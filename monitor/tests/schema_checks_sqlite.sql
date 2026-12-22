-- Minimal SQLite twin of the data tables the monitor's freshness queries read (invented
-- fixtures only). Same table and column names as db/schema.sql.
CREATE TABLE accounts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT NOT NULL,
    name         TEXT NOT NULL,
    institution  TEXT,
    ultimo_fetch TEXT,
    UNIQUE (source, name)
);
CREATE TABLE balances (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER REFERENCES accounts (id),
    balance     NUMERIC NOT NULL DEFAULT 0,
    currency    TEXT NOT NULL DEFAULT 'EUR',
    balance_base NUMERIC,
    base_currency TEXT NOT NULL DEFAULT 'EUR',
    as_of_date  TEXT NOT NULL,
    UNIQUE (account_id, currency, as_of_date)
);
CREATE TABLE transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER REFERENCES accounts (id),
    date        TEXT NOT NULL
);
CREATE TABLE net_worth_snapshots (snapshot_date TEXT NOT NULL);
CREATE TABLE fx_rates (date TEXT NOT NULL);
CREATE TABLE benchmark_prices (date TEXT NOT NULL);
