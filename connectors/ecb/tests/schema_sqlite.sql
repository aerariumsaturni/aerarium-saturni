-- Schema SQLite STAND-IN per i test del connettore FX BCE.
-- Replica le STESSE chiavi univoche di db/schema.sql + migrazione 003:
--   fx_rates UNIQUE(currency, date); balances con balance_base/fx_rate; transactions
--   con amount_base/fx_rate. Ciò che si verifica qui è la logica di upsert/idempotenza
--   e di conversione col fallback. La verifica su Postgres REALE è il run reale.

CREATE TABLE fx_rates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    currency    TEXT NOT NULL,
    date        TEXT NOT NULL,
    rate_to_eur NUMERIC NOT NULL,
    imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (currency, date)
);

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
    counterparty TEXT,
    description  TEXT,
    category     TEXT,
    is_recurring INTEGER NOT NULL DEFAULT 0,
    raw_ref      TEXT NOT NULL,
    imported_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    base_currency TEXT NOT NULL DEFAULT 'EUR',  -- migr. 010; default di comodo per le fixture
    UNIQUE (raw_ref)
);

CREATE TABLE balances (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER REFERENCES accounts (id),
    balance      NUMERIC NOT NULL,
    currency     TEXT NOT NULL,
    balance_base NUMERIC,
    fx_rate      NUMERIC,
    as_of_date   TEXT NOT NULL,
    imported_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    base_currency TEXT NOT NULL DEFAULT 'EUR',  -- migr. 010; default di comodo per le fixture
    UNIQUE (account_id, currency, as_of_date)
);
