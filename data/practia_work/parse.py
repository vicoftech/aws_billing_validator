import pdfplumber, glob, os, re, json
from decimal import Decimal as D
CUIT={'33-70799551-9':'BER','30-50000944-2':'BSJ','30-69243266-1':'BSF','30-50009880-1':'BSC'}
def num(s): return D(s.replace('.','').replace(',','.'))
rows=[]; meta=[]
for f in sorted(glob.glob(r'data/invoices/Practia/*.PDF')):
    with pdfplumber.open(f) as p:
        pg=p.pages[0]; t=pg.extract_text()
        meta.append((os.path.basename(f), len(pg.images), len(pg.annots), len(p.pages), p.metadata.get('Title'), p.metadata.get('Producer')))
    num_m=re.search(r'N°\s*(\d{4})-\s*(\d{8})',t)
    fecha=re.search(r'Fecha:\s*(\d\d/\d\d/\d{4})',t).group(1)
    tipo='FCE' if 'FCE' in t.split('\n')[1] else 'FAC'
    cuit=[c for c in CUIT if 'CUIT: '+c in t][0]
    desc_m=re.search(r'Descripcion Total\n(.*?)\nMoneda',t,re.S)
    desc=desc_m.group(1)
    amt=re.search(r'([\d\.]+,\d\d)$',desc.split('\n')[0]).group(1)
    desc_clean=re.sub(r'\s+[\d\.]+,\d\d$','',desc.split('\n')[0])+' '+' '.join(desc.split('\n')[1:])
    tot=re.search(r'\n([\d\.]+,\d\d) ([\d\.]+,\d\d) 0,00 0,00 ([\d\.]+,\d\d)\n',t)
    sub,iva,total=[num(x) for x in tot.groups()]
    assert num(amt)==sub,(f,amt,sub)
    ok = abs(sub*D('1.21')-total)<D('0.02') and abs(sub+iva-total)<D('0.02')
    vto=re.search(r'Vencimiento:\s*(\d\d/\d\d/\d{4})',t).group(1)
    svc=re.search(r'servicio\s+(\w+)',desc_clean).group(1)
    proj=re.search(r'(?:Proyecto)\s*(.*)$',desc_clean).group(1).strip()
    rows.append(dict(file=os.path.basename(f),tipo=tipo,numero=num_m.group(1)+'-'+num_m.group(2),fecha=fecha,vto=vto,banco=CUIT[cuit],servicio=svc,proyecto=proj,desc=desc_clean.strip(),subtotal=str(sub),iva=str(iva),total=str(total),ok=ok))
json.dump(rows,open('data/practia_work/facturas.json','w',encoding='utf-8'),ensure_ascii=False,indent=1)
out=open('data/practia_work/explore.txt','w',encoding='utf-8')
for r in sorted(rows,key=lambda r:(r['fecha'][-4:],r['fecha'][3:5],r['proyecto'][:5],r['banco'])):
    out.write(f"{r['numero']} {r['tipo']} {r['fecha']} vto {r['vto']} {r['banco']} svc={r['servicio']} sub={r['subtotal']} total={r['total']} ok={r['ok']} | {r['proyecto']}\n")
out.write('\nMETA (file, images, annots, pages, title, producer)\n')
for m in meta: out.write(str(m)+'\n')
out.close()
