-- 014 — Monitor state: incidents, job and provider runs, manual uploads, reports sent, heartbeat.
-- References: core/state.py (readers), core/jobs.py (job, provider and upload writers), monitor/ (incidents).
--
-- WHAT IT ADDS (new tables only: ADDITIVE)
--   * incidents: what the monitor found broken, with its hysteresis counter and the time each
--     transition was notified (one open row per key, partial unique index).
--   * job_runs / provider_runs: every scheduled job run and, for the ingest, every provider's
--     outcome. Replaces reading systemd unit state, so it works on any host.
--   * manual_uploads: uploads of manual sources (phone upload or inbox), rejections included.
--   * reports_sent: each monthly report delivered; drives the one-time "updated" resend.
--   * monitor_heartbeat: one row, when the monitor last completed a cycle.
--
-- NO EXISTING ROW TOUCHED. IDEMPOTENT: IF NOT EXISTS everywhere. One transaction.
-- DEPLOY ORDER: this migration BEFORE the new images (jobs, report, api and the monitor write
-- these tables). Old code ignores them; new readers tolerate their absence.
-- ROLLBACK: db/migrations/rollback/014-monitor-rollback.sql

BEGIN;

-- incidents: one row per incident; closed_at NULL = still open (one open row per key).
CREATE TABLE IF NOT EXISTS incidents (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key                TEXT NOT NULL,             -- stable id, e.g. ingest:ibkr, stale:ecb
    title              TEXT NOT NULL,             -- translated and redacted
    detail             TEXT,                      -- translated and redacted
    fix_steps          TEXT,                      -- rendered fix, translated and redacted
    alert_type         TEXT NOT NULL DEFAULT 'source_broken',  -- registered alert type id
    opened_at          TIMESTAMPTZ NOT NULL,
    closed_at          TIMESTAMPTZ,
    notified_open_at   TIMESTAMPTZ,               -- set only after a channel received it
    notified_close_at  TIMESTAMPTZ,
    last_seen_at       TIMESTAMPTZ NOT NULL,
    misses             INTEGER NOT NULL DEFAULT 0 CHECK (misses >= 0)  -- clean cycles in a row
);
CREATE UNIQUE INDEX IF NOT EXISTS incidents_one_open_per_key ON incidents (key) WHERE closed_at IS NULL;

-- job_runs: one row per run of a scheduled job (ingest, backup, report, gates...).
CREATE TABLE IF NOT EXISTS job_runs (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job          TEXT NOT NULL,
    started_at   TIMESTAMPTZ NOT NULL,
    finished_at  TIMESTAMPTZ,
    status       TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
    error        TEXT                             -- redacted
);
CREATE INDEX IF NOT EXISTS job_runs_job_started_idx ON job_runs (job, started_at);

-- provider_runs: one row per provider (or pipeline step) of an ingest run.
-- 'partial' = the provider ran and exited 0 but skipped part of its work (e.g. some bank accounts).
CREATE TABLE IF NOT EXISTS provider_runs (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_run_id   BIGINT NOT NULL REFERENCES job_runs (id),
    provider_id  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('ok', 'failed', 'skipped', 'disabled', 'partial')),
    exit_code    INTEGER,
    error        TEXT                             -- redacted
);
CREATE INDEX IF NOT EXISTS provider_runs_job_run_idx ON provider_runs (job_run_id);

-- manual_uploads: every upload of a manual source, accepted or rejected.
CREATE TABLE IF NOT EXISTS manual_uploads (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider_id    TEXT NOT NULL,
    received_at    TIMESTAMPTZ NOT NULL,
    origin         TEXT NOT NULL CHECK (origin IN ('upload', 'inbox')),
    status         TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')),
    http_status    INTEGER,
    message        TEXT,                          -- redacted
    rows           INTEGER,
    new_rows       INTEGER,
    last_movement  DATE
);
CREATE INDEX IF NOT EXISTS manual_uploads_provider_received_idx ON manual_uploads (provider_id, received_at);

-- reports_sent: every monthly report delivered (normal, or the updated resend).
CREATE TABLE IF NOT EXISTS reports_sent (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    month              TEXT NOT NULL,             -- YYYY-MM
    sent_at            TIMESTAMPTZ NOT NULL,
    version            TEXT NOT NULL CHECK (version IN ('normal', 'updated')),
    manual_incomplete  TEXT NOT NULL DEFAULT '[]',  -- JSON list of flagged provider ids
    open_incidents     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS reports_sent_month_idx ON reports_sent (month);

-- monitor_heartbeat: a single row, the end of the last monitor cycle.
CREATE TABLE IF NOT EXISTS monitor_heartbeat (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    last_run_at  TIMESTAMPTZ NOT NULL
);

COMMIT;
