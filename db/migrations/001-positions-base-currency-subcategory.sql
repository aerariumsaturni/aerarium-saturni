-- Migrazione 001 — arricchimento di positions.
-- Riferimenti: db/schema.sql
--
-- Aggiunge tre colonne a `positions` per:
--   - allocazione in VALUTA BASE comparabile tra valute (oggi market_value somma EUR+USD nativi);
--   - distinguere ETF vs azioni (subCategory);
--   - tracciare il cambio usato per la conversione.
--
-- IDEMPOTENTE: ADD COLUMN IF NOT EXISTS. Rieseguibile senza errori e SENZA perdita
-- dati (nessun DROP). Le colonne nuove restano NULL sulle righe già presenti finché
-- non si ri-esegue l'import del connettore (i dati IBKR sono ri-scaricabili).

ALTER TABLE positions ADD COLUMN IF NOT EXISTS market_value_base NUMERIC(20, 4);  -- da positionValueInBase
ALTER TABLE positions ADD COLUMN IF NOT EXISTS fx_rate           NUMERIC(20, 6);  -- da fxRateToBase
ALTER TABLE positions ADD COLUMN IF NOT EXISTS sub_category      TEXT;            -- da subCategory (ETF/COMMON/...)
