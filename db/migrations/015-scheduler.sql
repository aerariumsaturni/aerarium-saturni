-- 015 — Scheduler state: when each scheduled job last ran, plus the scheduler's own heartbeat.
-- References: core/migrate.py (the runner that applies this file).
--
-- WHAT IT ADDS (new table only: ADDITIVE)
--   * scheduler_state: one row per job name, with its last start, last finish and last status.
--     The row job='__scheduler__' is the scheduler's heartbeat.
--
-- NO EXISTING ROW TOUCHED. IDEMPOTENT: IF NOT EXISTS everywhere. One transaction.
-- ROLLBACK: db/migrations/rollback/015-scheduler-rollback.sql

BEGIN;

CREATE TABLE IF NOT EXISTS scheduler_state (
    job               TEXT PRIMARY KEY,           -- job name; '__scheduler__' = the heartbeat
    last_started_at   TIMESTAMPTZ,
    last_finished_at  TIMESTAMPTZ,
    last_status       TEXT CHECK (last_status IN ('running', 'ok', 'failed'))
);

COMMIT;
