-- 017 — Realized gains: the profit or loss IBKR states for what was closed, and which years were read.
-- References: connectors/ibkr/realized.py (writes), analytics/realized.py and api/queries.py (read).
--
-- WHAT IT ADDS (new tables and indexes only: ADDITIVE)
--   * realized_pnl: one row per IBKR row (transactionID) of an execution or corporate action that
--     closes something, with IBKR's own `fifoPnlRealized`. Rows of a corporate action that only
--     swaps one security for another are kept too, with 0: they say that two conids are one
--     security. A table of its own, so that `trades`, `corporate_actions` and every figure read
--     from them stay as they are.
--   * realized_coverage: one row per calendar year of the account, with the days read from IBKR.
--
-- NO EXISTING ROW TOUCHED. IDEMPOTENT: IF NOT EXISTS everywhere. One transaction.
-- ROLLBACK: db/migrations/rollback/017-realized-pnl-rollback.sql

BEGIN;

CREATE TABLE IF NOT EXISTS realized_pnl (
    transaction_id       TEXT PRIMARY KEY,      -- IBKR row (transactionID): the idempotency key
    account_id           BIGINT REFERENCES accounts (id),
    kind                 TEXT NOT NULL CHECK (kind IN ('trade', 'corporate_action')),
    trade_id             TEXT,                  -- the operation: rows of a cancel and rebook share it
    action_id            TEXT,                  -- the corporate action: links its rows
    transaction_type     TEXT,                  -- ExchTrade | TradeCancel | ... or the action type
    date                 DATE NOT NULL,         -- trade date; report date for a corporate action
    symbol               TEXT NOT NULL,
    conid                TEXT,
    isin                 TEXT,
    asset_category       TEXT,
    sub_category         TEXT,
    description          TEXT,
    quantity             NUMERIC(20, 8),        -- signed as IBKR gives it
    price                NUMERIC(20, 8),
    currency             TEXT NOT NULL,
    commission           NUMERIC(20, 8),        -- <= 0, already inside `realized`
    commission_currency  TEXT,
    realized             NUMERIC(20, 8),        -- fifoPnlRealized, in `currency`; NULL = not given
    fx_rate              NUMERIC(20, 8),        -- fxRateToBase
    base_currency        TEXT,                  -- currency fx_rate converts to; NULL = not declared
    imported_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS realized_pnl_date_idx ON realized_pnl (date);

CREATE TABLE IF NOT EXISTS realized_coverage (
    year            INTEGER PRIMARY KEY,
    first_day       DATE,                       -- days of the year read so far; NULL = none
    last_day        DATE,
    status          TEXT NOT NULL
                    CHECK (status IN ('pending', 'ok', 'no_field', 'no_section', 'refused',
                                      'before_account')),
    detail          TEXT,                       -- sections without the field, or not in the query
    first_activity  DATE,                       -- first day with money or a trade in what was read
    asked_on        DATE,                       -- last day this year was asked for by itself
    refusals        INTEGER NOT NULL DEFAULT 0, -- answers without the year, in a row
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMIT;
