"""Genera el reporte Markdown de facturación Practia a partir de facturas.json (parseado de los PDFs)."""
import json
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
R = json.load(open(ROOT / "data/practia_work/facturas.json", encoding="utf-8"))

BANKS = ["BSF", "BER", "BSJ", "BSC"]
BANK_NAME = {
    "BSF": "Banco Santa Fe (BSF)",
    "BER": "Banco Entre Ríos (BER)",
    "BSJ": "Banco San Juan (BSJ)",
    "BSC": "Banco Santa Cruz (BSC)",
}
CONCEPTS = ["Individuos", "Empresas", "Biocatch", "Pagos"]
MONTHS = ["Agosto", "Septiembre"]


def concept(r):
    p = r["proyecto"]
    for c in ("Biocatch", "Pagos", "Individuos"):
        if p.startswith(c):
            return c
    return "Empresas"


for r in R:
    r["c"] = concept(r)
    r["sub"] = D(r["subtotal"])
    r["iv"] = D(r["iva"])
    r["tot"] = D(r["total"])
    assert r["ok"], r["numero"]


def ars(x, sign=False):
    s = f"{abs(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    pre = "-" if x < 0 else ("+" if sign and x > 0 else "")
    return f"{pre}$ {s}"


def mm(x):
    return f"$ {x / D(1_000_000):,.2f} M".replace(",", "X").replace(".", ",").replace("X", ".")


def pct(x, d=1, sign=False):
    s = f"{abs(x):.{d}f}".replace(".", ",")
    pre = "-" if x < 0 else ("+" if sign and x > 0 else "")
    return f"{pre}{s}%"


def S(key, **flt):
    return sum((r[key] for r in R if all(r[k] == v for k, v in flt.items())), D(0))


G_SUB, G_IVA, G_TOT = S("sub"), S("iv"), S("tot")
AUG = dict(servicio="Agosto")
SEP = dict(servicio="Septiembre")
aug_sub, aug_iva, aug_tot = S("sub", **AUG), S("iv", **AUG), S("tot", **AUG)
sep_sub, sep_iva, sep_tot = S("sub", **SEP), S("iv", **SEP), S("tot", **SEP)
n_aug = sum(1 for r in R if r["servicio"] == "Agosto")
n_sep = sum(1 for r in R if r["servicio"] == "Septiembre")

# --- chequeos de uniformidad ---
def share(c, m, b):
    tot = S("sub", c=c, servicio=m)
    return S("sub", c=c, servicio=m, banco=b) / tot if tot else None


def ratio(c, b):
    a = S("sub", c=c, servicio="Agosto", banco=b)
    s = S("sub", c=c, servicio="Septiembre", banco=b)
    return s / a if a else None


ratios = {c: [ratio(c, b) for b in BANKS] for c in ("Individuos", "Empresas", "Biocatch")}
for c, v in ratios.items():
    assert max(v) - min(v) < D("0.00001"), (c, v)
r_ind, r_emp, r_bio = ratios["Individuos"][0], ratios["Empresas"][0], ratios["Biocatch"][0]

emp_sep = {b: S("sub", c="Empresas", servicio="Septiembre", banco=b) for b in BANKS}
emp_sep_tot = {b: S("tot", c="Empresas", servicio="Septiembre", banco=b) for b in BANKS}
emp_sep_sub, emp_sep_total = S("sub", c="Empresas", servicio="Septiembre"), S("tot", c="Empresas", servicio="Septiembre")
emp_aug_sub = S("sub", c="Empresas", servicio="Agosto")
ind_aug_sub, ind_sep_sub = S("sub", c="Individuos", servicio="Agosto"), S("sub", c="Individuos", servicio="Septiembre")
pagos_sub = S("sub", c="Pagos")
bio_pool = S("sub", c="Biocatch", servicio="Agosto")

fce = [r for r in R if r["tipo"] == "FCE"]
fac = [r for r in R if r["tipo"] == "FAC"]
fce_min, fac_max = min(r["sub"] for r in fce), max(r["sub"] for r in fac)
fce_tot = sum(r["tot"] for r in fce)

L = []
a = L.append

a("# Análisis de facturación Practia (Pragma Tecnología y Desarrollo S.R.L.)")
a("")
a("**Fuente:** 28 facturas PDF en `data/invoices/Practia/` · **Moneda:** pesos argentinos (ARS) · **Emisor:** Pragma Tecnología y Desarrollo S.R.L. (CUIT 30-70946836-3) · **IVA:** 21 % en todas las facturas.")
a("")
a("Siglas de clientes (identificadas por razón social y CUIT de cada factura): **BSF** = Nuevo Banco Santa Fe · **BER** = Nuevo Banco de Entre Ríos · **BSJ** = Banco San Juan · **BSC** = Banco Santa Cruz.")
a("")
a("> **Validación de datos:** las 28 facturas se leyeron del texto nativo del PDF (no OCR). En todas, `neto + IVA = total` y el neto coincide con el importe de la única línea de descripción. Los importes de este reporte son los de las facturas, sin ajustes.")
a("")

# ---------------- Resumen ejecutivo
a("## Resumen ejecutivo")
a("")
a(f"- **Total facturado (28 facturas): {ars(G_TOT)} con IVA** ({ars(G_SUB)} neto + {ars(G_IVA)} de IVA).")
a(f"- Son **dos lotes mensuales**: servicio **Agosto 2026** ({n_aug} facturas, emitidas el 16/09/2026, {ars(aug_tot)}) y servicio **Septiembre 2026** ({n_sep} facturas, emitidas el 11/11/2026, {ars(sep_tot)}).")
a("- **Octubre 2026:** no hay ninguna factura emitida en octubre ni con servicio de octubre en la carpeta. Lo que **vence** en octubre es el lote de Agosto (ver sección 2).")
a(f"- El costo **cayó {pct((D(1) - sep_sub / aug_sub) * 100)}** de Agosto a Septiembre en neto ({ars(aug_sub - sep_sub)}): Individuos {ars(ind_aug_sub - ind_sep_sub)}, Empresas {ars(emp_aug_sub - emp_sep_sub)}, Pagos {ars(pagos_sub)} (no se facturó en Septiembre); Biocatch no varió.")
a(f"- **Individuos es el 59,8 % del gasto neto**, Empresas el 32,8 %, Biocatch el 5,4 % y Pagos el 2,0 %.")
a(f"- **BSF concentra el {pct(S('sub', banco='BSF') / G_SUB * 100)}** del total y BSF + BER el {pct((S('sub', banco='BSF') + S('sub', banco='BER')) / G_SUB * 100)}.")
a("- **Hallazgo clave:** el reparto entre bancos usa **porcentajes fijos por concepto**, y entre meses cada concepto se mueve con el **mismo factor para los 4 bancos** (ver sección 5). Esto indica que Practia factura un *pool* por concepto y lo prorratea.")
a(f"- **Automatización:** **no tiene importe propio en ninguna factura.** Aparece solo en Septiembre, dentro de la línea de Empresas (\"Cross/Cross Automatización/BAU OBE/COMEX\"). El **tope máximo** atribuible es toda la línea de Empresas de Septiembre: **{ars(emp_sep_sub)} neto / {ars(emp_sep_total)} con IVA** (sección 6).")
a("")

# ---------------- 1
a("## 1. Importe total facturado")
a("")
a("| | Facturas | Neto | IVA 21 % | Total con IVA |")
a("|---|---:|---:|---:|---:|")
a(f"| Servicio Agosto 2026 (emitido 16/09/2026) | {n_aug} | {ars(aug_sub)} | {ars(aug_iva)} | {ars(aug_tot)} |")
a(f"| Servicio Septiembre 2026 (emitido 11/11/2026) | {n_sep} | {ars(sep_sub)} | {ars(sep_iva)} | {ars(sep_tot)} |")
a(f"| **Total** | **{len(R)}** | **{ars(G_SUB)}** | **{ars(G_IVA)}** | **{ars(G_TOT)}** |")
a("")
a(f"Equivale a unos {mm(G_TOT)} con IVA. El IVA ({ars(G_IVA)}) es crédito fiscal recuperable para los bancos, por lo que el costo económico relevante es el neto.")
a("")

# ---------------- 2
a("## 2. Facturado en Octubre de 2026")
a("")
a("La carpeta no contiene facturas de octubre bajo ninguna de las lecturas posibles:")
a("")
a("| Criterio | Resultado |")
a("|---|---|")
a("| Emitidas en octubre (campo *Fecha*) | **0 facturas.** Las fechas son 16/09/2026 y 11/11/2026. |")
a("| Servicio correspondiente a octubre | **0 facturas.** Solo hay servicio Agosto y Septiembre. |")
a(f"| **Con vencimiento en octubre** (16/10/2026) | **{n_aug} facturas** (todo el lote de Agosto): neto {ars(aug_sub)}, **total {ars(aug_tot)}** |")
a("")
a("Si lo que se buscaba era el impacto en octubre, la cifra relevante es la tercera: **" + ars(aug_tot) + "** vencían el 16/10/2026. El lote de Septiembre vence el 11/12/2026.")
a("")
a(f"**Proyección (supuesto, no dato):** Practia factura con rezago creciente (Agosto se facturó 16 días después del cierre; Septiembre, 42 días después). Si Octubre repitiera la estructura de Septiembre (sin Pagos), la factura de octubre rondaría **{ars(sep_sub)} neto / {ars(sep_tot)} con IVA**. Conviene provisionarlo, porque aún no está emitido.")
a("")

# ---------------- 3
a("## 3. Conceptos facturados y costos aproximados")
a("")
a("Cada factura tiene **una sola línea**: *\"Por servicios profesionales Banco de X – servicio <mes> – Proyecto <concepto>\"*. No hay detalle de horas, perfiles, tarifas ni cantidades. Los conceptos son los 4 proyectos:")
a("")
a("| Concepto (Proyecto) | Meses facturado | Facturas | Neto acumulado | % del neto | Neto mensual aprox. (4 bancos) |")
a("|---|---|---:|---:|---:|---:|")
for c in CONCEPTS:
    n = sum(1 for r in R if r["c"] == c)
    meses = ", ".join(m for m in MONTHS if any(r["c"] == c and r["servicio"] == m for r in R))
    s = S("sub", c=c)
    nm = len({r["servicio"] for r in R if r["c"] == c})
    a(f"| **{c}** | {meses} | {n} | {ars(s)} | {pct(s / G_SUB * 100)} | {ars(s / nm)} |")
a(f"| **Total** | | {len(R)} | {ars(G_SUB)} | 100,0 % | |")
a("")
a("**Neto por concepto y mes (suma de los 4 bancos):**")
a("")
a("| Concepto | Agosto | Septiembre | Variación | Variación % |")
a("|---|---:|---:|---:|---:|")
for c in CONCEPTS:
    x, y = S("sub", c=c, servicio="Agosto"), S("sub", c=c, servicio="Septiembre")
    a(f"| {c} | {ars(x)} | {ars(y)} | {ars(y - x, True)} | {pct((y / x - 1) * 100, 1, True)} |")
a(f"| **Total** | **{ars(aug_sub)}** | **{ars(sep_sub)}** | **{ars(sep_sub - aug_sub, True)}** | **{pct((sep_sub / aug_sub - 1) * 100, 1, True)}** |")
a("")
a("**Cómo se describe cada concepto en las facturas:**")
a("")
a("| Concepto | Descripción literal | Observación |")
a("|---|---|---|")
a("| Individuos | `Proyecto Individuos` | Estable en nombre. Es el mayor gasto. Baja 29,6 % en Septiembre. |")
a("| Empresas (Agosto) | `Proyecto Empresas Plataforma / Estabilización / Negocio / Inversiones / Financiación` | Proyecto agrupado de 5 frentes. |")
a("| Empresas (Septiembre) | `Proyecto Empresas Cross/Cross Automatización/BAU OBE /COMEX` | **El nombre cambió.** Aparece *Automatización* (y Cross, BAU OBE, COMEX); desaparecen Plataforma, Estabilización, Negocio, Inversiones y Financiación. |")
a("| Biocatch | `Proyecto Biocatch` | Importe idéntico los dos meses. |")
a("| Pagos | `Proyecto Pagos` | Solo en Agosto. No aparece en Septiembre. |")
a("")
a("**Rango por factura (neto, un banco, un mes):**")
a("")
a("| Concepto | Mínimo | Máximo |")
a("|---|---:|---:|")
for c in CONCEPTS:
    v = [r["sub"] for r in R if r["c"] == c]
    a(f"| {c} | {ars(min(v))} | {ars(max(v))} |")
a("")

# ---------------- 4
a("## 4. Costos por banco")
a("")
a("| Banco | Facturas | Neto Agosto | Neto Septiembre | Neto total | IVA | **Total con IVA** | % del neto | Variación Sep vs Ago |")
a("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
for b in BANKS:
    x, y = S("sub", banco=b, servicio="Agosto"), S("sub", banco=b, servicio="Septiembre")
    n = sum(1 for r in R if r["banco"] == b)
    a(f"| **{BANK_NAME[b]}** | {n} | {ars(x)} | {ars(y)} | {ars(x + y)} | {ars(S('iv', banco=b))} | **{ars(S('tot', banco=b))}** | {pct((x + y) / G_SUB * 100)} | {pct((y / x - 1) * 100, 1, True)} |")
a(f"| **Total** | {len(R)} | {ars(aug_sub)} | {ars(sep_sub)} | {ars(G_SUB)} | {ars(G_IVA)} | **{ars(G_TOT)}** | 100,0 % | {pct((sep_sub / aug_sub - 1) * 100, 1, True)} |")
a("")
a("**Neto por banco y concepto (acumulado Agosto + Septiembre):**")
a("")
a("| Banco | Individuos | Empresas | Biocatch | Pagos | Total neto |")
a("|---|---:|---:|---:|---:|---:|")
for b in BANKS:
    cells = [S("sub", banco=b, c=c) for c in CONCEPTS]
    a(f"| **{b}** | " + " | ".join(ars(x) for x in cells) + f" | **{ars(sum(cells))}** |")
a("| **Total** | " + " | ".join(ars(S("sub", c=c)) for c in CONCEPTS) + f" | **{ars(G_SUB)}** |")
a("")

# ---------------- 5
a("## 5. ¿Se repiten uniformemente los conceptos por banco?")
a("")
a("### 5.1 Presencia de conceptos")
a("")
a("**Sí en cobertura:** los 4 bancos reciben exactamente los mismos conceptos cada mes (Agosto: 4 conceptos × 4 bancos = 16 facturas; Septiembre: 3 conceptos × 4 bancos = 12). No hay ningún banco al que le falte un concepto que otro tenga. La única asimetría es temporal: **Pagos se facturó a los 4 bancos en Agosto y a ninguno en Septiembre**.")
a("")
a("| Concepto | BSF | BER | BSJ | BSC |")
a("|---|:-:|:-:|:-:|:-:|")
for c in CONCEPTS:
    cells = []
    for b in BANKS:
        ms = [m[:3] for m in MONTHS if any(r["c"] == c and r["banco"] == b and r["servicio"] == m for r in R)]
        cells.append(" + ".join(ms))
    a(f"| {c} | " + " | ".join(cells) + " |")
a("")
a("### 5.2 Porcentaje de cada banco dentro de cada concepto (clave de reparto)")
a("")
a("| Concepto | BSF | BER | BSJ | BSC |")
a("|---|---:|---:|---:|---:|")
for c in CONCEPTS:
    m = "Agosto"
    sh = [share(c, m, b) * 100 for b in BANKS]
    a(f"| {c} | " + " | ".join(pct(x, 1) for x in sh) + " |")
a("")
a("Estos porcentajes son **idénticos en Agosto y en Septiembre** (verificado con los importes de las 28 facturas) y son cifras redondas:")
a("")
a("- **Individuos y Empresas** se reparten igual: **BSF 53,2 % · BER 27,5 % · BSJ 11,0 % · BSC 8,3 %**.")
a("- **Biocatch:** BSF 52,1 % · BER 25,2 % · BSJ 12,5 % · BSC 10,2 %.")
a("- **Pagos:** BSF 40 % · BER 34 % · BSJ 14 % · BSC 12 %.")
a("")
a("Es decir, **no es uniforme entre bancos en importe** (BSF paga ~53 %, BSC ~8 %), pero **sí es uniforme por regla**: cada concepto tiene una clave de reparto fija, y las claves de Individuos y Empresas coinciden.")
a("")
a("### 5.3 Variación mensual: factor idéntico para los 4 bancos")
a("")
a("| Concepto | Factor Septiembre / Agosto | Igual en los 4 bancos |")
a("|---|---:|:-:|")
a(f"| Individuos | {f"{ratios['Individuos'][0]:.6f}".replace(".", ",")} ({pct((r_ind - 1) * 100, 2, True)}) | Sí |")
a(f"| Empresas | {f"{ratios['Empresas'][0]:.6f}".replace(".", ",")} ({pct((r_emp - 1) * 100, 2, True)}) | Sí |")
a(f"| Biocatch | {f"{ratios['Biocatch'][0]:.6f}".replace(".", ",")} (sin cambio) | Sí |")
a("")
a("Los pools por concepto, reconstruidos sumando los 4 bancos:")
a("")
a("| Concepto | Agosto | Septiembre |")
a("|---|---:|---:|")
for c in CONCEPTS:
    a(f"| {c} | {ars(S('sub', c=c, servicio='Agosto'))} | {ars(S('sub', c=c, servicio='Septiembre')) if S('sub', c=c, servicio='Septiembre') else '—'} |")
a("")
a(f"Pagos suma exactamente **{ars(pagos_sub)}**, una cifra redonda, compatible con un precio fijo pactado.")
a("")

# ---------------- 6
a("## 6. Concepto \"Automatización\" (punto crítico)")
a("")
a("### 6.1 Qué dicen las facturas")
a("")
a("- La palabra **Automatización** figura en **4 facturas, todas del servicio Septiembre 2026**, una por banco (BSF 0004-00006906, BER 0004-00006907, BSJ 0004-00006908, BSC 0004-00006909).")
a("- Aparece **dentro de la descripción del Proyecto Empresas**: `Empresas Cross/Cross Automatización/BAU OBE /COMEX`. Es una de las etiquetas del proyecto, no una línea separada.")
a("- **Ninguna factura asigna un importe a Automatización.** Cada factura tiene una única línea con un único importe.")
a("- No existe ninguna factura de Agosto con ese concepto; en Agosto el proyecto Empresas se llamaba `Plataforma / Estabilización / Negocio / Inversiones / Financiación`.")
a("")
a("**Por lo tanto, el importe de Automatización no se puede aislar con la información disponible.** Lo que sí se puede acotar:")
a("")
a("### 6.2 Cota máxima: toda la línea Empresas de Septiembre")
a("")
a("| Banco | Factura | Neto | IVA | **Total con IVA** | % |")
a("|---|---|---:|---:|---:|---:|")
for b in BANKS:
    r = [x for x in R if x["banco"] == b and x["c"] == "Empresas" and x["servicio"] == "Septiembre"][0]
    a(f"| {BANK_NAME[b]} | {r['numero']} | {ars(r['sub'])} | {ars(r['iv'])} | **{ars(r['tot'])}** | {pct(r['sub'] / emp_sep_sub * 100)} |")
a(f"| **Total** | 4 facturas | **{ars(emp_sep_sub)}** | **{ars(S('iv', c='Empresas', servicio='Septiembre'))}** | **{ars(emp_sep_total)}** | 100,0 % |")
a("")
a(f"Esa cifra representa el **{pct(emp_sep_sub / sep_sub * 100)} del neto de Septiembre** y el **{pct(emp_sep_sub / G_SUB * 100)} del neto total** analizado. **Automatización vale como máximo eso, y casi seguro menos**, porque comparte la línea con Cross, BAU OBE y COMEX.")
a("")
a("### 6.3 Escenario ilustrativo (no es un dato de las facturas)")
a("")
a("La descripción enumera **4 etiquetas**: Cross, Automatización, BAU OBE y COMEX (\"Cross/Cross\" podría contarse como una o como dos, lo que cambiaría el reparto). Si valieran lo mismo (hipótesis de trabajo, sin respaldo documental), Automatización sería:")
a("")
a("| Escenario | Neto | Con IVA |")
a("|---|---:|---:|")
a(f"| Cota máxima (100 % de la línea) | {ars(emp_sep_sub)} | {ars(emp_sep_total)} |")
a(f"| Reparto equitativo entre las 4 etiquetas (25 %) | {ars(emp_sep_sub / 4)} | {ars(emp_sep_total / 4)} |")
a("")
a("Usar este número en una decisión de costos sería un error sin confirmación del proveedor: el peso real puede ser muy distinto.")
a("")
a("### 6.4 Lo que sí se observa sobre el costo asociado")
a("")
a(f"- El proyecto Empresas **bajó {pct((D(1) - r_emp) * 100, 2)}** al pasar a la nueva descripción (de {ars(emp_aug_sub)} a {ars(emp_sep_sub)}, es decir {ars(emp_aug_sub - emp_sep_sub)} menos). El cambio de descripción, que incorpora Automatización, **coincide con una baja y no con un aumento** del costo del proyecto (es una correlación observada, no una causa demostrada).")
a("- La baja es proporcional en los 4 bancos (mismo factor 0,565759), así que el cambio de composición se aplicó al pool, no a un banco en particular.")
a(f"- Automatización se reparte entre bancos con la clave de Empresas: **BSF {ars(emp_sep['BSF'])} · BER {ars(emp_sep['BER'])} · BSJ {ars(emp_sep['BSJ'])} · BSC {ars(emp_sep['BSC'])}** (neto, como tope).")
a("")
a("### 6.5 Qué pedirle a Practia para obtener el importe real")
a("")
a("1. Desglose del Proyecto Empresas de Septiembre por frente (Cross, Automatización, BAU OBE, COMEX): horas, perfiles, tarifa y monto.")
a("2. Equivalencia entre los 5 frentes de Agosto y los 4 de Septiembre: si Automatización es nuevo, o si absorbió parte de Plataforma o Estabilización.")
a("3. Si el pool de Empresas es precio fijo o *time & materials*, y qué explica la baja del 43,4 %.")
a("4. Si el cambio es definitivo, para proyectar Octubre y siguientes.")
a("")

# ---------------- 7
a("## 7. Insights adicionales")
a("")
a("1. **Todo el costo sale de cuatro pools prorrateados por claves fijas.** Con un solo número por concepto y la clave de reparto se reconstruyen las 28 facturas. Eso facilita auditar: cualquier desvío en un banco respecto de su clave es una anomalía.")
a(f"2. **Biocatch es costo fijo congelado:** {ars(bio_pool)} neto por mes (suma de los 4 bancos), idéntico en Agosto y Septiembre, a pesar de que el resto del servicio varió. Sin ajuste por inflación entre meses. Conviene saber si hay cláusula de actualización.")
a(f"3. **Pagos desapareció en Septiembre** ({ars(pagos_sub)} neto en Agosto). No se sabe si el proyecto terminó o si falta facturarlo. Hay una pista: en la serie de FCE de Septiembre faltan los números **0004-00006902, 6903 y 6904** (se emiten 6898–6901 y 6905–6909). Pueden ser otros clientes o anuladas, pero conviene confirmarlo con Practia. En Agosto las series 6753–6762 y 4151–4156 están completas y consecutivas.")
a(f"4. **Alta concentración:** BSF explica el {pct(S('sub', banco='BSF') / G_SUB * 100)} del neto; con BER llegan al {pct((S('sub', banco='BSF') + S('sub', banco='BER')) / G_SUB * 100)}. Individuos es el 59,8 % del costo: cualquier negociación debería empezar ahí.")
a(f"5. **El gasto neto cayó {pct((D(1) - sep_sub / aug_sub) * 100)} mes a mes** ({ars(aug_sub - sep_sub)}). Si el nivel de Septiembre es el nuevo piso, el costo anual proyectado baja de forma material. Si no, hay que entender qué se discontinuó.")
a(f"6. **Rezago de facturación creciente:** Agosto se facturó el 16/09 (+16 días del cierre) y Septiembre el 11/11 (+42 días). Octubre aún no está facturado; si el servicio continúa, hay costo devengado sin comprobante.")
a(f"7. **Facturas de Crédito Electrónica MiPyME (FCE):** {len(fce)} de las 28 facturas son FCE y suman {ars(fce_tot)} con IVA ({pct(fce_tot / G_TOT * 100)} del total). Todas las FCE tienen neto ≥ {ars(fce_min)} y todas las facturas comunes ≤ {ars(fac_max)}, es decir, el umbral de FCE se cumple sin excepciones. El texto legal de las propias facturas dice que una FCE se considera **aceptada si no se rechaza dentro de 30 días corridos desde su recepción**, y que pasado ese plazo sin cancelación constituye título ejecutivo. Para el lote de Agosto esa ventana ya habría vencido (salvo que la recepción haya sido posterior a la emisión); para el de Septiembre, tomando la fecha de emisión como referencia, **cierra alrededor del 11/12/2026**. Si hay dudas sobre Automatización, conviene plantearlas antes.")
a("8. **Calidad de la descripción:** hay erratas en las facturas (`servicois`, `profeionales`, `utomatización` en la factura de BER, `EmpresasCross` sin espacio en la de BSJ) y descripciones heterogéneas entre bancos (`Agosto`, `Agosto 26`, `Agosto 2026`). Indica carga manual; es otra razón para pedir un detalle formal.")
a(f"9. **Las facturas no informan unidad de medida** (horas, FTE, entregables). Sin eso no se puede calcular tarifa ni comparar contra mercado.")
a("")

# ---------------- anexo
a("## Anexo. Detalle de las 28 facturas")
a("")
a("| N° factura | Tipo | Emisión | Vencimiento | Banco | Servicio | Concepto | Neto | IVA | Total |")
a("|---|:-:|---|---|:-:|---|---|---:|---:|---:|")
order = {c: i for i, c in enumerate(CONCEPTS)}
for r in sorted(R, key=lambda r: (MONTHS.index(r["servicio"]), order[r["c"]], BANKS.index(r["banco"]))):
    a(f"| {r['numero']} | {r['tipo']} | {r['fecha']} | {r['vto']} | {r['banco']} | {r['servicio']} | {r['c']} | {ars(r['sub'])} | {ars(r['iv'])} | {ars(r['tot'])} |")
a(f"| **Total** | | | | | | | **{ars(G_SUB)}** | **{ars(G_IVA)}** | **{ars(G_TOT)}** |")
a("")
a("*Reporte generado a partir del texto de los PDF. Script reproducible: `data/practia_work/parse.py` → `facturas.json` → `data/practia_work/build_report.py`.*")

out = ROOT / "reports" / "practia" / "reporte-facturacion-practia.md"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(("\n".join(L) + "\n").replace(" %", "%"), encoding="utf-8")
print("OK", out, len(L))

