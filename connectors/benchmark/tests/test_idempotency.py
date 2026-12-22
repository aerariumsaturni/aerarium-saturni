"""Test di IDEMPOTENZA della scrittura benchmark_prices + lettura dell'ultima data.

Stand-in: SQLite in-memory. La logica testata è la stessa del Postgres reale
(UPSERT su PRIMARY KEY(symbol, date)).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.benchmark.db import DIALECT_SQLITE, last_price_date, write_prices
from connectors.benchmark.normalize import PriceRow

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

sqlite3.register_adapter(Decimal, str)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _rows() -> list[PriceRow]:
    return [
        PriceRow("MSCI_ACWI_NR_EUR", date(2026, 9, 24), Decimal("523.50"), "EUR", "msci"),
        PriceRow("MSCI_ACWI_NR_EUR", date(2026, 9, 25), Decimal("525.08"), "EUR", "msci"),
        PriceRow("MSCI_USA_NR_EUR", date(2026, 9, 25), Decimal("30000.12"), "EUR", "msci"),
    ]


def _count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM benchmark_prices").fetchone()[0]


def test_first_write_inserts(conn):
    assert write_prices(conn, _rows(), dialect=DIALECT_SQLITE)["prices"] == 3
    assert _count(conn) == 3


def test_reapply_does_not_duplicate(conn):
    for _ in range(3):
        write_prices(conn, _rows(), dialect=DIALECT_SQLITE)
    assert _count(conn) == 3


def test_reapply_updates_close_in_place(conn):
    """Un livello rettificato dalla fonte fa UPDATE in place, non righe nuove."""
    write_prices(conn, _rows(), dialect=DIALECT_SQLITE)
    aggiornate = _rows()
    aggiornate[1] = PriceRow(
        "MSCI_ACWI_NR_EUR", date(2026, 9, 25), Decimal("525.11"), "EUR", "msci"
    )
    write_prices(conn, aggiornate, dialect=DIALECT_SQLITE)
    assert _count(conn) == 3
    nuovo = conn.execute(
        "SELECT close FROM benchmark_prices "
        "WHERE symbol='MSCI_ACWI_NR_EUR' AND date='2026-09-25'"
    ).fetchone()[0]
    assert float(nuovo) == pytest.approx(525.11)


def test_last_price_date_per_symbol(conn):
    assert last_price_date(conn, "MSCI_ACWI_NR_EUR", dialect=DIALECT_SQLITE) is None
    write_prices(conn, _rows(), dialect=DIALECT_SQLITE)
    assert last_price_date(conn, "MSCI_ACWI_NR_EUR", dialect=DIALECT_SQLITE) == date(2026, 9, 25)
    assert last_price_date(conn, "MSCI_USA_NR_EUR", dialect=DIALECT_SQLITE) == date(2026, 9, 25)
    assert last_price_date(conn, "ALTRO", dialect=DIALECT_SQLITE) is None
