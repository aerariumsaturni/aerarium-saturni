-- 007 — `trades.exchange`: la ROTTA dell'ordine.
--
-- PERCHE': su IBKR la commissione puo' dipendere dalla rotta. Su `IBRECINV`
-- (investimento ricorrente) puo' essere PROPORZIONALE all'importo, mentre su un
-- ordine in borsa (NASDAQ, DARK) puo' essere un FISSO.
--
-- Senza questa colonna il pannello dei costi dice QUANTO si paga ma non PERCHE',
-- e non si vede che accorpare gli acquisti NON riduce un costo proporzionale.
-- E' la colonna che rende l'informazione azionabile, non un campo decorativo.
--
-- IDEMPOTENTE: ADD COLUMN IF NOT EXISTS, nessun DROP (coerente con 001-006).
-- Le righe gia' presenti restano con exchange NULL fino al prossimo ingest, che
-- le riscrive per upsert su trade_id.

ALTER TABLE trades ADD COLUMN IF NOT EXISTS exchange TEXT;

CREATE INDEX IF NOT EXISTS idx_trades_exchange ON trades (exchange);
