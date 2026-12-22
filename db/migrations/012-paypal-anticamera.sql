-- 012 — PayPal: anticamera dei movimenti, apertura del cancello, data dell'ultimo fetch per conto.
-- Riferimenti: connectors/enablebanking/db.py (scrittura), connectors/enablebanking/paypal.py (passo `paypal`
-- dell'ingest + CLI `marca`), analytics/paypal_abbinamento.py (abbinamento puro),
-- analytics/check_gate_paypal.py (cancello).
--
-- COSA AGGIUNGE (solo tabelle nuove e una colonna nullable: ADDITIVA)
--   * paypal_movimenti: un movimento PayPal BOOK per riga, in attesa di sapere se ha toccato il
--     saldo PayPal (`saldo` -> promosso in transactions) o se e' un acquisto pagato con carta
--     (`carta` -> resta qui, la riga bancaria gemella e' la fonte di verita').
--     stato/gemella_tx_id/promossa_tx_id, una volta definitivi, non si toccano piu' (idempotenza):
--     l'upsert del connettore aggiorna solo i campi nativi.
--   * paypal_apertura: la rettifica d'apertura del cancello, per valuta, calcolata UNA volta.
--   * accounts.ultimo_fetch: giorno dell'ultimo fetch riuscito del conto (connettore EB). Serve
--     alla guardia di maturazione: la data dei saldi Revolut e' quella dell'ultimo
--     movimento, non del fetch, quindi non dice se la banca e'
--     aggiornata.
--
-- NESSUNA RIGA ESISTENTE RISCRITTA. IDEMPOTENTE: IF NOT EXISTS ovunque. Una sola transazione.
-- ORDINE DI DEPLOY: questa migrazione PRIMA delle immagini nuove (il connettore EB nuovo scrive
-- accounts.ultimo_fetch e paypal_movimenti). Il codice VECCHIO ignora tabelle e colonna nuove.
-- ROLLBACK: db/migrations/rollback/012-paypal-anticamera-rollback.sql

BEGIN;

CREATE TABLE IF NOT EXISTS paypal_movimenti (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    raw_ref             TEXT NOT NULL UNIQUE,     -- "eb:" + entry_reference (come transactions)
    account_id          BIGINT NOT NULL REFERENCES accounts (id),  -- sottoconto della valuta
    date                DATE NOT NULL,            -- transaction_date (PayPal non da' altre date)
    amount              NUMERIC(20, 4) NOT NULL,  -- con segno: DBIT < 0, CRDT > 0
    currency            TEXT NOT NULL,
    counterparty        TEXT,                     -- creditor.name (uscite) / debtor.name (entrate)
    description         TEXT,
    bank_transaction_code TEXT,                   -- es. PAYMENT/PAYMENT, PAYMENT/REFUND
    stato               TEXT NOT NULL DEFAULT 'in_attesa'
                        CHECK (stato IN ('in_attesa', 'carta', 'saldo')),
    gemella_tx_id       BIGINT REFERENCES transactions (id),   -- riga bancaria gemella (carta)
    metodo              TEXT CHECK (metodo IN ('esatto', 'cambio', 'manuale')),
    promossa_tx_id      BIGINT REFERENCES transactions (id),   -- riga creata in transactions (saldo)
    valutata_il         TIMESTAMPTZ,              -- quando lo stato e' diventato definitivo
    segnalazione        TEXT CHECK (segnalazione IN ('ambigua', 'gemella_tardiva')),
    segnalazione_tx_id  BIGINT,                   -- la gemella tardiva (informativo, nessuna FK)
    imported_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS paypal_movimenti_stato_idx ON paypal_movimenti (stato);

CREATE TABLE IF NOT EXISTS paypal_apertura (
    valuta        TEXT PRIMARY KEY,
    d0            DATE NOT NULL,                  -- primo saldo registrato del sottoconto
    saldo_d0      NUMERIC(20, 4) NOT NULL,        -- saldo PayPal dichiarato a d0 (congelato)
    importo       NUMERIC(20, 4) NOT NULL,        -- apertura alla prima esecuzione del cancello
    calcolata_il  TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE accounts ADD COLUMN IF NOT EXISTS ultimo_fetch DATE;

COMMIT;
