from __future__ import annotations

import json
from pathlib import Path

import typer

from src.aws_billing_client import AwsBillingError, aws_billing_to_dict, fetch_aws_billing
from src.aws_billing_input import load_aws_billing_from_input
from src.comparator import compare_invoice_to_aws
from src.config_loader import load_config
from src.pdf_parser import PdfParseError, invoice_data_to_dict, parse_invoice_pdf
from src.report_generator import VERDICT_LABEL, generate_report

app = typer.Typer(
    name="aws-invoice-validator",
    help="Valida facturas PDF de AWS contra billing real (Cost Explorer).",
)


def _default_config_path() -> Path:
    return Path("config/config.yaml")


def _default_mapping_path() -> Path:
    return Path("config/service_mapping.yaml")


def _save_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False, default=str)


@app.callback()
def _root() -> None:
    """Valida facturas PDF de AWS contra billing real (Cost Explorer)."""


@app.command("run")
def run(
    invoice: Path = typer.Option(..., "--invoice", "-i", help="Ruta al PDF de la factura."),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Perfil AWS (default: config)."),
    config_path: Path = typer.Option(
        _default_config_path(), "--config", "-c", help="Archivo config.yaml."
    ),
    mapping_path: Path = typer.Option(
        _default_mapping_path(), "--mapping", "-m", help="Archivo service_mapping.yaml."
    ),
    output: Path = typer.Option(Path("reports"), "--output", "-o", help="Directorio de reportes."),
    raw_dir: Path = typer.Option(Path("data/raw"), "--raw-dir", help="Directorio para JSON intermedios."),
    skip_aws: bool = typer.Option(False, "--skip-aws", help="Omitir consulta AWS (solo parse PDF)."),
    aws_input: Path | None = typer.Option(
        None,
        "--aws-input",
        help=(
            "Carpeta con el billing AWS exportado por scripts/collect_aws_billing.* "
            "(p. ej. input/aws_billing). Modo OFFLINE: no consulta AWS."
        ),
    ),
) -> None:
    """Ejecuta el flujo completo: parse PDF, AWS billing, comparar y reporte."""
    if not config_path.exists():
        typer.secho(f"Config no encontrada: {config_path}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    config = load_config(config_path, mapping_path)
    if profile:
        config.aws_profile = profile

    typer.echo(f"[PDF] Parseando factura: {invoice}")
    try:
        invoice_data = parse_invoice_pdf(invoice, config)
    except PdfParseError as exc:
        typer.secho(f"Error al parsear PDF: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    period = invoice_data.billing_month or "unknown"
    run_id = invoice_data.invoice_number or invoice.stem
    safe_run_id = "".join(c if c.isalnum() or c in "-_" else "-" for c in run_id)
    raw_run_dir = raw_dir / period / safe_run_id
    invoice_json_path = raw_run_dir / "invoice_data.json"
    aws_json_path = raw_run_dir / "aws_billing_data.json"

    _save_json(invoice_json_path, invoice_data_to_dict(invoice_data))
    typer.echo(f"   Período detectado: {period}")
    typer.echo(f"   Líneas extraídas: {len(invoice_data.lines)}")
    typer.echo(f"   JSON factura: {invoice_json_path}")

    if skip_aws:
        typer.secho("Modo --skip-aws: no se consultará AWS ni se generará reporte completo.", fg=typer.colors.YELLOW)
        raise typer.Exit(code=0)

    try:
        if aws_input is not None:
            typer.echo(f"[AWS] Cargando billing exportado (offline): {aws_input}")
            aws_data = load_aws_billing_from_input(aws_input, period, config)
        else:
            typer.echo(f"[AWS] Consultando Cost Explorer (perfil: {config.aws_profile})...")
            aws_data = fetch_aws_billing(period, config, profile=profile)
    except AwsBillingError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    _save_json(aws_json_path, aws_billing_to_dict(aws_data))
    typer.echo(f"   Servicios AWS: {len(aws_data.lines)}")
    typer.echo(f"   Total AWS Unblended: USD {aws_data.total_unblended:,.2f}")
    if aws_data.marketplace_total:
        typer.echo(f"   De los cuales AWS Marketplace: USD {aws_data.marketplace_total:,.2f}")
        for name, amount in sorted(aws_data.marketplace_breakdown.items(), key=lambda kv: -kv[1]):
            typer.echo(f"      - {name}: USD {amount:,.2f}")
    if aws_data.savings_total:
        typer.echo(f"   Ahorros proveedor:   USD {aws_data.savings_total:,.2f}")
        for name, amount in sorted(aws_data.savings_breakdown.items()):
            typer.echo(f"      - {name}: USD {amount:,.2f}")
    typer.echo(f"   Total AWS ajustado:  USD {aws_data.total:,.2f}")
    for note in aws_data.notes:
        typer.secho(f"   Aviso: {note}", fg=typer.colors.YELLOW)
    typer.echo(f"   JSON AWS: {aws_json_path}")

    typer.echo("[CMP] Comparando factura vs. AWS...")
    comparison = compare_invoice_to_aws(invoice_data, aws_data, config)

    report_path = generate_report(
        invoice=invoice_data,
        aws_data=aws_data,
        comparison=comparison,
        config=config,
        output_dir=output,
        invoice_path=invoice.resolve(),
        raw_invoice_json=invoice_json_path.resolve(),
        raw_aws_json=aws_json_path.resolve(),
    )

    typer.echo("")
    typer.secho("=== Resumen ===", bold=True)
    typer.echo(f"Total facturado (AWS): USD {comparison.total_invoice:,.2f}")
    typer.echo(f"Total AWS Unblended:   USD {comparison.total_aws_unblended:,.2f}")
    typer.echo(f"  (AWS Marketplace:    USD {comparison.total_aws_marketplace:,.2f})")
    typer.echo(f"Ahorros proveedor:     USD {comparison.total_aws_savings:,.2f}")
    typer.echo(f"Total AWS ajustado:    USD {comparison.total_aws:,.2f}")
    typer.echo(f"Diferencia:            USD {comparison.total_difference:+,.2f}")
    typer.secho(f"Veredicto:             {VERDICT_LABEL[comparison.verdict]}", bold=True)
    typer.echo("")
    typer.secho(f"Reporte generado: {report_path}", fg=typer.colors.GREEN)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
