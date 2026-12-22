"""Estrazione geometrica dal PDF «LISTA MOVIMENTI» (pdfplumber, coordinate parola).

Strategia:
`extract_words()` -> clustering in righe visuali per baseline (`top`) -> separazione
della colonna Importo per posizione X. Le funzioni di questo modulo sono PURE
(testabili offline su parole sintetiche); pdfplumber è importato LAZY solo in
`extract_pdf_lines()`, così la suite gira senza PDF (dati personali).

Geometria del PDF (pagina A4 595x842 pt):
- colonna Importo allineata a DESTRA, x1 ~ 588 per tutti gli
  importi; l'importo condivide SEMPRE la baseline della riga di apertura del record;
- importi DENTRO le descrizioni ("CARTA *0001 DI EUR 31,95"): x1 <= 540.
Soglia congelata a metà strada: 550. Il checksum al centesimo (normalize.py)
fa da guardia a qualunque regressione geometrica su export futuri.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

# Soglia X: una parola-importo con x1 >= soglia appartiene alla colonna Importo.
# Dalla geometria del PDF (max x1 descrizioni = 540, colonna importi a x1 ~ 588).
AMOUNT_COL_MIN_X1 = 550.0

# Importo in formato italiano: migliaia col punto, decimali con la virgola.
AMOUNT_IT_RE = re.compile(r"^-?\d{1,3}(?:\.\d{3})*,\d{2}$")

# Tolleranza verticale per il clustering in righe visuali (pt). Interlinea:
# 8 pt -> 2.5 pt separa nettamente le baseline senza fondere righe.
Y_TOLERANCE = 2.5


@dataclass(frozen=True)
class Line:
    """Riga logica estratta: testo (colonna descrizione/date) + eventuale parola
    della colonna Importo che condivide la stessa baseline."""
    text: str
    amount: Optional[str] = None


def cluster_words(words: Iterable[dict], y_tolerance: float = Y_TOLERANCE
                  ) -> list[list[dict]]:
    """Raggruppa le parole (dict pdfplumber: text/x0/x1/top) in righe visuali.

    Due parole stanno sulla stessa riga se i loro `top` distano meno di
    `y_tolerance`. Ritorna le righe ordinate dall'alto in basso, con le parole
    ordinate da sinistra a destra (x0).
    """
    ordered = sorted(words, key=lambda w: (w["top"], w["x0"]))
    lines: list[list[dict]] = []
    current: list[dict] = []
    current_top: Optional[float] = None
    for w in ordered:
        if current_top is None or abs(w["top"] - current_top) <= y_tolerance:
            current.append(w)
            # baseline di riferimento = primo top della riga (stabile)
            if current_top is None:
                current_top = w["top"]
        else:
            lines.append(sorted(current, key=lambda x: x["x0"]))
            current = [w]
            current_top = w["top"]
    if current:
        lines.append(sorted(current, key=lambda x: x["x0"]))
    return lines


def words_to_line(line_words: list[dict]) -> Line:
    """Riga visuale -> Line: separa la parola della colonna Importo dal testo.

    Una parola è "della colonna Importo" se matcha l'importo italiano E ha
    x1 >= AMOUNT_COL_MIN_X1. Più parole-importo nella colonna sulla stessa
    baseline = struttura inattesa -> ValueError (fail loud).
    """
    text_parts: list[str] = []
    amounts: list[str] = []
    for w in line_words:
        if AMOUNT_IT_RE.match(w["text"]) and w["x1"] >= AMOUNT_COL_MIN_X1:
            amounts.append(w["text"])
        else:
            text_parts.append(w["text"])
    if len(amounts) > 1:
        raise ValueError(
            f"Riga con {len(amounts)} importi nella colonna Importo: {amounts!r}")
    return Line(text=" ".join(text_parts), amount=amounts[0] if amounts else None)


def extract_pdf_lines(path: Path) -> list[Line]:
    """PDF -> righe logiche di TUTTE le pagine, in ordine di lettura.

    Import LAZY di pdfplumber: il resto del connettore (e la suite di test)
    non lo richiede. I record a cavallo di pagina restano ricostruibili perché
    le righe sono concatenate nell'ordine delle pagine (il boilerplate di
    testa/coda pagina viene filtrato a valle, in normalize.parse_lines).
    """
    import pdfplumber  # dipendenza dichiarata in requirements.txt

    lines: list[Line] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            for line_words in cluster_words(page.extract_words()):
                lines.append(words_to_line(line_words))
    return lines
