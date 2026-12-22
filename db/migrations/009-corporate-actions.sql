-- 009 — `corporate_actions`: azioni societarie IBKR (sezione <CorporateActions> del Flex).
--
-- PERCHÉ. Un raggruppamento di azioni (esempio: ACME, 1:30) è registrato da IBKR NON fra le
-- operazioni ma come azione societaria: due righe `type="RS"` dello stesso `actionID`,
-- il titolo vecchio che esce (ACME.OLD −400) e il nuovo che entra (ACME +13,3333, conid e
-- ISIN nuovi). Senza questa tabella, sommando `trades` si ottengono 399,6667 azioni invece
-- delle 13 effettive. La Flex Query deve esportare la sezione.
--
-- PERCHÉ UNA TABELLA A SÉ e non righe in `trades`: un'azione societaria non ha
-- commissione né controvalore, e `/api/costi` e il cancello di cassa contano operazioni
-- e volumi per `trade_id`. Metterle in `trades` avrebbe obbligato a filtrarle in ogni
-- consumatore. Le quantità si ricostruiscono PER CONID (il simbolo cambia):
--   SELECT conid, SUM(q) FROM (SELECT conid, quantity q FROM trades
--                              UNION ALL SELECT conid, quantity FROM corporate_actions) x
--   GROUP BY conid;
--
-- IDEMPOTENTE: CREATE ... IF NOT EXISTS; nessuna tabella esistente toccata. Può girare
-- prima del codice nuovo senza effetti (il codice vecchio ignora la tabella).

CREATE TABLE IF NOT EXISTS corporate_actions (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id        BIGINT REFERENCES accounts (id),
    transaction_id    TEXT NOT NULL,        -- riga IBKR (transactionID): chiave d'idempotenza
    action_id         TEXT,                 -- actionID: lega le righe della stessa azione
    action_type       TEXT NOT NULL,        -- type IBKR: RS (raggruppamento), FS (frazionamento), ...
    report_date       DATE NOT NULL,        -- reportDate: data contabile (confine)
    action_date       DATE,                 -- da dateTime (data dell'evento)
    symbol            TEXT NOT NULL,
    conid             TEXT,                 -- la chiave per ricostruire le quantità
    isin              TEXT,
    asset_category    TEXT,
    sub_category      TEXT,
    currency          TEXT NOT NULL,
    quantity          NUMERIC(20, 8),       -- con segno: − esce, + entra
    amount            NUMERIC(20, 8),
    proceeds          NUMERIC(20, 8),
    value             NUMERIC(20, 8),
    fx_rate           NUMERIC(20, 8),       -- fxRateToBase
    level_of_detail   TEXT,
    description       TEXT,
    imported_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_corporate_actions_transaction_id
    ON corporate_actions (transaction_id);
CREATE INDEX IF NOT EXISTS idx_corporate_actions_conid ON corporate_actions (conid);
