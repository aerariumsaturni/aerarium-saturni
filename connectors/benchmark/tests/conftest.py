"""Fixture per i test del connettore benchmark (file delle quote di un ETF).

I test NON toccano mai la rete: il transport è un callable finto. `make_xlsx` costruisce un file
con la STESSA struttura di quello vero (testi in sharedStrings, un foglio, righe d'intestazione,
quote dalla più recente, testo legale in fondo) e contenuti INVENTATI.
"""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'


def make_xlsx(quote: list[tuple[str, object]], *, isin: str = "IE00TEST0001",
              currency: str = "USD", header: tuple[str, str] = ("Date", "NAV")) -> bytes:
    """`quote` = [("24-Dec-2026", 123.45), ...]. Un valore str diventa una cella di testo."""
    testi: list[str] = []

    def cella(rif: str, v: object) -> str:
        if isinstance(v, str):
            testi.append(v)
            return f'<c r="{rif}" t="s"><v>{len(testi) - 1}</v></c>'
        return f'<c r="{rif}" t="n"><v>{v}</v></c>'

    righe = [("Fund Name:", "Fondo Finto"), ("ISIN:", isin), ("Report Date:", "25-Dec-2026"),
             ("NAV Currency:", currency), (), header, *quote, (), ("Testo legale finto.",)]
    xml = "".join(
        f'<row r="{n}">' + "".join(cella(f"{'AB'[i]}{n}", v) for i, v in enumerate(riga)) + "</row>"
        for n, riga in enumerate(righe, 1))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml",
                   f"<worksheet {_NS}><sheetData>{xml}</sheetData></worksheet>")
        z.writestr("xl/sharedStrings.xml", f"<sst {_NS}>" + "".join(
            f"<si><t>{escape(t)}</t></si>" for t in testi) + "</sst>")
    return out.getvalue()
