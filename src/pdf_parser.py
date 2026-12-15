from __future__ import annotations

import os
import re
import shutil
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pdfplumber

from src.models import AppConfig, InvoiceData, InvoiceLine


class PdfParseError(Exception):
    """Error al parsear la factura PDF."""


MONTH_NAMES = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

AMOUNT_PATTERN = re.compile(
    r"(?P<currency>USD|EUR|DOP|\$|€)?\s*"
    r"(?P<amount>-?\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})|-?\d+[.,]\d{2})"
)
ARG_AMOUNT = r"\d{1,3}(?:\.\d{3})*,\d{2}"
USD_AMOUNT = r"\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+\.\d{2}"
DATE_ISO_PATTERN = re.compile(
    r"(?P<start>\d{4}-\d{2}-\d{2})\s*(?:to|a|–|-|—)\s*(?P<end>\d{4}-\d{2}-\d{2})"
)
AWS_SERVICES_PERIOD_PATTERN = re.compile(
    r"servicios\s+aws\s+(?P<month>[a-zA-Z]+)\s+(?P<year>20\d{2})",
    re.IGNORECASE,
)
KNOWN_MONTHS_PATTERN = "|".join(MONTH_NAMES.keys())
DATE_MONTH_YEAR_PATTERN = re.compile(
    rf"(?P<month>{KNOWN_MONTHS_PATTERN})\s+(?P<year>20\d{{2}})",
    re.IGNORECASE,
)
INVOICE_NUMBER_PATTERN = re.compile(
    r"(?:invoice\s*(?:no\.?|number|#|n[°º])?|factura\s*(?:n[°º]|no\.?|#)?)\s*:?\s*"
    r"(?P<number>[A-Z0-9][A-Z0-9\-_/]+)",
    re.IGNORECASE,
)
INVOICE_FCEA_PATTERN = re.compile(r"\b(\d{4}-\d{8})\b")
AWS_ACCOUNT_PATTERN = re.compile(
    r"(?:account\s*(?:id|number|no\.?)?|cuenta\s*(?:aws)?)\s*:?\s*(?P<id>\d{12})",
    re.IGNORECASE,
)
CURRENCY_PATTERN = re.compile(
    r"(?:currency|moneda)\s*:?\s*(?P<currency>USD|EUR|DOP)",
    re.IGNORECASE,
)
TOTAL_PATTERN = re.compile(
    r"(?:total|grand\s+total|amount\s+due|importe\s+total)\s*(?P<sep>:)?\s*"
    r"(?P<currency>USD|EUR|DOP|\$)?\s*"
    rf"(?P<amount>{ARG_AMOUNT}|{USD_AMOUNT})",
    re.IGNORECASE,
)
SUBTOTAL_PATTERN = re.compile(
    r"(?:subtotal|sub\s*total|neto)\s*:?\s*"
    r"(?P<currency>USD|EUR|DOP|\$)?\s*"
    rf"(?P<amount>{ARG_AMOUNT}|{USD_AMOUNT})",
    re.IGNORECASE,
)
TAX_PATTERN = re.compile(
    r"(?:tax|iva|itbis|impuesto)(?:\s*\d+(?:\.\d+)?%)?\s*:?\s*"
    r"(?P<currency>USD|EUR|DOP|\$)?\s*"
    rf"(?P<amount>{ARG_AMOUNT}|{USD_AMOUNT})",
    re.IGNORECASE,
)
FX_RATE_PATTERN = re.compile(
    r"tipo\s+de\s+cambio\s*:?\s*(?P<rate>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
CLOUDHESIVE_LINE_PATTERN = re.compile(
    rf"^(?P<desc>Aws\s+.+?)\s+\d+\s+{ARG_AMOUNT}\s+(?P<amount>{ARG_AMOUNT})\s*$",
    re.MULTILINE | re.IGNORECASE,
)
CLOUDHESIVE_OCR_RESALE_PATTERN = re.compile(
    rf"^Aws\s+Resale\s+Servicios\s+AWS\s+(?P<month>\w+)\s+(?P<year>20\d{{2}})\s+"
    rf"(?:(?:{ARG_AMOUNT})\s+)?(?P<amount>{ARG_AMOUNT})",
    re.MULTILINE | re.IGNORECASE,
)
CLOUDHESIVE_OCR_FEE_PATTERN = re.compile(
    rf"^Aws\s+Cargo\s+Administrativo[^\n]*?"
    rf"(?:{ARG_AMOUNT}\s+)?(?P<amount>{ARG_AMOUNT})\s*$",
    re.MULTILINE | re.IGNORECASE,
)
SON_DOLARES_TOTAL_PATTERN = re.compile(
    # `d\S{1,2}lares` tolera que el OCR lea mal la "ó" de "dólares".
    r"son\s+d\S{1,2}lares.*?[:]\s*(?P<amount>\d{1,3}(?:\.\d{3})*[.,]\d{2})",
    re.IGNORECASE | re.DOTALL,
)
INVOICE_HEADER_NUMBER_PATTERN = re.compile(r"\b(\d{4})\s*[-–]\s*(\d{6,8})\b")
OCR_SPACE_BEFORE_DECIMALS = re.compile(r"(?<=\d)\s+(?=,\d{2}\b)")
OCR_AMOUNT = rf"{ARG_AMOUNT}|\d{{1,3}}(?:\.\d{{3}})+\.\d{{2}}"


def _parse_amount(raw: str) -> Decimal:
    cleaned = raw.strip().replace(" ", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+\.\d{2}", cleaned):
        integer_part, decimal_part = cleaned.rsplit(".", 1)
        cleaned = integer_part.replace(".", "") + "." + decimal_part
    elif re.fullmatch(ARG_AMOUNT, cleaned):
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    else:
        cleaned = cleaned.replace(",", "")
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise PdfParseError(f"Monto inválido: {raw}") from exc


def _resolve_tesseract_cmd() -> str | None:
    env_cmd = os.environ.get("TESSERACT_CMD")
    if env_cmd and Path(env_cmd).exists():
        return env_cmd
    which = shutil.which("tesseract")
    if which:
        return which
    default_win = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if default_win.exists():
        return str(default_win)
    return None


def _extract_text_via_ocr(pdf_path: Path) -> str:
    try:
        import pytesseract
    except ImportError as exc:
        raise PdfParseError(
            "PDF escaneado (solo imagen). Instale: pip install pytesseract pillow"
        ) from exc

    tesseract_cmd = _resolve_tesseract_cmd()
    if not tesseract_cmd:
        raise PdfParseError(
            "PDF escaneado: Tesseract OCR no encontrado. "
            "Instale Tesseract OCR o defina TESSERACT_CMD."
        )
    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    parts: list[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_idx, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            if text.strip():
                parts.append(text)
                continue
            img = page.to_image(resolution=300)
            parts.append(pytesseract.image_to_string(img.original, lang="eng+spa"))
            if page_idx == 0:
                # El número de comprobante suele estar en el encabezado y el OCR de página
                # completa lo pierde; se re-lee solo la franja superior derecha.
                header = page.crop((page.width * 0.5, 0, page.width, page.height * 0.12))
                header_text = pytesseract.image_to_string(
                    header.to_image(resolution=300).original,
                    lang="eng+spa",
                    config="--psm 6",
                )
                parts.append(f"ENCABEZADO\n{header_text}")
    # El OCR a veces separa los decimales ("10.931 ,71"): se normaliza antes de parsear montos.
    return OCR_SPACE_BEFORE_DECIMALS.sub("", "\n".join(parts)).strip()


def _month_bounds(year: int, month_num: int) -> tuple[date, date, str]:
    start = date(year, month_num, 1)
    if month_num == 12:
        end = date(year, 12, 31)
    else:
        next_month = date(year, month_num + 1, 1)
        end = next_month.fromordinal(next_month.toordinal() - 1)
    return start, end, f"{year:04d}-{month_num:02d}"


def _normalize_currency(token: str | None) -> str:
    if not token:
        return "USD"
    token = token.strip().upper()
    if token == "$":
        return "USD"
    if token == "€":
        return "EUR"
    return token


def _month_name_to_number(name: str) -> int | None:
    return MONTH_NAMES.get(name.lower())


def _extract_period(text: str) -> tuple[date | None, date | None, str | None]:
    iso_match = DATE_ISO_PATTERN.search(text)
    if iso_match:
        start = date.fromisoformat(iso_match.group("start"))
        end = date.fromisoformat(iso_match.group("end"))
        billing_month = f"{start.year:04d}-{start.month:02d}"
        return start, end, billing_month

    aws_match = AWS_SERVICES_PERIOD_PATTERN.search(text)
    if aws_match:
        month_num = _month_name_to_number(aws_match.group("month"))
        if month_num:
            year = int(aws_match.group("year"))
            return _month_bounds(year, month_num)

    for month_match in DATE_MONTH_YEAR_PATTERN.finditer(text):
        month_num = _month_name_to_number(month_match.group("month"))
        if month_num:
            year = int(month_match.group("year"))
            return _month_bounds(year, month_num)

    billing_month_match = re.search(r"\b(20\d{2})[-/](\d{2})\b", text)
    if billing_month_match:
        year = int(billing_month_match.group(1))
        month = int(billing_month_match.group(2))
        return _month_bounds(year, month)

    return None, None, None


def _is_provider_fee(service: str, description: str | None, keywords: list[str]) -> bool:
    haystack = f"{service} {description or ''}".lower()
    return any(keyword.lower() in haystack for keyword in keywords)


def _extract_lines_from_tables(
    tables: list[list[list[str | None]]],
    config: AppConfig,
) -> list[InvoiceLine]:
    lines: list[InvoiceLine] = []
    for table in tables:
        if not table or len(table) < 2:
            continue

        header = [str(cell or "").lower() for cell in table[0]]
        service_idx = _find_column(header, ("service", "servicio", "product", "description", "descripción"))
        amount_idx = _find_column(header, ("amount", "monto", "cost", "costo", "total", "charge"))
        desc_idx = _find_column(header, ("description", "descripción", "detail", "detalle"))

        if service_idx is None or amount_idx is None:
            continue

        for row in table[1:]:
            if not row or max(service_idx, amount_idx) >= len(row):
                continue
            service = str(row[service_idx] or "").strip()
            amount_raw = str(row[amount_idx] or "").strip()
            description = (
                str(row[desc_idx] or "").strip() if desc_idx is not None and desc_idx < len(row) else None
            )
            if not service or not amount_raw:
                continue
            amount_match = AMOUNT_PATTERN.search(amount_raw)
            if not amount_match:
                continue
            amount = _parse_amount(amount_match.group("amount"))
            if amount == 0:
                continue
            lines.append(
                InvoiceLine(
                    service=service,
                    description=description,
                    amount=amount,
                    is_provider_fee=_is_provider_fee(service, description, config.provider_fee_keywords),
                )
            )
    return lines


def _find_column(header: list[str], candidates: tuple[str, ...]) -> int | None:
    for idx, cell in enumerate(header):
        if any(candidate in cell for candidate in candidates):
            return idx
    return None


def _extract_lines_from_text(text: str, config: AppConfig) -> list[InvoiceLine]:
    lines: list[InvoiceLine] = []

    for match in CLOUDHESIVE_LINE_PATTERN.finditer(text):
        service = match.group("desc").strip()
        amount = _parse_amount(match.group("amount"))
        lines.append(
            InvoiceLine(
                service=service,
                amount=amount,
                is_provider_fee=_is_provider_fee(service, None, config.provider_fee_keywords),
            )
        )

    # Los patrones OCR se aplican siempre y se fusionan con lo ya extraído: en facturas
    # escaneadas la columna "cantidad" suele perderse, por lo que el patrón anterior solo
    # captura algunas líneas (p. ej. el resale) y omitiría el cargo administrativo.
    known_amounts = {line.amount for line in lines}

    for match in CLOUDHESIVE_OCR_RESALE_PATTERN.finditer(text):
        amount = _parse_amount(match.group("amount"))
        if amount in known_amounts:
            continue
        month = match.group("month")
        year = match.group("year")
        service = f"Aws Resale Servicios AWS {month} {year}"
        lines.append(InvoiceLine(service=service, amount=amount, is_provider_fee=False))
        known_amounts.add(amount)
    for match in CLOUDHESIVE_OCR_FEE_PATTERN.finditer(text):
        amount = _parse_amount(match.group("amount"))
        if amount in known_amounts:
            continue
        service = "Aws Cargo Administrativo 6,5%"
        lines.append(
            InvoiceLine(
                service=service,
                amount=amount,
                is_provider_fee=_is_provider_fee(service, None, config.provider_fee_keywords),
            )
        )
        known_amounts.add(amount)
    if lines:
        return lines

    line_pattern = re.compile(
        r"^(?P<service>[A-Za-z0-9][A-Za-z0-9\s\-/&().]+?)\s+"
        r"(?P<currency>USD|EUR|DOP|\$)?\s*"
        rf"(?P<amount>{ARG_AMOUNT}|{USD_AMOUNT})\s*$"
    )
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or len(line) < 5:
            continue
        lower = line.lower()
        if any(word in lower for word in ("total", "subtotal", "tax", "invoice", "factura", "period")):
            continue
        match = line_pattern.match(line)
        if not match:
            continue
        service = match.group("service").strip()
        amount = _parse_amount(match.group("amount"))
        lines.append(
            InvoiceLine(
                service=service,
                amount=amount,
                is_provider_fee=_is_provider_fee(service, None, config.provider_fee_keywords),
            )
        )
    return lines


def parse_invoice_pdf(pdf_path: Path, config: AppConfig) -> InvoiceData:
    if not pdf_path.exists():
        raise PdfParseError(f"Archivo no encontrado: {pdf_path}")

    full_text_parts: list[str] = []
    all_tables: list[list[list[str | None]]] = []

    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text() or ""
                full_text_parts.append(text)
                tables = page.extract_tables() or []
                all_tables.extend(tables)
    except Exception as exc:
        raise PdfParseError(f"No se pudo leer el PDF: {exc}") from exc

    full_text = "\n".join(full_text_parts).strip()
    used_ocr = False
    if not full_text and not all_tables:
        full_text = _extract_text_via_ocr(pdf_path)
        used_ocr = True
    if not full_text:
        raise PdfParseError("El PDF no contiene texto ni tablas parseables (¿es escaneado sin OCR?).")

    start_date, end_date, billing_month = _extract_period(full_text)
    if not billing_month:
        raise PdfParseError(
            "No se pudo detectar el período facturado. "
            "Incluya fechas ISO (2026-07-01 a 2026-07-31) o mes/año en el PDF."
        )

    currency_match = CURRENCY_PATTERN.search(full_text)
    if currency_match:
        currency = _normalize_currency(currency_match.group("currency"))
    elif re.search(r"son\s+d[oó]lares|dolar\s+estado\s+unidense", full_text, re.I):
        currency = "USD"
    else:
        currency = "USD"

    invoice_number = None
    fcea_match = INVOICE_FCEA_PATTERN.search(full_text)
    if fcea_match:
        invoice_number = fcea_match.group(1)
    else:
        inv_match = INVOICE_NUMBER_PATTERN.search(full_text)
        if inv_match:
            candidate = inv_match.group("number")
            if len(candidate) >= 5 and re.search(r"\d", candidate):
                invoice_number = candidate
    if not invoice_number:
        invoice_number = pdf_path.stem

    aws_account_id = None
    acct_match = AWS_ACCOUNT_PATTERN.search(full_text)
    if acct_match:
        aws_account_id = acct_match.group("id")

    lines = _extract_lines_from_tables(all_tables, config)
    if not lines:
        lines = _extract_lines_from_text(full_text, config)

    subtotal = None
    subtotal_match = SUBTOTAL_PATTERN.search(full_text)
    if subtotal_match:
        subtotal = _parse_amount(subtotal_match.group("amount"))

    tax = None
    tax_match = TAX_PATTERN.search(full_text)
    if tax_match:
        tax = _parse_amount(tax_match.group("amount"))

    total = None
    # Preferir "TOTAL : monto" (con dos puntos) sobre el encabezado de columna "... TOTAL"
    # seguido de un monto en la línea siguiente (p. ej. el IVA en facturas Cloudhesive).
    total_matches = list(TOTAL_PATTERN.finditer(full_text))
    with_sep = [m for m in total_matches if m.group("sep")]
    total_match = with_sep[-1] if with_sep else (total_matches[0] if total_matches else None)
    if total_match:
        total = _parse_amount(total_match.group("amount"))
    if total is None:
        son_match = SON_DOLARES_TOTAL_PATTERN.search(full_text)
        if son_match:
            total = _parse_amount(son_match.group("amount"))

    parse_warnings: list[str] = []

    if total is None:
        aws_lines = [line for line in lines if not line.is_provider_fee]
        if aws_lines:
            total = sum((line.amount for line in aws_lines), start=Decimal("0"))
        elif lines:
            total = sum((line.amount for line in lines), start=Decimal("0"))
        if total is not None:
            parse_warnings.append(
                "No se detectó el total del PDF; se usó la suma de las líneas AWS como total."
            )

    if total is None:
        raise PdfParseError(
            "No se encontraron líneas de servicio ni un total facturado en el PDF."
        )

    # Validaciones cruzadas: un OCR defectuoso suele romper estas igualdades.
    tolerance = Decimal("0.02")
    lines_sum = sum((line.amount for line in lines), start=Decimal("0"))
    if subtotal is not None and abs(lines_sum - subtotal) > tolerance:
        parse_warnings.append(
            f"La suma de líneas extraídas ({lines_sum:.2f}) no coincide con el neto "
            f"({subtotal:.2f}); puede faltar una línea."
        )
    if subtotal is not None and tax is not None and abs(subtotal + tax - total) > tolerance:
        parse_warnings.append(
            f"Neto ({subtotal:.2f}) + impuestos ({tax:.2f}) no coincide con el total "
            f"({total:.2f}); revisar lectura OCR."
        )

    provider = None
    if re.search(r"cloudhesive", full_text, re.I):
        provider = "Cloudhesive Argentina S.A."
    else:
        provider_match = re.search(r"(?:provider|proveedor|vendor)\s*:?\s*(?P<p>.+)", full_text, re.I)
        if provider_match:
            provider = provider_match.group("p").strip().split("\n")[0]

    return InvoiceData(
        invoice_number=invoice_number,
        billing_month=billing_month,
        start_date=start_date,
        end_date=end_date,
        currency=currency,
        lines=lines,
        subtotal=subtotal,
        tax=tax,
        total=total,
        aws_account_id=aws_account_id,
        provider=provider,
        source_file=str(pdf_path),
        parse_warnings=parse_warnings,
    )


def invoice_data_to_dict(invoice: InvoiceData) -> dict:
    return invoice.model_dump(mode="json")
