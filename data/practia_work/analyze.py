import json
from decimal import Decimal as D
from collections import defaultdict
R=json.load(open('data/practia_work/facturas.json',encoding='utf-8'))
def concept(r):
    p=r['proyecto']
    if p.startswith('Biocatch'): return 'Biocatch'
    if p.startswith('Pagos'): return 'Pagos'
    if p.startswith('Individuos'): return 'Individuos'
    return 'Empresas'
for r in R: r['c']=concept(r); r['sub']=D(r['subtotal']); r['tot']=D(r['total']); r['iv']=D(r['iva'])
f=lambda x:f"{x:,.2f}"
o=open('data/practia_work/analysis.txt','w',encoding='utf-8')
w=lambda *a:o.write(' '.join(str(x) for x in a)+'\n')
w('TOTAL sub %s iva %s tot %s n=%d'%(f(sum(r['sub'] for r in R)),f(sum(r['iv'] for r in R)),f(sum(r['tot'] for r in R)),len(R)))
for m in ['Agosto','Septiembre']:
    s=[r for r in R if r['servicio']==m]
    w(m,len(s),f(sum(r['sub'] for r in s)),f(sum(r['iv'] for r in s)),f(sum(r['tot'] for r in s)))
banks=['BSF','BER','BSJ','BSC']; cons=['Individuos','Empresas','Biocatch','Pagos']
w('\nBY BANK x MONTH (sub)')
for b in banks:
    a=sum(r['sub'] for r in R if r['banco']==b and r['servicio']=='Agosto'); s=sum(r['sub'] for r in R if r['banco']==b and r['servicio']=='Septiembre')
    w(b,f(a),f(s),f(a+s),'tot',f(sum(r['tot'] for r in R if r['banco']==b)),'delta%',f((s/a-1)*100))
w('\nCONCEPT x MONTH (sub)')
for c in cons:
    a=sum(r['sub'] for r in R if r['c']==c and r['servicio']=='Agosto'); s=sum(r['sub'] for r in R if r['c']==c and r['servicio']=='Septiembre')
    w(c,f(a),f(s),f(a+s),'delta%', f((s/a-1)*100) if a else '')
w('\nMATRIX bank x concept x month sub')
for b in banks:
    for c in cons:
        a=[r['sub'] for r in R if r['banco']==b and r['c']==c and r['servicio']=='Agosto']; s=[r['sub'] for r in R if r['banco']==b and r['c']==c and r['servicio']=='Septiembre']
        a=a[0] if a else None; s=s[0] if s else None
        w(b,c,f(a) if a else '-',f(s) if s else '-', ('ratio %.6f'%(s/a)) if a and s else '')
w('\nBANK SHARE within concept/month')
for m in ['Agosto','Septiembre']:
    for c in cons:
        tot=sum(r['sub'] for r in R if r['c']==c and r['servicio']==m)
        if tot==0: continue
        w(m,c,' '.join('%s=%.3f%%'%(b,sum(r['sub'] for r in R if r['c']==c and r['servicio']==m and r['banco']==b)/tot*100) for b in banks))
w('\nBANK SHARE of grand total sub')
G=sum(r['sub'] for r in R)
for b in banks: w(b,'%.3f%%'%(sum(r['sub'] for r in R if r['banco']==b)/G*100))
w('\nBiocatch share vs Pagos per bank ratios (Aug)')
for b in banks:
    g=lambda c:sum(r['sub'] for r in R if r['banco']==b and r['c']==c and r['servicio']=='Agosto')
    w(b,'Pagos/Bio=%.4f'%(g('Pagos')/g('Biocatch')),'Emp/Ind=%.4f'%(g('Empresas')/g('Individuos')))
w('\nSep Emp/Ind')
for b in banks:
    g=lambda c:sum(r['sub'] for r in R if r['banco']==b and r['c']==c and r['servicio']=='Septiembre')
    w(b,'Emp/Ind=%.4f'%(g('Empresas')/g('Individuos')))
w('\nFCE vs FAC')
for t in ['FCE','FAC']:
    s=[r['sub'] for r in R if r['tipo']==t]; w(t,len(s),f(min(s)),f(max(s)))
w('\nAug-only Pagos total sub',f(sum(r['sub'] for r in R if r['c']=='Pagos')))
w('Aug Emp-> Sep Emp drop abs',f(sum(r['sub'] for r in R if r['c']=='Empresas' and r['servicio']=='Agosto')-sum(r['sub'] for r in R if r['c']=='Empresas' and r['servicio']=='Septiembre')))
w('Aug Ind->Sep Ind drop abs',f(sum(r['sub'] for r in R if r['c']=='Individuos' and r['servicio']=='Agosto')-sum(r['sub'] for r in R if r['c']=='Individuos' and r['servicio']=='Septiembre')))
o.close()

