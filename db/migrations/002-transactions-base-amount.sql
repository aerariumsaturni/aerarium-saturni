-- 002 — transactions: importo in valuta base (EUR) + cambio usato.
-- Idempotente: ADD COLUMN IF NOT EXISTS, nessun DROP (coerente con migrazione 001).
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS amount_base NUMERIC(20, 4);
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS fx_rate     NUMERIC(20, 6);
