"""Scrittura DB idempotente delle righe fx_rates (connettore FX BCE).

Pattern IMITATO da connectors/enablebanking/db.py: stesso approccio DIALECT
(postgres|sqlite), UPSERT (INSERT ... ON CONFLICT DO UPDATE), nessuna dipendenza
da un driver specifico.

Idempotenza (db/schema.sql + migrazione 003):
- fx_rates: UNIQUE(currency, date). Re-import dello stesso giorno -> UPDATE del
  tasso, nessuna riga nuova.

NB: la connessione è DB-API 2.0 (psycopg per Postgres nel run reale; sqlite3 nei test).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from .normalize import FxRow, NormalizedFx

DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"


def _placeholder(dialect: str) -> str:
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def _num(value: Decimal | None) -> Any:
    # sqlite3 riceve Decimal via adapter (Decimal->str) registrato nei test;
    # psycopg/Postgres accetta Decimal direttamente.
    return value


def _upsert_rate(cur, dialect: str, row: FxRow) -> None:
    ph = _placeholder(dialect)
    e = "EXCLUDED" if dialect == DIALECT_POSTGRES else "excluded"
    conflict = (
        f"ON CONFLICT (currency, date) DO UPDATE SET rate_to_eur = {e}.rate_to_eur"
    )
    sql = (
        f"INSERT INTO fx_rates (currency, date, rate_to_eur) "
        f"VALUES ({ph}, {ph}, {ph}) {conflict}"
    )
    cur.execute(sql, (row.currency, row.date.isoformat(), _num(row.rate_to_eur)))


def write_rates(conn, data: NormalizedFx, *, dialect: str = DIALECT_POSTGRES) -> dict:
    """Scrive le righe fx_rates in modo IDEMPOTENTE (upsert su currency, date).

    Args:
        conn: connessione DB-API 2.0 (psycopg per Postgres, sqlite3 per i test).
        data: risultato di normalize().
        dialect: 'postgres' (run reale) o 'sqlite' (test).

    Returns:
        {"rates": n} righe processate.
    """
    cur = conn.cursor()
    n = 0
    rows: Iterable[FxRow] = data.rows
    for row in rows:
        _upsert_rate(cur, dialect, row)
        n += 1
    conn.commit()
    return {"rates": n}
