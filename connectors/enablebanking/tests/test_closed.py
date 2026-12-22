"""An account the user closed, and what happens if the bank gives it again. Invented data."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.enablebanking import closed
from connectors.enablebanking.db import DIALECT_SQLITE, write_normalized
from connectors.enablebanking.normalize import NormalizedData, aggiungi_conto, normalize_conto

sqlite3.register_adapter(Decimal, str)
SCHEMA = Path(__file__).resolve().parent / "schema_sqlite.sql"


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    yield conn
    conn.close()


def _fetch(db, day: date, amount: str, balance_day: str) -> None:
    """A run that reads the account; the bank dates the balance by the last movement."""
    data = NormalizedData(fetch_date=day)
    aggiungi_conto(data, normalize_conto(
        {"identification_hash": "h-1", "currency": "EUR", "name": "Invented"},
        {"balances": [{"balance_amount": {"amount": amount, "currency": "EUR"},
                       "balance_type": "CLBD", "reference_date": balance_day}]},
        {"transactions": []}, day, institution="Example Bank"))
    write_normalized(db, data, dialect=DIALECT_SQLITE)


def _newest(db) -> tuple:
    return db.execute("SELECT CAST(balance AS REAL), as_of_date FROM balances "
                      "ORDER BY as_of_date DESC LIMIT 1").fetchone()


def test_closing_and_coming_back(db):
    _fetch(db, date(2026, 12, 1), "20.00", "2026-11-10")
    closed.close(db, [1], date(2026, 12, 5))
    assert _newest(db) == (0.0, "2026-12-05")
    assert db.execute("SELECT ultimo_fetch FROM accounts").fetchone() == (None,)

    _fetch(db, date(2026, 12, 9), "20.00", "2026-11-10")
    assert _newest(db) == (20.0, "2026-12-09")
    assert db.execute("SELECT ultimo_fetch FROM accounts").fetchone() == ("2026-12-09",)

    rows = db.execute("SELECT COUNT(*) FROM balances").fetchone()
    _fetch(db, date(2026, 12, 10), "20.00", "2026-11-10")
    assert db.execute("SELECT COUNT(*) FROM balances").fetchone() == rows


def test_closing_on_the_day_of_the_last_balance(db):
    _fetch(db, date(2026, 12, 5), "20.00", "2026-12-05")
    closed.close(db, [1], date(2026, 12, 5))
    assert _newest(db) == (0.0, "2026-12-05")


def test_an_empty_account_nobody_closed_stays_empty(db):
    """One answer may hold an older balance next to the 0 of today."""
    data = NormalizedData(fetch_date=date(2026, 12, 22))
    aggiungi_conto(data, normalize_conto(
        {"identification_hash": "h-1", "currency": "EUR", "name": "Invented"},
        {"balances": [{"balance_amount": {"amount": a, "currency": "EUR"}, "balance_type": kind,
                       "reference_date": day}
                      for a, kind, day in (("0", "ITAV", "2026-12-21"), ("100", "CLBD", "2026-12-20"))]},
        {"transactions": []}, date(2026, 12, 22), institution="Example Bank"))
    for _ in range(2):
        write_normalized(db, data, dialect=DIALECT_SQLITE)
        assert _newest(db) == (0.0, "2026-12-21")
    closed.close(db, [1], date(2026, 12, 21))
    write_normalized(db, data, dialect=DIALECT_SQLITE)
    assert _newest(db) == (0.0, "2026-12-22")
