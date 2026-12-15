# Spec: AWS Invoice Validator

## 1. Objetivo

Construir una herramienta (agente/CLI) para correr localmente en Cursor que:

1. Reciba como input la **factura PDF** emitida por el proveedor (reseller/MSP) por consumo de AWS.
2. Descargue de **AWS Cost & Billing** (vía perfil `org`) los datos reales de consumo del período facturado.
3. Compare ambos datasets (factura vs. billing real de AWS).
4. Genere un **reporte en Markdown** con la evidencia del cruce y una **recomendación de aprobación o rechazo** de la factura.

Ejecución inicial: 100% local, disparada manualmente por el agente de Cursor (sin CI/CD ni triggers automáticos por ahora).

## 2. Alcance (v1)

**Incluye:**
- Un solo payer account (`org`), un solo período por corrida (mes calendario).
- Extracción de line items desde el PDF (servicio, monto, moneda, período).
- Obtención de costos reales vía AWS Cost Explorer (o Cost & Usage Report, a definir — ver sección 6).
- Comparación a nivel de "servicio" y total, con tolerancia configurable.
- Reporte `.md` con hallazgos y veredicto sugerido.

**Fuera de alcance (v1):**
- Multi-payer / multi-cuenta en una sola corrida.
- Automatización end-to-end (cron, Lambda, pipeline).
- Conciliación línea por línea con granularidad de Resource ID (se puede dejar como extensión futura).
- Aprobación/rechazo automático sin revisión humana (la herramienta **sugiere**, no decide).

## 3. Flujo general

```
factura.pdf
    │
    ▼
[1] Parser PDF ──► invoice_data.json (normalizado)
    │                   │
    │                   ▼
    │            período + moneda detectados
    │                   │
    ▼                   ▼
[2] AWS Client (profile org) ──► aws_billing_data.json
    │
    ▼
[3] Comparador (matching + tolerancias)
    │
    ▼
[4] Generador de reporte ──► reports/YYYY-MM/reporte-validacion.md
```

## 4. Arquitectura y componentes

| Componente | Responsabilidad |
|---|---|
| `pdf_parser` | Extrae texto/tablas del PDF y normaliza a estructura de datos (servicio, descripción, monto, moneda, período, total). |
| `aws_billing_client` | Usa `boto3` con `profile_name=org` para traer costos reales del período (Cost Explorer API u otra fuente). |
| `comparator` | Empareja conceptos factura vs. AWS, calcula diferencias absolutas/porcentuales, aplica tolerancias, clasifica hallazgos. |
| `report_generator` | Arma el `.md` final con tablas, evidencia y veredicto. |
| `cli` | Orquesta el flujo: `python -m validator run --invoice factura.pdf`. |
| `config` | Tolerancias, mapeo de nombres de servicio factura↔AWS, perfil AWS, moneda de referencia. |

## 5. Input: Factura PDF

Dado que el formato depende del proveedor, se necesita definir (ver §17) si:
- La factura es **generada por AWS** (billing consolidado reenviado tal cual por el reseller), o
- Es una **factura propia del proveedor** (con su propio formato, posible markup, ITBIS/IVA, etc.) que referencia consumo AWS.

El parser debe extraer como mínimo:
- Período facturado (`start_date`, `end_date` o `billing_month`).
- Moneda.
- Línea por línea: servicio/concepto, descripción, monto.
- Total facturado (subtotal + impuestos si aplica, dejando el monto "AWS puro" separable si el proveedor agrega markup o fees).
- Número de factura / cuenta AWS referenciada (si el PDF la incluye), para trazabilidad.

**Librerías candidatas:** `pdfplumber` (texto y tablas), con fallback a extracción por regex si la tabla no es parseable directamente. Si el PDF viene escaneado (imagen), se necesitaría OCR (`pytesseract`) — a confirmar si es un caso real.

## 6. Fuente de verdad: AWS Billing (perfil `org`)

Opciones de API, a elegir según lo que necesite el nivel de detalle:

1. **Cost Explorer API** (`ce:GetCostAndUsage`) — más simple, agrupable por `SERVICE`, filtrable por período. Suficiente para comparar por servicio/total.
2. **Cost and Usage Report (CUR)** en S3 — más granular (por recurso, por línea de uso), pero requiere que el CUR esté habilitado y accesible.

**Recomendación v1:** empezar con Cost Explorer (`GetCostAndUsage`, `Granularity=MONTHLY`, `GroupBy=SERVICE`), que no requiere setup adicional más allá de permisos IAM sobre el payer account.

Requisitos:
- Perfil AWS local `org` configurado con credenciales válidas (`~/.aws/config` / `~/.aws/credentials`) o SSO.
- Permisos IAM mínimos: `ce:GetCostAndUsage`, `ce:GetDimensionValues` (y `s3:GetObject` si se usa CUR).
- El período de consulta se calcula a partir del período detectado en la factura (§5).

## 7. Lógica de comparación y validación

1. **Normalización de nombres de servicio**: la factura puede decir "Amazon Elastic Compute Cloud" o "EC2" y AWS Cost Explorer devuelve "Amazon Elastic Compute Cloud - Compute". Se necesita un mapeo/alias configurable (`config/service_mapping.yaml`).
2. **Conversión de moneda**: si la factura está en una moneda distinta a USD, aplicar tipo de cambio (a definir fuente: fijo en config, o API de FX).
3. **Matching**: por servicio (y opcionalmente por cuenta linked, si el payer tiene member accounts).
4. **Cálculo de diferencia**: `diff = monto_factura - monto_aws`, `diff_pct = diff / monto_aws`.
5. **Tolerancias configurables** (ej. `config.yaml`):
   - Tolerancia por línea: ±2% o monto absoluto mínimo (ej. USD 5).
   - Tolerancia total: ±1%.
6. **Clasificación de hallazgos**:
   - ✅ **OK**: dentro de tolerancia.
   - ⚠️ **Diferencia menor**: fuera de tolerancia de línea pero explicable (ej. markup conocido del proveedor, impuestos).
   - ❌ **Diferencia crítica**: fuera de tolerancia total o línea sin contrapartida en AWS (servicio facturado que no aparece en billing real, o viceversa).
7. **Veredicto sugerido**: `APROBAR` si todos los hallazgos son OK/menores dentro de umbral; `RECHAZAR` (o "requiere revisión manual") si hay al menos una diferencia crítica.

## 8. Output: Reporte `.md`

Ruta sugerida: `reports/<periodo>/reporte-validacion-<numero_factura>.md`

Contenido:

```markdown
# Validación de Factura AWS — <Período> — Factura N° <X>

## Resumen
- Proveedor: ...
- Cuenta AWS (payer): org / <account_id>
- Período: 2026-07-01 a 2026-07-31
- Total facturado: USD X,XXX.XX
- Total AWS (real): USD X,XXX.XX
- Diferencia total: USD XX.XX (X.X%)
- **Veredicto sugerido: ✅ APROBAR / ❌ RECHAZAR / ⚠️ REVISIÓN MANUAL**

## Detalle por servicio

| Servicio | Facturado | AWS Real | Diferencia | % | Estado |
|---|---|---|---|---|---|
| EC2 | ... | ... | ... | ... | ✅ |
| S3 | ... | ... | ... | ... | ⚠️ |

## Hallazgos y evidencia
- (Explicación de cada diferencia relevante, con fuente: qué dice la factura, qué dice Cost Explorer)

## Notas metodológicas
- Fuente de datos AWS: Cost Explorer (GetCostAndUsage), consultado el <fecha>.
- Tolerancias aplicadas: línea ±X%, total ±X%.
- Tipo de cambio usado (si aplica): ...

## Adjuntos / trazabilidad
- Archivo factura original: factura.pdf
- JSON crudo AWS: aws_billing_data.json
- JSON crudo factura parseada: invoice_data.json
```

## 9. Estructura del proyecto

```
aws-invoice-validator/
├── src/
│   ├── pdf_parser.py
│   ├── aws_billing_client.py
│   ├── comparator.py
│   ├── report_generator.py
│   └── cli.py
├── config/
│   ├── config.yaml          # tolerancias, perfil AWS, moneda
│   └── service_mapping.yaml # alias factura ↔ AWS service names
├── data/
│   ├── invoices/             # PDFs de entrada
│   └── raw/                  # JSON intermedios (invoice + aws) por corrida
├── reports/                  # output .md por período/factura
├── tests/
│   ├── test_pdf_parser.py
│   ├── test_comparator.py
│   └── fixtures/              # PDFs de muestra + respuestas AWS mockeadas
├── requirements.txt
└── README.md
```

## 10. Stack tecnológico

- **Python 3.11+**
- `boto3` — cliente AWS
- `pdfplumber` (o `pypdf` como fallback) — parsing de PDF
- `pydantic` — validación/normalización de estructuras (InvoiceLine, AwsCostLine)
- `pyyaml` — configuración
- `click` o `typer` — CLI
- `pytest` — testing

## 11. CLI / Uso

```bash
python -m src.cli run \
  --invoice data/invoices/factura-julio-2026.pdf \
  --profile org \
  --config config/config.yaml \
  --output reports/2026-07/
```

Salida esperada en consola: resumen corto + path al `.md` generado.

## 12. Configuración (`config.yaml`, ejemplo)

```yaml
aws:
  profile: org
  region: us-east-1
tolerances:
  per_line_pct: 2.0
  per_line_abs_usd: 5.0
  total_pct: 1.0
currency:
  invoice_currency: USD
  fx_source: fixed   # fixed | api
  fixed_rate: 1.0
```

## 13. Manejo de errores y edge cases

- PDF no parseable / formato inesperado → el proceso debe abortar con mensaje claro, no generar reporte con datos incompletos silenciosamente.
- Servicio en factura sin contrapartida en AWS Cost Explorer (o viceversa) → marcar explícitamente como hallazgo, no ignorar.
- Credenciales AWS inválidas/expiradas (típico en SSO) → mensaje claro pidiendo `aws sso login --profile org`.
- Factura con múltiples cuentas linked bajo el payer → v1 asume que se compara contra el consolidado del payer; desagregar por cuenta queda como extensión futura si aplica.

## 14. Seguridad

- No commitear PDFs de facturas reales ni JSONs con datos de costos al repo (agregar `data/` y `reports/` a `.gitignore`, salvo fixtures de test anonimizados).
- Uso de perfiles/SSO de AWS locales, sin hardcodear credenciales.
- Reportes `.md` pueden contener información sensible de costos — tratar como confidencial igual que la factura.

## 15. Testing

- Unit tests para `pdf_parser` con 2-3 PDFs de muestra (fixtures) representativos del formato real del proveedor.
- Unit tests para `comparator` con datasets sintéticos cubriendo: match exacto, diferencia dentro de tolerancia, diferencia crítica, servicio faltante en un lado.
- Mock de `boto3` (via `moto` o respuestas fijas) para no depender de llamadas reales a AWS en tests.

## 16. Roadmap / Futuro (fuera de v1)

- Automatización mensual (trigger al recibir la factura por email o al subirla a una carpeta).
- Soporte multi-payer / multi-cuenta en una corrida.
- Conciliación a nivel de recurso usando CUR en vez de Cost Explorer.
- Integración con sistema de aprobación (Slack, Jira, ticketing) para registrar la decisión final humana.
- Dashboard histórico de discrepancias por proveedor/período.

## 17. Supuestos y preguntas abiertas

Antes de implementar, conviene confirmar:

1. **¿La factura PDF es del formato propio del proveedor o es el billing de AWS reenviado tal cual?** Esto define cuánto trabajo de parsing/normalización se necesita y si hay markup/fees a separar del consumo puro de AWS.
2. **¿El proveedor agrega algún cargo adicional** (management fee, soporte, impuestos locales) que no debe compararse 1:1 contra Cost Explorer? Si es así, hay que definir cómo aislar el "componente AWS puro" del total facturado.
3. **¿El payer `org` tiene member accounts (Organizations)?** Si sí, ¿la factura desagrega por cuenta o viene consolidada?
4. **¿En qué moneda está la factura?** Si no es USD, se necesita definir fuente de tipo de cambio.
5. **¿Existe ya un histórico de facturas/reportes previos** que sirva como fixture de referencia para diseñar el parser y validar el comparador?

Se puede arrancar la implementación con supuestos razonables documentados en el propio README del proyecto, y ajustar el parser/comparator en cuanto se pruebe contra una factura real.
