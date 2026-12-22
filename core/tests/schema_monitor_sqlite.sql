-- SQLite twin of db/migrations/014-monitor.sql for tests: same tables, same columns in the
-- same order, same CHECK constraints (core/tests/test_schema_monitor.py keeps them aligned).
-- Timestamps and dates are ISO-8601 TEXT.

-- incidents: one row per incident; closed_at NULL = still open (one open row per key).
CREATE TABLE IF NOT EXISTS incidents (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    key                TEXT NOT NULL,             -- stable id, e.g. ingest:ibkr, stale:ecb
    title              TEXT NOT NULL,             -- translated and redacted
    detail             TEXT,                      -- translated and redacted
    fix_steps          TEXT,                      -- rendered fix, translated and redacted
    alert_type         TEXT NOT NULL DEFAULT 'source_broken',  -- registered alert type id
    opened_at          TEXT NOT NULL,
    closed_at          TEXT,
    notified_open_at   TEXT,               -- set only after a channel received it
    notified_close_at  TEXT,
    last_seen_at       TEXT NOT NULL,
    misses             INTEGER NOT NULL DEFAULT 0 CHECK (misses >= 0)  -- clean cycles in a row
);
CREATE UNIQUE INDEX IF NOT EXISTS incidents_one_open_per_key ON incidents (key) WHERE closed_at IS NULL;

-- job_runs: one row per run of a scheduled job (ingest, backup, report, gates...).
CREATE TABLE IF NOT EXISTS job_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job          TEXT NOT NULL,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    status       TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
    error        TEXT                             -- redacted
);
CREATE INDEX IF NOT EXISTS job_runs_job_started_idx ON job_runs (job, started_at);

-- provider_runs: one row per provider (or pipeline step) of an ingest run.
-- 'partial' = the provider ran and exited 0 but skipped part of its work (e.g. some bank accounts).
CREATE TABLE IF NOT EXISTS provider_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_run_id   INTEGER NOT NULL REFERENCES job_runs (id),
    provider_id  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('ok', 'failed', 'skipped', 'disabled', 'partial')),
    exit_code    INTEGER,
    error        TEXT                             -- redacted
);
CREATE INDEX IF NOT EXISTS provider_runs_job_run_idx ON provider_runs (job_run_id);

-- manual_uploads: every upload of a manual source, accepted or rejected.
CREATE TABLE IF NOT EXISTS manual_uploads (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id    TEXT NOT NULL,
    received_at    TEXT NOT NULL,
    origin         TEXT NOT NULL CHECK (origin IN ('upload', 'inbox')),
    status         TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')),
    http_status    INTEGER,
    message        TEXT,                          -- redacted
    rows           INTEGER,
    new_rows       INTEGER,
    last_movement  TEXT
);
CREATE INDEX IF NOT EXISTS manual_uploads_provider_received_idx ON manual_uploads (provider_id, received_at);

-- reports_sent: every monthly report delivered (normal, or the updated resend).
CREATE TABLE IF NOT EXISTS reports_sent (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    month              TEXT NOT NULL,             -- YYYY-MM
    sent_at            TEXT NOT NULL,
    version            TEXT NOT NULL CHECK (version IN ('normal', 'updated')),
    manual_incomplete  TEXT NOT NULL DEFAULT '[]',  -- JSON list of flagged provider ids
    open_incidents     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS reports_sent_month_idx ON reports_sent (month);

-- monitor_heartbeat: a single row, the end of the last monitor cycle.
CREATE TABLE IF NOT EXISTS monitor_heartbeat (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    last_run_at  TEXT NOT NULL
);

-- scheduler_state (015)
CREATE TABLE IF NOT EXISTS scheduler_state (
    job               TEXT PRIMARY KEY,
    last_started_at   TEXT,
    last_finished_at  TEXT,
    last_status       TEXT CHECK (last_status IN ('running', 'ok', 'failed'))
);

-- job_requests (016). JSON is text here; the partial unique index is the same as on Postgres.
CREATE TABLE IF NOT EXISTS job_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    job           TEXT NOT NULL,
    params        TEXT NOT NULL DEFAULT '{}',
    requested_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')),
    started_at    TEXT,
    finished_at   TEXT,
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'ok', 'partial', 'failed', 'refused')),
    detail        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS job_requests_open_uniq
    ON job_requests (job, params) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS job_requests_status_idx ON job_requests (status, id);

-- bank_accesses (016)
CREATE TABLE IF NOT EXISTS bank_accesses (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    bank  TEXT NOT NULL,
    at    TEXT NOT NULL,
    kind  TEXT CHECK (kind IN ('ingest', 'retry', 'consent', 'manual'))
);
CREATE INDEX IF NOT EXISTS bank_accesses_bank_at_idx ON bank_accesses (bank, at);
