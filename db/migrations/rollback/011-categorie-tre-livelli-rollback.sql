-- ROLLBACK della migrazione 011.
-- NON e' una migrazione: sta in rollback/ perche' nessuno la applichi per errore insieme
-- alle 0NN-*.sql. Si usa SOLO insieme al ritorno del codice/immagini precedenti.
--
-- Guardia: rifiuta se esiste anche una sola correzione MANUALE (category_manual) o una
-- regola di origine 'manuale': sono decisioni dell'utente, non ricostruibili dal codice.
-- In quel caso: prima dump (jobs/backup.sh), poi decidere a mano. Le categorie da regola
-- seed invece si ricalcolano dal codice (si perdono senza danno). category_ai non si tocca.

BEGIN;

DO $$
DECLARE n bigint;
BEGIN
    SELECT (SELECT count(*) FROM transactions WHERE category_manual IS NOT NULL)
         + (SELECT count(*) FROM category_rules WHERE origin = 'manuale')
      INTO n;
    IF n > 0 THEN
        RAISE EXCEPTION 'rollback 011 rifiutato: % correzioni/regole manuali presenti', n;
    END IF;
END
$$;

ALTER TABLE transactions DROP COLUMN IF EXISTS category_manual_at;
ALTER TABLE transactions DROP COLUMN IF EXISTS category_manual;
ALTER TABLE transactions DROP COLUMN IF EXISTS category_rule_at;
ALTER TABLE transactions DROP COLUMN IF EXISTS category_rule_id;
ALTER TABLE transactions DROP COLUMN IF EXISTS category_rule;
DROP TABLE IF EXISTS category_rules;

COMMIT;
