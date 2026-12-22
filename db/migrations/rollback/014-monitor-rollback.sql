-- Rollback of migration 014 (monitor state tables). Drops the monitor's history: incidents,
-- job and provider runs, manual uploads, reports sent and the heartbeat. No other table changes.
BEGIN;
DROP TABLE IF EXISTS provider_runs;
DROP TABLE IF EXISTS job_runs;
DROP TABLE IF EXISTS incidents;
DROP TABLE IF EXISTS manual_uploads;
DROP TABLE IF EXISTS reports_sent;
DROP TABLE IF EXISTS monitor_heartbeat;
COMMIT;
