from __future__ import annotations

from pathlib import Path

import yaml

from src.models import AppConfig


def load_config(config_path: Path, mapping_path: Path | None = None) -> AppConfig:
    with config_path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    mappings: dict[str, list[str]] = {}
    if mapping_path and mapping_path.exists():
        with mapping_path.open(encoding="utf-8") as f:
            mapping_raw = yaml.safe_load(f) or {}
        mappings = mapping_raw.get("mappings", {})

    aws = raw.get("aws", {})
    tolerances = raw.get("tolerances", {})
    currency = raw.get("currency", {})
    provider_fees = raw.get("provider_fees", {})

    return AppConfig(
        aws_profile=aws.get("profile", "org"),
        aws_region=aws.get("region", "us-east-1"),
        per_line_pct=tolerances.get("per_line_pct", 2.0),
        per_line_abs_usd=tolerances.get("per_line_abs_usd", 5.0),
        total_pct=tolerances.get("total_pct", 1.0),
        invoice_currency=currency.get("invoice_currency", "USD"),
        fx_source=currency.get("fx_source", "fixed"),
        fixed_rate=currency.get("fixed_rate", 1.0),
        provider_fee_keywords=provider_fees.get("keywords", []),
        service_mappings=mappings,
        savings_record_types=aws.get("savings_record_types", []),
        consolidated_invoice_keywords=aws.get("consolidated_invoice_keywords", []),
        marketplace_billing_entity=aws.get("marketplace_billing_entity", "AWS Marketplace"),
        marketplace_highlight_keywords=aws.get("marketplace_highlight_keywords", []),
    )
