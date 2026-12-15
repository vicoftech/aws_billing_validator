from __future__ import annotations

from decimal import Decimal

from src.models import (
    AppConfig,
    AwsBillingData,
    ComparisonLine,
    ComparisonResult,
    FindingStatus,
    InvoiceData,
    Verdict,
)

CONSOLIDATED_DEFAULT_KEYWORDS = ("aws resale", "servicios aws", "resale")


def _build_reverse_mapping(config: AppConfig) -> dict[str, str]:
    reverse: dict[str, str] = {}
    for canonical, aliases in config.service_mappings.items():
        reverse[canonical.lower()] = canonical
        reverse[canonical] = canonical
        for alias in aliases:
            reverse[alias.lower()] = canonical
            reverse[alias] = canonical
    return reverse


def normalize_service_name(name: str, config: AppConfig) -> str:
    reverse = _build_reverse_mapping(config)
    stripped = name.strip()
    if stripped in reverse:
        return reverse[stripped]
    lowered = stripped.lower()
    if lowered in reverse:
        return reverse[lowered]

    for alias, canonical in reverse.items():
        if alias.lower() in lowered or lowered in alias.lower():
            return canonical

    return stripped


def _apply_fx(amount: Decimal, config: AppConfig) -> Decimal:
    if config.fx_source == "fixed":
        return amount * Decimal(str(config.fixed_rate))
    return amount


def _pct_diff(invoice_amount: Decimal, aws_amount: Decimal) -> Decimal | None:
    if aws_amount == 0:
        return None
    return (invoice_amount - aws_amount) / aws_amount * Decimal("100")


def _within_line_tolerance(diff: Decimal, diff_pct: Decimal | None, config: AppConfig) -> bool:
    abs_diff = abs(diff)
    if abs_diff <= config.per_line_abs_usd:
        return True
    if diff_pct is not None and abs(diff_pct) <= config.per_line_pct:
        return True
    return False


def _within_total_tolerance(diff: Decimal, diff_pct: Decimal | None, config: AppConfig) -> bool:
    if diff_pct is not None and abs(diff_pct) <= config.total_pct:
        return True
    return False


def _is_consolidated_invoice(invoice: InvoiceData, config: AppConfig) -> bool:
    keywords = config.consolidated_invoice_keywords or list(CONSOLIDATED_DEFAULT_KEYWORDS)
    aws_lines = [line for line in invoice.lines if not line.is_provider_fee]
    if len(aws_lines) != 1:
        return False
    haystack = aws_lines[0].service.lower()
    return any(keyword.lower() in haystack for keyword in keywords)


def _classify_line(
    invoice_amount: Decimal | None,
    aws_amount: Decimal | None,
    config: AppConfig,
    is_provider_fee: bool = False,
    consolidated: bool = False,
) -> tuple[FindingStatus, str | None]:
    if is_provider_fee:
        return FindingStatus.MINOR, "Cargo del proveedor (no comparado 1:1 contra AWS)."

    if consolidated and invoice_amount is None and aws_amount is not None:
        return FindingStatus.OK, "Desglose AWS informativo (factura consolidada del proveedor)."

    if invoice_amount is None and aws_amount is not None:
        return FindingStatus.CRITICAL, "Servicio presente en AWS pero ausente en la factura."

    if invoice_amount is not None and aws_amount is None:
        return FindingStatus.CRITICAL, "Servicio facturado sin contrapartida en AWS Cost Explorer."

    assert invoice_amount is not None and aws_amount is not None
    diff = invoice_amount - aws_amount
    diff_pct = _pct_diff(invoice_amount, aws_amount)

    if _within_line_tolerance(diff, diff_pct, config):
        return FindingStatus.OK, None

    return FindingStatus.MINOR, (
        f"Diferencia fuera de tolerancia de línea "
        f"({diff:+.2f} USD, {diff_pct:.2f}% si aplica)."
        if diff_pct is not None
        else f"Diferencia fuera de tolerancia de línea ({diff:+.2f} USD)."
    )


def compare_invoice_to_aws(
    invoice: InvoiceData,
    aws_data: AwsBillingData,
    config: AppConfig,
) -> ComparisonResult:
    consolidated = _is_consolidated_invoice(invoice, config)

    invoice_by_service: dict[str, Decimal] = {}
    provider_fees: dict[str, Decimal] = {}

    for line in invoice.lines:
        canonical = normalize_service_name(line.service, config)
        converted = _apply_fx(line.amount, config)
        if line.is_provider_fee:
            provider_fees[canonical] = provider_fees.get(canonical, Decimal("0")) + converted
        else:
            invoice_by_service[canonical] = (
                invoice_by_service.get(canonical, Decimal("0")) + converted
            )

    aws_by_service: dict[str, Decimal] = {}
    for line in aws_data.lines:
        canonical = normalize_service_name(line.service, config)
        aws_by_service[canonical] = aws_by_service.get(canonical, Decimal("0")) + line.amount_usd

    comparison_lines: list[ComparisonLine] = []
    findings: list[str] = []
    has_critical = False
    has_minor = False

    if aws_data.savings_total > 0:
        savings_notes = "; ".join(
            f"{name}: {amount:.2f} USD"
            for name, amount in sorted(aws_data.savings_breakdown.items())
        )
        findings.append(
            f"Ahorros AWS reintegrados al costo ({aws_data.savings_total:.2f} USD): {savings_notes}. "
            "Estos descuentos los retiene el proveedor y no se transfieren al consumidor."
        )
        comparison_lines.append(
            ComparisonLine(
                service="[Ahorros proveedor reintegrados]",
                invoice_amount=None,
                aws_amount=aws_data.savings_total,
                difference=None,
                difference_pct=None,
                status=FindingStatus.OK,
                notes="Sumados al total AWS para comparación contra factura.",
            )
        )

    marketplace_canonical: dict[str, Decimal] = {}
    for service_name, amount in aws_data.marketplace_breakdown.items():
        canonical = normalize_service_name(service_name, config)
        marketplace_canonical[canonical] = marketplace_canonical.get(canonical, Decimal("0")) + amount

    if aws_data.marketplace_total != 0:
        invoice_aws_total = sum(invoice_by_service.values(), start=Decimal("0"))
        mp_total = aws_data.marketplace_total
        mp_pct = (
            mp_total / aws_data.total_unblended * Decimal("100")
            if aws_data.total_unblended
            else Decimal("0")
        )
        highlight = [
            (name, amount)
            for name, amount in sorted(marketplace_canonical.items())
            if any(k.lower() in name.lower() for k in config.marketplace_highlight_keywords)
        ]
        mp_detail = "; ".join(
            f"{name}: {amount:.2f} USD" for name, amount in sorted(marketplace_canonical.items())
        )
        finding = (
            f"AWS Marketplace incluido en el costo AWS ({mp_total:.2f} USD, {mp_pct:.1f}% del "
            f"UnblendedCost): {mp_detail}."
        )
        if highlight:
            hl = ", ".join(f"{name} ({amount:.2f} USD)" for name, amount in highlight)
            finding += f" Contratación destacada: {hl}."

        # Contrafactual: ¿la factura cierra con o sin Marketplace? Evidencia de que el
        # proveedor lo está facturando dentro del consolidado.
        total_with = aws_data.total
        total_without = total_with - mp_total
        diff_with = invoice_aws_total - total_with
        diff_without = invoice_aws_total - total_without
        ok_with = _within_total_tolerance(diff_with, _pct_diff(invoice_aws_total, total_with), config)
        ok_without = _within_total_tolerance(
            diff_without, _pct_diff(invoice_aws_total, total_without), config
        )
        finding += (
            f" Con Marketplace la diferencia contra la factura es {diff_with:+.2f} USD"
            f"{' (dentro de tolerancia)' if ok_with else ' (fuera de tolerancia)'}; "
            f"sin Marketplace sería {diff_without:+.2f} USD"
            f"{' (dentro de tolerancia)' if ok_without else ' (fuera de tolerancia)'}."
        )
        if ok_with and not ok_without:
            finding += " La factura incluye el Marketplace."
        findings.append(finding)
        comparison_lines.append(
            ComparisonLine(
                service="[AWS Marketplace incluido]",
                invoice_amount=None,
                aws_amount=mp_total,
                difference=None,
                difference_pct=None,
                status=FindingStatus.OK,
                notes="Incluido en el total AWS; desglose por producto abajo.",
            )
        )

    # Servicios destacados (Oracle@AWS, Direct Connect): se informa su importe y si
    # provienen de Marketplace o de AWS directo. Ya están incluidos en el total AWS.
    highlighted = [
        (service, amount, service in marketplace_canonical)
        for service, amount in sorted(aws_by_service.items())
        if any(k.lower() in service.lower() for k in config.marketplace_highlight_keywords)
    ]
    if highlighted:
        detail = "; ".join(
            f"{name}: {amount:.2f} USD ({'AWS Marketplace' if is_mp else 'AWS directo'})"
            for name, amount, is_mp in highlighted
        )
        findings.append(f"Servicios destacados incluidos en el costo AWS: {detail}.")

    if consolidated:
        consolidated_line = next(
            line for line in invoice.lines if not line.is_provider_fee
        )
        inv_total = _apply_fx(consolidated_line.amount, config)
        aws_total = aws_data.total
        diff = inv_total - aws_total
        diff_pct = _pct_diff(inv_total, aws_total)
        status, notes = _classify_line(inv_total, aws_total, config)
        if notes is None and status == FindingStatus.OK:
            notes = "Comparación consolidada factura vs. AWS (UnblendedCost + ahorros proveedor)."
        comparison_lines.append(
            ComparisonLine(
                service=consolidated_line.service,
                invoice_amount=inv_total,
                aws_amount=aws_total,
                difference=diff,
                difference_pct=diff_pct,
                status=status,
                notes=notes,
            )
        )
        if status == FindingStatus.CRITICAL:
            has_critical = True
            findings.append(
                f"{consolidated_line.service}: {notes} "
                f"(Facturado: {inv_total:.2f}, AWS ajustado: {aws_total:.2f})."
            )
        elif status == FindingStatus.MINOR and notes:
            has_minor = True
            findings.append(f"{consolidated_line.service}: {notes}")

        for service, aws_amount in sorted(aws_by_service.items()):
            mp_note = ""
            if service in marketplace_canonical:
                mp_note = " [AWS Marketplace]"
            comparison_lines.append(
                ComparisonLine(
                    service=service,
                    invoice_amount=None,
                    aws_amount=aws_amount,
                    difference=None,
                    difference_pct=None,
                    status=FindingStatus.OK,
                    notes=f"Desglose AWS informativo (factura consolidada del proveedor).{mp_note}",
                )
            )

        for service, fee_amount in sorted(provider_fees.items()):
            fee_ratio = ""
            if inv_total:
                fee_ratio = f" (equivale a {fee_amount / inv_total * Decimal('100'):.2f}% del componente AWS facturado)"
            notes = (
                f"Cargo del proveedor: {fee_amount:.2f} {config.invoice_currency}{fee_ratio} "
                "(excluido de comparación AWS; no afecta el veredicto)."
            )
            findings.append(f"{service}: {notes}")
            comparison_lines.append(
                ComparisonLine(
                    service=service,
                    invoice_amount=fee_amount,
                    aws_amount=None,
                    difference=None,
                    difference_pct=None,
                    status=FindingStatus.MINOR,
                    notes=notes,
                )
            )
    else:
        all_services = sorted(set(invoice_by_service) | set(aws_by_service) | set(provider_fees))

        for service in all_services:
            inv_amount = invoice_by_service.get(service)
            aws_amount = aws_by_service.get(service)
            is_fee = service in provider_fees and inv_amount is None

            if is_fee:
                fee_amount = provider_fees[service]
                status = FindingStatus.MINOR
                notes = (
                    f"Cargo del proveedor: {fee_amount:.2f} {config.invoice_currency} "
                    "(excluido de comparación AWS; no afecta el veredicto)."
                )
                findings.append(f"{service}: {notes}")
                comparison_lines.append(
                    ComparisonLine(
                        service=service,
                        invoice_amount=fee_amount,
                        aws_amount=None,
                        difference=None,
                        difference_pct=None,
                        status=status,
                        notes=notes,
                    )
                )
                continue

            status, notes = _classify_line(inv_amount, aws_amount, config)
            diff = None
            diff_pct = None
            if inv_amount is not None and aws_amount is not None:
                diff = inv_amount - aws_amount
                diff_pct = _pct_diff(inv_amount, aws_amount)

            if status == FindingStatus.CRITICAL:
                has_critical = True
                findings.append(
                    f"{service}: {notes} "
                    f"(Facturado: {inv_amount}, AWS: {aws_amount})."
                )
            elif status == FindingStatus.MINOR and notes:
                has_minor = True
                findings.append(f"{service}: {notes}")

            comparison_lines.append(
                ComparisonLine(
                    service=service,
                    invoice_amount=inv_amount,
                    aws_amount=aws_amount,
                    difference=diff,
                    difference_pct=diff_pct,
                    status=status,
                    notes=notes,
                )
            )

    total_invoice = sum(invoice_by_service.values(), start=Decimal("0"))
    total_aws_unblended = aws_data.total_unblended
    total_aws_savings = aws_data.savings_total
    total_aws = aws_data.total
    total_difference = total_invoice - total_aws
    total_difference_pct = _pct_diff(total_invoice, total_aws)

    if consolidated:
        has_critical = False
        has_minor = False
        consolidated_result = comparison_lines[
            next(
                i
                for i, line in enumerate(comparison_lines)
                if line.invoice_amount is not None
                and line.aws_amount is not None
                and line.service != "[Ahorros proveedor reintegrados]"
            )
        ]
        if consolidated_result.status == FindingStatus.CRITICAL:
            has_critical = True
        elif consolidated_result.status == FindingStatus.MINOR:
            has_minor = True

    if _within_total_tolerance(total_difference, total_difference_pct, config):
        total_status = FindingStatus.OK
    elif has_critical:
        total_status = FindingStatus.CRITICAL
    else:
        total_status = FindingStatus.MINOR

    if has_critical or total_status == FindingStatus.CRITICAL:
        verdict: Verdict = "RECHAZAR"
    elif total_status == FindingStatus.OK:
        verdict = "APROBAR"
    elif has_minor or total_status == FindingStatus.MINOR:
        verdict = "REVISION_MANUAL"
    else:
        verdict = "APROBAR"

    if total_status != FindingStatus.OK:
        pct_str = f"{total_difference_pct:.2f}%" if total_difference_pct is not None else "N/A"
        findings.append(
            f"Total: diferencia de {total_difference:+.2f} USD ({pct_str}) "
            f"sobre AWS ajustado (Unblended {total_aws_unblended:.2f} + "
            f"ahorros {total_aws_savings:.2f}) — estado {total_status.value}."
        )
    else:
        findings.append(
            f"Total: coincidencia dentro de tolerancia. AWS Unblended {total_aws_unblended:.2f} USD + "
            f"ahorros proveedor {total_aws_savings:.2f} USD = {total_aws:.2f} USD "
            f"vs. facturado {total_invoice:.2f} USD."
        )

    return ComparisonResult(
        lines=comparison_lines,
        total_invoice=total_invoice,
        total_aws_unblended=total_aws_unblended,
        total_aws_savings=total_aws_savings,
        total_aws_marketplace=aws_data.marketplace_total,
        total_aws=total_aws,
        total_difference=total_difference,
        total_difference_pct=total_difference_pct,
        total_status=total_status,
        verdict=verdict,
        findings=findings,
    )
