-- Rollback della migrazione 012. Da eseguire SOLO dopo aver tolto le righe PayPal
-- promosse in transactions, se si vuole tornare a «niente PayPal»:
--   DELETE FROM transactions WHERE id IN (SELECT promossa_tx_id FROM paypal_movimenti
--                                          WHERE promossa_tx_id IS NOT NULL);
-- I sottoconti PayPal (accounts.institution = 'PayPal') e i loro saldi restano: si cancellano
-- a parte, per nome `<hash>:%`, se serve.
BEGIN;
DROP TABLE IF EXISTS paypal_movimenti;
DROP TABLE IF EXISTS paypal_apertura;
ALTER TABLE accounts DROP COLUMN IF EXISTS ultimo_fetch;
COMMIT;
