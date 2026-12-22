-- 008 — `trades`: una riga per RIGA di IBKR (chiave `transaction_id`), non per tradeID.
--
-- PERCHÉ. IBKR a volte ANNULLA e RI-REGISTRA un'esecuzione. Nell'export la stessa
-- operazione compare tre volte: l'originale (commissione −2), la cancellazione
-- (`TradeCancel`, tradeID VUOTO, segni opposti, restituisce SOLO il controvalore) e la
-- ri-registrazione (STESSO tradeID, commissione 0). Con `UNIQUE (trade_id)` si poteva
-- tenerne una sola: restava la ri-registrazione e i −2 € addebitati sparivano.
-- La chiave giusta è `transactionID`: unica per riga, presente anche sulla
-- cancellazione. Le tre righe, sommate coi segni di IBKR, danno esattamente ciò che è successo
-- (1 quota, 1 controvalore, 2 € di commissione).
-- `trade_id` resta l'identificatore dell'OPERAZIONE (sulla cancellazione = origTradeID):
-- chi aggrega per operazione somma per `trade_id`.
--
-- IDEMPOTENTE e SICURA SUI DATI ESISTENTI (le righe gia' scritte):
--   * ADD COLUMN IF NOT EXISTS, DROP CONSTRAINT IF EXISTS, CREATE INDEX IF NOT EXISTS;
--   * NESSUNA riga cancellata né modificata qui. Le righe esistenti restano con
--     transaction_id NULL («legacy»): un indice UNIQUE ammette più NULL, quindi non
--     collidono. Il primo import col codice nuovo le SOSTITUISCE, nella stessa
--     transazione, con le righe chiave-transactionID della stessa operazione
--     (connectors/ibkr/db.py → _replace_legacy_trades). Controllo post-deploy:
--       SELECT COUNT(*) FROM trades WHERE transaction_id IS NULL;   -- atteso 0
--
-- ⚠️ ORDINE DI DEPLOY: questa migrazione e il codice nuovo vanno insieme. Il codice
-- VECCHIO fa `ON CONFLICT (trade_id)`, che senza il vincolo UNIQUE su trade_id
-- fallisce (errore pulito, nessuna scrittura parziale). Non lasciare passare un
-- ingest notturno fra migrazione e aggiornamento dell'immagine.

ALTER TABLE trades ADD COLUMN IF NOT EXISTS transaction_id TEXT;    -- da transactionID
ALTER TABLE trades ADD COLUMN IF NOT EXISTS transaction_type TEXT;  -- ExchTrade | TradeCancel | ...

-- Il vecchio vincolo: nome di default di Postgres per `UNIQUE (trade_id)` in 006.
ALTER TABLE trades DROP CONSTRAINT IF EXISTS trades_trade_id_key;

-- La nuova chiave d'idempotenza (ON CONFLICT (transaction_id) la usa).
CREATE UNIQUE INDEX IF NOT EXISTS uq_trades_transaction_id ON trades (transaction_id);

-- trade_id non è più unico ma resta la chiave di aggregazione per operazione.
CREATE INDEX IF NOT EXISTS idx_trades_trade_id ON trades (trade_id);
