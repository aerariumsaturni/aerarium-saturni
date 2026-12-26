-- Schema SQLite STAND-IN per i test di idempotenza (Postgres non disponibile
-- senza Docker sul Mac di sviluppo). Replica le STESSE chiavi univoche di
-- db/schema.sql: ciò che si verifica qui è la logica di upsert/idempotenza.
-- La verifica su Postgres REALE (ON CONFLICT ... DO UPDATE con sintassi pg) resta
-- una prova a parte.

CREATE TABLE accounts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    name        TEXT NOT NULL,
    type        TEXT,
    currency    TEXT,
    institution TEXT,
    created_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    ultimo_fetch TEXT,
    UNIQUE (source, name)
);

CREATE TABLE positions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER REFERENCES accounts (id),
    symbol       TEXT NOT NULL,
    asset_class  TEXT,
    quantity     NUMERIC NOT NULL,
    avg_cost     NUMERIC,
    market_value NUMERIC,
    market_value_base NUMERIC,
    fx_rate      NUMERIC,
    sub_category TEXT,
    currency     TEXT NOT NULL,
    as_of_date   TEXT NOT NULL,
    isin         TEXT,
    conid        TEXT,
    imported_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    base_currency TEXT NOT NULL DEFAULT 'EUR',  -- migr. 010; default SOLO di comodo per le fixture dei lettori
    UNIQUE (account_id, symbol, as_of_date)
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
    base_currency TEXT NOT NULL DEFAULT 'EUR',  -- migr. 010; default SOLO di comodo per le fixture dei lettori
    UNIQUE (account_id, currency, as_of_date)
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
    base_currency TEXT NOT NULL DEFAULT 'EUR',  -- migr. 010; default SOLO di comodo per le fixture dei lettori
    UNIQUE (raw_ref)
);

CREATE TABLE net_worth_snapshots (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_date     TEXT NOT NULL,
    total_assets      NUMERIC,
    total_liabilities NUMERIC NOT NULL DEFAULT 0,
    net_worth         NUMERIC,
    -- migr. 010: currency_ref NOT NULL e chiave (data, valuta) — piu'
    -- serie NAV possono coesistere nella stessa data. Default di comodo per le fixture.
    currency_ref      TEXT NOT NULL DEFAULT 'EUR',
    breakdown_json    TEXT,
    imported_at       TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (snapshot_date, currency_ref)
);

CREATE TABLE trades (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id          INTEGER REFERENCES accounts (id),
    trade_id            TEXT NOT NULL,     -- operazione: tradeID (origTradeID sulle cancellazioni)
    transaction_id      TEXT,              -- riga IBKR: chiave d'idempotenza (migr. 008)
    transaction_type    TEXT,              -- ExchTrade | TradeCancel | ...
    trade_date          TEXT NOT NULL,
    settle_date         TEXT,
    symbol              TEXT NOT NULL,
    isin                TEXT,
    asset_category      TEXT,
    sub_category        TEXT,
    buy_sell            TEXT,
    quantity            NUMERIC,
    trade_price         NUMERIC,
    currency            TEXT NOT NULL,
    proceeds            NUMERIC,
    commission          NUMERIC,
    commission_currency TEXT,
    proceeds_base       NUMERIC,
    commission_base     NUMERIC,
    fx_rate             NUMERIC,
    is_fx_conversion    INTEGER NOT NULL DEFAULT 0,
    conid               TEXT,
    exchange            TEXT,          -- rotta dell'ordine: spiega il costo
    level_of_detail     TEXT,
    description         TEXT,
    imported_at         TEXT DEFAULT CURRENT_TIMESTAMP,
    base_currency TEXT NOT NULL DEFAULT 'EUR'  -- migr. 010; default SOLO di comodo per le fixture dei lettori
);
-- migr. 008: una riga per RIGA di IBKR. NULL ammessi (righe legacy).
CREATE UNIQUE INDEX uq_trades_transaction_id ON trades (transaction_id);
CREATE INDEX idx_trades_trade_id ON trades (trade_id);

-- migr. 009: azioni societarie
CREATE TABLE corporate_actions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id        INTEGER REFERENCES accounts (id),
    transaction_id    TEXT NOT NULL,
    action_id         TEXT,
    action_type       TEXT NOT NULL,
    report_date       TEXT NOT NULL,
    action_date       TEXT,
    symbol            TEXT NOT NULL,
    conid             TEXT,
    isin              TEXT,
    asset_category    TEXT,
    sub_category      TEXT,
    currency          TEXT NOT NULL,
    quantity          NUMERIC,
    amount            NUMERIC,
    proceeds          NUMERIC,
    value             NUMERIC,
    fx_rate           NUMERIC,
    level_of_detail   TEXT,
    description       TEXT,
    imported_at       TEXT DEFAULT CURRENT_TIMESTAMP,
    base_currency TEXT NOT NULL DEFAULT 'EUR'  -- migr. 010; default SOLO di comodo per le fixture dei lettori
);
CREATE UNIQUE INDEX uq_corporate_actions_transaction_id ON corporate_actions (transaction_id);

-- migr. 017: realized gains
CREATE TABLE realized_pnl (
    transaction_id       TEXT PRIMARY KEY,
    account_id           INTEGER REFERENCES accounts (id),
    kind                 TEXT NOT NULL CHECK (kind IN ('trade', 'corporate_action')),
    trade_id             TEXT,
    action_id            TEXT,
    transaction_type     TEXT,
    date                 TEXT NOT NULL,
    symbol               TEXT NOT NULL,
    conid                TEXT,
    isin                 TEXT,
    asset_category       TEXT,
    sub_category         TEXT,
    description          TEXT,
    quantity             NUMERIC,
    price                NUMERIC,
    currency             TEXT NOT NULL,
    commission           NUMERIC,
    commission_currency  TEXT,
    realized             NUMERIC,
    fx_rate              NUMERIC,
    base_currency        TEXT,
    imported_at          TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX realized_pnl_date_idx ON realized_pnl (date);

CREATE TABLE realized_coverage (
    year            INTEGER PRIMARY KEY,
    first_day       TEXT,
    last_day        TEXT,
    status          TEXT NOT NULL
                    CHECK (status IN ('pending', 'ok', 'no_field', 'no_section', 'refused',
                                      'before_account')),
    detail          TEXT,
    first_activity  TEXT,
    asked_on        TEXT,
    refusals        INTEGER NOT NULL DEFAULT 0,
    updated_at      TEXT DEFAULT CURRENT_TIMESTAMP
);
