# input/

Datos de entrada para correr el validador **sin acceso al profile AWS** (modo offline).

```
input/
└── aws_billing/
    └── <YYYY-MM>/          # un directorio por período facturado
        ├── 00_identity.txt ... 12_*.txt
        └── NN_*.table.txt  # misma data en columnas, para leer a ojo
```

## Flujo

1. **En la PC con acceso al profile AWS** (payer `org`) correr el script de recolección:

   ```bash
   aws sso login --profile org
   ./scripts/collect_aws_billing.sh 2026-11            # Linux / macOS / Git Bash
   ```
   ```powershell
   aws sso login --profile org
   .\scripts\collect_aws_billing.ps1 -Period 2026-11   # Windows
   ```

   Genera `input/aws_billing/2026-11/`. El `<YYYY-MM>` es el mes facturado en la factura.

2. Commitear/copiar esa carpeta a esta PC (`git add input/aws_billing/2026-11 && git commit && git push`).

3. **En esta PC**, correr el validador apuntando al input:

   ```bash
   python -m src.cli run \
     --invoice "data/invoices/FCEA 0011-00000400 - PDF -1340712.pdf" \
     --aws-input input/aws_billing
   ```

## Qué contiene cada archivo

| Archivo | Contenido | Lo usa el validador |
|---|---|---|
| `00_identity.txt` | `account_id` del payer, organización y cuentas linked | account_id |
| `01_cost_by_service.txt` | UnblendedCost por `SERVICE` (incluye Marketplace y descuentos) | **Sí** (total y líneas) |
| `02_cost_by_record_type.txt` | UnblendedCost por `RECORD_TYPE`: acá están los **ahorros** (tab *Savings*) en negativo | **Sí** (ahorros → se suman al costo) |
| `03_..._service_and_record_type.txt` | Ahorros/descuentos desglosados por servicio | Evidencia |
| `04_cost_by_billing_entity.txt` | AWS vs AWS Marketplace | Evidencia |
| `05_marketplace_by_service.txt` | Costos de **AWS Marketplace** por producto (Oracle Database@AWS, etc.) | **Sí** (desglose Marketplace) |
| `06_marketplace_by_service_and_record_type.txt` | Marketplace por tipo de registro | Evidencia |
| `07_cost_by_service_and_usage_type.txt` | Detalle por `USAGE_TYPE` | Evidencia |
| `08_focus_oracle_directconnect.txt` | Extracto de 07: Oracle@AWS y Direct Connect | Evidencia |
| `09_cost_by_linked_account.txt` | Costo por cuenta linked | Evidencia |
| `10_metrics_by_service.txt` | Unblended / NetUnblended / Amortized / NetAmortized | Referencia |
| `11_dimension_values.txt` | Valores reales de `RECORD_TYPE`, `SERVICE`, `BILLING_ENTITY`, etc. | Para ajustar `config.yaml` |
| `12_savings_plans_ri_utilization.txt` | Utilización de Savings Plans / RI (mejor esfuerzo) | Referencia |
| `_run_info.txt` | Fecha, profile y consultas fallidas | Trazabilidad |

Formato: TSV (columnas separadas por TAB). Las líneas que empiezan con `#` son comentarios; si una
consulta falló, el script deja `# ERROR ...` y el validador **aborta** con un mensaje claro en vez de
usar datos incompletos.

## Reglas de negocio aplicadas

- **Ahorros** (`savings_record_types` en `config/config.yaml`): se toman en valor absoluto y se **suman**
  al UnblendedCost, porque el ahorro corresponde al proveedor y no al consumidor.
- **Marketplace** (Oracle Database@AWS, etc.): ya viene dentro del UnblendedCost por servicio; se desglosa
  y se informa si la factura cierra con o sin él. **Direct Connect** se destaca aunque sea cargo AWS directo.
- Si los nombres reales de `RECORD_TYPE` difieren de la config, revisar `11_dimension_values.txt`
  y ajustar `savings_record_types` (la comparación ignora espacios y mayúsculas).

## Seguridad

Estos archivos contienen importes y IDs de cuenta reales: commitear **solo a repos privados** y tratarlos
como confidenciales igual que la factura. El PDF de la factura (`data/invoices/`) sigue en `.gitignore`.
