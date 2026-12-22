"""
Calcolo dell'XIRR (tasso interno di rendimento money-weighted), actual/365.

Convenzione flussi (dal punto di vista dell'investitore):
    - Depositi: flusso negativo (soldi che escono dal conto verso il portafoglio).
    - Prelievi / valore finale: flusso positivo (soldi che rientrano).

Formula NPV:
    NPV(r) = Σ cf_i / (1+r)^(t_i/365)
    dove t_i = (data_i - data_minima).days

Algoritmo:
    1. Newton-Raphson (convergenza rapida in condizioni normali).
    2. Fallback bisezione su [-0.9999, 10.0] se NR diverge o esce dal dominio.
    3. ValueError se non c'è almeno un flusso positivo e uno negativo.

Interfaccia pubblica:
    xirr(cashflows, guess=0.1) -> float
"""

from __future__ import annotations

import math
from datetime import date
from typing import Sequence

# Parametri di convergenza
_MAX_ITER_NR = 100          # iterazioni massime Newton-Raphson
_MAX_ITER_BISECT = 200      # iterazioni massime bisezione
_TOLERANCE = 1e-8           # soglia di convergenza su |NPV|
_RATE_MIN = -0.9999         # limite inferiore del dominio (1+r > 0)
_RATE_MAX = 10.0            # limite superiore del dominio


def _npv(rate: float, cashflows: list[tuple[date, float]], base: date) -> float:
    """Calcola il valore attuale netto alla tasso `rate` (actual/365)."""
    return sum(
        cf / (1.0 + rate) ** ((day - base).days / 365.0)
        for day, cf in cashflows
    )


def _dnpv(rate: float, cashflows: list[tuple[date, float]], base: date) -> float:
    """Derivata del NPV rispetto a `rate` (per Newton-Raphson)."""
    return sum(
        -cf * ((day - base).days / 365.0) / (1.0 + rate) ** ((day - base).days / 365.0 + 1.0)
        for day, cf in cashflows
    )


def xirr(
    cashflows: Sequence[tuple[date, float]],
    guess: float = 0.1,
) -> float:
    """Calcola l'XIRR dei flussi di cassa forniti.

    Argomenti:
        cashflows: lista di (data, importo). Depositi = negativi, rientri = positivi.
        guess:     stima iniziale per Newton-Raphson (default 0.10 = 10%).

    Ritorna:
        Il tasso r tale che NPV(r) ≈ 0 (entro _TOLERANCE).

    Eccezioni:
        ValueError: se non ci sono almeno un flusso positivo e uno negativo,
                    o se l'algoritmo non converge.
    """
    flows = list(cashflows)

    # Validazione: servono almeno un positivo e un negativo
    has_positive = any(cf > 0 for _, cf in flows)
    has_negative = any(cf < 0 for _, cf in flows)
    if not has_positive or not has_negative:
        raise ValueError(
            "xirr richiede almeno un flusso positivo (rientro) e uno negativo "
            "(investimento). Impossibile calcolare un tasso senza entrambi."
        )

    base = min(day for day, _ in flows)

    # --- Newton-Raphson ---
    rate = guess
    for _ in range(_MAX_ITER_NR):
        npv_val = _npv(rate, flows, base)
        if abs(npv_val) < _TOLERANCE:
            return rate
        deriv = _dnpv(rate, flows, base)
        if deriv == 0.0 or math.isnan(deriv) or math.isinf(deriv):
            break  # derivata nulla o indefinita: passa alla bisezione
        rate_new = rate - npv_val / deriv
        # Controlla che il nuovo tasso rimanga nel dominio
        if rate_new <= _RATE_MIN or rate_new >= _RATE_MAX or math.isnan(rate_new):
            break  # uscito dal dominio: passa alla bisezione
        rate = rate_new

    # --- Fallback: bisezione su [_RATE_MIN, _RATE_MAX] ---
    lo = _RATE_MIN
    hi = _RATE_MAX

    npv_lo = _npv(lo, flows, base)
    npv_hi = _npv(hi, flows, base)

    # Verifica che il NPV cambi segno nell'intervallo (teorema degli zeri)
    if npv_lo * npv_hi > 0:
        raise ValueError(
            "Impossibile trovare lo XIRR: il NPV non cambia segno in "
            f"[{_RATE_MIN}, {_RATE_MAX}]. Verificare i flussi in input."
        )

    for _ in range(_MAX_ITER_BISECT):
        mid = (lo + hi) / 2.0
        npv_mid = _npv(mid, flows, base)
        if abs(npv_mid) < _TOLERANCE:
            return mid
        if npv_lo * npv_mid < 0:
            hi = mid
            npv_hi = npv_mid
        else:
            lo = mid
            npv_lo = npv_mid

    raise ValueError(
        f"xirr non ha converguto dopo {_MAX_ITER_NR} iterazioni NR e "
        f"{_MAX_ITER_BISECT} iterazioni di bisezione."
    )
