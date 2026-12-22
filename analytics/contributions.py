"""
Calcolo della serie del versato netto cumulato e della mediana dei totali
mensili dei depositi (default del contributo mensile FIRE/Monte Carlo).

Interfaccia pubblica:
    cumulative_contributions(flows) -> list[tuple[date, Decimal]]
    median_monthly_deposits(deposits, today) -> MonthlyDepositMedian | None
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Sequence


def cumulative_contributions(
    flows: Sequence[tuple[date, Decimal]],
) -> list[tuple[date, Decimal]]:
    """Restituisce la serie del versato netto cumulato.

    Argomenti:
        flows: lista di (data, importo) dove importo > 0 = deposito, < 0 = prelievo.
               Non deve essere ordinata; più flussi nello stesso giorno sono ammessi.

    Ritorna:
        Lista di (data, cumulato) ordinata per data con un punto per giorno.
        Lista vuota se flows è vuota.
    """
    if not flows:
        return []

    # Raggruppa i flussi per data sommando gli importi (gestisce date duplicate)
    per_day: dict[date, Decimal] = defaultdict(Decimal)
    for day, amount in flows:
        per_day[day] += amount

    # Ordina per data e costruisce la somma progressiva
    result: list[tuple[date, Decimal]] = []
    running_total = Decimal("0")
    for day in sorted(per_day):
        running_total += per_day[day]
        result.append((day, running_total))

    return result


# ---------------------------------------------------------------------------
# Mediana dei totali mensili dei depositi (default contributo FIRE/Monte Carlo)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MonthlyDepositMedian:
    """Risultato della mediana mensile dei depositi (per note API oneste)."""

    median: float       # mediana dei totali mensili (EUR)
    months: int         # mesi solari considerati (INCLUSI quelli a zero)
    first_month: str    # "AAAA-MM" del mese del primo deposito
    last_month: str     # "AAAA-MM" dell'ultimo mese solare concluso


def _month_index(y: int, m: int) -> int:
    """Indice lineare del mese solare (per iterare mesi consecutivi)."""
    return y * 12 + (m - 1)


def _month_label(idx: int) -> str:
    """Etichetta "AAAA-MM" dall'indice lineare del mese."""
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def median_monthly_deposits(
    deposits: Sequence[tuple[date, Decimal | float]],
    today: date,
) -> MonthlyDepositMedian | None:
    """Mediana dei totali mensili dei depositi, su mesi solari CONSECUTIVI.

    Finestra: dal mese del primo deposito all'ultimo mese solare CONCLUSO
    (il mese di `today` è escluso perché parziale). I mesi senza depositi
    contano come 0: il ritmo si misura sul calendario, non sui soli mesi
    attivi — è ciò che permette alla mediana di assorbire outlier (grossi
    versamenti una tantum) e mesi con extra.

    Argomenti:
        deposits: (data, importo) dei SOLI depositi (il chiamante filtra i
                  prelievi). Ordine libero; più depositi nello stesso mese
                  si sommano.
        today:    data odierna; l'ultimo mese completo è il precedente.

    Ritorna:
        MonthlyDepositMedian, oppure None se nessun deposito cade in un mese
        concluso (storia vuota, o solo depositi nel mese corrente/successivi).
    """
    last_complete = _month_index(today.year, today.month) - 1

    # Totali per mese solare, SOLO mesi conclusi (il corrente è parziale).
    per_month: dict[int, float] = defaultdict(float)
    for day, amount in deposits:
        idx = _month_index(day.year, day.month)
        if idx <= last_complete:
            per_month[idx] += float(amount)

    if not per_month:
        return None

    first = min(per_month)
    # Ogni mese solare da `first` a `last_complete` contribuisce (0 se vuoto).
    totals = [per_month.get(idx, 0.0) for idx in range(first, last_complete + 1)]

    return MonthlyDepositMedian(
        median=float(median(totals)),
        months=len(totals),
        first_month=_month_label(first),
        last_month=_month_label(last_complete),
    )
