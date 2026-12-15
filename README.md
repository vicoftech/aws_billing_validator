# AWS Invoice Validator

Herramienta CLI local para validar facturas PDF de consumo AWS (emitidas por un reseller/MSP) contra los costos reales obtenidos de **AWS Cost Explorer** con el perfil `org`.

## Qué hace

1. Parsea la factura PDF (servicios, montos, período, moneda).
2. Descarga costos reales del mes facturado vía `GetCostAndUsage` (agrupado por `SERVICE`).
3. Compara factura vs. AWS con tolerancias configurables y mapeo de nombres de servicio.
4. Genera un reporte Markdown con hallazgos y veredicto sugerido (**APROBAR**, **RECHAZAR**, **REVISIÓN MANUAL**).

## Requisitos

- Python 3.11+
- Perfil AWS local `org` con permisos `ce:GetCostAndUsage` (SSO o credenciales en `~/.aws/`)

## Instalación

```bash
python -m venv .venv
.venv\Scripts\activate   # Windows
pip install -r requirements.txt
```

## Uso

```bash
python -m src.cli run \
  --invoice data/invoices/factura-julio-2026.pdf \
  --profile org \
  --config config/config.yaml \
  --output reports/
```

Modo offline (sin acceso al profile AWS): recolectar el billing con `scripts/collect_aws_billing.sh|.ps1`
en una PC con acceso, commitear `input/aws_billing/<YYYY-MM>/` y correr:

```bash
python -m src.cli run --invoice data/invoices/factura.pdf --aws-input input/aws_billing
```

Ver [`input/README.md`](input/README.md) (ahorros del proveedor se suman al costo; Marketplace —Oracle@AWS— y Direct Connect se desglosan).

Solo parsear PDF (sin AWS):

```bash
python -m src.cli run --invoice data/invoices/factura.pdf --skip-aws
```

## Supuestos v1 (documentados)

| Tema | Supuesto |
|---|---|
| Formato factura | PDF con texto seleccionable (no escaneado). Soporta tablas y líneas `Servicio ... Monto`. |
| Proveedor | Puede incluir cargos propios (management fee, impuestos). Se detectan por keywords en `config.yaml` y se marcan como hallazgo menor, no comparados 1:1. |
| Cuenta AWS | Un solo payer (`org`), consolidado. No desagrega por member accounts. |
| Moneda | Por defecto USD. FX configurable (`fixed_rate` en config). |
| Fuente AWS | Cost Explorer API (no CUR en S3). |

## Configuración

- `config/config.yaml` — perfil AWS, tolerancias, moneda, keywords de fees del proveedor.
- `config/service_mapping.yaml` — alias entre nombres en factura y servicios de Cost Explorer.

## Salidas

```
data/raw/<periodo>/<factura>/invoice_data.json
data/raw/<periodo>/<factura>/aws_billing_data.json
reports/<periodo>/reporte-validacion-<numero>.md
```

## Tests

```bash
pytest tests/ -v
```

## Preguntas abiertas (ajustar al probar con factura real)

1. ¿La factura es formato propio del proveedor o billing AWS reenviado?
2. ¿Qué cargos adicionales (fees, impuestos) hay que excluir de la comparación?
3. ¿Hay member accounts bajo el payer?
4. ¿Moneda distinta a USD?
5. ¿PDFs escaneados (requieren OCR)?

Ajuste el parser en `src/pdf_parser.py` y el mapeo en `config/service_mapping.yaml` cuando tenga una factura real de referencia.

## Seguridad

- No commitear PDFs reales ni JSONs de costos (`data/`, `reports/` están en `.gitignore`).
- Reportes contienen información sensible — tratar como confidencial.
