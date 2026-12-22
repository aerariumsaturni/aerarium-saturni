-- Schema SQLite STAND-IN per i test del connettore benchmark.
-- Replica la STESSA chiave di db/migrations/004-benchmark-prices.sql:
--   benchmark_prices PRIMARY KEY(symbol, date). Ciò che si verifica qui è la
--   logica di upsert/idempotenza. La verifica su Postgres REALE è il run reale.

CREATE TABLE benchmark_prices (
    symbol      TEXT NOT NULL,
    date        TEXT NOT NULL,
    close       NUMERIC NOT NULL,
    currency    TEXT NOT NULL,
    source      TEXT NOT NULL,
    imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (symbol, date)
);
