-- Schema SQLite STAND-IN per i test di idempotenza del connettore Enable Banking.
-- Replica le STESSE chiavi univoche di db/schema.sql (accounts/transactions/balances).
-- Ciò che si verifica qui è la logica di upsert/idempotenza; la verifica su Postgres
-- REALE (ON CONFLICT ... DO UPDATE pg) si prova su un Postgres reale.

CREATE TABLE accounts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    name        TEXT NOT NULL,
    type        TEXT,
    currency    TEXT,
    institution TEXT,
    created_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    ultimo_fetch TEXT,  -- migr. 012: giorno dell'ultimo fetch riuscito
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

CREATE TABLE balances (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER REFERENCES accounts (id),
    balance      NUMERIC NOT NULL,
    currency     TEXT NOT NULL,
    balance_base NUMERIC,
    fx_rate      NUMERIC,
    as_of_date   TEXT NOT NULL,
    imported_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    base_currency TEXT NOT NULL,  -- migr. 010: chi scrive la dichiara
    UNIQUE (account_id, currency, as_of_date)
);

-- fx_rates: tassi BCE (per i test di conversione). Stessa chiave del Postgres reale.
CREATE TABLE fx_rates (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    currency     TEXT NOT NULL,
    date         TEXT NOT NULL,
    rate_to_eur  NUMERIC NOT NULL,
    imported_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (currency, date)
);

-- migr. 012: anticamera dei movimenti PayPal e apertura del cancello.
-- Stesse colonne e vincoli di db/migrations/012-paypal-anticamera.sql (test di parità).
CREATE TABLE paypal_movimenti (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_ref             TEXT NOT NULL UNIQUE,
    account_id          INTEGER NOT NULL REFERENCES accounts (id),
    date                TEXT NOT NULL,
    amount              NUMERIC NOT NULL,
    currency            TEXT NOT NULL,
    counterparty        TEXT,
    description         TEXT,
    bank_transaction_code TEXT,
    stato               TEXT NOT NULL DEFAULT 'in_attesa'
                        CHECK (stato IN ('in_attesa', 'carta', 'saldo')),
    gemella_tx_id       INTEGER REFERENCES transactions (id),
    metodo              TEXT CHECK (metodo IN ('esatto', 'cambio', 'manuale')),
    promossa_tx_id      INTEGER REFERENCES transactions (id),
    valutata_il         TEXT,
    segnalazione        TEXT CHECK (segnalazione IN ('ambigua', 'gemella_tardiva')),
    segnalazione_tx_id  INTEGER,
    imported_at         TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE paypal_apertura (
    valuta        TEXT PRIMARY KEY,
    d0            TEXT NOT NULL,
    saldo_d0      NUMERIC NOT NULL,
    importo       NUMERIC NOT NULL,
    calcolata_il  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
