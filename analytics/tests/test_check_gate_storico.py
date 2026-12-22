"""Test del cancello storico: confronto puro + TWR dal DB (SQLite stand-in)."""
from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from analytics.check_gate_storico import evaluate_hist_gate, our_twr_pp

# Riusa lo schema SQLite del connettore IBKR (stesse tabelle).
SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)
sqlite3.register_adapter(Decimal, str)


def test_evaluate_hist_gate_pass_within_tol():
    r = evaluate_hist_gate(our_twr_pp=12.3, ibkr_twr_pp=12.5)
    assert r["overall"] is True
    assert r["delta_twr_pp"] == pytest.approx(0.2)


def test_evaluate_hist_gate_fail_outside_tol():
    r = evaluate_hist_gate(our_twr_pp=10.0, ibkr_twr_pp=12.0)
    assert r["overall"] is False


def test_evaluate_hist_gate_boundary_is_inclusive():
    # delta esattamente = tol (0.5) deve essere PASS (confronto <=)
    r = evaluate_hist_gate(our_twr_pp=12.0, ibkr_twr_pp=12.5)
    assert r["delta_twr_pp"] == pytest.approx(0.5)
    assert r["overall"] is True


def test_our_twr_pp_neutralizes_flows():
    """NAV 100 -> 110 con un deposito di 5 il giorno 2 (start-of-day):
    r2 = 110/(100+5)-1 = 4.7619%."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    conn.execute(
        "INSERT INTO accounts (source, name, type) VALUES ('ibkr', 'U1', 'broker')"
    )
    acc_id = conn.execute("SELECT id FROM accounts").fetchone()[0]
    conn.execute(
        "INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth) "
        "VALUES ('2024-01-01', 100, 100)"
    )
    conn.execute(
        "INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth) "
        "VALUES ('2024-01-02', 110, 110)"
    )
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "category, raw_ref) VALUES (?, '2024-01-02', 5, 'EUR', 5, 'deposit', 'ibkr:t1')",
        (acc_id,),
    )
    conn.commit()
    twr = our_twr_pp(conn, date(2024, 1, 1), date(2024, 1, 2), placeholder="?")
    conn.close()
    assert twr == pytest.approx(110.0 / 105.0 * 100.0 - 100.0)  # 4.7619%


def test_our_twr_pp_neutralizes_weekend_deposit_and_zero_prefix():
    """Il cancello storico deve applicare la STESSA
    pulizia della dashboard — scartare il prefisso NAV 0 e agganciare i flussi al
    primo snapshot NAV — altrimenti un deposito in un giorno senza snapshot esplode.
    Caso: conto aperto a NAV 0, poi NAV ven 1000 -> lun 6000
    con deposito di 5000 di DOMENICA (nessuno snapshot quel giorno). Il TWR reale
    del periodo è ~0 (la crescita del NAV è tutta il deposito)."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    conn.execute("INSERT INTO accounts (source, name, type) VALUES ('ibkr', 'U1', 'broker')")
    acc_id = conn.execute("SELECT id FROM accounts").fetchone()[0]
    for d_, nav in [("2025-06-11", 0.0), ("2025-06-13", 1000.0), ("2025-06-16", 6000.0)]:
        conn.execute(
            "INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth) "
            "VALUES (?, ?, ?)",
            (d_, nav, nav),
        )
    # Deposito di domenica 2025-06-15 (nessuno snapshot quel giorno).
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "category, raw_ref) VALUES (?, '2025-06-15', 5000, 'EUR', 5000, 'deposit', 'ibkr:t1')",
        (acc_id,),
    )
    conn.commit()
    twr = our_twr_pp(conn, date(2025, 6, 13), date(2025, 6, 16), placeholder="?")
    conn.close()
    # Senza la pulizia esploderebbe (deposito contato come rendimento); con la pulizia ~0.
    assert twr == pytest.approx(0.0, abs=1e-6)
