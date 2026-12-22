-- Schema SQLite STAND-IN per i test del connettore Alpian CSV.
-- Replica le STESSE chiavi univoche di db/schema.sql (accounts/transactions/balances).

CREATE TABLE accounts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    name        TEXT NOT NULL,
    type        TEXT,
    currency    TEXT,
    institution TEXT,
    created_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (source, name)
);

CREATE TABLE transactions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER REFERENCES accounts (id),
    date         TEXT NOT NULL,
    amount       NUMERIC NOT NULL,
    currency     TEXT NOT NULL,
    amount_base  NUMERIC,
    fx_rate      NUMERIC,
    base_currency TEXT NOT NULL,
    counterparty TEXT,
    description  TEXT,
    category     TEXT,
    category_manual TEXT,
    is_recurring INTEGER NOT NULL DEFAULT 0,
    raw_ref      TEXT NOT NULL,
    imported_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (raw_ref)
);

CREATE TABLE balances (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER REFERENCES accounts (id),
    balance      NUMERIC NOT NULL,
    currency     TEXT NOT NULL,
    balance_base NUMERIC,
    fx_rate      NUMERIC,
    base_currency TEXT NOT NULL,
    as_of_date   TEXT NOT NULL,
    imported_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (account_id, currency, as_of_date)
);
