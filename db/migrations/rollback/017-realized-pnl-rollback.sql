-- Rollback of migration 017 (realized gains). Drops both tables with their rows: they hold only
-- what IBKR can send again. No other table changes. Also forget the migration, so `cli migrate`
-- would apply it again.
BEGIN;
DROP TABLE IF EXISTS realized_pnl;
DROP TABLE IF EXISTS realized_coverage;
DELETE FROM schema_migrations WHERE filename = '017-realized-pnl.sql';
COMMIT;
