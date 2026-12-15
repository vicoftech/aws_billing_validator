"""Carga el billing de AWS desde archivos exportados por scripts/collect_aws_billing.*

Permite correr el validador OFFLINE (sin acceso al profile AWS) a partir de los
archivos TSV generados en otra PC y commiteados en ``input/aws_billing/<YYYY-MM>/``.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from src.aws_billing_client import AwsBillingError, _month_bounds
from src.models import AppConfig, AwsBillingData, AwsCostLine

FILE_BY_SERVICE = "01_cost_by_service.txt"
FILE_BY_RECORD_TYPE = "02_cost_by_record_type.txt"
FILE_MARKETPLACE = "05_marketplace_by_service.txt"
FILE_IDENTITY = "00_identity.txt"

REQUIRED_FILES = (FILE_BY_SERVICE, FILE_BY_RECORD_TYPE, FILE_MARKETPLACE)


def _norm(value: str) -> str:
    """'Solution Provider Program Discount' == 'SolutionProviderProgramDiscount'."""
    return re.sub(r"[^a-z0-9]", "", value.lower())


def resolve_input_dir(input_dir: Path, billing_month: str) -> Path:
    """Acepta la base (``input/aws_billing``) o directamente la carpeta del período."""
    candidate = input_dir / billing_month
    return candidate if candidate.is_dir() else input_dir


def _read_tsv(path: Path, ncols: int) -> list[list[str]]:
    if not path.exists():
        raise AwsBillingError(
            f"Falta el archivo de input {path}. Ejecute scripts/collect_aws_billing.sh "
            f"(o .ps1) en una PC con acceso al profile AWS y copie el resultado."
        )
    rows: list[list[str]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = raw.rstrip("\r\n")
        if line.startswith("# ERROR"):
            raise AwsBillingError(
                f"{path.name} contiene un error de la recolección ({line[2:].strip()}). "
                f"Vuelva a ejecutar el script de recolección y revise permisos IAM."
            )
        if not line.strip() or line.startswith("#"):
            continue
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) < ncols:
            raise AwsBillingError(
                f"{path.name}:{lineno}: se esperaban {ncols} columnas separadas por TAB, "
                f"hay {len(cells)}: {line!r}"
            )
        rows.append(cells)
    return rows


def _amount(path: Path, cell: str) -> Decimal:
    try:
        return Decimal(cell)
    except InvalidOperation as exc:
        raise AwsBillingError(f"{path.name}: monto inválido {cell!r}") from exc


def _read_account_id(directory: Path) -> str | None:
    path = directory / FILE_IDENTITY
    if not path.exists():
        return None
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        if raw.startswith("account_id\t"):
            return raw.split("\t", 1)[1].strip() or None
    return None


def load_aws_billing_from_input(
    input_dir: Path,
    billing_month: str,
    config: AppConfig,
) -> AwsBillingData:
    period_start, period_end = _month_bounds(billing_month)
    directory = resolve_input_dir(input_dir, billing_month)
    if not directory.is_dir():
        raise AwsBillingError(f"No existe la carpeta de input AWS: {directory}")

    paths = {name: directory / name for name in REQUIRED_FILES}

    # --- costo por servicio (UnblendedCost; incluye Marketplace y descuentos) ---
    service_amounts: dict[str, Decimal] = {}
    for service, amount in _read_tsv(paths[FILE_BY_SERVICE], 2):
        value = _amount(paths[FILE_BY_SERVICE], amount)
        service_amounts[service] = service_amounts.get(service, Decimal("0")) + value
    lines = [
        AwsCostLine(service=s, amount_usd=a) for s, a in service_amounts.items() if a != 0
    ]
    total_unblended = sum((line.amount_usd for line in lines), start=Decimal("0"))

    # --- ahorros (tab Savings): descuentos del proveedor, negativos en Cost Explorer ---
    wanted = {_norm(r) for r in config.savings_record_types}
    savings_breakdown: dict[str, Decimal] = {}
    other_record_types: dict[str, Decimal] = {}
    for record_type, amount in _read_tsv(paths[FILE_BY_RECORD_TYPE], 2):
        value = _amount(paths[FILE_BY_RECORD_TYPE], amount)
        if value == 0:
            continue
        if _norm(record_type) in wanted:
            savings_breakdown[record_type] = savings_breakdown.get(record_type, Decimal("0")) + abs(value)
        elif value < 0:
            # Los descuentos/créditos vienen negativos; Usage/Tax/Fee no son ahorros.
            other_record_types[record_type] = value
    savings_total = sum(savings_breakdown.values(), start=Decimal("0"))

    # --- AWS Marketplace (Oracle Database@AWS, etc.) ---
    marketplace_breakdown: dict[str, Decimal] = {}
    for service, amount in _read_tsv(paths[FILE_MARKETPLACE], 2):
        value = _amount(paths[FILE_MARKETPLACE], amount)
        if value == 0:
            continue
        marketplace_breakdown[service] = marketplace_breakdown.get(service, Decimal("0")) + value
    missing = [s for s in marketplace_breakdown if s not in service_amounts]
    if missing:
        raise AwsBillingError(
            "Servicios de AWS Marketplace no presentes en el total por SERVICE: "
            + ", ".join(sorted(missing))
        )
    marketplace_total = sum(marketplace_breakdown.values(), start=Decimal("0"))

    notes = [f"Fuente: archivos exportados de Cost Explorer en {directory}."]
    if not savings_breakdown:
        notes.append(
            "No se encontraron RECORD_TYPE de ahorros (savings_record_types en config) con importe "
            f"distinto de cero. Record types negativos presentes: {', '.join(sorted(other_record_types)) or 'ninguno'}."
        )
    elif other_record_types:
        notes.append(
            "Record types negativos NO tratados como ahorro (revisar si alguno corresponde a la tab Savings): "
            + ", ".join(f"{k} ({v:+.2f})" for k, v in sorted(other_record_types.items()))
        )

    run_info = directory / "_run_info.txt"
    fetched_at = (
        datetime.fromtimestamp(run_info.stat().st_mtime, tz=timezone.utc)
        if run_info.exists()
        else datetime.fromtimestamp(paths[FILE_BY_SERVICE].stat().st_mtime, tz=timezone.utc)
    )

    return AwsBillingData(
        period_start=period_start,
        period_end=period_end,
        lines=lines,
        total_unblended=total_unblended,
        savings_total=savings_total,
        savings_breakdown=savings_breakdown,
        marketplace_total=marketplace_total,
        marketplace_breakdown=marketplace_breakdown,
        total=total_unblended + savings_total,
        account_id=_read_account_id(directory),
        fetched_at=fetched_at,
        notes=notes,
    )
