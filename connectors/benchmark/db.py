"""Scrittura DB idempotente delle righe benchmark_prices (connettore benchmark).

Pattern IMITATO da connectors/ecb/db.py: stesso approccio DIALECT
(postgres|sqlite), UPSERT (INSERT ... ON CONFLICT DO UPDATE), nessuna dipendenza
da un driver specifico.

Idempotenza (db/migrations/004-benchmark-prices.sql):
- benchmark_prices: PRIMARY KEY(symbol, date). Re-import dello stesso giorno ->
  UPDATE del livello (la fonte può rettificare a posteriori), nessuna riga nuova.
- last_price_date(): ultima data in tabella per simbolo -> base del run
  incrementale (run.py chiede solo la coda).

NB: la connessione è DB-API 2.0 (psycopg per Postgres nel run reale; sqlite3 nei test).
"""

from __future__ import annotations

from datetime import date
from typing import Iterable, Optional

from .normalize import PriceRow

DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"


def _placeholder(dialect: str) -> str:
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def _upsert_price(cur, dialect: str, row: PriceRow) -> None:
    ph = _placeholder(dialect)
    e = "EXCLUDED" if dialect == DIALECT_POSTGRES else "excluded"
    conflict = (
        f"ON CONFLICT (symbol, date) DO UPDATE SET "
        f"close = {e}.close, currency = {e}.currency, source = {e}.source"
    )
    sql = (
        f"INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
        f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}) {conflict}"
    )
    cur.execute(
        sql,
        (row.symbol, row.date.isoformat(), row.close, row.currency, row.source),
    )


def write_prices(
    conn, rows: Iterable[PriceRow], *, dialect: str = DIALECT_POSTGRES
) -> dict:
    """Scrive le righe benchmark_prices in modo IDEMPOTENTE (upsert su symbol, date).

    Args:
        conn: connessione DB-API 2.0 (psycopg per Postgres, sqlite3 per i test).
        rows: righe PriceRow (da normalize()).
        dialect: 'postgres' (run reale) o 'sqlite' (test).

    Returns:
        {"prices": n} righe processate.
    """
    cur = conn.cursor()
    n = 0
    for row in rows:
        _upsert_price(cur, dialect, row)
        n += 1
    conn.commit()
    return {"prices": n}


def last_price_date(conn, symbol: str, *, dialect: str = DIALECT_POSTGRES) -> Optional[date]:
    """Ultima data presente in benchmark_prices per `symbol` (None se nessuna riga)."""
    ph = _placeholder(dialect)
    cur = conn.cursor()
    cur.execute(f"SELECT MAX(date) FROM benchmark_prices WHERE symbol = {ph}", (symbol,))
    row = cur.fetchone()
    raw = row[0] if row else None
    if raw is None:
        return None
    # psycopg -> date; sqlite -> 'AAAA-MM-GG'
    return raw if isinstance(raw, date) else date.fromisoformat(str(raw)[:10])
