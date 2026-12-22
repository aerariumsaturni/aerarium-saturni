"""Curve normalizzate a 100 per il pannello «portafoglio vs benchmark».

Funzione PURA: nessun DB, nessuna rete, nessun side effect. Consuma serie già
calcolate altrove:
- portafoglio = INDICE TWR esistente (analytics/twr.py, convenzione start-of-day,
  confrontabile con quella di IBKR PortfolioAnalyst: qui NON si ricalcola
  né si modifica nulla — si ribasa soltanto);
- benchmark   = prezzi giornalieri in EUR (benchmark_prices, convertiti al layer
  di lettura con i tassi BCE).

Regola di confronto (scelta fissata): OGNI serie si ribasa a 100 sul SUO primo
punto disponibile >= inizio range. Così una serie che parte più tardi (es. il
portafoglio da giugno, i benchmark da gennaio) resta confrontabile: tutte
le curve leggono «quanto vale oggi 100 investito al primo punto utile nel range».
"""

from __future__ import annotations

from datetime import date
from typing import Optional, Sequence


def rebase_to_100(
    series: Sequence[tuple[date, float]],
    start: date,
    end: Optional[date] = None,
) -> list[tuple[date, float]]:
    """Ribasa una serie a 100 sul primo punto con data >= start.

    Args:
        series: punti (data, valore), in qualunque ordine (si ordina qui).
        start:  inizio del range; i punti precedenti si scartano.
        end:    fine del range (inclusa); se data, i punti successivi si
                scartano (es. benchmark più fresco dell'ultimo NAV: si confronta
                sulla stessa finestra).

    Returns:
        Punti (data, valore_ribasato) ordinati per data; il primo vale 100.0.
        Lista vuota se nessun punto cade nella finestra.
    """
    window = sorted(
        (d, v) for d, v in series
        if d >= start and (end is None or d <= end)
    )
    if not window:
        return []
    base = window[0][1]
    if base == 0.0:
        # Base nulla = ribasamento indefinito (non capita con l'indice TWR, che
        # parte da 1.0, né con prezzi > 0; ci si protegge comunque).
        return []
    return [(d, v / base * 100.0) for d, v in window]
