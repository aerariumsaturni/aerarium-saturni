-- 011 — Categorie dei movimenti a tre livelli: manuale > regola > ai.
-- Riferimenti: analytics/categorie.py
-- (precedenza UNICA), analytics/regole_categorie.py (motore regole + correzione manuale).
--
-- COSA AGGIUNGE (solo colonne nullable e una tabella nuova: ADDITIVA)
--   * category_rules: regole deterministiche (campo + tipo di confronto + pattern -> categoria),
--     origine 'seed' (definite nel codice, sincronizzate a ogni run) o 'manuale' (nate da una
--     correzione dell'utente), con flag `active`.
--   * transactions.category_rule / _rule_id / _rule_at: l'esito delle regole per riga.
--   * transactions.category_manual / _manual_at: la correzione manuale per riga.
--   La fonte AI resta category_ai / category_ai_at (migr. 005): le righe gia' categorizzate
--   dall'AI hanno quindi fonte «ai» SENZA alcuna riscrittura (la fonte e' derivata dalla
--   colonna valorizzata, in un solo punto: analytics/categorie.PRECEDENZA).
--
-- NESSUNA RIGA ESISTENTE RISCRITTA: ADD COLUMN nullable senza default = solo metadati.
-- IDEMPOTENTE: IF NOT EXISTS ovunque. Una sola transazione.
-- ORDINE DI DEPLOY: questa migrazione PRIMA delle immagini nuove (il codice nuovo legge le
-- colonne se ci sono, ma il passo `categorie` dell'ingest e l'endpoint di correzione le
-- scrivono). Il codice VECCHIO ignora le colonne nuove: migrare prima e' innocuo.
-- ROLLBACK: db/migrations/rollback/011-categorie-tre-livelli-rollback.sql

BEGIN;

CREATE TABLE IF NOT EXISTS category_rules (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    field       TEXT NOT NULL CHECK (field IN ('counterparty', 'description', 'testo', 'category_tech')),
    match       TEXT NOT NULL CHECK (match IN ('regex', 'uguale')),
    pattern     TEXT NOT NULL,
    category    TEXT NOT NULL,             -- validata contro analytics/categorie.CATEGORIE dal motore
    direction   TEXT NOT NULL DEFAULT 'tutte' CHECK (direction IN ('uscita', 'entrata', 'tutte')),
    origin      TEXT NOT NULL CHECK (origin IN ('seed', 'manuale')),
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (origin, field, match, pattern, direction)
);

ALTER TABLE transactions ADD COLUMN IF NOT EXISTS category_rule      TEXT;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS category_rule_id   BIGINT
    REFERENCES category_rules (id) ON DELETE SET NULL;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS category_rule_at   TIMESTAMPTZ;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS category_manual    TEXT;
ALTER TABLE transactions ADD COLUMN IF NOT EXISTS category_manual_at TIMESTAMPTZ;

COMMIT;
