from __future__ import annotations

import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from src.aws_billing_client import AwsBillingError
from src.aws_billing_input import load_aws_billing_from_input
from src.comparator import compare_invoice_to_aws
from src.config_loader import load_config
from src.models import AppConfig, InvoiceData, InvoiceLine

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_BASE = ROOT / "tests" / "fixtures" / "aws_input"


@pytest.fixture
def config() -> AppConfig:
    return load_config(ROOT / "config" / "config.yaml", ROOT / "config" / "service_mapping.yaml")


def test_loads_totals_savings_and_marketplace(config: AppConfig) -> None:
    data = load_aws_billing_from_input(FIXTURE_BASE, "2026-07", config)

    assert data.account_id == "123456789012"
    assert data.total_unblended == Decimal("2075.00")
    # Ahorros: SolutionProviderProgramDiscount (sin espacios) + Bundled Discount, en valor absoluto.
    assert data.savings_breakdown == {
        "SolutionProviderProgramDiscount": Decimal("90.00"),
        "Bundled Discount": Decimal("10.00"),
    }
    assert data.savings_total == Decimal("100.00")
    # El ahorro se SUMA al costo (es del proveedor, no del consumidor).
    assert data.total == Decimal("2175.00")
    # Marketplace ya está incluido en el total por servicio; solo se desglosa.
    assert data.marketplace_breakdown == {"Oracle Database@AWS": Decimal("810.00")}
    assert data.marketplace_total == Decimal("810.00")
    # Credit no es ahorro del proveedor: se avisa, no se suma.
    assert any("Credit" in n for n in data.notes)


def test_accepts_period_dir_directly(config: AppConfig) -> None:
    data = load_aws_billing_from_input(FIXTURE_BASE / "2026-07", "2026-07", config)
    assert data.total == Decimal("2175.00")


def test_missing_file_gives_clear_error(config: AppConfig, tmp_path: Path) -> None:
    with pytest.raises(AwsBillingError, match="collect_aws_billing"):
        load_aws_billing_from_input(tmp_path, "2026-07", config)


def test_collection_error_marker_aborts(config: AppConfig, tmp_path: Path) -> None:
    shutil.copytree(FIXTURE_BASE / "2026-07", tmp_path / "2026-07")
    path = tmp_path / "2026-07" / "05_marketplace_by_service.txt"
    path.write_text(path.read_text() + "# ERROR consultando 05\n# AccessDenied\n")
    with pytest.raises(AwsBillingError, match="error de la recolección"):
        load_aws_billing_from_input(tmp_path, "2026-07", config)


def test_marketplace_service_missing_from_total_aborts(config: AppConfig, tmp_path: Path) -> None:
    shutil.copytree(FIXTURE_BASE / "2026-07", tmp_path / "2026-07")
    (tmp_path / "2026-07" / "05_marketplace_by_service.txt").write_text("Otro Producto\t5.00\n")
    with pytest.raises(AwsBillingError, match="Marketplace"):
        load_aws_billing_from_input(tmp_path, "2026-07", config)


def test_comparison_uses_savings_marketplace_and_highlights(config: AppConfig) -> None:
    aws = load_aws_billing_from_input(FIXTURE_BASE, "2026-07", config)
    invoice = InvoiceData(
        invoice_number="T-1",
        billing_month="2026-07",
        lines=[InvoiceLine(service="Servicios AWS", amount=Decimal("2175.00"))],
        total=Decimal("2175.00"),
    )
    result = compare_invoice_to_aws(invoice, aws, config)
    assert result.total_aws == Decimal("2175.00")
    assert result.total_aws_marketplace == Decimal("810.00")
    assert result.verdict == "APROBAR"
    joined = " ".join(result.findings)
    assert "Oracle Database@AWS" in joined and "AWS Marketplace" in joined
    assert "AWS Direct Connect" in joined and "AWS directo" in joined
