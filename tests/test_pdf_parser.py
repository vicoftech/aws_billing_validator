from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.config_loader import load_config
from src.models import AppConfig
from src.pdf_parser import PdfParseError, parse_invoice_pdf


@pytest.fixture
def config() -> AppConfig:
    root = Path(__file__).resolve().parents[1]
    return load_config(
        root / "config" / "config.yaml",
        root / "config" / "service_mapping.yaml",
    )


SAMPLE_TEXT = """
Invoice Number: INV-2026-001
Period: 2026-07-01 to 2026-07-31
Currency: USD
Account ID: 123456789012

Service                         Amount
Amazon Elastic Compute Cloud    1500.00
Amazon Simple Storage Service    250.50
Management Fee                   100.00

Subtotal: 1850.50
Tax: 0.00
Total: 1850.50
"""


def _mock_pdfplumber(text: str, tables: list | None = None) -> MagicMock:
    mock_page = MagicMock()
    mock_page.extract_text.return_value = text
    mock_page.extract_tables.return_value = tables or []

    mock_pdf = MagicMock()
    mock_pdf.__enter__.return_value.pages = [mock_page]
    mock_pdf.__exit__.return_value = False
    return mock_pdf


def test_parse_invoice_from_text(config: AppConfig, tmp_path: Path) -> None:
    pdf_path = tmp_path / "factura.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    table = [
        ["Service", "Amount"],
        ["Amazon Elastic Compute Cloud", "1500.00"],
        ["Amazon Simple Storage Service", "250.50"],
        ["Management Fee", "100.00"],
    ]

    with patch("src.pdf_parser.pdfplumber.open", return_value=_mock_pdfplumber(SAMPLE_TEXT, [table])):
        invoice = parse_invoice_pdf(pdf_path, config)

    assert invoice.billing_month == "2026-07"
    assert invoice.invoice_number == "INV-2026-001"
    assert invoice.aws_account_id == "123456789012"
    assert invoice.currency == "USD"
    assert invoice.total == Decimal("1850.50")
    assert len(invoice.lines) >= 3

    fee_lines = [l for l in invoice.lines if l.is_provider_fee]
    assert len(fee_lines) >= 1


def test_parse_invoice_missing_period_aborts(config: AppConfig, tmp_path: Path) -> None:
    pdf_path = tmp_path / "bad.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    with patch(
        "src.pdf_parser.pdfplumber.open",
        return_value=_mock_pdfplumber("Invoice without dates\nTotal: 100.00"),
    ):
        with pytest.raises(PdfParseError, match="período"):
            parse_invoice_pdf(pdf_path, config)


def test_parse_invoice_missing_file(config: AppConfig, tmp_path: Path) -> None:
    with pytest.raises(PdfParseError, match="no encontrado"):
        parse_invoice_pdf(tmp_path / "missing.pdf", config)


def test_parse_invoice_empty_pdf_aborts(config: AppConfig, tmp_path: Path) -> None:
    pdf_path = tmp_path / "empty.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    with patch(
        "src.pdf_parser.pdfplumber.open",
        return_value=_mock_pdfplumber("", []),
    ), patch(
        "src.pdf_parser._extract_text_via_ocr",
        side_effect=PdfParseError("no contiene texto"),
    ):
        with pytest.raises(PdfParseError, match="no contiene texto"):
            parse_invoice_pdf(pdf_path, config)


OCR_SCANNED_TEXT = """
FACTURA DE CREDITO
ELECTRONICA MiPyMEs
Fecha: 13/11/2026
CODIGO DESCRIPCION CANTIDAD PRECIO TOTAL
Aws Resale Servicios AWS Octubre 2026 48.878,67 48.878,67
Aws Cargo Administrativo 6,5% 3.177,11 3.177,11
Administrative
Fee
Neto : 52.055,78
Importe IVA 21% : 10.931 ,71
Son dólares: sesenta y dos mil novecientos ochenta y siete y 49 / 100 : 62.987,49
ENCABEZADO
FACTURA DE CREDITO
Código Nro. 0011-00000393
"""


def test_parse_scanned_invoice_ocr_merges_lines_and_normalizes_amounts(
    config: AppConfig, tmp_path: Path
) -> None:
    """Regresión factura Cloudhesive oct-2026: faltaba el cargo admin., IVA mal leído, sin total."""
    pdf_path = tmp_path / "scan.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    from src.pdf_parser import OCR_SPACE_BEFORE_DECIMALS

    ocr_text = OCR_SPACE_BEFORE_DECIMALS.sub("", OCR_SCANNED_TEXT)
    with patch(
        "src.pdf_parser.pdfplumber.open", return_value=_mock_pdfplumber("", [])
    ), patch("src.pdf_parser._extract_text_via_ocr", return_value=ocr_text):
        invoice = parse_invoice_pdf(pdf_path, config)

    assert invoice.invoice_number == "0011-00000393"
    assert invoice.billing_month == "2026-10"
    assert invoice.subtotal == Decimal("52055.78")
    assert invoice.tax == Decimal("10931.71")
    assert invoice.total == Decimal("62987.49")
    assert [(l.amount, l.is_provider_fee) for l in invoice.lines] == [
        (Decimal("48878.67"), False),
        (Decimal("3177.11"), True),
    ]
    assert invoice.parse_warnings == []


def test_parse_warns_when_lines_do_not_match_net(config: AppConfig, tmp_path: Path) -> None:
    pdf_path = tmp_path / "scan.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    text = (
        "Aws Resale Servicios AWS Octubre 2026 48.878,67 48.878,67\n"
        "Neto : 52.055,78\n"
        "Importe IVA 21% : 10.931,71\n"
        "Son dólares: sesenta : 62.987,49\n"
    )
    with patch(
        "src.pdf_parser.pdfplumber.open", return_value=_mock_pdfplumber("", [])
    ), patch("src.pdf_parser._extract_text_via_ocr", return_value=text):
        invoice = parse_invoice_pdf(pdf_path, config)
    assert any("no coincide con el neto" in w for w in invoice.parse_warnings)
