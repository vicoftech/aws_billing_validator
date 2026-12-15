"""Genera un PDF de muestra para tests (requiere pdfplumber instalado)."""

from pathlib import Path

# PDF mínimo con texto embebido (formato PDF 1.4 simplificado)
SAMPLE_PDF_CONTENT = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>endobj
4 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
5 0 obj<</Length 600>>stream
BT
/F1 10 Tf
50 750 Td
(Invoice Number: INV-2026-001) Tj
0 -20 Td
(Period: 2026-07-01 to 2026-07-31) Tj
0 -20 Td
(Currency: USD) Tj
0 -20 Td
(Account ID: 123456789012) Tj
0 -40 Td
(Service                    Amount) Tj
0 -20 Td
(Amazon Elastic Compute Cloud  1500.00) Tj
0 -20 Td
(Amazon Simple Storage Service  250.50) Tj
0 -20 Td
(Management Fee                 100.00) Tj
0 -20 Td
(Subtotal: 1850.50) Tj
0 -20 Td
(Tax: 0.00) Tj
0 -20 Td
(Total: 1850.50) Tj
ET
endstream
endobj
xref
0 6
0000000000 65535 f 
0000000009 00000 n 
0000000058 00000 n 
0000000115 00000 n 
0000000266 00000 n 
0000000345 00000 n 
trailer<</Size 6/Root 1 0 R>>
startxref
997
%%EOF
"""


def write_sample_pdf(target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(SAMPLE_PDF_CONTENT)


if __name__ == "__main__":
    out = Path(__file__).parent / "sample_invoice.pdf"
    write_sample_pdf(out)
    print(f"Created {out}")
