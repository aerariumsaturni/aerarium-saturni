-- 003 — Tassi di cambio di riferimento BCE + valore in EUR base dei saldi.
-- Riferimenti: connectors/ecb/.
--
-- IDEMPOTENTE: CREATE TABLE IF NOT EXISTS + ADD COLUMN IF NOT EXISTS, nessun DROP
-- (coerente con le migrazioni 001/002). Rieseguibile senza errori né perdita dati.

-- fx_rates: un tasso di riferimento BCE per (valuta, data).
--   rate_to_eur = quante unità di valuta per 1 EUR (EUR-based, come pubblica la BCE).
--   Per convertire un importo in valuta X verso EUR: eur = amount_X / rate_to_eur.
--   EUR ha rate_to_eur = 1.0 (aggiunto dal connettore, non presente nel feed BCE).
CREATE TABLE IF NOT EXISTS fx_rates (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    currency     TEXT NOT NULL,             -- valuta nativa (USD, CHF, JPY, MXN, EUR...)
    date         DATE NOT NULL,             -- data del tasso di riferimento (giorno lavorativo BCE)
    rate_to_eur  NUMERIC(20, 8) NOT NULL,   -- 1 EUR = rate_to_eur unità di `currency`
    imported_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: un solo tasso per valuta/data
    UNIQUE (currency, date)
);

-- Indice per il lookup col fallback "tasso più recente <= data del movimento/saldo".
CREATE INDEX IF NOT EXISTS idx_fx_rates_ccy_date ON fx_rates (currency, date);

-- balances: valore del saldo convertito in EUR base (scelta di progetto). Si materializza in colonna così l'API legge un valore
-- già coerente coi movimenti (transactions.amount_base), senza conversione sparsa a
-- query-time. NULL finché non c'è un tasso per quella (valuta, data); EUR = balance.
ALTER TABLE balances ADD COLUMN IF NOT EXISTS balance_base NUMERIC(20, 4);
ALTER TABLE balances ADD COLUMN IF NOT EXISTS fx_rate      NUMERIC(20, 6);
