from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class FindingStatus(str, Enum):
    OK = "ok"
    MINOR = "minor"
    CRITICAL = "critical"


class InvoiceLine(BaseModel):
    service: str
    description: str | None = None
    amount: Decimal
    is_provider_fee: bool = False


class InvoiceData(BaseModel):
    invoice_number: str | None = None
    billing_month: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    currency: str = "USD"
    lines: list[InvoiceLine] = Field(default_factory=list)
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal
    aws_account_id: str | None = None
    provider: str | None = None
    source_file: str = ""
    parse_warnings: list[str] = Field(default_factory=list)


class AwsCostLine(BaseModel):
    service: str
    amount_usd: Decimal


class AwsBillingData(BaseModel):
    period_start: date
    period_end: date
    currency: str = "USD"
    lines: list[AwsCostLine] = Field(default_factory=list)
    total_unblended: Decimal
    savings_total: Decimal = Decimal("0")
    savings_breakdown: dict[str, Decimal] = Field(default_factory=dict)
    # Cargos de AWS Marketplace (p. ej. Oracle Database@AWS). Ya están incluidos en
    # `lines`/`total_unblended` (no se filtran por BILLING_ENTITY); este desglose solo
    # los hace visibles y auditables.
    marketplace_total: Decimal = Decimal("0")
    marketplace_breakdown: dict[str, Decimal] = Field(default_factory=dict)
    total: Decimal
    account_id: str | None = None
    fetched_at: datetime = Field(default_factory=datetime.now)
    # Avisos de la carga (p. ej. record types no tratados como ahorro).
    notes: list[str] = Field(default_factory=list)


class ComparisonLine(BaseModel):
    service: str
    invoice_amount: Decimal | None = None
    aws_amount: Decimal | None = None
    difference: Decimal | None = None
    difference_pct: Decimal | None = None
    status: FindingStatus
    notes: str | None = None


Verdict = Literal["APROBAR", "RECHAZAR", "REVISION_MANUAL"]


class ComparisonResult(BaseModel):
    lines: list[ComparisonLine] = Field(default_factory=list)
    total_invoice: Decimal
    total_aws_unblended: Decimal
    total_aws_savings: Decimal
    total_aws_marketplace: Decimal = Decimal("0")
    total_aws: Decimal
    total_difference: Decimal
    total_difference_pct: Decimal | None = None
    total_status: FindingStatus = FindingStatus.OK
    verdict: Verdict = "APROBAR"
    findings: list[str] = Field(default_factory=list)


class AppConfig(BaseModel):
    aws_profile: str = "org"
    aws_region: str = "us-east-1"
    per_line_pct: Decimal = Decimal("2.0")
    per_line_abs_usd: Decimal = Decimal("5.0")
    total_pct: Decimal = Decimal("1.0")
    invoice_currency: str = "USD"
    fx_source: str = "fixed"
    fixed_rate: Decimal = Decimal("1.0")
    provider_fee_keywords: list[str] = Field(default_factory=list)
    service_mappings: dict[str, list[str]] = Field(default_factory=dict)
    savings_record_types: list[str] = Field(default_factory=list)
    consolidated_invoice_keywords: list[str] = Field(default_factory=list)
    marketplace_billing_entity: str = "AWS Marketplace"
    marketplace_highlight_keywords: list[str] = Field(default_factory=list)
