from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound

from src.models import AppConfig, AwsBillingData, AwsCostLine


class AwsBillingError(Exception):
    """Error al obtener datos de AWS Cost Explorer."""


DEFAULT_SAVINGS_RECORD_TYPES = [
    "Solution Provider Program Discount",
    "Bundled Discount",
    "Private Rate Discount",
    "Distributor Discount",
]


def _norm_record_type(value: str) -> str:
    return "".join(c for c in value.lower() if c.isalnum())


def _month_bounds(billing_month: str) -> tuple[date, date]:
    year_str, month_str = billing_month.split("-")
    year = int(year_str)
    month = int(month_str)
    start = date(year, month, 1)
    if month == 12:
        end = date(year, 12, 31)
    else:
        next_month = date(year, month + 1, 1)
        end = next_month.fromordinal(next_month.toordinal() - 1)
    return start, end


def _parse_cost_amount(value: str) -> Decimal:
    return Decimal(value or "0")


def _paginate_cost_and_usage(client, params: dict) -> list[dict]:
    groups: list[dict] = []
    next_token = None
    while True:
        request = dict(params)
        if next_token:
            request["NextPageToken"] = next_token
        response = client.get_cost_and_usage(**request)
        for result in response.get("ResultsByTime", []):
            groups.extend(result.get("Groups", []))
        next_token = response.get("NextPageToken")
        if not next_token:
            break
    return groups


def _fetch_savings_breakdown(
    client,
    time_period: dict,
    savings_record_types: list[str],
) -> tuple[Decimal, dict[str, Decimal]]:
    # Comparación tolerante: "Solution Provider Program Discount" == "SolutionProviderProgramDiscount".
    record_types = {
        _norm_record_type(r) for r in (savings_record_types or DEFAULT_SAVINGS_RECORD_TYPES)
    }
    groups = _paginate_cost_and_usage(
        client,
        {
            "TimePeriod": time_period,
            "Granularity": "MONTHLY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": [{"Type": "DIMENSION", "Key": "RECORD_TYPE"}],
        },
    )

    breakdown: dict[str, Decimal] = {}
    for group in groups:
        record_type = group["Keys"][0]
        if _norm_record_type(record_type) not in record_types:
            continue
        amount = _parse_cost_amount(group["Metrics"]["UnblendedCost"]["Amount"])
        if amount == 0:
            continue
        # Los descuentos vienen negativos en Cost Explorer; el ahorro es el valor absoluto.
        savings = abs(amount)
        breakdown[record_type] = breakdown.get(record_type, Decimal("0")) + savings

    total_savings = sum(breakdown.values(), start=Decimal("0"))
    return total_savings, breakdown


def _fetch_marketplace_breakdown(
    client,
    time_period: dict,
    billing_entity: str,
) -> tuple[Decimal, dict[str, Decimal]]:
    """Cargos de AWS Marketplace por servicio/producto (p. ej. Oracle Database@AWS).

    Estos importes ya forman parte del UnblendedCost por SERVICE; la consulta solo
    los aísla filtrando por BILLING_ENTITY para poder auditarlos por separado.
    """
    groups = _paginate_cost_and_usage(
        client,
        {
            "TimePeriod": time_period,
            "Granularity": "MONTHLY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
            "Filter": {"Dimensions": {"Key": "BILLING_ENTITY", "Values": [billing_entity]}},
        },
    )
    breakdown: dict[str, Decimal] = {}
    for group in groups:
        service = group["Keys"][0]
        amount = _parse_cost_amount(group["Metrics"]["UnblendedCost"]["Amount"])
        if amount == 0:
            continue
        breakdown[service] = breakdown.get(service, Decimal("0")) + amount
    return sum(breakdown.values(), start=Decimal("0")), breakdown


def fetch_aws_billing(
    billing_month: str,
    config: AppConfig,
    profile: str | None = None,
) -> AwsBillingData:
    period_start, period_end = _month_bounds(billing_month)
    profile_name = profile or config.aws_profile

    try:
        session = boto3.Session(profile_name=profile_name, region_name=config.aws_region)
        client = session.client("ce")
        sts = session.client("sts")
        account_id = sts.get_caller_identity()["Account"]
    except ProfileNotFound as exc:
        raise AwsBillingError(
            f"Perfil AWS '{profile_name}' no encontrado. "
            f"Configure ~/.aws/config o use otro perfil con --profile."
        ) from exc
    except (NoCredentialsError, ClientError) as exc:
        raise AwsBillingError(
            f"Credenciales AWS inválidas o expiradas para el perfil '{profile_name}'. "
            f"Ejecute: aws sso login --profile {profile_name}"
        ) from exc

    time_period = {
        "Start": period_start.isoformat(),
        "End": (period_end.fromordinal(period_end.toordinal() + 1)).isoformat(),
    }

    lines: list[AwsCostLine] = []

    try:
        service_groups = _paginate_cost_and_usage(
            client,
            {
                "TimePeriod": time_period,
                "Granularity": "MONTHLY",
                "Metrics": ["UnblendedCost"],
                "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
            },
        )
        for group in service_groups:
            service = group["Keys"][0]
            amount = _parse_cost_amount(group["Metrics"]["UnblendedCost"]["Amount"])
            if amount == 0:
                continue
            lines.append(AwsCostLine(service=service, amount_usd=amount))

        savings_total, savings_breakdown = _fetch_savings_breakdown(
            client, time_period, config.savings_record_types
        )
        marketplace_total, marketplace_breakdown = _fetch_marketplace_breakdown(
            client, time_period, config.marketplace_billing_entity
        )
    except (ClientError, BotoCoreError) as exc:
        error_code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
        if error_code in {"ExpiredToken", "UnauthorizedOperation", "AccessDeniedException"}:
            raise AwsBillingError(
                f"Credenciales AWS inválidas o expiradas para el perfil '{profile_name}'. "
                f"Ejecute: aws sso login --profile {profile_name}"
            ) from exc
        raise AwsBillingError(f"Error al consultar Cost Explorer: {exc}") from exc

    total_unblended = sum((line.amount_usd for line in lines), start=Decimal("0"))
    # El Marketplace va incluido en total_unblended (la consulta por SERVICE no filtra
    # por entidad). Se valida que cada producto Marketplace exista en `lines`, para
    # detectar si alguna vez dejara de estar contemplado en el total.
    service_amounts = {line.service: line.amount_usd for line in lines}
    missing = [s for s in marketplace_breakdown if s not in service_amounts]
    if missing:
        raise AwsBillingError(
            "Servicios de AWS Marketplace no presentes en el total por SERVICE: "
            + ", ".join(sorted(missing))
        )
    total_adjusted = total_unblended + savings_total

    return AwsBillingData(
        period_start=period_start,
        period_end=period_end,
        lines=lines,
        total_unblended=total_unblended,
        savings_total=savings_total,
        savings_breakdown=savings_breakdown,
        marketplace_total=marketplace_total,
        marketplace_breakdown=marketplace_breakdown,
        total=total_adjusted,
        account_id=account_id,
        fetched_at=datetime.now(timezone.utc),
    )


def aws_billing_to_dict(data: AwsBillingData) -> dict:
    return data.model_dump(mode="json")
