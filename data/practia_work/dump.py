import pdfplumber, glob, os
out=open(r'data/practia_work/all_text.txt','w',encoding='utf-8')
for f in sorted(glob.glob(r'data/invoices/Practia/*.PDF')):
    with pdfplumber.open(f) as p:
        out.write(f"#### FILE {os.path.basename(f)} pages={len(p.pages)}\n")
        for pg in p.pages:
            out.write((pg.extract_text() or '<<EMPTY>>')+"\n")
out.close()
