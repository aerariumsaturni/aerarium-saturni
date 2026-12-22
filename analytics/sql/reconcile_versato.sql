-- Quadratura versato netto vs NAV.
-- Logica sensibile al periodo (period-aware): il guadagno di un periodo [t0,t1] è
--   guadagno = NAV(t1) - NAV(t0) - versamenti_netti_nel_periodo
-- dove versamenti_netti = SUM(amount_base) dei depositi/prelievi con t0 < date <= t1.
-- Registro nativo-prima: una sola serie NAV (currency_ref = 'EUR') e solo righe con
-- base_currency = 'EUR', cosi' NAV e versato restano nella stessa valuta.
--
-- NB: se la Flex Query è "Year to Date", i movimenti coprono solo l'anno corrente:
-- la quadratura è quindi sul periodo coperto dagli snapshot NAV, NON all-time.
-- Per la quadratura all-time servono i versamenti since-inception (backfill multi-call).
--
-- Confronto finale: `guadagno_periodo_implicito` va confrontato col guadagno/performance
-- del MEDESIMO periodo riportato da IBKR (a mercato fermo, per un numero stabile).

WITH bounds AS (
    SELECT
        (SELECT snapshot_date FROM net_worth_snapshots WHERE currency_ref = 'EUR' ORDER BY snapshot_date ASC  LIMIT 1) AS t0,
        (SELECT snapshot_date FROM net_worth_snapshots WHERE currency_ref = 'EUR' ORDER BY snapshot_date DESC LIMIT 1) AS t1,
        (SELECT net_worth     FROM net_worth_snapshots WHERE currency_ref = 'EUR' ORDER BY snapshot_date ASC  LIMIT 1) AS nav_t0,
        (SELECT net_worth     FROM net_worth_snapshots WHERE currency_ref = 'EUR' ORDER BY snapshot_date DESC LIMIT 1) AS nav_t1
)
SELECT
    b.t0 AS data_inizio,
    b.t1 AS data_fine,
    b.nav_t0 AS nav_inizio,
    b.nav_t1 AS nav_fine,
    COALESCE((
        SELECT SUM(t.amount_base) FROM transactions t
        WHERE t.category IN ('deposit','withdrawal') AND t.base_currency = 'EUR'
          AND t.date > b.t0 AND t.date <= b.t1
    ), 0) AS versato_netto_periodo,
    (b.nav_t1 - b.nav_t0) - COALESCE((
        SELECT SUM(t.amount_base) FROM transactions t
        WHERE t.category IN ('deposit','withdrawal') AND t.base_currency = 'EUR'
          AND t.date > b.t0 AND t.date <= b.t1
    ), 0) AS guadagno_periodo_implicito
FROM bounds b;
