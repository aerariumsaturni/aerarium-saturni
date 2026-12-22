-- 016 — Job requests (asked from the settings page, run by the scheduler) and the log of bank accesses.
-- References: core/migrate.py (the runner that applies this file).
--
-- WHAT IT ADDS (new tables and indexes only: ADDITIVE)
--   * job_requests: one row per run asked from outside the schedule. The control service inserts a
--     `queued` row, the scheduler runs it and writes the outcome. A partial unique index keeps two
--     identical requests from being queued or running at once, whoever inserts them.
--   * bank_accesses: one row per attempt to reach a bank, written before the call.
--
-- NO EXISTING ROW TOUCHED. IDEMPOTENT: IF NOT EXISTS everywhere. One transaction.
-- ROLLBACK: db/migrations/rollback/016-control-rollback.sql

BEGIN;

CREATE TABLE IF NOT EXISTS job_requests (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job           TEXT NOT NULL,                       -- a name of scheduler/requests.py
    params        JSONB NOT NULL DEFAULT '{}',
    requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at    TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'ok', 'partial', 'failed', 'refused')),
    detail        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS job_requests_open_uniq
    ON job_requests (job, params) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS job_requests_status_idx ON job_requests (status, id);

CREATE TABLE IF NOT EXISTS bank_accesses (
    id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    bank  TEXT NOT NULL,
    at    TIMESTAMPTZ NOT NULL,
    kind  TEXT CHECK (kind IN ('ingest', 'retry', 'consent', 'manual'))
);
CREATE INDEX IF NOT EXISTS bank_accesses_bank_at_idx ON bank_accesses (bank, at);

COMMIT;
