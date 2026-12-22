-- Rollback of migration 015 (scheduler state). Drops the scheduler's run times and heartbeat.
-- No other table changes. Also forget the migration, so `cli migrate` would apply it again.
BEGIN;
DROP TABLE IF EXISTS scheduler_state;
DELETE FROM schema_migrations WHERE filename = '015-scheduler.sql';
COMMIT;
