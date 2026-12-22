-- Rollback della 013: riporta raw_ref dei movimenti EB a "eb:<entry_reference>".
-- Da usare insieme al ritorno all'immagine VECCHIA dell'ingest.
--
-- LIMITE: dopo il primo ingest col codice nuovo possono esistere le DUE gambe di un giroconto
-- (stesso entry_reference su due conti). Col formato vecchio collidono: in quel caso il rollback
-- si FERMA con un errore e non tocca nulla. Decidere a mano quale riga tenere (o ripristinare
-- il backup di prima del deploy) e rilanciarlo.

BEGIN;

DO $$
DECLARE
    n_collisioni integer;
BEGIN
    SELECT count(*) INTO n_collisioni FROM (
        SELECT 'eb:' || substr(t.raw_ref, length(p.padre) + 5) AS vecchia
        FROM transactions t
        JOIN (SELECT id, regexp_replace(name, ':[A-Z]{3}$', '') AS padre
              FROM accounts WHERE source = 'enablebanking') p ON p.id = t.account_id
        WHERE left(t.raw_ref, length(p.padre) + 4) = 'eb:' || p.padre || ':'
        GROUP BY 1 HAVING count(*) > 1
    ) c;
    IF n_collisioni > 0 THEN
        RAISE EXCEPTION 'rollback 013: % entry_reference presenti su piu'' conti (gambe di giroconti '
                        'scritte dopo la 013). Nulla e'' stato modificato.', n_collisioni;
    END IF;
END $$;

UPDATE transactions t
SET raw_ref = 'eb:' || substr(t.raw_ref, length(p.padre) + 5)
FROM (SELECT id, regexp_replace(name, ':[A-Z]{3}$', '') AS padre
      FROM accounts WHERE source = 'enablebanking') p
WHERE t.account_id = p.id
  AND left(t.raw_ref, length(p.padre) + 4) = 'eb:' || p.padre || ':';

DO $$
BEGIN
    IF to_regclass('public.paypal_movimenti') IS NOT NULL THEN
        UPDATE paypal_movimenti m
        SET raw_ref = 'eb:' || substr(m.raw_ref, length(p.padre) + 5)
        FROM (SELECT id, regexp_replace(name, ':[A-Z]{3}$', '') AS padre
              FROM accounts WHERE source = 'enablebanking') p
        WHERE m.account_id = p.id
          AND left(m.raw_ref, length(p.padre) + 4) = 'eb:' || p.padre || ':';
    END IF;
END $$;

COMMIT;
