<#
.SYNOPSIS
  Recolecta del billing de AWS (Cost Explorer / Organizations) lo necesario para que el
  validador corra OFFLINE. Equivalente PowerShell de collect_aws_billing.sh.

.DESCRIPTION
  Se ejecuta en una PC con acceso al profile AWS del payer. El resultado queda en
  input/aws_billing/<YYYY-MM>/ y se commitea para usarlo en la PC sin acceso.
  Cada consulta genera NN_nombre.txt (TSV, lo lee el validador) y NN_nombre.table.txt
  (columnas alineadas, para leer a ojo). Lineas que empiezan con '#' = comentarios.

.EXAMPLE
  aws sso login --profile org
  .\scripts\collect_aws_billing.ps1 -Period 2026-11
#>
param(
  [Parameter(Mandatory = $true)][ValidatePattern('^\d{4}-(0[1-9]|1[0-2])$')][string]$Period,
  [string]$Profile = 'org',
  [string]$OutBase = 'input/aws_billing',
  [string]$MarketplaceEntity = 'AWS Marketplace'
)

$ErrorActionPreference = 'Continue'
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$year = [int]$Period.Substring(0, 4)
$month = [int]$Period.Substring(5, 2)
if ($month -eq 12) { $ny = $year + 1; $nm = 1 } else { $ny = $year; $nm = $month + 1 }
$Start = '{0:0000}-{1:00}-01' -f $year, $month
$End = '{0:0000}-{1:00}-01' -f $ny, $nm   # exclusivo, como exige Cost Explorer

# Ruta ABSOLUTA: los metodos .NET ([System.IO.File]) resuelven rutas relativas contra el
# directorio del proceso, que en PowerShell NO coincide con Get-Location. Si OutBase es
# relativo se toma respecto de la raiz del repo (padre de scripts/), no del cwd.
if (-not [System.IO.Path]::IsPathRooted($OutBase)) {
  $OutBase = Join-Path (Split-Path -Parent $PSScriptRoot) $OutBase
}
$Out = [System.IO.Path]::GetFullPath((Join-Path $OutBase $Period))
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$Now = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
$Failed = New-Object System.Collections.Generic.List[string]

# Cost Explorer solo existe en us-east-1.
$AwsBase = @('--profile', $Profile, '--region', 'us-east-1')

function Write-Lines([string]$Path, [string[]]$Lines, [switch]$Append) {
  if ($Append) { [System.IO.File]::AppendAllLines($Path, $Lines, $Utf8NoBom) }
  else { [System.IO.File]::WriteAllLines($Path, $Lines, $Utf8NoBom) }
}

function Write-Header([string]$Path, [string]$Desc) {
  Write-Lines $Path @("# $Desc", "# period=$Period start=$Start end_exclusive=$End profile=$Profile generated=$Now")
}

function Write-Table([string]$Path) {
  $dst = $Path -replace '\.txt$', '.table.txt'
  $all = Get-Content -LiteralPath $Path -Encoding UTF8
  $comments = @($all | Where-Object { $_ -like '#*' })
  $rows = @($all | Where-Object { $_ -and $_ -notlike '#*' } | ForEach-Object { , ($_ -split "`t") })
  $widths = @()
  foreach ($r in $rows) {
    for ($i = 0; $i -lt $r.Count; $i++) {
      $len = $r[$i].Length
      if ($i -ge $widths.Count) { $widths += $len } elseif ($len -gt $widths[$i]) { $widths[$i] = $len }
    }
  }
  $body = foreach ($r in $rows) {
    $cells = for ($i = 0; $i -lt $r.Count; $i++) { $r[$i].PadRight($widths[$i]) }
    ($cells -join '  ').TrimEnd()
  }
  Write-Lines $dst (@($comments) + @('') + @($body))
}

function Add-Failure([string]$Name, [string]$Path, $ErrLines) {
  $Failed.Add($Name)
  Write-Host "   !! FALLO: $Name" -ForegroundColor Red
  $ErrLines | ForEach-Object { Write-Host "      $_" -ForegroundColor Red }
  Write-Lines $Path (@("# ERROR consultando $Name") + @($ErrLines | ForEach-Object { "# $_" })) -Append
}

# Invoca aws capturando stdout (lineas) y stderr aparte. Devuelve @{Ok; Out; Err}.
function Invoke-Aws([string[]]$AwsArgs) {
  $errFile = [System.IO.Path]::GetTempFileName()
  try {
    $stdout = & aws @AwsBase @AwsArgs 2>$errFile
    $ok = ($LASTEXITCODE -eq 0)
    $err = @(Get-Content -LiteralPath $errFile -ErrorAction SilentlyContinue)
  } finally { Remove-Item -LiteralPath $errFile -ErrorAction SilentlyContinue }
  return @{ Ok = $ok; Out = @($stdout); Err = $err }
}

# $Filter: JSON o $null. $GroupBy: lista de 'Type=DIMENSION,Key=XXX'.
function Get-CeRows([string]$File, [string]$Desc, [string[]]$Metrics, [int]$NKeys, [string]$Filter, [string[]]$GroupBy) {
  $path = Join-Path $Out $File
  Write-Host ">> $File"
  Write-Header $path $Desc

  $keysExpr = (0..($NKeys - 1) | ForEach-Object { "Keys[$_]" }) -join ','
  $metExpr = ($Metrics | ForEach-Object { "Metrics.$_.Amount" }) -join ','
  $expr = "ResultsByTime[].Groups[].[$keysExpr,$metExpr]"

  $filterFile = $null
  $common = @('ce', 'get-cost-and-usage', '--time-period', "Start=$Start,End=$End",
    '--granularity', 'MONTHLY', '--metrics') + $Metrics + @('--group-by') + $GroupBy
  if ($Filter) {
    # Evita problemas de comillas de PowerShell con JSON: va por archivo.
    $filterFile = [System.IO.Path]::GetTempFileName()
    [System.IO.File]::WriteAllText($filterFile, $Filter, $Utf8NoBom)
    $common += @('--filter', ('file://' + $filterFile))
  }

  try {
    $token = $null
    while ($true) {
      $a = $common
      if ($token) { $a = $a + @('--next-page-token', $token) }
      $r = Invoke-Aws ($a + @('--output', 'text', '--query', $expr))
      if (-not $r.Ok) { Add-Failure $File $path $r.Err; break }
      $lines = @($r.Out | Where-Object { $_ -and $_ -ne 'None' })
      if ($lines.Count) { Write-Lines $path $lines -Append }

      $t = Invoke-Aws ($a + @('--output', 'text', '--query', 'NextPageToken'))
      $tok = if ($t.Ok -and $t.Out.Count) { [string]$t.Out[0] } else { '' }
      if (-not $tok -or $tok -eq 'None') { break }
      $token = $tok
    }
  } finally {
    if ($filterFile) { Remove-Item -LiteralPath $filterFile -ErrorAction SilentlyContinue }
  }
  Write-Table $path
}

$MpFilter = '{"Dimensions":{"Key":"BILLING_ENTITY","Values":["' + $MarketplaceEntity + '"]}}'
$GService = 'Type=DIMENSION,Key=SERVICE'
$GRecord = 'Type=DIMENSION,Key=RECORD_TYPE'
$GUsage = 'Type=DIMENSION,Key=USAGE_TYPE'
$GEntity = 'Type=DIMENSION,Key=BILLING_ENTITY'
$GAccount = 'Type=DIMENSION,Key=LINKED_ACCOUNT'

Write-Host "== Billing AWS $Period (profile=$Profile) -> $Out =="

# ---- 00 identidad / organizacion ----
Write-Host '>> 00_identity.txt'
$f = Join-Path $Out '00_identity.txt'
Write-Header $f 'Identidad y organizacion (el validador lee account_id)'
$r = Invoke-Aws @('sts', 'get-caller-identity', '--query', 'Account', '--output', 'text')
if ($r.Ok) {
  Write-Lines $f @("account_id`t$($r.Out[0])") -Append
} else { Add-Failure '00_identity (sts get-caller-identity)' $f $r.Err }
$r = Invoke-Aws @('organizations', 'describe-organization', '--query', 'Organization.[Id,MasterAccountId,FeatureSet]', '--output', 'text')
$extra = @('# --- organizations describe-organization (id, payer) ---')
if ($r.Ok -and $r.Out.Count) {
  $p = ([string]$r.Out[0]) -split "`t"
  $extra += "# org_id=$($p[0]) payer_account=$($p[1]) feature_set=$($p[2])"
} else { $extra += ($r.Err | ForEach-Object { "# $_" }) }
$extra += '# --- organizations list-accounts (AccountId, Name, Status) ---'
$r = Invoke-Aws @('organizations', 'list-accounts', '--query', 'Accounts[].[Id,Name,Status]', '--output', 'text')
if ($r.Ok) { $extra += ($r.Out | ForEach-Object { "accounts`t$_" }) } else { $extra += ($r.Err | ForEach-Object { "# $_" }) }
Write-Lines $f $extra -Append
Write-Table $f

# ---- 01..10 Cost Explorer ----
Get-CeRows '01_cost_by_service.txt' 'SERVICE <TAB> UnblendedCost (USD). Total por servicio, incluye Marketplace y descuentos' @('UnblendedCost') 1 $null @($GService)
Get-CeRows '02_cost_by_record_type.txt' 'RECORD_TYPE <TAB> UnblendedCost (USD). Aqui aparecen los AHORROS/descuentos (tab Savings) en negativo' @('UnblendedCost') 1 $null @($GRecord)
Get-CeRows '03_cost_by_service_and_record_type.txt' 'SERVICE <TAB> RECORD_TYPE <TAB> UnblendedCost (USD). Ahorros/descuentos por servicio' @('UnblendedCost') 2 $null @($GService, $GRecord)
Get-CeRows '04_cost_by_billing_entity.txt' 'BILLING_ENTITY <TAB> UnblendedCost (USD). AWS vs AWS Marketplace' @('UnblendedCost') 1 $null @($GEntity)
Get-CeRows '05_marketplace_by_service.txt' "SERVICE <TAB> UnblendedCost (USD) filtrado BILLING_ENTITY='$MarketplaceEntity' (p.ej. Oracle Database@AWS)" @('UnblendedCost') 1 $MpFilter @($GService)
Get-CeRows '06_marketplace_by_service_and_record_type.txt' "SERVICE <TAB> RECORD_TYPE <TAB> UnblendedCost (USD) filtrado BILLING_ENTITY='$MarketplaceEntity'" @('UnblendedCost') 2 $MpFilter @($GService, $GRecord)
Get-CeRows '07_cost_by_service_and_usage_type.txt' 'SERVICE <TAB> USAGE_TYPE <TAB> UnblendedCost (USD). Detalle fino (Oracle@AWS, Direct Connect, etc.)' @('UnblendedCost') 2 $null @($GService, $GUsage)

# 08: extracto local de 07 con Oracle y Direct Connect (sin llamadas extra a la API)
Write-Host '>> 08_focus_oracle_directconnect.txt'
$f = Join-Path $Out '08_focus_oracle_directconnect.txt'
Write-Header $f 'Extracto de 07: SERVICE <TAB> USAGE_TYPE <TAB> UnblendedCost (solo Oracle / Direct Connect)'
$src = Get-Content -LiteralPath (Join-Path $Out '07_cost_by_service_and_usage_type.txt') -Encoding UTF8
$hits = @($src | Where-Object { $_ -and $_ -notlike '#*' -and $_ -match '(?i)oracle|direct[ -]?connect' })
if ($hits.Count) { Write-Lines $f $hits -Append } else { Write-Lines $f @('# (sin coincidencias)') -Append }
Write-Table $f

Get-CeRows '09_cost_by_linked_account.txt' 'LINKED_ACCOUNT <TAB> UnblendedCost (USD)' @('UnblendedCost') 1 $null @($GAccount)
Get-CeRows '10_metrics_by_service.txt' 'SERVICE <TAB> UnblendedCost <TAB> NetUnblendedCost <TAB> AmortizedCost <TAB> NetAmortizedCost (referencia)' @('UnblendedCost', 'NetUnblendedCost', 'AmortizedCost', 'NetAmortizedCost') 1 $null @($GService)

# ---- 11 valores de dimensiones ----
Write-Host '>> 11_dimension_values.txt'
$f = Join-Path $Out '11_dimension_values.txt'
Write-Header $f 'Valores de dimension del periodo: DIMENSION <TAB> VALOR (verificar nombres exactos de RECORD_TYPE/SERVICE)'
foreach ($dim in 'RECORD_TYPE', 'BILLING_ENTITY', 'SERVICE', 'LEGAL_ENTITY_NAME', 'INVOICING_ENTITY', 'LINKED_ACCOUNT') {
  $r = Invoke-Aws @('ce', 'get-dimension-values', '--time-period', "Start=$Start,End=$End", '--dimension', $dim,
    '--query', 'DimensionValues[].Value', '--output', 'text')
  if ($r.Ok) {
    $vals = @(($r.Out -join "`t") -split "`t" | Where-Object { $_ })
    Write-Lines $f ($vals | ForEach-Object { "$dim`t$_" }) -Append
  } else { Add-Failure "11_dimension_values ($dim)" $f $r.Err }
}
Write-Table $f

# ---- 12 Savings Plans / RI (mejor esfuerzo) ----
Write-Host '>> 12_savings_plans_ri_utilization.txt'
$f = Join-Path $Out '12_savings_plans_ri_utilization.txt'
Write-Header $f 'Utilizacion de Savings Plans / Reservas (mejor esfuerzo; error = no aplica)'
$sp = Invoke-Aws @('ce', 'get-savings-plans-utilization', '--time-period', "Start=$Start,End=$End", '--query', 'Total', '--output', 'yaml')
$ri = Invoke-Aws @('ce', 'get-reservation-utilization', '--time-period', "Start=$Start,End=$End", '--query', 'Total', '--output', 'yaml')
Write-Lines $f (@('## get-savings-plans-utilization (Total)') + $sp.Out + $sp.Err + @('', '## get-reservation-utilization (Total)') + $ri.Out + $ri.Err) -Append

# ---- resumen ----
$failedTxt = if ($Failed.Count) { $Failed -join ' ' } else { 'none' }
Write-Lines (Join-Path $Out '_run_info.txt') @("period=$Period", "profile=$Profile", "generated=$Now",
  "marketplace_entity=$MarketplaceEntity", "failed=$failedTxt")

Write-Host ''
Write-Host "Listo: $Out"
if ($Failed.Count) {
  Write-Host "Consultas con error: $failedTxt" -ForegroundColor Red
  Write-Host '(revisar permisos IAM: ce:GetCostAndUsage, ce:GetDimensionValues, organizations:Describe*/List*, sts:GetCallerIdentity)' -ForegroundColor Red
  exit 1
}
