"""Test di IDEMPOTENZA della scrittura fx_rates (connettore FX BCE).

Dimostra in modo eseguibile che riapplicare lo stesso import NON duplica.
Stand-in: SQLite in-memory. La logica testata è la stessa del Postgres reale
(UPSERT su UNIQUE(currency, date)). Verifica su Postgres = run reale.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ecb.db import DIALECT_SQLITE, write_rates
from connectors.ecb.normalize import normalize

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

# sqlite3 non gestisce nativamente Decimal: adapter Decimal->str (solo per i test).
sqlite3.register_adapter(Decimal, str)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_first_write_inserts_rates(conn, ecb_hist_xml):
    data = normalize(ecb_hist_xml, currencies=("USD", "CHF"))
    # 3 giornate * (USD + CHF + EUR) = 9 righe
    counts = write_rates(conn, data, dialect=DIALECT_SQLITE)
    assert counts["rates"] == 9
    assert _count(conn, "fx_rates") == 9


def test_reapply_does_not_duplicate(conn, ecb_hist_xml):
    """Rieseguire lo stesso import NON crea righe duplicate (idempotenza)."""
    data = normalize(ecb_hist_xml, currencies=("USD", "CHF"))
    write_rates(conn, data, dialect=DIALECT_SQLITE)
    write_rates(conn, data, dialect=DIALECT_SQLITE)
    write_rates(conn, data, dialect=DIALECT_SQLITE)
    assert _count(conn, "fx_rates") == 9


def test_reapply_updates_rate_in_place(conn, ecb_hist_xml):
    """Un re-import con tasso aggiornato fa UPDATE in place, non una nuova riga."""
    data = normalize(ecb_hist_xml, currencies=("USD", "CHF"))
    write_rates(conn, data, dialect=DIALECT_SQLITE)

    # cambia un tasso esistente (stessa currency+date)
    target = next(r for r in data.rows
                  if r.currency == "USD" and r.date.isoformat() == "2026-06-23")
    target.rate_to_eur = Decimal("9.9999")
    write_rates(conn, data, dialect=DIALECT_SQLITE)

    assert _count(conn, "fx_rates") == 9  # nessun duplicato
    new_rate = conn.execute(
        "SELECT rate_to_eur FROM fx_rates WHERE currency='USD' AND date='2026-06-23'"
    ).fetchone()[0]
    assert float(new_rate) == pytest.approx(9.9999)
