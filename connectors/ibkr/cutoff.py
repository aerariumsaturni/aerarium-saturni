"""Confine di immutabilità dello storico.

Lo storico pre-2026 è un blocco immutabile: il job giornaliero non deve mai
scriverlo e il backfill non deve scrivere il presente. La partizione è netta su
una data di taglio (STORICO_CUTOFF). filter_by_cutoff è una funzione PURA: non
muta l'input e non tocca il DB.
"""
from __future__ import annotations

from datetime import date

from .normalize import NormalizedData

# Tutto ciò che è STRETTAMENTE PRIMA di questa data è "storico" (dominio backfill).
# Da questa data in poi è "live" (dominio del job giornaliero).
STORICO_CUTOFF = date(2026, 1, 1)


def filter_by_cutoff(
    data: NormalizedData,
    *,
    historical: bool,
    cutoff: date = STORICO_CUTOFF,
) -> NormalizedData:
    """Partiziona le righe normalizzate sul confine di immutabilità.

    Args:
        data: risultato di normalize().
        historical: True = tieni solo le righe con data < cutoff (backfill);
                    False = tieni solo le righe con data >= cutoff (live/daily).
        cutoff: data di taglio (default STORICO_CUTOFF).

    Returns:
        Un NUOVO NormalizedData filtrato (l'input non viene mutato).
    """
    def keep(d: date) -> bool:
        return (d < cutoff) if historical else (d >= cutoff)

    return NormalizedData(
        positions=[r for r in data.positions if keep(r.as_of_date)],
        balances=[r for r in data.balances if keep(r.as_of_date)],
        snapshots=[r for r in data.snapshots if keep(r.snapshot_date)],
        transactions=[r for r in data.transactions if keep(r.date)],
        # le operazioni seguono lo STESSO confine: senza questo filtro il job
        # notturno riscriverebbe le operazioni pre-2026, cioe' il blocco che
        # e che il progetto dichiara immutabile.
        trades=[r for r in data.trades if keep(r.trade_date)],
        # azioni societarie: stesso confine, sulla data contabile (reportDate)
        corporate_actions=[r for r in data.corporate_actions if keep(r.report_date)],
    )
