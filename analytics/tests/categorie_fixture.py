"""Fixture SQLite per le categorie a tre livelli (migr. 011). Dati SINTETICI."""

from __future__ import annotations

import sqlite3

DDL_011 = """
CREATE TABLE category_rules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    field       TEXT NOT NULL CHECK (field IN ('counterparty', 'description', 'testo', 'category_tech')),
    match       TEXT NOT NULL CHECK (match IN ('regex', 'uguale')),
    pattern     TEXT NOT NULL,
    category    TEXT NOT NULL,
    direction   TEXT NOT NULL DEFAULT 'tutte' CHECK (direction IN ('uscita', 'entrata', 'tutte')),
    origin      TEXT NOT NULL CHECK (origin IN ('seed', 'manuale')),
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    note        TEXT,
    created_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (origin, field, match, pattern, direction)
);
"""
COLONNE_011 = ("category_rule TEXT", "category_rule_id INTEGER", "category_rule_at TEXT",
               "category_manual TEXT", "category_manual_at TEXT")


def crea_db() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript("""
    CREATE TABLE accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,
                           name TEXT NOT NULL, institution TEXT);
    CREATE TABLE transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER, date TEXT NOT NULL,
        amount NUMERIC NOT NULL, currency TEXT NOT NULL DEFAULT 'EUR', amount_base NUMERIC,
        base_currency TEXT NOT NULL DEFAULT 'EUR', counterparty TEXT, description TEXT,
        category TEXT, category_ai TEXT, category_ai_at TEXT, raw_ref TEXT UNIQUE);
    """)
    c.executescript(DDL_011)
    for col in COLONNE_011:
        c.execute(f"ALTER TABLE transactions ADD COLUMN {col}")
    c.execute("INSERT INTO accounts (source, name, institution) VALUES ('enablebanking', 'b', 'Revolut')")
    c.execute("INSERT INTO accounts (source, name, institution) VALUES ('ibkr', 'U0', 'IBKR')")
    c.commit()
    return c


def tx(c, amount, cp=None, desc=None, cat=None, cat_ai=None, account_id=1, d="2026-10-05") -> int:
    cur = c.execute(
        "INSERT INTO transactions (account_id, date, amount, amount_base, counterparty, "
        "description, category, category_ai, raw_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (account_id, d, amount, amount, cp, desc, cat, cat_ai,
         f"r{c.execute('SELECT count(*) FROM transactions').fetchone()[0] + 1}"))
    c.commit()
    return cur.lastrowid


def riga(c, tx_id) -> dict:
    cur = c.execute("SELECT category_ai, category_rule, category_rule_id, category_manual, "
                    "category_manual_at, category_rule_at FROM transactions WHERE id = ?", (tx_id,))
    return dict(zip(("ai", "rule", "rule_id", "manual", "manual_at", "rule_at"), cur.fetchone()))
