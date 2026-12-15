from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from src.comparator import compare_invoice_to_aws, normalize_service_name
from src.config_loader import load_config
from src.models import AppConfig, AwsBillingData, AwsCostLine, InvoiceData, InvoiceLine, FindingStatus


@pytest.fixture
def config() -> AppConfig:
    root = Path(__file__).resolve().parents[1]
    return load_config(
        root / "config" / "config.yaml",
        root / "config" / "service_mapping.yaml",
    )


def _invoice(lines: list[tuple[str, Decimal, bool]], total: Decimal) -> InvoiceData:
    return InvoiceData(
        invoice_number="TEST-001",
        billing_month="2026-07",
        currency="USD",
        lines=[
            InvoiceLine(service=s, amount=a, is_provider_fee=fee)
            for s, a, fee in lines
        ],
        total=total,
    )


def _aws(
    lines: list[tuple[str, Decimal]],
    savings_total: Decimal = Decimal("0"),
    savings_breakdown: dict[str, Decimal] | None = None,
) -> AwsBillingData:
    from datetime import date, datetime, timezone

    cost_lines = [AwsCostLine(service=s, amount_usd=a) for s, a in lines]
    total_unblended = sum((l.amount_usd for l in cost_lines), start=Decimal("0"))
    breakdown = savings_breakdown or {}
    total = total_unblended + savings_total
    return AwsBillingData(
        period_start=date(2026, 7, 1),
        period_end=date(2026, 7, 31),
        lines=cost_lines,
        total_unblended=total_unblended,
        savings_total=savings_total,
        savings_breakdown=breakdown,
        total=total,
        fetched_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
    )


def test_normalize_service_name_ec2_alias(config: AppConfig) -> None:
    assert normalize_service_name("EC2", config) == "EC2"
    assert normalize_service_name("Amazon Elastic Compute Cloud", config) == "EC2"


def test_exact_match_approves(config: AppConfig) -> None:
    invoice = _invoice(
        [
            ("EC2", Decimal("1000.00"), False),
            ("S3", Decimal("200.00"), False),
        ],
        Decimal("1200.00"),
    )
    aws = _aws(
        [
            ("Amazon Elastic Compute Cloud - Compute", Decimal("1000.00")),
            ("Amazon Simple Storage Service", Decimal("200.00")),
        ]
    )
    result = compare_invoice_to_aws(invoice, aws, config)
    assert result.verdict == "APROBAR"
    assert all(line.status == FindingStatus.OK for line in result.lines if line.aws_amount)


def test_within_tolerance_approves(config: AppConfig) -> None:
    invoice = _invoice([("EC2", Decimal("1010.00"), False)], Decimal("1010.00"))
    aws = _aws([("Amazon Elastic Compute Cloud - Compute", Decimal("1000.00"))])
    result = compare_invoice_to_aws(invoice, aws, config)
    assert result.verdict in ("APROBAR", "REVISION_MANUAL")
    assert result.lines[0].status in (FindingStatus.OK, FindingStatus.MINOR)


def test_critical_missing_aws_service(config: AppConfig) -> None:
    invoice = _invoice([("EC2", Decimal("500.00"), False)], Decimal("500.00"))
    aws = _aws([])
    result = compare_invoice_to_aws(invoice, aws, config)
    assert result.verdict == "RECHAZAR"
    assert any(line.status == FindingStatus.CRITICAL for line in result.lines)


def test_critical_service_only_in_aws(config: AppConfig) -> None:
    invoice = _invoice([], Decimal("0"))
    aws = _aws([("Amazon Simple Storage Service", Decimal("100.00"))])
    result = compare_invoice_to_aws(invoice, aws, config)
    assert result.verdict == "RECHAZAR"
    assert any(line.status == FindingStatus.CRITICAL for line in result.lines)


def test_provider_fee_marked_minor(config: AppConfig) -> None:
    invoice = _invoice(
        [
            ("EC2", Decimal("1000.00"), False),
            ("Management Fee", Decimal("50.00"), True),
        ],
        Decimal("1050.00"),
    )
    aws = _aws([("Amazon Elastic Compute Cloud - Compute", Decimal("1000.00"))])
    result = compare_invoice_to_aws(invoice, aws, config)
    fee_lines = [l for l in result.lines if "Management" in l.service or l.notes and "proveedor" in l.notes.lower()]
    assert fee_lines
    assert fee_lines[0].status == FindingStatus.MINOR


def test_large_difference_rejects(config: AppConfig) -> None:
    invoice = _invoice([("EC2", Decimal("2000.00"), False)], Decimal("2000.00"))
    aws = _aws([("Amazon Elastic Compute Cloud - Compute", Decimal("1000.00"))])
    result = compare_invoice_to_aws(invoice, aws, config)
    assert result.verdict in ("RECHAZAR", "REVISION_MANUAL")


def test_aws_fixture_file_exists() -> None:
    fixture = Path(__file__).parent / "fixtures" / "aws_billing_sample.json"
    assert fixture.exists()
    data = json.loads(fixture.read_text(encoding="utf-8"))
    assert "lines" in data


def test_provider_fee_does_not_block_approval(config: AppConfig) -> None:
    invoice = _invoice(
        [
            ("Aws Resale Servicios AWS Julio 2026", Decimal("20626.61"), False),
            ("Management Fee", Decimal("50.00"), True),
        ],
        Decimal("20626.61"),
    )
    aws = _aws(
        [("EC2", Decimal("19015.16"))],
        savings_total=Decimal("1611.67"),
        savings_breakdown={"Solution Provider Program Discount": Decimal("1611.67")},
    )
    aws.total = Decimal("20626.83")

    result = compare_invoice_to_aws(invoice, aws, config)
    assert result.verdict == "APROBAR"


def test_savings_added_to_aws_total(config: AppConfig) -> None:
    invoice = _invoice(
        [("Aws Resale Servicios AWS Julio 2026", Decimal("20626.61"), False)],
        Decimal("20626.61"),
    )
    aws = _aws(
        [("EC2", Decimal("19015.16"))],
        savings_total=Decimal("1611.67"),
        savings_breakdown={"Solution Provider Program Discount": Decimal("1611.67")},
    )
    aws.total = Decimal("20626.83")

    result = compare_invoice_to_aws(invoice, aws, config)
    assert result.total_aws_savings == Decimal("1611.67")
    assert result.total_aws == Decimal("20626.83")
    assert result.verdict == "APROBAR"


def _aws_with_marketplace(
    lines: list[tuple[str, Decimal]],
    marketplace: dict[str, Decimal],
    savings_total: Decimal = Decimal("0"),
) -> AwsBillingData:
    aws = _aws(
        lines,
        savings_total=savings_total,
        savings_breakdown={"Solution Provider Program Discount": savings_total} if savings_total else None,
    )
    aws.marketplace_breakdown = marketplace
    aws.marketplace_total = sum(marketplace.values(), start=Decimal("0"))
    return aws


def test_marketplace_oracle_included_in_total_and_reported(config: AppConfig) -> None:
    """Oct 2026 (importes de CE redondeados por servicio): AWS 25,912.23 + Marketplace 20,863.36 + ahorros 2,103.27."""
    invoice = _invoice(
        [
            ("Aws Resale Servicios AWS Octubre", Decimal("48878.67"), False),
            ("Aws Cargo Administrativo 6,5%", Decimal("3177.11"), True),
        ],
        Decimal("62987.49"),
    )
    aws = _aws_with_marketplace(
        [
            ("Amazon Elastic Compute Cloud - Compute", Decimal("25912.23")),
            ("Oracle Database@AWS", Decimal("19166.66")),
            ("Fortinet FortiGate VM Next-Generation Firewall | Network Security", Decimal("1477.98")),
            ("Claude Sonnet 4.6 (Amazon Bedrock Edition)", Decimal("172.51")),
            ("Claude Haiku 4.5 (Amazon Bedrock Edition)", Decimal("45.38")),
            ("Claude Sonnet 4.5 (Amazon Bedrock Edition)", Decimal("0.83")),
        ],
        marketplace={
            "Oracle Database@AWS": Decimal("19166.66"),
            "Fortinet FortiGate VM Next-Generation Firewall | Network Security": Decimal("1477.98"),
            "Claude Sonnet 4.6 (Amazon Bedrock Edition)": Decimal("172.51"),
            "Claude Haiku 4.5 (Amazon Bedrock Edition)": Decimal("45.38"),
            "Claude Sonnet 4.5 (Amazon Bedrock Edition)": Decimal("0.83"),
        },
        savings_total=Decimal("2103.27"),
    )

    result = compare_invoice_to_aws(invoice, aws, config)

    # El Marketplace forma parte del total AWS y del veredicto.
    assert result.total_aws_marketplace == Decimal("20863.36")
    assert result.total_aws_unblended == Decimal("46775.59")
    assert result.total_aws == Decimal("48878.86")
    assert result.verdict == "APROBAR"

    # Se destaca Oracle y se demuestra que la factura cierra solo con Marketplace.
    finding = next(f for f in result.findings if f.startswith("AWS Marketplace incluido"))
    assert "Oracle Database@AWS" in finding
    assert "Contratación destacada" in finding
    assert "La factura incluye el Marketplace" in finding
    assert any(line.service == "[AWS Marketplace incluido]" for line in result.lines)
    assert any(
        line.service == "Oracle Database@AWS" and "[AWS Marketplace]" in (line.notes or "")
        for line in result.lines
    )


def test_fee_ratio_reported_for_consolidated_invoice(config: AppConfig) -> None:
    invoice = _invoice(
        [
            ("Aws Resale Servicios AWS Octubre", Decimal("48878.67"), False),
            ("Aws Cargo Administrativo 6,5%", Decimal("3177.11"), True),
        ],
        Decimal("62987.49"),
    )
    aws = _aws([("EC2", Decimal("48878.87"))])
    result = compare_invoice_to_aws(invoice, aws, config)
    assert any("6.50%" in f for f in result.findings)
    assert result.verdict == "APROBAR"


def test_without_marketplace_invoice_would_not_match(config: AppConfig) -> None:
    """Si el Marketplace no estuviera contemplado, la factura quedaría fuera de tolerancia."""
    invoice = _invoice(
        [("Aws Resale Servicios AWS Octubre", Decimal("48878.67"), False)],
        Decimal("48878.67"),
    )
    aws = _aws_with_marketplace(
        [("EC2", Decimal("25912.23")), ("Oracle Database@AWS", Decimal("20863.37"))],
        marketplace={"Oracle Database@AWS": Decimal("20863.37")},
        savings_total=Decimal("2103.27"),
    )
    result = compare_invoice_to_aws(invoice, aws, config)
    finding = next(f for f in result.findings if f.startswith("AWS Marketplace incluido"))
    assert "sin Marketplace sería" in finding
    assert "(fuera de tolerancia)" in finding
