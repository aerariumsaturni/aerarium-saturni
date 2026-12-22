"""Which currencies are imported. Invented data."""

from __future__ import annotations

import sqlite3

from connectors.ecb.config import wanted_currencies
from connectors.ecb.run import stored_currencies


def test_the_currencies_in_use_are_imported(monkeypatch):
    monkeypatch.delenv("ECB_FX_CURRENCIES", raising=False)
    monkeypatch.setenv("DISPLAY_CCY_ALLOWED", "EUR,SEK")
    conn = sqlite3.connect(":memory:")
    for table in ("accounts", "transactions", "balances", "positions"):
        conn.execute(f"CREATE TABLE {table} (currency TEXT)")
    conn.execute("INSERT INTO accounts VALUES ('PLN'), ('EUR'), (NULL)")
    conn.execute("INSERT INTO transactions VALUES ('JPY'), ('PLN')")
    wanted = wanted_currencies(stored_currencies(conn))
    assert set(wanted) == {"USD", "CHF", "GBP", "SEK", "PLN", "JPY"} and len(wanted) == 6


def test_the_variable_replaces_them(monkeypatch):
    monkeypatch.setenv("ECB_FX_CURRENCIES", "usd, nok")
    assert wanted_currencies(["PLN"]) == ("USD", "NOK")
