-- 013 — Enable Banking: chiave d'idempotenza dei movimenti per conto.
-- Riferimenti: connectors/enablebanking/normalize.py (raw_ref_eb), connectors/enablebanking/db.py
-- (ChiaviNonMigrate).
--
-- PERCHE': la chiave era "eb:<entry_reference>", globale. Su Revolut le due gambe di un
-- giroconto fra sottoconti in valuta hanno lo STESSO entry_reference: se ne teneva una
-- sola. Ora la chiave e' "eb:<hash del conto>:<entry_reference>", dove
-- l'hash e' accounts.name del conto, senza il suffisso ":<VALUTA>" dei sottoconti multivaluta
-- (PayPal: la chiave sta sul conto padre).
--
-- COSA FA: riscrive raw_ref delle righe EB esistenti nel formato nuovo, in transactions e in
-- paypal_movimenti. Nessuna riga aggiunta o cancellata. Le gambe mancanti dei giroconti degli
-- ultimi 89 giorni entrano col primo ingest dopo il deploy; quelle piu' vecchie restano perse.
-- IDEMPOTENTE: le righe gia' nel formato nuovo non si toccano. Una sola transazione.
-- ORDINE DI DEPLOY: questa migrazione PRIMA dell'immagine nuova dell'ingest. Il codice nuovo
-- rifiuta di scrivere se trova chiavi vecchie (exit 4, nessuna riga scritta); il codice VECCHIO
-- invece, dopo la migrazione, reinserirebbe come nuove le righe degli ultimi 89 giorni: non
-- lanciare un ingest vecchio dopo questa migrazione.
-- ROLLBACK: db/migrations/rollback/013-eb-chiave-per-conto-rollback.sql

BEGIN;

UPDATE transactions t
SET raw_ref = 'eb:' || p.padre || ':' || substr(t.raw_ref, 4)
FROM (SELECT id, regexp_replace(name, ':[A-Z]{3}$', '') AS padre
      FROM accounts WHERE source = 'enablebanking') p
WHERE t.account_id = p.id
  AND t.raw_ref LIKE 'eb:%'
  AND left(t.raw_ref, length(p.padre) + 4) <> 'eb:' || p.padre || ':';

DO $$
BEGIN
    IF to_regclass('public.paypal_movimenti') IS NOT NULL THEN
        UPDATE paypal_movimenti m
        SET raw_ref = 'eb:' || p.padre || ':' || substr(m.raw_ref, 4)
        FROM (SELECT id, regexp_replace(name, ':[A-Z]{3}$', '') AS padre
              FROM accounts WHERE source = 'enablebanking') p
        WHERE m.account_id = p.id
          AND m.raw_ref LIKE 'eb:%'
          AND left(m.raw_ref, length(p.padre) + 4) <> 'eb:' || p.padre || ':';
    END IF;
END $$;

COMMIT;
