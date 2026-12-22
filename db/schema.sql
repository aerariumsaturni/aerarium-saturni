-- db/schema.sql — schema comune
-- Principio chiave: IDEMPOTENZA. Ogni tabella che riceve import ha una chiave
-- naturale univoca, così rieseguire un import fa UPDATE e non duplica (ON CONFLICT).
-- Idempotente anche come script: CREATE TABLE IF NOT EXISTS.

-- accounts: conti e fonti (conto bancario, conto broker, pilastro pensionistico).
CREATE TABLE IF NOT EXISTS accounts (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source       TEXT NOT NULL,          -- ibkr | gocardless | csv_ch | manual
    name         TEXT NOT NULL,
    type         TEXT,                   -- bank | broker | pension
    currency     TEXT,                   -- valuta base del conto
    institution  TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    ultimo_fetch DATE,                   -- ultimo fetch riuscito del conto (migr. 012)
    -- un conto è identificato univocamente da (source, name): es. ibkr + accountId
    UNIQUE (source, name)
);

-- category_rules: regole deterministiche di categoria (migr. 011). Prima di
-- transactions perche' transactions.category_rule_id la referenzia.
CREATE TABLE IF NOT EXISTS category_rules (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    field       TEXT NOT NULL CHECK (field IN ('counterparty', 'description', 'testo', 'category_tech')),
    match       TEXT NOT NULL CHECK (match IN ('regex', 'uguale')),
    pattern     TEXT NOT NULL,
    category    TEXT NOT NULL,             -- validata contro analytics/categorie.CATEGORIE
    direction   TEXT NOT NULL DEFAULT 'tutte' CHECK (direction IN ('uscita', 'entrata', 'tutte')),
    origin      TEXT NOT NULL CHECK (origin IN ('seed', 'manuale')),
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (origin, field, match, pattern, direction)
);

-- transactions: movimenti di cash flow.
CREATE TABLE IF NOT EXISTS transactions (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id   BIGINT REFERENCES accounts (id),
    date         DATE NOT NULL,
    amount       NUMERIC(20, 4) NOT NULL,
    currency     TEXT NOT NULL,
    amount_base  NUMERIC(20, 4),         -- importo nella valuta base_currency DELLA RIGA
    fx_rate      NUMERIC(20, 6),         -- cambio valuta nativa -> base (informativo)
    base_currency TEXT NOT NULL,         -- valuta di amount_base/fx_rate (migr. 010)
    counterparty TEXT,
    description  TEXT,
    category     TEXT,                   -- nullable; riempita da regole/AI
    category_ai  TEXT,                   -- categoria AI (tassonomia ai/categorize.CATEGORIE_AI, migr. 005)
    category_ai_at TIMESTAMPTZ,          -- quando l'AI ha categorizzato (migr. 005)
    -- migr. 011: fonti della categoria; precedenza SOLO in analytics/categorie.py
    category_rule      TEXT,             -- esito delle regole (analytics/regole_categorie.py)
    category_rule_id   BIGINT REFERENCES category_rules (id) ON DELETE SET NULL,
    category_rule_at   TIMESTAMPTZ,
    category_manual    TEXT,             -- correzione manuale dell'utente (vince sempre)
    category_manual_at TIMESTAMPTZ,
    is_recurring BOOLEAN NOT NULL DEFAULT FALSE,
    raw_ref      TEXT NOT NULL,          -- idempotenza: riferimento grezzo univoco della fonte
    imported_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: lo stesso movimento (stesso raw_ref) non si duplica
    UNIQUE (raw_ref)
);

-- positions: posizioni di investimento (da IBKR).
CREATE TABLE IF NOT EXISTS positions (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id   BIGINT REFERENCES accounts (id),
    symbol       TEXT NOT NULL,
    asset_class  TEXT,                   -- da assetCategory (STK, OPT, FUND, BOND, CASH...)
    quantity     NUMERIC(20, 6) NOT NULL,
    avg_cost     NUMERIC(20, 6),         -- da costBasisPrice
    market_value NUMERIC(20, 4),         -- da positionValue (valuta nativa)
    market_value_base NUMERIC(20, 4),    -- da positionValueInBase (nella valuta base_currency della riga)
    fx_rate      NUMERIC(20, 6),         -- da fxRateToBase (cambio valuta nativa -> base)
    base_currency TEXT NOT NULL,         -- valuta di market_value_base/fx_rate (migr. 010)
    sub_category TEXT,                   -- da subCategory (es. ETF, COMMON) per distinguere ETF vs azioni
    currency     TEXT NOT NULL,          -- valuta nativa preservata
    as_of_date   DATE NOT NULL,          -- da reportDate
    isin         TEXT,                   -- best-effort: isin/securityID
    conid        TEXT,                   -- contract id IBKR
    imported_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: una sola riga per strumento/conto/data
    UNIQUE (account_id, symbol, as_of_date)
);

-- balances: saldi liquidi per conto e valuta, datati.
CREATE TABLE IF NOT EXISTS balances (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id   BIGINT REFERENCES accounts (id),
    balance      NUMERIC(20, 4) NOT NULL,  -- da endingCash
    currency     TEXT NOT NULL,            -- valuta nativa preservata
    balance_base NUMERIC(20, 4),           -- saldo nella valuta base_currency della riga (oggi EUR via BCE)
    fx_rate      NUMERIC(20, 6),           -- cambio valuta nativa -> base usato per balance_base
    base_currency TEXT NOT NULL,           -- valuta di balance_base/fx_rate (migr. 010)
    as_of_date   DATE NOT NULL,            -- da reportDate/toDate
    imported_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: un solo saldo per conto/valuta/data
    UNIQUE (account_id, currency, as_of_date)
);

-- fx_rates: tassi di cambio di riferimento BCE per (valuta, data). Vedi
-- connectors/ecb/. rate_to_eur = unità di valuta per 1 EUR
-- (EUR-based); conversione: eur = amount_X / rate_to_eur. EUR ha rate_to_eur = 1.0.
CREATE TABLE IF NOT EXISTS fx_rates (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    currency     TEXT NOT NULL,             -- valuta nativa (USD, CHF, JPY, MXN, EUR...)
    date         DATE NOT NULL,             -- data del tasso (giorno lavorativo BCE)
    rate_to_eur  NUMERIC(20, 8) NOT NULL,   -- 1 EUR = rate_to_eur unità di `currency`
    imported_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: un solo tasso per valuta/data
    UNIQUE (currency, date)
);

-- benchmark_prices: chiusure giornaliere dei benchmark (migrazione 004).
-- Vedi connectors/benchmark/. Livelli di indici MSCI Net
-- Return gia' in EUR (nessuna conversione); lo schema resta generico: una serie in
-- altra valuta verrebbe convertita al layer di lettura con i tassi BCE (fx_rates).
CREATE TABLE IF NOT EXISTS benchmark_prices (
    symbol      TEXT NOT NULL,              -- chiave serie (MSCI_ACWI_NR_EUR, MSCI_USA_NR_EUR)
    date        DATE NOT NULL,              -- giornata di borsa
    close       NUMERIC NOT NULL,           -- livello di chiusura (level_eod MSCI)
    currency    TEXT NOT NULL,              -- valuta NATIVA della serie (EUR, USD)
    source      TEXT NOT NULL,              -- fonte dei dati (msci; storico: yahoo)
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: un solo prezzo per simbolo/data
    PRIMARY KEY (symbol, date)
);

-- net_worth_snapshots: fotografia giornaliera del patrimonio netto.
CREATE TABLE IF NOT EXISTS net_worth_snapshots (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snapshot_date     DATE NOT NULL,        -- da reportDate dell'EquitySummary
    total_assets      NUMERIC(20, 4),       -- da total (NAV)
    total_liabilities NUMERIC(20, 4) NOT NULL DEFAULT 0,
    net_worth         NUMERIC(20, 4),       -- total_assets - total_liabilities
    currency_ref      TEXT NOT NULL,        -- valuta della RIGA (base dichiarata dall'export)
    breakdown_json    JSONB,                -- allocazione per classe/valuta (cash/stock...)
    imported_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: un solo snapshot per (data, valuta). Migr. 010: piu'
    -- serie NAV (una per valuta base dichiarata) possono coesistere nella stessa data;
    -- chi legge ne sceglie UNA per data (analytics/valuta.scegli_serie_nav).
    UNIQUE (snapshot_date, currency_ref)
);

-- dividends: predisposta, non popolata dal connettore IBKR delle origini.
CREATE TABLE IF NOT EXISTS dividends (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id  BIGINT REFERENCES accounts (id),
    symbol      TEXT NOT NULL,
    date        DATE NOT NULL,
    amount      NUMERIC(20, 4) NOT NULL,
    currency    TEXT NOT NULL,
    raw_ref     TEXT,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (raw_ref)
);

-- trades: OPERAZIONI del broker (acquisti, vendite, conversioni valutarie) — migr. 006.
-- Riferimento: connectors/ibkr/normalize.py.
-- Segni conservati come li dà IBKR: proceeds < 0 in acquisto, commission <= 0 (costo),
-- così SUM(commission) è direttamente il costo. Conversione in EUR con il `fxRateToBase`
-- della riga IBKR (NON i tassi BCE di fx_rates, che possono differire).
CREATE TABLE IF NOT EXISTS trades (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id          BIGINT REFERENCES accounts (id),
    trade_id            TEXT NOT NULL,        -- OPERAZIONE: tradeID (origTradeID sulle cancellazioni)
    transaction_id      TEXT,                 -- RIGA IBKR (transactionID): chiave d'idempotenza, migr. 008
    transaction_type    TEXT,                 -- ExchTrade | TradeCancel | ... (migr. 008)
    trade_date          DATE NOT NULL,        -- da tradeDate
    settle_date         DATE,                 -- da settleDateTarget (NB: NON settleDate)
    symbol              TEXT NOT NULL,
    isin                TEXT,
    asset_category      TEXT,                 -- STK per i titoli, CASH per i cambi valuta
    sub_category        TEXT,                 -- ETF | COMMON
    buy_sell            TEXT,                 -- BUY | SELL
    quantity            NUMERIC(20, 8),       -- negativa in vendita, frazionaria ammessa
    trade_price         NUMERIC(20, 8),       -- valuta nativa
    currency            TEXT NOT NULL,
    proceeds            NUMERIC(20, 8),       -- < 0 acquisto, > 0 vendita
    commission          NUMERIC(20, 8),       -- <= 0 (è un costo)
    commission_currency TEXT,                 -- può differire da currency
    proceeds_base       NUMERIC(20, 8),       -- proceeds * fxRateToBase (valuta base_currency)
    commission_base     NUMERIC(20, 8),       -- NULL se il cambio della valuta non è sulla riga
    fx_rate             NUMERIC(20, 8),       -- da fxRateToBase
    base_currency       TEXT NOT NULL,        -- valuta di *_base/fx_rate (migr. 010)
    is_fx_conversion    BOOLEAN NOT NULL DEFAULT FALSE,  -- TRUE = cambio valuta, non investimento
    conid               TEXT,
    exchange            TEXT,          -- rotta dell'ordine: spiega il costo
    level_of_detail     TEXT,                 -- atteso EXECUTION
    description         TEXT,
    imported_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_trades_date ON trades (trade_date);
-- IDEMPOTENZA (migr. 008): una riga per RIGA di IBKR, non per
-- tradeID. IBKR può annullare e ri-registrare un'esecuzione: originale, cancellazione
-- (tradeID vuoto) e ri-registrazione (stesso tradeID) sono TRE righe, che sommate coi
-- segni della fonte danno ciò che è successo. trade_id resta la chiave di aggregazione
-- per operazione. transaction_id è nullable solo per le righe legacy pre-008 (UNIQUE
-- ammette più NULL); il connettore lo scrive sempre.
CREATE UNIQUE INDEX IF NOT EXISTS uq_trades_transaction_id ON trades (transaction_id);
CREATE INDEX IF NOT EXISTS idx_trades_trade_id ON trades (trade_id);

-- corporate_actions: azioni societarie IBKR (raggruppamenti, frazionamenti...) — migr. 009.
-- Riferimento: db/migrations/009-corporate-actions.sql (perché una tabella a sé, non righe
-- in trades). Quantità da ricostruire PER CONID.
CREATE TABLE IF NOT EXISTS corporate_actions (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id        BIGINT REFERENCES accounts (id),
    transaction_id    TEXT NOT NULL,        -- riga IBKR (transactionID): chiave d'idempotenza
    action_id         TEXT,                 -- actionID: lega le righe della stessa azione
    action_type       TEXT NOT NULL,        -- type IBKR: RS (raggruppamento), FS (frazionamento), ...
    report_date       DATE NOT NULL,        -- reportDate: data contabile (confine)
    action_date       DATE,                 -- da dateTime (data dell'evento)
    symbol            TEXT NOT NULL,
    conid             TEXT,                 -- la chiave per ricostruire le quantità
    isin              TEXT,
    asset_category    TEXT,
    sub_category      TEXT,
    currency          TEXT NOT NULL,
    quantity          NUMERIC(20, 8),       -- con segno: − esce, + entra
    amount            NUMERIC(20, 8),
    proceeds          NUMERIC(20, 8),
    value             NUMERIC(20, 8),
    fx_rate           NUMERIC(20, 8),       -- fxRateToBase
    base_currency     TEXT NOT NULL,        -- valuta di fx_rate (migr. 010)
    level_of_detail   TEXT,
    description       TEXT,
    imported_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_corporate_actions_transaction_id
    ON corporate_actions (transaction_id);
CREATE INDEX IF NOT EXISTS idx_corporate_actions_conid ON corporate_actions (conid);

-- paypal_movimenti / paypal_apertura (migr. 012): anticamera dei movimenti PayPal
-- e rettifica d'apertura del cancello. Stesso testo della migrazione.
CREATE TABLE IF NOT EXISTS paypal_movimenti (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    raw_ref             TEXT NOT NULL UNIQUE,     -- "eb:<hash conto>:<entry_reference>" (migr. 013)
    account_id          BIGINT NOT NULL REFERENCES accounts (id),  -- sottoconto della valuta
    date                DATE NOT NULL,            -- transaction_date (PayPal non da' altre date)
    amount              NUMERIC(20, 4) NOT NULL,  -- con segno: DBIT < 0, CRDT > 0
    currency            TEXT NOT NULL,
    counterparty        TEXT,                     -- creditor.name (uscite) / debtor.name (entrate)
    description         TEXT,
    bank_transaction_code TEXT,                   -- es. PAYMENT/PAYMENT, PAYMENT/REFUND
    stato               TEXT NOT NULL DEFAULT 'in_attesa'
                        CHECK (stato IN ('in_attesa', 'carta', 'saldo')),
    gemella_tx_id       BIGINT REFERENCES transactions (id),   -- riga bancaria gemella (carta)
    metodo              TEXT CHECK (metodo IN ('esatto', 'cambio', 'manuale')),
    promossa_tx_id      BIGINT REFERENCES transactions (id),   -- riga creata in transactions (saldo)
    valutata_il         TIMESTAMPTZ,              -- quando lo stato e' diventato definitivo
    segnalazione        TEXT CHECK (segnalazione IN ('ambigua', 'gemella_tardiva')),
    segnalazione_tx_id  BIGINT,                   -- la gemella tardiva (informativo, nessuna FK)
    imported_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS paypal_movimenti_stato_idx ON paypal_movimenti (stato);

CREATE TABLE IF NOT EXISTS paypal_apertura (
    valuta        TEXT PRIMARY KEY,
    d0            DATE NOT NULL,                  -- primo saldo registrato del sottoconto
    saldo_d0      NUMERIC(20, 4) NOT NULL,        -- saldo PayPal dichiarato a d0 (congelato)
    importo       NUMERIC(20, 4) NOT NULL,        -- apertura alla prima esecuzione del cancello
    calcolata_il  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Monitor state (migr. 014): incidents, job/provider runs, manual uploads, reports sent,

-- heartbeat. Same text as the migration.
-- incidents: one row per incident; closed_at NULL = still open (one open row per key).
CREATE TABLE IF NOT EXISTS incidents (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key                TEXT NOT NULL,             -- stable id, e.g. ingest:ibkr, stale:ecb
    title              TEXT NOT NULL,             -- translated and redacted
    detail             TEXT,                      -- translated and redacted
    fix_steps          TEXT,                      -- rendered fix, translated and redacted
    alert_type         TEXT NOT NULL DEFAULT 'source_broken',  -- registered alert type id
    opened_at          TIMESTAMPTZ NOT NULL,
    closed_at          TIMESTAMPTZ,
    notified_open_at   TIMESTAMPTZ,               -- set only after a channel received it
    notified_close_at  TIMESTAMPTZ,
    last_seen_at       TIMESTAMPTZ NOT NULL,
    misses             INTEGER NOT NULL DEFAULT 0 CHECK (misses >= 0)  -- clean cycles in a row
);
CREATE UNIQUE INDEX IF NOT EXISTS incidents_one_open_per_key ON incidents (key) WHERE closed_at IS NULL;

-- job_runs: one row per run of a scheduled job (ingest, backup, report, gates...).
CREATE TABLE IF NOT EXISTS job_runs (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job          TEXT NOT NULL,
    started_at   TIMESTAMPTZ NOT NULL,
    finished_at  TIMESTAMPTZ,
    status       TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
    error        TEXT                             -- redacted
);
CREATE INDEX IF NOT EXISTS job_runs_job_started_idx ON job_runs (job, started_at);

-- provider_runs: one row per provider (or pipeline step) of an ingest run.
-- 'partial' = the provider ran and exited 0 but skipped part of its work (e.g. some bank accounts).
CREATE TABLE IF NOT EXISTS provider_runs (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_run_id   BIGINT NOT NULL REFERENCES job_runs (id),
    provider_id  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('ok', 'failed', 'skipped', 'disabled', 'partial')),
    exit_code    INTEGER,
    error        TEXT                             -- redacted
);
CREATE INDEX IF NOT EXISTS provider_runs_job_run_idx ON provider_runs (job_run_id);

-- manual_uploads: every upload of a manual source, accepted or rejected.
CREATE TABLE IF NOT EXISTS manual_uploads (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider_id    TEXT NOT NULL,
    received_at    TIMESTAMPTZ NOT NULL,
    origin         TEXT NOT NULL CHECK (origin IN ('upload', 'inbox')),
    status         TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')),
    http_status    INTEGER,
    message        TEXT,                          -- redacted
    rows           INTEGER,
    new_rows       INTEGER,
    last_movement  DATE
);
CREATE INDEX IF NOT EXISTS manual_uploads_provider_received_idx ON manual_uploads (provider_id, received_at);

-- reports_sent: every monthly report delivered (normal, or the updated resend).
CREATE TABLE IF NOT EXISTS reports_sent (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    month              TEXT NOT NULL,             -- YYYY-MM
    sent_at            TIMESTAMPTZ NOT NULL,
    version            TEXT NOT NULL CHECK (version IN ('normal', 'updated')),
    manual_incomplete  TEXT NOT NULL DEFAULT '[]',  -- JSON list of flagged provider ids
    open_incidents     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS reports_sent_month_idx ON reports_sent (month);

-- monitor_heartbeat: a single row, the end of the last monitor cycle.
CREATE TABLE IF NOT EXISTS monitor_heartbeat (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    last_run_at  TIMESTAMPTZ NOT NULL
);

-- scheduler_state: when each scheduled job last ran; job='__scheduler__' is the heartbeat (015).
CREATE TABLE IF NOT EXISTS scheduler_state (
    job               TEXT PRIMARY KEY,
    last_started_at   TIMESTAMPTZ,
    last_finished_at  TIMESTAMPTZ,
    last_status       TEXT CHECK (last_status IN ('running', 'ok', 'failed'))
);

-- job_requests: runs asked from the settings page, executed by the scheduler (016). The partial
-- unique index keeps identical requests from being queued or running twice.
CREATE TABLE IF NOT EXISTS job_requests (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job           TEXT NOT NULL,
    params        JSONB NOT NULL DEFAULT '{}',
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at    TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'ok', 'partial', 'failed', 'refused')),
    detail        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS job_requests_open_uniq
    ON job_requests (job, params) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS job_requests_status_idx ON job_requests (status, id);

-- bank_accesses: one row per attempt to reach a bank, written before the call (016).
CREATE TABLE IF NOT EXISTS bank_accesses (
    id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    bank  TEXT NOT NULL,
    at    TIMESTAMPTZ NOT NULL,
    kind  TEXT CHECK (kind IN ('ingest', 'retry', 'consent', 'manual'))
);
CREATE INDEX IF NOT EXISTS bank_accesses_bank_at_idx ON bank_accesses (bank, at);

-- realized_pnl: IBKR's own realized profit or loss, one row per IBKR row that closes something
-- (017). Apart from `trades`, so that costs, NAV and returns never read it.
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

-- realized_coverage: which years of realized gains were read from IBKR (017).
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

-- schema_migrations: what `cli migrate` has applied. A fresh install records every migration
-- file here, because this schema already contains them: nothing is pending.
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename    TEXT PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL
);
INSERT INTO schema_migrations (filename, applied_at) VALUES
    ('001-positions-base-currency-subcategory.sql', now()),
    ('002-transactions-base-amount.sql', now()),
    ('003-fx-rates-and-base.sql', now()),
    ('004-benchmark-prices.sql', now()),
    ('005-transactions-category-ai.sql', now()),
    ('006-trades.sql', now()),
    ('007-trades-exchange.sql', now()),
    ('008-trades-transaction-id.sql', now()),
    ('009-corporate-actions.sql', now()),
    ('010-valuta-base-per-riga.sql', now()),
    ('011-categorie-tre-livelli.sql', now()),
    ('012-paypal-anticamera.sql', now()),
    ('013-eb-chiave-per-conto.sql', now()),
    ('014-monitor.sql', now()),
    ('015-scheduler.sql', now()),
    ('016-control.sql', now()),
    ('017-realized-pnl.sql', now())
ON CONFLICT (filename) DO NOTHING;
