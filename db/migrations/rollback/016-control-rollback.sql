-- Rollback of migration 016 (job requests, bank accesses). Drops both tables with their rows.
-- No other table changes. Also forget the migration, so `cli migrate` would apply it again.
BEGIN;
DROP TABLE IF EXISTS job_requests;
DROP TABLE IF EXISTS bank_accesses;
DELETE FROM schema_migrations WHERE filename = '016-control.sql';
COMMIT;
