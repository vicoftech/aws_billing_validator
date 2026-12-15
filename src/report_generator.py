from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

from src.models import (
    AppConfig,
    AwsBillingData,
    ComparisonResult,
    FindingStatus,
    InvoiceData,
)


STATUS_EMOJI = {
    FindingStatus.OK: "✅",
    FindingStatus.MINOR: "⚠️",
    FindingStatus.CRITICAL: "❌",
}

VERDICT_LABEL = {
    "APROBAR": "APROBAR",
    "RECHAZAR": "RECHAZAR",
    "REVISION_MANUAL": "REVISION MANUAL",
}
VERDICT_EMOJI = {
    "APROBAR": "[OK] APROBAR",
    "RECHAZAR": "[X] RECHAZAR",
    "REVISION_MANUAL": "[!] REVISION MANUAL",
}


def _fmt_amount(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"USD {value:,.2f}"


def _md_cell(text: str) -> str:
    """Escapa '|' para no romper las tablas Markdown (ej. productos Marketplace)."""
    return text.replace("|", "\\|")


def _fmt_pct(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f}%"


def generate_report(
    invoice: InvoiceData,
    aws_data: AwsBillingData,
    comparison: ComparisonResult,
    config: AppConfig,
    output_dir: Path,
    invoice_path: Path,
    raw_invoice_json: Path,
    raw_aws_json: Path,
) -> Path:
    period = invoice.billing_month or "unknown"
    invoice_label = invoice.invoice_number or "sin-numero"
    safe_label = "".join(c if c.isalnum() or c in "-_" else "-" for c in invoice_label)
    report_dir = output_dir / period
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"reporte-validacion-{safe_label}.md"

    period_range = "—"
    if invoice.start_date and invoice.end_date:
        period_range = f"{invoice.start_date.isoformat()} a {invoice.end_date.isoformat()}"

    lines_table = [
        "| Servicio | Facturado | AWS Real | Diferencia | % | Estado |",
        "|---|---|---|---|---|---|",
    ]
    for line in comparison.lines:
        lines_table.append(
            "| {service} | {inv} | {aws} | {diff} | {pct} | {status} |".format(
                service=_md_cell(line.service),
                inv=_fmt_amount(line.invoice_amount),
                aws=_fmt_amount(line.aws_amount),
                diff=_fmt_amount(line.difference),
                pct=_fmt_pct(line.difference_pct),
                status=f"{STATUS_EMOJI[line.status]} {line.status.value.upper()}",
            )
        )

    findings_block = "\n".join(f"- {finding}" for finding in comparison.findings) or "- Sin hallazgos relevantes."

    provider_fee_total = sum(
        (line.amount for line in invoice.lines if line.is_provider_fee), start=Decimal("0")
    )
    invoice_breakdown = [
        f"- Neto facturado: {_fmt_amount(invoice.subtotal)}",
        f"  - Componente AWS: {_fmt_amount(comparison.total_invoice)}",
        f"  - Cargos del proveedor (no comparados): {_fmt_amount(provider_fee_total)}",
        f"- IVA / impuestos: {_fmt_amount(invoice.tax)}",
        f"- Total factura (con impuestos): {_fmt_amount(invoice.total)}",
    ]
    if invoice.parse_warnings:
        invoice_breakdown.extend(f"- Advertencia de parseo: {w}" for w in invoice.parse_warnings)

    marketplace_block = ""
    if aws_data.marketplace_breakdown:
        mp_rows = [
            "| Producto Marketplace | Costo AWS (USD) | % del Unblended |",
            "|---|---|---|",
        ]
        for name, amount in sorted(
            aws_data.marketplace_breakdown.items(), key=lambda kv: kv[1], reverse=True
        ):
            pct = (
                amount / aws_data.total_unblended * Decimal("100")
                if aws_data.total_unblended
                else Decimal("0")
            )
            star = (
                " ⭐"
                if any(k.lower() in name.lower() for k in config.marketplace_highlight_keywords)
                else ""
            )
            mp_rows.append(f"| {_md_cell(name)}{star} | {_fmt_amount(amount)} | {pct:.1f}% |")
        mp_rows.append(
            f"| **Total Marketplace** | **{_fmt_amount(aws_data.marketplace_total)}** | "
            f"**{(aws_data.marketplace_total / aws_data.total_unblended * Decimal('100')) if aws_data.total_unblended else Decimal('0'):.1f}%** |"
        )
        direct = aws_data.total_unblended - aws_data.marketplace_total
        marketplace_block = f"""
## Costos de AWS Marketplace (incluidos en el total AWS)

{chr(10).join(mp_rows)}

- AWS directo (sin Marketplace): {_fmt_amount(direct)}
- AWS Marketplace: {_fmt_amount(aws_data.marketplace_total)}
- Total UnblendedCost: {_fmt_amount(aws_data.total_unblended)}
- ⭐ = contratación destacada (p. ej. Oracle Database@AWS).
"""

    aws_notes = "".join(f"- {n}\n" for n in aws_data.notes)

    content = f"""# Validación de Factura AWS — {period} — Factura N° {invoice_label}

## Resumen
- Proveedor: {invoice.provider or "No detectado"}
- Cuenta AWS (payer): {config.aws_profile} / {aws_data.account_id or "N/A"}
- Período: {period_range}
- Total facturado (componente AWS): {_fmt_amount(comparison.total_invoice)}
- Total AWS UnblendedCost: {_fmt_amount(comparison.total_aws_unblended)}
  - De los cuales AWS Marketplace: {_fmt_amount(comparison.total_aws_marketplace)}
- Ahorros proveedor reintegrados: {_fmt_amount(comparison.total_aws_savings)}
- **Total AWS ajustado (Unblended + ahorros):** {_fmt_amount(comparison.total_aws)}
- Diferencia total: {_fmt_amount(comparison.total_difference)} ({_fmt_pct(comparison.total_difference_pct)})
- **Veredicto sugerido: {VERDICT_EMOJI[comparison.verdict]}**

## Desglose de la factura
{chr(10).join(invoice_breakdown)}
{marketplace_block}
## Detalle por servicio

{chr(10).join(lines_table)}

## Hallazgos y evidencia
{findings_block}

## Notas metodológicas
- Fuente de datos AWS: Cost Explorer (GetCostAndUsage), consultado el {aws_data.fetched_at.strftime("%Y-%m-%d %H:%M UTC")}.
- Total AWS ajustado = UnblendedCost por servicio (incluye AWS Marketplace, entidad `{config.marketplace_billing_entity}`) + ahorros/descuentos del proveedor (tab Savings: {", ".join(aws_data.savings_breakdown.keys()) or "N/A"}).
{aws_notes}- Tolerancias aplicadas: línea ±{config.per_line_pct}% o ±USD {config.per_line_abs_usd}; total ±{config.total_pct}%.
- Tipo de cambio usado: {config.fx_source} ({config.fixed_rate} {config.invoice_currency} → USD).
- Moneda factura: {invoice.currency}.

## Adjuntos / trazabilidad
- Archivo factura original: `{invoice_path}`
- JSON crudo AWS: `{raw_aws_json}`
- JSON crudo factura parseada: `{raw_invoice_json}`
- Reporte generado: `{report_path}` ({datetime.now().strftime("%Y-%m-%d %H:%M")})
"""
    report_path.write_text(content, encoding="utf-8")
    return report_path
