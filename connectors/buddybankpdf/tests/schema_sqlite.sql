-- Schema SQLite STAND-IN per i test del backfill Revolut CSV.
-- Replica le STESSE chiavi univoche di db/schema.sql (accounts/transactions).
-- Qui si verifica la logica (mapping conti, cutoff, upsert/idempotenza); la
-- verifica su Postgres reale si prova su un Postgres reale.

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
    base_currency TEXT NOT NULL,  -- migr. 010: chi scrive la dichiara
    UNIQUE (raw_ref)
);
