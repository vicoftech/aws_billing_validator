#!/usr/bin/env bash
# Recolecta del billing de AWS (Cost Explorer / Organizations) todo lo que necesita
# el validador para correr OFFLINE. Se ejecuta en una PC que SI tiene acceso al
# profile AWS del payer; el resultado se copia/commitea en input/aws_billing/<YYYY-MM>/.
#
# Uso:
#   ./scripts/collect_aws_billing.sh <YYYY-MM> [profile=org] [out_base=input/aws_billing]
#
# Ejemplo:
#   aws sso login --profile org
#   ./scripts/collect_aws_billing.sh 2026-11
#
# Salida (por cada consulta): NN_nombre.txt (TSV, lo lee el validador) y
# NN_nombre.table.txt (misma data alineada en columnas, para leer a ojo).
# Las lineas que empiezan con '#' son comentarios/encabezados.
#
# Compatible con bash 3.2 (macOS) y Linux. Requiere AWS CLI v2.

set -uo pipefail

PERIOD="${1:-}"
PROFILE="${2:-org}"
OUT_BASE="${3:-input/aws_billing}"
MARKETPLACE_ENTITY="${MARKETPLACE_ENTITY:-AWS Marketplace}"

if ! [[ "$PERIOD" =~ ^[0-9]{4}-(0[1-9]|1[0-2])$ ]]; then
  echo "Uso: $0 <YYYY-MM> [profile=org] [out_base=input/aws_billing]" >&2
  exit 2
fi

YEAR="${PERIOD%-*}"
MONTH=$((10#${PERIOD#*-}))
if ((MONTH == 12)); then NY=$((YEAR + 1)); NM=1; else NY=$YEAR; NM=$((MONTH + 1)); fi
START="$(printf '%04d-%02d-01' "$YEAR" "$MONTH")"
END="$(printf '%04d-%02d-01' "$NY" "$NM")" # exclusivo, como exige Cost Explorer

OUT="$OUT_BASE/$PERIOD"
mkdir -p "$OUT"
ERRFILE="$(mktemp)"
trap 'rm -f "$ERRFILE"' EXIT
FAILED=()
NOW="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

# Cost Explorer solo existe en us-east-1.
AWS=(aws --profile "$PROFILE" --region us-east-1)

header() { # <archivo> <descripcion>
  {
    echo "# $2"
    echo "# period=$PERIOD start=$START end_exclusive=$END profile=$PROFILE generated=$NOW"
  } >"$1"
}

make_table() { # <archivo .txt> -> <archivo .table.txt>
  local src="$1" dst="${1%.txt}.table.txt"
  {
    grep '^#' "$src"
    echo
    grep -v '^#' "$src" | column -t -s "$(printf '\t')"
  } >"$dst" 2>/dev/null || cp "$src" "$dst"
}

fail() { # <nombre> <detalle>
  FAILED+=("$1")
  echo "   !! FALLO: $1" >&2
  sed 's/^/      /' "$ERRFILE" >&2
  {
    echo "# ERROR consultando $1"
    sed 's/^/# /' "$ERRFILE"
  } >>"$2"
}

# ce_rows <archivo> <descripcion> <metricas,csv> <nro_keys> <filtro_json|-> <group-by...>
ce_rows() {
  local name="$1" out="$OUT/$1" desc="$2" metrics="$3" nkeys="$4" filter="$5"
  shift 5
  local keys_expr="" metrics_expr="" i m token="" rows tok
  local -a marr cmd
  for ((i = 0; i < nkeys; i++)); do keys_expr="${keys_expr}Keys[$i],"; done
  IFS=',' read -r -a marr <<<"$metrics"
  for m in "${marr[@]}"; do metrics_expr="${metrics_expr}Metrics.${m}.Amount,"; done
  local expr="ResultsByTime[].Groups[].[${keys_expr}${metrics_expr%,}]"

  echo ">> $name"
  header "$out" "$desc"
  while :; do
    cmd=("${AWS[@]}" ce get-cost-and-usage
      --time-period "Start=$START,End=$END" --granularity MONTHLY
      --metrics "${marr[@]}" --group-by "$@")
    [[ "$filter" != "-" ]] && cmd+=(--filter "$filter")
    [[ -n "$token" ]] && cmd+=(--next-page-token "$token")

    if ! rows="$("${cmd[@]}" --output text --query "$expr" 2>"$ERRFILE")"; then
      fail "$name" "$out"
      break
    fi
    [[ -n "$rows" && "$rows" != "None" ]] && printf '%s\n' "$rows" >>"$out"

    tok="$("${cmd[@]}" --output text --query NextPageToken 2>/dev/null || true)"
    if [[ -z "$tok" || "$tok" == "None" ]]; then break; fi
    token="$tok"
  done
  make_table "$out"
}

MP_FILTER="{\"Dimensions\":{\"Key\":\"BILLING_ENTITY\",\"Values\":[\"$MARKETPLACE_ENTITY\"]}}"
G_SERVICE="Type=DIMENSION,Key=SERVICE"
G_RECORD="Type=DIMENSION,Key=RECORD_TYPE"
G_USAGE="Type=DIMENSION,Key=USAGE_TYPE"
G_ENTITY="Type=DIMENSION,Key=BILLING_ENTITY"
G_ACCOUNT="Type=DIMENSION,Key=LINKED_ACCOUNT"

echo "== Billing AWS $PERIOD (profile=$PROFILE) -> $OUT =="

# ---- 00 identidad / organizacion ------------------------------------------------
echo ">> 00_identity.txt"
F="$OUT/00_identity.txt"
header "$F" "Identidad y organizacion (el validador lee account_id)"
if ACC="$("${AWS[@]}" sts get-caller-identity --query Account --output text 2>"$ERRFILE")"; then
  printf 'account_id\t%s\n' "$ACC" >>"$F"
else
  fail "00_identity (sts get-caller-identity)" "$F"
fi
{
  echo "# --- organizations describe-organization (id, payer) ---"
  "${AWS[@]}" organizations describe-organization \
    --query 'Organization.[Id,MasterAccountId,FeatureSet]' --output text 2>&1 |
    awk -F'\t' '{printf "# org_id=%s payer_account=%s feature_set=%s\n",$1,$2,$3}'
  echo "# --- organizations list-accounts (AccountId, Name, Status) ---"
  "${AWS[@]}" organizations list-accounts \
    --query 'Accounts[].[Id,Name,Status]' --output text 2>&1 | sed 's/^/accounts\t/'
} >>"$F"
make_table "$F"

# ---- 01..10 Cost Explorer --------------------------------------------------------
ce_rows 01_cost_by_service.txt \
  "SERVICE <TAB> UnblendedCost (USD). Total por servicio, incluye Marketplace y descuentos" \
  UnblendedCost 1 - "$G_SERVICE"

ce_rows 02_cost_by_record_type.txt \
  "RECORD_TYPE <TAB> UnblendedCost (USD). Aqui aparecen los AHORROS/descuentos (tab Savings) en negativo" \
  UnblendedCost 1 - "$G_RECORD"

ce_rows 03_cost_by_service_and_record_type.txt \
  "SERVICE <TAB> RECORD_TYPE <TAB> UnblendedCost (USD). Ahorros/descuentos por servicio" \
  UnblendedCost 2 - "$G_SERVICE" "$G_RECORD"

ce_rows 04_cost_by_billing_entity.txt \
  "BILLING_ENTITY <TAB> UnblendedCost (USD). AWS vs AWS Marketplace" \
  UnblendedCost 1 - "$G_ENTITY"

ce_rows 05_marketplace_by_service.txt \
  "SERVICE <TAB> UnblendedCost (USD) filtrado BILLING_ENTITY='$MARKETPLACE_ENTITY' (p.ej. Oracle Database@AWS)" \
  UnblendedCost 1 "$MP_FILTER" "$G_SERVICE"

ce_rows 06_marketplace_by_service_and_record_type.txt \
  "SERVICE <TAB> RECORD_TYPE <TAB> UnblendedCost (USD) filtrado BILLING_ENTITY='$MARKETPLACE_ENTITY'" \
  UnblendedCost 2 "$MP_FILTER" "$G_SERVICE" "$G_RECORD"

ce_rows 07_cost_by_service_and_usage_type.txt \
  "SERVICE <TAB> USAGE_TYPE <TAB> UnblendedCost (USD). Detalle fino (Oracle@AWS, Direct Connect, etc.)" \
  UnblendedCost 2 - "$G_SERVICE" "$G_USAGE"

# 08: extracto local de 07 con Oracle y Direct Connect (sin llamadas extra a la API)
echo ">> 08_focus_oracle_directconnect.txt"
F="$OUT/08_focus_oracle_directconnect.txt"
header "$F" "Extracto de 07: SERVICE <TAB> USAGE_TYPE <TAB> UnblendedCost (solo Oracle / Direct Connect)"
grep -v '^#' "$OUT/07_cost_by_service_and_usage_type.txt" | grep -iE 'oracle|direct[ -]?connect' >>"$F" || echo "# (sin coincidencias)" >>"$F"
make_table "$F"

ce_rows 09_cost_by_linked_account.txt \
  "LINKED_ACCOUNT <TAB> UnblendedCost (USD)" \
  UnblendedCost 1 - "$G_ACCOUNT"

ce_rows 10_metrics_by_service.txt \
  "SERVICE <TAB> UnblendedCost <TAB> NetUnblendedCost <TAB> AmortizedCost <TAB> NetAmortizedCost (referencia)" \
  UnblendedCost,NetUnblendedCost,AmortizedCost,NetAmortizedCost 1 - "$G_SERVICE"

# ---- 11 valores de dimensiones (para verificar nombres exactos) -------------------
echo ">> 11_dimension_values.txt"
F="$OUT/11_dimension_values.txt"
header "$F" "Valores de dimension del periodo: DIMENSION <TAB> VALOR (verificar nombres exactos de RECORD_TYPE/SERVICE)"
for DIM in RECORD_TYPE BILLING_ENTITY SERVICE LEGAL_ENTITY_NAME INVOICING_ENTITY LINKED_ACCOUNT; do
  if VALS="$("${AWS[@]}" ce get-dimension-values --time-period "Start=$START,End=$END" \
    --dimension "$DIM" --query 'DimensionValues[].Value' --output text 2>"$ERRFILE")"; then
    printf '%s\n' "$VALS" | tr '\t' '\n' | sed "s/^/$DIM\t/" >>"$F"
  else
    fail "11_dimension_values ($DIM)" "$F"
  fi
done
make_table "$F"

# ---- 12 Savings Plans / RI (mejor esfuerzo; puede no aplicar) ---------------------
echo ">> 12_savings_plans_ri_utilization.txt"
F="$OUT/12_savings_plans_ri_utilization.txt"
header "$F" "Utilizacion de Savings Plans / Reservas (mejor esfuerzo; error = no aplica)"
{
  echo "## get-savings-plans-utilization (Total)"
  "${AWS[@]}" ce get-savings-plans-utilization --time-period "Start=$START,End=$END" \
    --query 'Total' --output yaml 2>&1
  echo
  echo "## get-reservation-utilization (Total)"
  "${AWS[@]}" ce get-reservation-utilization --time-period "Start=$START,End=$END" \
    --query 'Total' --output yaml 2>&1
} >>"$F" || true

# ---- resumen ----------------------------------------------------------------------
{
  echo "period=$PERIOD"
  echo "profile=$PROFILE"
  echo "generated=$NOW"
  echo "marketplace_entity=$MARKETPLACE_ENTITY"
  echo "failed=${FAILED[*]:-none}"
} >"$OUT/_run_info.txt"

echo
echo "Listo: $OUT"
if ((${#FAILED[@]})); then
  echo "Consultas con error: ${FAILED[*]}" >&2
  echo "(revisar permisos IAM: ce:GetCostAndUsage, ce:GetDimensionValues, organizations:Describe*/List*, sts:GetCallerIdentity)" >&2
  exit 1
fi
