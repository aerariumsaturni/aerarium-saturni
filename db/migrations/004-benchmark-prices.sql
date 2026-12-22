-- 004 — Prezzi giornalieri dei benchmark.
-- Riferimenti: connectors/benchmark/.
--
-- IDEMPOTENTE: CREATE TABLE IF NOT EXISTS, nessun DROP (coerente con 001–003).
-- Rieseguibile senza errori né perdita dati.

-- benchmark_prices: una chiusura giornaliera per (simbolo, data), in valuta
-- NATIVA (VWCE.DE in EUR, ^SP500TR in USD). La conversione in EUR avviene al
-- layer di LETTURA (analytics/API) con i tassi BCE in fx_rates — un solo punto
-- di verità FX; lo store resta fedele alla fonte.
CREATE TABLE IF NOT EXISTS benchmark_prices (
    symbol      TEXT NOT NULL,              -- simbolo Yahoo (VWCE.DE, ^SP500TR)
    date        DATE NOT NULL,              -- giornata di borsa
    close       NUMERIC NOT NULL,           -- chiusura (adjclose se disponibile)
    currency    TEXT NOT NULL,              -- valuta NATIVA della serie (EUR, USD)
    source      TEXT NOT NULL,              -- fonte dei dati (yahoo)
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- IDEMPOTENZA: un solo prezzo per simbolo/data (upsert ON CONFLICT)
    PRIMARY KEY (symbol, date)
);
