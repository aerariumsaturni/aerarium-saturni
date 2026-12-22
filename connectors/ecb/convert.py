"""Conversione in EUR base via tassi BCE.

Due responsabilità:
1. lookup_rate(): dato (currency, date) ritorna il tasso BCE da usare, col
   FALLBACK al tasso più recente <= date (la BCE non pubblica nei weekend/festivi).
2. backfill_*(): applica la conversione alle righe NON-EUR già scritte in
   transactions e balances (one-shot ri-eseguibile/idempotente).

Convenzione BCE: rate_to_eur = unità di valuta per 1 EUR (EUR-based).
  -> eur = amount_native / rate_to_eur
EUR ha rate_to_eur = 1.0 (lo carica il connettore), quindi EUR->EUR resta invariato.

Il lookup lavora su una connessione DB-API 2.0 (psycopg per Postgres, sqlite3 nei
test) col solito DIALECT placeholder. NON dipende da un driver specifico.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"

EUR = "EUR"


def _placeholder(dialect: str) -> str:
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def _as_date(value) -> date:
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).split("T", 1)[0], "%Y-%m-%d").date()


def lookup_rate(cur, currency: str, when, *, dialect: str = DIALECT_POSTGRES
                ) -> Optional[Decimal]:
    """Tasso BCE da usare per (currency, when), col fallback al più recente <= when.

    EUR ritorna sempre 1.0 (anche senza riga in fx_rates).
    Ritorna None se nessun tasso <= when esiste per quella valuta (es. data
    antecedente alla prima quotazione): in tal caso NON si inventa un valore.
    """
    ccy = (currency or "").strip().upper()
    if ccy == EUR:
        return Decimal("1.0")
    d = _as_date(when)
    ph = _placeholder(dialect)
    cur.execute(
        f"SELECT rate_to_eur FROM fx_rates "
        f"WHERE currency = {ph} AND date <= {ph} "
        f"ORDER BY date DESC LIMIT 1",
        (ccy, d.isoformat()),
    )
    row = cur.fetchone()
    if row is None or row[0] is None:
        return None
    return Decimal(str(row[0]))


def to_eur(amount: Optional[Decimal], rate_to_eur: Optional[Decimal]
           ) -> Optional[Decimal]:
    """Converte un importo in valuta nativa verso EUR. None se manca uno dei due.

    Convenzione BCE (rate_to_eur = unità per 1 EUR): eur = amount / rate_to_eur.
    Arrotonda a 4 decimali (coerente con NUMERIC(20,4) delle colonne *_base).
    """
    if amount is None or rate_to_eur is None or rate_to_eur == 0:
        return None
    eur = Decimal(str(amount)) / Decimal(str(rate_to_eur))
    return eur.quantize(Decimal("0.0001"))


# --- Backfill delle righe già scritte ----------------------------------------

def backfill_transactions(conn, *, dialect: str = DIALECT_POSTGRES) -> dict:
    """Valorizza amount_base/fx_rate dei movimenti NON-EUR da fx_rates.

    Idempotente/ri-eseguibile: ricalcola sempre dal tasso corrente (UPDATE in place,
    nessuna riga nuova). Le righe EUR NON vengono toccate (restano base = amount).
    Una valuta/data senza tasso disponibile resta NULL (onesto).

    SOLO le righe con `base_currency = 'EUR'`. Questa funzione scrive
    `amount_base` IN EURO: su una riga a base CHF (o qualunque base ≠ EUR)
    produrrebbe un numero sbagliato in silenzio. Sulle righe a base EUR il
    comportamento e' identico a prima (compreso il difetto noto, la cui
    decisione resta separata).

    Returns: conteggi {candidate, updated, still_null}.
    """
    cur = conn.cursor()
    ph = _placeholder(dialect)
    # candidate = movimenti non-EUR a base EUR (EUR è già a posto dal connettore EB)
    cur.execute(
        f"SELECT id, currency, date, amount FROM transactions "
        f"WHERE upper(currency) <> {ph} AND base_currency = {ph}",
        (EUR, EUR),
    )
    rows = cur.fetchall()
    updated = 0
    still_null = 0
    for tx_id, currency, tx_date, amount in rows:
        rate = lookup_rate(cur, currency, tx_date, dialect=dialect)
        eur = to_eur(Decimal(str(amount)), rate) if rate is not None else None
        cur.execute(
            f"UPDATE transactions SET amount_base = {ph}, fx_rate = {ph} "
            f"WHERE id = {ph}",
            (
                str(eur) if eur is not None else None,
                str(rate) if rate is not None else None,
                tx_id,
            ),
        )
        if eur is not None:
            updated += 1
        else:
            still_null += 1
    conn.commit()
    return {"candidate": len(rows), "updated": updated, "still_null": still_null}


def backfill_balances(conn, *, dialect: str = DIALECT_POSTGRES) -> dict:
    """Valorizza balance_base/fx_rate dei saldi (EUR incluso) da fx_rates.

    Per EUR: balance_base = balance, fx_rate = 1.0 (così la somma totale è completa).
    Per non-EUR: conversione via tasso BCE (fallback al più recente <= as_of_date).
    Idempotente/ri-eseguibile (UPDATE in place). Saldo senza tasso -> base NULL.

    SOLO i saldi con `base_currency = 'EUR'` (questa funzione scrive
    `balance_base` in euro); sulle righe a base EUR comportamento invariato.

    Returns: conteggi {candidate, updated, still_null}.
    """
    cur = conn.cursor()
    ph = _placeholder(dialect)
    cur.execute(
        f"SELECT id, currency, as_of_date, balance FROM balances WHERE base_currency = {ph}",
        (EUR,),
    )
    rows = cur.fetchall()
    updated = 0
    still_null = 0
    for bal_id, currency, as_of, balance in rows:
        rate = lookup_rate(cur, currency, as_of, dialect=dialect)
        eur = to_eur(Decimal(str(balance)), rate) if rate is not None else None
        cur.execute(
            f"UPDATE balances SET balance_base = {ph}, fx_rate = {ph} "
            f"WHERE id = {ph}",
            (
                str(eur) if eur is not None else None,
                str(rate) if rate is not None else None,
                bal_id,
            ),
        )
        if eur is not None:
            updated += 1
        else:
            still_null += 1
    conn.commit()
    return {"candidate": len(rows), "updated": updated, "still_null": still_null}
