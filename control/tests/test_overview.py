"""Schedule, backups, checkup and the database update, as the pages read them. Invented data."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from control import worker
from control.tests.conftest import MORNING, NOW
from core import migrate
from scheduler.loop import Scheduler
from scheduler.jobs import JOBS

UTC = timezone.utc


# ------------------------------------------------------------------------------- schedule

def test_every_job_is_listed_with_its_next_run_and_its_last(page):
    page.sql("INSERT INTO scheduler_state VALUES ('ingest', ?, ?, 'ok')",
             MORNING.isoformat(), (MORNING + timedelta(minutes=3)).isoformat())
    body = page.browser.get("/schedule").json()
    assert body["timezone"] == "UTC"
    jobs = {job["id"]: job for job in body["jobs"]}
    assert set(jobs) == set(JOBS)
    ingest = jobs["ingest"]
    assert ingest["cron"] == "0 7 * * *" and ingest["enabled"] and ingest["source"] == "default"
    assert ingest["label"] == "Daily update of the data" and ingest["setting"] == "SCHEDULE_INGEST"
    assert ingest["next_run"] == "2026-12-23T07:00:00+00:00"
    assert (ingest["last_run"], ingest["last_status"]) == (MORNING.isoformat(), "ok")
    assert jobs["report"]["last_run"] is None and jobs["report"]["last_known"] is True


def test_a_job_that_never_ran_says_never_and_not_today(page):
    """The scheduler stores when it first saw a job, with no status: it is not a run."""
    page.sql("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, NULL)", MORNING.isoformat())
    job = {j["id"]: j for j in page.browser.get("/schedule").json()["jobs"]}["ingest"]
    assert (job["last_run"], job["last_status"], job["last_known"]) == (None, None, True)


def test_an_empty_schedule_is_a_job_that_is_off(page, monkeypatch):
    monkeypatch.setenv("SCHEDULE_BACKUP", "")
    job = {j["id"]: j for j in page.browser.get("/schedule").json()["jobs"]}["backup"]
    assert job["cron"] == "" and job["enabled"] is False and job["next_run"] is None


def test_a_schedule_that_does_not_parse_is_reported_not_hidden(page, monkeypatch):
    monkeypatch.setenv("SCHEDULE_BACKUP", "every day")
    job = {j["id"]: j for j in page.browser.get("/schedule").json()["jobs"]}["backup"]
    assert job["invalid"] is True and job["enabled"] is False


def test_without_the_database_the_schedule_still_shows(page, monkeypatch):
    from control import connectors
    monkeypatch.setattr(connectors, "connect", lambda: (_ for _ in ()).throw(OSError("down")))
    body = page.browser.get("/schedule").json()
    assert all(job["last_known"] is False and job["cron"] for job in body["jobs"])


def test_changing_a_time_never_starts_a_job(page, monkeypatch, tmp_path):
    """Moving 07:00 to 12:00 at 13:00 must not call the banks within the minute."""
    from core import overrides
    for key in ("SCHEDULE_BACKUP", "SCHEDULE_GATE_PAYPAL", "SCHEDULE_GATE_CASH",
                "SCHEDULE_GATE_FX", "SCHEDULE_REPORT"):
        monkeypatch.setenv(key, "")
    # the daily update ran at 07:00; it is 13:00 now
    page.sql("INSERT INTO scheduler_state VALUES ('ingest', ?, ?, 'ok')",
             MORNING.isoformat(), MORNING.isoformat())
    now = NOW.replace(hour=13)
    page.browser.put({"set": {"SCHEDULE_INGEST": "0 12 * * *"}})
    overrides.apply()
    stamp = overrides.changed_at("SCHEDULE_INGEST")
    assert stamp is not None
    sched = Scheduler(connect=page.db, clock=lambda: now)
    conn = page.db()
    try:
        # the change is stamped by the wall clock; an occurrence before it never counts
        assert sched.due_jobs(conn, max(now, stamp) + timedelta(minutes=1), seed=False) == []
    finally:
        conn.close()


# --------------------------------------------------------------------------------- backups

def dump(folder, name, size=10, age=0):
    path = folder / name
    path.write_bytes(b"x" * size)


@pytest.fixture
def dumps(tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    folder.mkdir()
    monkeypatch.setenv("BACKUP_DIR", str(folder))
    return folder


def test_the_dumps_are_listed_newest_first_and_only_those(page, dumps, tmp_path):
    dump(dumps, "fintech-20261220-073000.dump", 300)
    dump(dumps, "fintech-20261221-073000.dump.gpg", 200)
    dump(dumps, "metabase-20261221-073000.dump", 50)
    dump(dumps, "notes.txt")
    dump(dumps, "fintech-20261221-073000.dump.bak")
    (dumps / "evil-20261222-073000.dump").symlink_to(tmp_path / "outside")
    body = page.browser.get("/backups").json()
    assert [(d["name"], d["database"], d["size"], d["encrypted"]) for d in body["dumps"]] == [
        ("metabase-20261221-073000.dump", "metabase", 50, False),
        ("fintech-20261221-073000.dump.gpg", "fintech", 200, True),
        ("fintech-20261220-073000.dump", "fintech", 300, False)]
    assert body["dumps"][0]["at"] == "2026-12-21T07:30:00+00:00" and body["total"] == 3
    assert body["retention_days"] == 14 and body["encrypted"] is False


def test_the_last_backup_run_says_whether_its_restore_test_passed(page, dumps):
    assert page.browser.get("/backups").json()["last_run"] is None
    page.run("backup", job="backup")          # a row of job_runs, status ok
    body = page.browser.get("/backups").json()
    assert body["last_run"]["status"] == "ok" and body["last_run"]["at"] == MORNING.isoformat()
    page.sql("INSERT INTO job_runs (job, started_at, finished_at, status, error) "
             "VALUES ('backup', ?, ?, 'failed', 'backup exit 1')",
             (MORNING + timedelta(days=1)).isoformat(), (MORNING + timedelta(days=1)).isoformat())
    assert page.browser.get("/backups").json()["last_run"]["status"] == "failed"
    assert "backup exit" not in page.browser.get("/backups").text      # the error text stays in the log


def test_encryption_is_what_the_newest_copies_are_not_what_the_setting_says(page, dumps, monkeypatch):
    monkeypatch.setenv("BACKUP_GPG_RECIPIENT", "invented-key-id")
    assert page.browser.get("/backups").json()["encrypted"] is None           # no copy yet
    dump(dumps, "fintech-20261220-073000.dump.gpg")
    dump(dumps, "metabase-20261220-073000.dump.gpg")
    assert page.browser.get("/backups").json()["encrypted"] is True
    dump(dumps, "fintech-20261221-073000.dump.gpg")
    dump(dumps, "metabase-20261221-073000.dump")            # the encryption stopped halfway
    body = page.browser.get("/backups")
    assert body.json()["encrypted"] is False and "invented-key-id" not in body.text


def test_a_missing_folder_is_an_empty_list(page, tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "nowhere"))
    assert page.browser.get("/backups").json()["dumps"] == []


# --------------------------------------------------------------- the database update

@pytest.fixture
def old_database(tmp_path, monkeypatch):
    """A database from before job_requests: 001 is applied, 002 would create the table."""
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "001-base.sql").write_text("CREATE TABLE base (a INTEGER);", encoding="utf-8")
    (folder / "002-control.sql").write_text("BEGIN;\nCREATE TABLE job_requests (id INTEGER);\nCOMMIT;", encoding="utf-8")
    (folder / "003-bad.sql").write_text("CREATE TABLE broken (;", encoding="utf-8")
    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE schema_migrations (filename TEXT PRIMARY KEY, applied_at TEXT)")
    conn.execute("INSERT INTO schema_migrations VALUES ('001-base.sql', 'x')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", folder)
    monkeypatch.setattr(worker, "migration_connection", lambda: sqlite3.connect(path))
    return path, folder


def tables(path):
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()


def test_migrate_works_without_job_requests(old_database):
    path, folder = old_database
    (folder / "003-bad.sql").unlink()
    assert "job_requests" not in tables(path)
    assert worker.migrate_database({}) == {"applied": ["002-control.sql"]}
    assert "job_requests" in tables(path)
    assert worker.migrate_database({}) == {"applied": []}


def test_migrate_through_the_page_without_job_requests(page, old_database):
    path, folder = old_database
    (folder / "003-bad.sql").unlink()
    page.sql("DROP TABLE job_requests")                 # the page's own database lacks it too
    answer = page.browser.post("/jobs/migrate", {})
    assert answer.status_code == 200 and answer.json() == {"applied": ["002-control.sql"]}


def test_migrate_refuses_while_a_job_holds_the_lock(old_database, monkeypatch):
    from core import joblock
    path, _ = old_database
    monkeypatch.setattr(joblock, "try_lock", lambda conn: False)
    with pytest.raises(worker.Refused) as refused:
        worker.migrate_database({})
    assert refused.value.code == "job_running"
    assert "job_requests" not in tables(path)             # nothing was applied


def test_migrate_takes_the_lock_and_gives_it_back(old_database, monkeypatch):
    from core import joblock
    calls = []
    monkeypatch.setattr(joblock, "try_lock", lambda conn: calls.append("lock") or True)
    monkeypatch.setattr(joblock, "unlock", lambda conn: calls.append("unlock"))
    path, folder = old_database
    (folder / "003-bad.sql").unlink()
    worker.migrate_database({})
    assert calls == ["lock", "unlock"]


def test_a_failing_migration_is_undone_and_its_text_stays_out(old_database):
    path, _ = old_database
    with pytest.raises(worker.Refused) as refused:
        worker.migrate_database({})
    assert refused.value.code == "migration_failed"
    assert "job_requests" in tables(path)                   # 002 stays applied; 003 left no trace
    assert "broken" not in tables(path)


def test_a_database_that_never_recorded_its_migrations_is_not_guessed_at(tmp_path, monkeypatch):
    path = tmp_path / "bare.sqlite"
    sqlite3.connect(path).close()
    monkeypatch.setattr(worker, "migration_connection", lambda: sqlite3.connect(path))
    with pytest.raises(worker.Refused) as refused:
        worker.migrate_database({})
    assert refused.value.code == "needs_baseline"


def test_the_page_says_what_each_refusal_means(page, monkeypatch):
    def refuse(code):
        def fail(given):
            raise worker.Refused(code)
        return fail
    for code, status in (("job_running", 409), ("needs_baseline", 409), ("migration_failed", 500)):
        monkeypatch.setitem(worker.TASKS, "migrate", refuse(code))
        answer = page.browser.post("/jobs/migrate", {})
        assert (answer.status_code, answer.json()["error"]) == (status, code)
        assert answer.json()["message"] and "{" not in answer.json()["message"]


# --------------------------------------------------------------------------------- status

def test_the_checkup_speaks_the_pages_words_and_holds_no_secret(page, monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "very-secret-db-password")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-invented-key")
    monkeypatch.setenv("AI_LLM_PROVIDER", "anthropic-api")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    from core import migrate as runner
    monkeypatch.setattr(runner, "connect", page.db)
    monkeypatch.setattr(worker, "migration_connection", page.db)
    answer = page.browser.get("/status")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["version"]
    checks = {c["id"]: c for c in body["checks"]}
    assert {"db.reachable", "db.migrations", "ai.provider", "control.password"} <= set(checks)
    ai = checks["ai.provider"]
    assert ai["status"] == "fail" and ai["title"] == "Writing assistant"
    assert ai["fix"] == "In AI, choose a service that is set up, or choose None."
    assert "very-secret-db-password" not in answer.text
    for check in body["checks"]:
        assert check["title"] and "{" not in check["title"] + check["fix"]
        assert check["status"] == "pass" or check["fix"]
        assert "docker compose run" not in check["fix"]      # the terminal is not the page's word


def test_the_checkup_lists_the_updates_that_wait(page, monkeypatch, old_database):
    path, folder = old_database
    (folder / "003-bad.sql").unlink()
    from core import migrate as runner
    monkeypatch.setattr(runner, "connect", lambda: sqlite3.connect(path))
    body = page.browser.get("/status").json()
    assert body["pending"] == ["002-control.sql"]
    db = {c["id"]: c for c in body["checks"]}["db.migrations"]
    assert db["status"] == "fail" and "Update the database" in db["fix"]
