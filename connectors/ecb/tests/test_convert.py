"""Test della conversione in EUR base: lookup col fallback + backfill.

Stand-in SQLite in-memory con lo schema (fx_rates + transactions + balances).
La logica è la stessa del Postgres reale (placeholder a parte).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ecb.convert import (
    DIALECT_SQLITE,
    backfill_balances,
    backfill_transactions,
    lookup_rate,
    to_eur,
)
from connectors.ecb.db import write_rates
from connectors.ecb.normalize import normalize

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)


@pytest.fixture()
def conn(ecb_hist_xml):
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    # carica i tassi storici sintetici (USD/CHF su 19/22/23 giugno + EUR)
    data = normalize(ecb_hist_xml, currencies=("USD", "CHF"))
    write_rates(c, data, dialect=DIALECT_SQLITE)
    yield c
    c.close()


# --- to_eur: matematica della conversione ------------------------------------

def test_to_eur_uses_division_by_rate():
    # 114.01 USD a 1.1401 USD/EUR = 100.00 EUR
    assert to_eur(Decimal("114.01"), Decimal("1.1401")) == Decimal("100.0000")


def test_to_eur_none_if_missing_rate():
    assert to_eur(Decimal("10"), None) is None
    assert to_eur(None, Decimal("1.1")) is None


# --- lookup_rate: fallback temporale -----------------------------------------

def test_lookup_exact_date(conn):
    cur = conn.cursor()
    assert lookup_rate(cur, "USD", date(2026, 6, 23), dialect=DIALECT_SQLITE) == Decimal("1.1340")


def test_lookup_fallback_to_previous_working_day(conn):
    """Sabato 2026-06-20: nessuna quotazione -> usa venerdì 2026-06-19."""
    cur = conn.cursor()
    rate = lookup_rate(cur, "USD", date(2026, 6, 20), dialect=DIALECT_SQLITE)
    assert rate == Decimal("1.2000")  # tasso del 19/06, non del 22/06


def test_lookup_eur_is_always_one(conn):
    cur = conn.cursor()
    assert lookup_rate(cur, "EUR", date(2020, 1, 1), dialect=DIALECT_SQLITE) == Decimal("1.0")


def test_lookup_none_before_first_quote(conn):
    """Data antecedente a qualsiasi quotazione -> None (non si inventa)."""
    cur = conn.cursor()
    assert lookup_rate(cur, "USD", date(2020, 1, 1), dialect=DIALECT_SQLITE) is None


# --- backfill transactions ----------------------------------------------------

def _seed_account(conn):
    conn.execute(
        "INSERT INTO accounts (source, name) VALUES ('enablebanking', 'acc-1')"
    )
    return conn.execute("SELECT id FROM accounts WHERE name='acc-1'").fetchone()[0]


def _insert_tx(conn, acc_id, raw_ref, d, amount, currency, amount_base=None, fx_rate=None):
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "fx_rate, raw_ref) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (acc_id, d, str(amount), currency, amount_base, fx_rate, raw_ref),
    )


def test_backfill_transactions_non_eur_with_fallback(conn):
    acc = _seed_account(conn)
    # USD del sabato 20/06: deve usare il tasso del venerdì 19/06 (1.2000)
    _insert_tx(conn, acc, "eb:usd-1", "2026-06-20", Decimal("-120.00"), "USD")
    # EUR resta invariato (amount_base = amount, fx_rate = 1.0 già scritti da EB)
    _insert_tx(conn, acc, "eb:eur-1", "2026-06-22", Decimal("-50.00"), "EUR",
               amount_base="-50.00", fx_rate="1.0")
    conn.commit()

    res = backfill_transactions(conn, dialect=DIALECT_SQLITE)
    assert res["candidate"] == 1   # solo la USD è non-EUR
    assert res["updated"] == 1
    assert res["still_null"] == 0

    # -120 USD / 1.2000 = -100.00 EUR
    usd = conn.execute(
        "SELECT amount_base, fx_rate FROM transactions WHERE raw_ref='eb:usd-1'"
    ).fetchone()
    assert float(usd[0]) == pytest.approx(-100.00)
    assert float(usd[1]) == pytest.approx(1.2000)

    # EUR non toccata dal backfill (filtro upper(currency) <> 'EUR')
    eur = conn.execute(
        "SELECT amount_base FROM transactions WHERE raw_ref='eb:eur-1'"
    ).fetchone()
    assert float(eur[0]) == pytest.approx(-50.00)


def test_backfill_transactions_still_null_without_rate(conn):
    acc = _seed_account(conn)
    # data antecedente a ogni quotazione -> nessun tasso -> resta NULL (onesto)
    _insert_tx(conn, acc, "eb:usd-old", "2020-01-01", Decimal("-10.00"), "USD")
    conn.commit()
    res = backfill_transactions(conn, dialect=DIALECT_SQLITE)
    assert res["updated"] == 0
    assert res["still_null"] == 1
    row = conn.execute(
        "SELECT amount_base, fx_rate FROM transactions WHERE raw_ref='eb:usd-old'"
    ).fetchone()
    assert row[0] is None and row[1] is None


def test_backfill_transactions_is_idempotent(conn):
    acc = _seed_account(conn)
    _insert_tx(conn, acc, "eb:usd-1", "2026-06-23", Decimal("-113.40"), "USD")
    conn.commit()
    r1 = backfill_transactions(conn, dialect=DIALECT_SQLITE)
    r2 = backfill_transactions(conn, dialect=DIALECT_SQLITE)
    assert r1 == r2  # ri-eseguire dà lo stesso esito
    val = conn.execute(
        "SELECT amount_base FROM transactions WHERE raw_ref='eb:usd-1'"
    ).fetchone()[0]
    assert float(val) == pytest.approx(-100.00)  # -113.40 / 1.1340


# --- backfill balances --------------------------------------------------------

def test_backfill_balances_eur_and_non_eur(conn):
    acc = _seed_account(conn)
    # saldo USD al 23/06 (1.1340) e saldo EUR (rate 1.0)
    conn.execute(
        "INSERT INTO balances (account_id, balance, currency, as_of_date) "
        "VALUES (?, ?, ?, ?)", (acc, "226.80", "USD", "2026-06-23"))
    conn.execute(
        "INSERT INTO balances (account_id, balance, currency, as_of_date) "
        "VALUES (?, ?, ?, ?)", (acc, "500.00", "EUR", "2026-06-23"))
    conn.commit()

    res = backfill_balances(conn, dialect=DIALECT_SQLITE)
    assert res["candidate"] == 2
    assert res["updated"] == 2  # EUR incluso

    usd = conn.execute(
        "SELECT balance_base, fx_rate FROM balances WHERE currency='USD'"
    ).fetchone()
    assert float(usd[0]) == pytest.approx(200.00)  # 226.80 / 1.1340
    assert float(usd[1]) == pytest.approx(1.1340)

    eur = conn.execute(
        "SELECT balance_base, fx_rate FROM balances WHERE currency='EUR'"
    ).fetchone()
    assert float(eur[0]) == pytest.approx(500.00)
    assert float(eur[1]) == pytest.approx(1.0)


# --- il backfill tocca SOLO le righe a base EUR ----------------

def _md5_righe(conn, tabella: str) -> str:
    import hashlib

    righe = conn.execute(f"SELECT * FROM {tabella} ORDER BY id").fetchall()
    return hashlib.md5(repr(righe).encode()).hexdigest()


def test_riga_usd_a_base_chf_non_viene_riconvertita_come_se_fosse_eur(conn):
    """Una riga USD a base CHF (IBKR dopo il cambio di base) ha amount_base in
    FRANCHI: il backfill BCE la riscriverebbe in euro, in silenzio. Deve restare
    intatta (md5 della riga); la riga USD a base EUR accanto si converte come sempre."""
    acc = _seed_account(conn)
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "fx_rate, raw_ref, base_currency) VALUES (?, '2026-06-23', '2.50', 'USD', "
        "'2.0000', '0.80000', 'ibkr:div-chf', 'CHF')", (acc,))
    _insert_tx(conn, acc, "eb:usd-eur", "2026-06-23", Decimal("-113.40"), "USD")
    conn.commit()

    def riga_chf():
        return conn.execute("SELECT * FROM transactions WHERE raw_ref='ibkr:div-chf'").fetchall()

    prima = riga_chf()
    res = backfill_transactions(conn, dialect=DIALECT_SQLITE)
    assert res["candidate"] == 1                       # solo la riga a base EUR
    assert riga_chf() == prima                         # amount_base/fx_rate invariati
    eur = conn.execute("SELECT amount_base FROM transactions WHERE raw_ref='eb:usd-eur'").fetchone()
    assert float(eur[0]) == pytest.approx(-100.00)


def test_saldo_a_base_chf_non_viene_toccato(conn):
    acc = _seed_account(conn)
    conn.execute(
        "INSERT INTO balances (account_id, balance, currency, balance_base, fx_rate, "
        "as_of_date, base_currency) VALUES (?, '226.80', 'USD', '180.10', '0.7941', "
        "'2026-06-23', 'CHF')", (acc,))
    conn.commit()
    prima = _md5_righe(conn, "balances")
    res = backfill_balances(conn, dialect=DIALECT_SQLITE)
    assert res["candidate"] == 0
    assert _md5_righe(conn, "balances") == prima
