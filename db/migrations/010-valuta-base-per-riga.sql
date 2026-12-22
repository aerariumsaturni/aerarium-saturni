-- 010 — Valuta base PER RIGA: ogni importo «in base» dichiara la sua valuta.
--
-- PERCHÉ. Fino a qui le colonne `*_base` erano «in EUR» per convenzione non scritta. Se
-- l'account IBKR passa a dichiarare CHF, un `amount_base` CHF nella stessa colonna di un
-- `amount_base` EUR sarebbe un numero falso senza un solo errore a schermo. Da ora la valuta
-- di ogni colonna `*_base` (e di `fx_rate`) è un DATO della riga, e la serie NAV può avere
-- più righe per data (una per valuta base dichiarata), scelte alla lettura da
-- `analytics/valuta.scegli_serie_nav`.
--
-- SOLO METADATI, NESSUN VALORE RISCRITTO:
--   * `ADD COLUMN ... NOT NULL DEFAULT 'EUR'` su PostgreSQL >= 11 (produzione: postgres:16)
--     salva il default nei metadati della colonna (pg_attribute.attmissingval): le righe
--     esistenti LEGGONO 'EUR' senza riscrittura della tabella. 'EUR' è un'ETICHETTA, non
--     una conversione: è la valuta in cui le colonne `*_base` sono davvero espresse oggi.
--   * subito dopo `DROP DEFAULT`: le righe esistenti restano 'EUR', ma chi scrive DEVE
--     dichiarare la base (un INSERT che la dimentica fallisce sul NOT NULL, non etichetta
--     in silenzio). Che i valori restino dopo il DROP DEFAULT è provato dai test.
--   * `currency_ref SET NOT NULL`: se esistesse uno snapshot senza valuta la migrazione
--     FALLISCE (non indovina). Atteso 0 righe NULL.
--   * chiave degli snapshot: da `UNIQUE (snapshot_date)` a `UNIQUE (snapshot_date,
--     currency_ref)` (il nome del vincolo nuovo è quello che Postgres darebbe allo stesso
--     vincolo scritto in db/schema.sql, così DB migrati e DB nuovi coincidono).
--
-- IDEMPOTENTE: ADD COLUMN IF NOT EXISTS, DROP DEFAULT/SET NOT NULL rieseguibili,
-- DROP CONSTRAINT IF EXISTS, vincolo nuovo aggiunto solo se manca. Rieseguita = no-op.
-- Una sola transazione: o tutto o niente.
--
-- ⚠️ ORDINE DI DEPLOY: questa migrazione va applicata PRIMA del codice nuovo.
-- Il codice VECCHIO fa `ON CONFLICT (snapshot_date)` sugli snapshot, che senza quel
-- vincolo fallirebbe (errore pulito, nessuna scrittura parziale); finché IBKR esce 5 per il
-- cambio di base (guard, che gira PRIMA di ogni scrittura) non ci arriva nemmeno.
-- Gli altri connettori del codice vecchio NON dichiarano base_currency: dopo la migrazione
-- un loro INSERT di righe NUOVE fallirebbe sul NOT NULL → migrazione e immagini nuove
-- nella stessa finestra, senza ingest in mezzo.
--
-- ROLLBACK: db/migrations/rollback/010-valuta-base-per-riga-rollback.sql (possibile finché
-- esiste una sola serie NAV per data).

BEGIN;

ALTER TABLE transactions      ADD COLUMN IF NOT EXISTS base_currency TEXT NOT NULL DEFAULT 'EUR';
ALTER TABLE transactions      ALTER COLUMN base_currency DROP DEFAULT;

ALTER TABLE balances          ADD COLUMN IF NOT EXISTS base_currency TEXT NOT NULL DEFAULT 'EUR';
ALTER TABLE balances          ALTER COLUMN base_currency DROP DEFAULT;

ALTER TABLE positions         ADD COLUMN IF NOT EXISTS base_currency TEXT NOT NULL DEFAULT 'EUR';
ALTER TABLE positions         ALTER COLUMN base_currency DROP DEFAULT;

ALTER TABLE trades            ADD COLUMN IF NOT EXISTS base_currency TEXT NOT NULL DEFAULT 'EUR';
ALTER TABLE trades            ALTER COLUMN base_currency DROP DEFAULT;

ALTER TABLE corporate_actions ADD COLUMN IF NOT EXISTS base_currency TEXT NOT NULL DEFAULT 'EUR';
ALTER TABLE corporate_actions ALTER COLUMN base_currency DROP DEFAULT;

-- Snapshot NAV: currency_ref diventa la vera valuta di riga, e la chiave la include.
ALTER TABLE net_worth_snapshots ALTER COLUMN currency_ref SET NOT NULL;
ALTER TABLE net_worth_snapshots DROP CONSTRAINT IF EXISTS net_worth_snapshots_snapshot_date_key;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'net_worth_snapshots_snapshot_date_currency_ref_key'
    ) THEN
        ALTER TABLE net_worth_snapshots
            ADD CONSTRAINT net_worth_snapshots_snapshot_date_currency_ref_key
            UNIQUE (snapshot_date, currency_ref);
    END IF;
END
$$;

COMMIT;
