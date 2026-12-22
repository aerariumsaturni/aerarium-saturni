-- 006 — trades: le OPERAZIONI (acquisti, vendite, conversioni valutarie) di IBKR.
-- Riferimenti: connectors/ibkr/normalize.py (_parse_trades).
--
-- IDEMPOTENTE: CREATE TABLE IF NOT EXISTS, nessun DROP (coerente con 001-005).
-- Rieseguibile senza errori né perdita dati.
--
-- PERCHÉ ESISTE: la sezione <Trades> arrivava nell'export Flex ogni notte e veniva
-- scartata in silenzio. Con lei si perdeva l'unica fonte del COSTO di investire:
-- una commissione proporzionale dell'1% su ogni acquisto ricorrente, contro
-- il TER annuo di un ETF a basso costo (frazione di punto). Era la voce di costo più grande del progetto,
-- e invisibile.
--
-- CONVENZIONE DEI SEGNI: si conservano ESATTAMENTE quelli di IBKR.
--   proceeds  < 0 sugli acquisti (denaro che esce), > 0 sulle vendite;
--   commission  sempre <= 0 (è un costo).
-- Così `SUM(commission)` è direttamente il costo, col segno giusto, e una somma
-- di `proceeds` è il flusso netto di cassa verso i titoli. Nessuna convenzione
-- nostra da ricordare per chi legge.
--
-- CONVERSIONE IN EURO: proceeds_base/commission_base usano il `fxRateToBase`
-- dichiarato da IBKR SULLA RIGA (moltiplicazione), non i tassi BCE in fx_rates
-- (divisione per rate_to_eur). Le due convenzioni sono in conflitto ed è un bug
-- aperto. Per le
-- operazioni la fonte del dato È IBKR, quindi si usa il cambio della fonte.
CREATE TABLE IF NOT EXISTS trades (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id          BIGINT REFERENCES accounts (id),
    trade_id            TEXT NOT NULL,        -- da tradeID (identificatore IBKR dell'esecuzione)
    trade_date          DATE NOT NULL,        -- da tradeDate (data dell'esecuzione)
    settle_date         DATE,                 -- da settleDateTarget (NB: NON settleDate)
    symbol              TEXT NOT NULL,        -- da symbol (VWCE, ACME, EUR.USD...)
    isin                TEXT,                 -- da isin/securityID (vuoto sulle conversioni)
    asset_category      TEXT,                 -- da assetCategory (STK per i titoli, CASH per i cambi)
    sub_category        TEXT,                 -- da subCategory (ETF, COMMON)
    buy_sell            TEXT,                 -- da buySell (BUY | SELL)
    quantity            NUMERIC(20, 8),       -- da quantity (negativa in vendita, frazionaria ammessa)
    trade_price         NUMERIC(20, 8),       -- da tradePrice (valuta nativa)
    currency            TEXT NOT NULL,        -- valuta nativa dell'operazione
    proceeds            NUMERIC(20, 8),       -- da proceeds (< 0 acquisto, > 0 vendita)
    commission          NUMERIC(20, 8),       -- da ibCommission (<= 0: è un costo)
    commission_currency TEXT,                 -- da ibCommissionCurrency (può differire da currency)
    proceeds_base       NUMERIC(20, 8),       -- proceeds * fxRateToBase (EUR base)
    commission_base     NUMERIC(20, 8),       -- commission * cambio (NULL se il cambio non è sulla riga)
    fx_rate             NUMERIC(20, 8),       -- da fxRateToBase (valuta nativa -> EUR base)
    is_fx_conversion    BOOLEAN NOT NULL DEFAULT FALSE,  -- TRUE = cambio valuta, non un investimento
    conid               TEXT,                 -- contract id IBKR
    level_of_detail     TEXT,                 -- da levelOfDetail (atteso EXECUTION)
    description         TEXT,
    imported_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: l'export è YearToDate e riporta le stesse operazioni ogni notte.
    -- Una sola riga per tradeID: la riesecuzione fa UPDATE, non duplica.
    UNIQUE (trade_id)
);

-- Lookup tipico del pannello costi: «commissioni per periodo, escluse le conversioni».
CREATE INDEX IF NOT EXISTS idx_trades_date ON trades (trade_date);
