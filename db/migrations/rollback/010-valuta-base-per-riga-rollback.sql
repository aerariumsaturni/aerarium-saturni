-- ROLLBACK della migrazione 010.
-- NON è una migrazione: sta in rollback/ perché nessuno la applichi per errore insieme
-- alle 0NN-*.sql. Si usa SOLO per tornare allo schema, e solo insieme al
-- ritorno del codice/immagini precedenti (il codice nuovo scrive base_currency).
--
-- Possibile finché esiste UNA sola serie NAV per data (prima di una seconda serie): se ci fossero
-- due righe per la stessa data il vincolo UNIQUE (snapshot_date) non si ricreerebbe e la
-- transazione fallirebbe intera (nulla cambiato). Se le righe a base ≠ EUR esistono già,
-- vanno prima tolte o si ripristina il dump.
-- Guardia: rifiuta se c'è anche una sola riga a base ≠ EUR (perderebbe l'etichetta).

BEGIN;

DO $$
DECLARE n bigint;
BEGIN
    SELECT (SELECT count(*) FROM transactions      WHERE base_currency <> 'EUR')
         + (SELECT count(*) FROM balances          WHERE base_currency <> 'EUR')
         + (SELECT count(*) FROM positions         WHERE base_currency <> 'EUR')
         + (SELECT count(*) FROM trades            WHERE base_currency <> 'EUR')
         + (SELECT count(*) FROM corporate_actions WHERE base_currency <> 'EUR')
      INTO n;
    IF n > 0 THEN
        RAISE EXCEPTION 'rollback 010 rifiutato: % righe con base_currency <> EUR', n;
    END IF;
END
$$;

ALTER TABLE net_worth_snapshots DROP CONSTRAINT IF EXISTS net_worth_snapshots_snapshot_date_currency_ref_key;
ALTER TABLE net_worth_snapshots ADD CONSTRAINT net_worth_snapshots_snapshot_date_key UNIQUE (snapshot_date);
ALTER TABLE net_worth_snapshots ALTER COLUMN currency_ref DROP NOT NULL;

ALTER TABLE transactions      DROP COLUMN IF EXISTS base_currency;
ALTER TABLE balances          DROP COLUMN IF EXISTS base_currency;
ALTER TABLE positions         DROP COLUMN IF EXISTS base_currency;
ALTER TABLE trades            DROP COLUMN IF EXISTS base_currency;
ALTER TABLE corporate_actions DROP COLUMN IF EXISTS base_currency;

COMMIT;
