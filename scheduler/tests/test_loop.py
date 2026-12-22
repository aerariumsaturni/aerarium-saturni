"""`due()` and the scheduler loop: state before the spawn, one run per occurrence, one job at a
time, one catch-up run after an outage, database errors, heartbeat. Everything is injected."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest

from scheduler import loop
from scheduler.cron import parse
from scheduler.loop import Scheduler, due

UTC = timezone.utc
DAILY7 = parse("0 7 * * *")


def at(d, h, m=0):
    return datetime(2026, 12, d, h, m, tzinfo=UTC)


# ------------------------------------------------------------------------------------ due()

def test_due_is_false_without_a_state_row():
    assert due(at(21, 12), None, DAILY7) is False


def test_due_when_an_occurrence_passed_since_the_last_start():
    assert due(at(21, 7, 1), at(20, 7, 0), DAILY7) is True


def test_not_due_when_the_last_start_is_after_the_latest_occurrence():
    assert due(at(21, 12), at(21, 7, 0), DAILY7) is False
    assert due(at(21, 12), at(21, 7, 30), DAILY7) is False


def test_not_due_before_the_first_occurrence_after_the_last_start():
    assert due(at(21, 6, 59), at(20, 7, 5), DAILY7) is False


def test_a_three_day_outage_is_due_once_not_three_times():
    last = at(18, 7, 0)
    assert due(at(21, 12), last, DAILY7) is True
    # after that single run (started now), nothing else is owed
    assert due(at(21, 12, 1), at(21, 12, 0), DAILY7) is False


def test_due_is_false_when_the_cron_has_no_occurrence():
    assert due(at(21, 12), at(1, 0), parse("0 0 31 2 *")) is False


# --------------------------------------------------------------------------- the loop itself

def make(db, clock, spawner, **kw):
    return Scheduler(connect=lambda: db, clock=clock, spawn=spawner, sleep=lambda s: None,
                     close_connection=False, **kw)


def state(db, job):
    row = db.execute("SELECT last_started_at, last_finished_at, last_status "
                     "FROM scheduler_state WHERE job = ?", (job,)).fetchone()
    return row


def test_first_sight_of_a_job_runs_nothing_and_waits_for_the_next_occurrence(
        db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    assert sched.tick() == []              # 06:00, no state row: not due, row is seeded
    assert state(db, "ingest")[2] is None  # a seed is not a run
    clock.now = at(21, 6, 59)
    assert sched.tick() == []
    clock.now = at(21, 7, 0)
    assert sched.tick() == ["ingest"]
    assert spawner.names == ["ingest"]


def test_state_is_running_before_the_spawn_and_ok_after(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 2)
    seen = {}
    spawner.during = lambda name: seen.update(row=state(db, name))
    sched.tick()
    assert seen["row"][2] == "running" and seen["row"][1] is None
    assert seen["row"][0] == at(21, 7, 2).isoformat()
    final = state(db, "ingest")
    assert final[2] == "ok" and final[1] is not None


def test_the_running_row_is_committed_before_the_spawn(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 2)
    flags = {}
    spawner.during = lambda name: flags.update(open_tx=db.in_transaction)
    sched.tick()
    assert flags["open_tx"] is False


def test_a_failing_exit_code_is_recorded_as_failed(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    spawner.codes["ingest"] = 3
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 5)
    sched.tick()
    assert state(db, "ingest")[2] == "failed"


def test_a_failed_job_is_not_retried_for_the_same_occurrence(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    spawner.codes["ingest"] = 1
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 5)
    sched.tick()
    for _ in range(30):
        clock.advance(minutes=1)
        sched.tick()
    assert spawner.names == ["ingest"]


def test_a_job_never_runs_twice_for_one_occurrence(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 0)
    for _ in range(200):
        sched.tick()
        clock.advance(minutes=1)
    assert spawner.names == ["ingest"]


def test_a_new_scheduler_does_not_rerun_what_the_previous_one_started(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    make(db, clock, spawner).tick()
    clock.now = at(21, 7, 0)
    make(db, clock, spawner).tick()
    clock.advance(minutes=3)
    make(db, clock, spawner).tick()  # restart (e.g. the container) right after the run
    assert spawner.names == ["ingest"]


def test_a_job_left_running_by_a_crash_is_not_rerun_and_is_closed_on_start(
        db, clock, spawner, only, caplog):
    only(SCHEDULE_INGEST="0 7 * * *")
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (at(21, 7, 0).isoformat(),))
    clock.now = at(21, 9, 0)
    sched = make(db, clock, spawner)
    with caplog.at_level(logging.WARNING):
        sched.recover()
    assert sched.tick() == [] and spawner.names == []
    assert state(db, "ingest")[2] == "failed"
    assert "ingest" in caplog.text


def test_one_job_at_a_time_in_due_order(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *", SCHEDULE_BACKUP="30 7 * * *",
         SCHEDULE_GATE_PAYPAL="45 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    active = []
    overlap = []

    def during(name):
        active.append(name)
        overlap.append(sum(1 for r in db.execute(
            "SELECT 1 FROM scheduler_state WHERE last_status = 'running'")))
        active.pop()

    spawner.during = during
    spawner.runtimes = {"ingest": timedelta(minutes=50)}  # still running past the next two
    clock.now = at(21, 7, 0)
    assert sched.tick() == ["ingest"]                       # 07:00 -> 07:50: only ingest was due
    assert sched.tick() == ["backup", "gate-paypal"]        # both owed now, in occurrence order
    assert overlap == [1, 1, 1]


def test_a_three_day_outage_gives_exactly_one_run(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    clock.now = at(17, 8, 0)
    sched.tick()                       # first sight on the 17th, after that day's 07:00
    clock.now = at(18, 7, 30)
    sched.tick()                       # runs the 18th
    assert spawner.names == ["ingest"]
    clock.now = at(21, 9, 0)           # the scheduler was down for 3 days (19, 20, 21 missed)
    sched.tick()
    sched.tick()
    clock.advance(hours=3)
    sched.tick()
    assert spawner.names == ["ingest", "ingest"]
    clock.now = at(22, 7, 0)           # and the schedule goes on normally
    sched.tick()
    assert spawner.names == ["ingest", "ingest", "ingest"]


def test_a_database_error_spawns_nothing_and_is_logged(db, clock, spawner, only, caplog):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 30)
    db.execute("DROP TABLE scheduler_state")
    with caplog.at_level(logging.ERROR):
        assert sched.tick() == []
    assert spawner.calls == []
    assert "no such table" in caplog.text.lower()


def test_an_unreachable_database_spawns_nothing(clock, spawner, only, caplog):
    only(SCHEDULE_INGEST="0 7 * * *")

    def broken():
        raise OSError("connection refused")

    sched = Scheduler(connect=broken, clock=clock, spawn=spawner, sleep=lambda s: None)
    with caplog.at_level(logging.ERROR):
        assert sched.tick() == []
    assert spawner.calls == [] and "connection refused" in caplog.text


def test_the_state_write_failing_before_the_spawn_blocks_that_spawn(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 30)
    db.execute("DROP TABLE scheduler_state")
    db.execute("CREATE TABLE scheduler_state (job TEXT PRIMARY KEY, last_started_at TEXT, "
               "last_finished_at TEXT, last_status TEXT CHECK (last_status = 'never'))")
    # heartbeat insert breaks the CHECK as well: nothing may be spawned
    assert sched.tick() == [] and spawner.calls == []


def test_the_heartbeat_row_is_updated_every_tick(db, clock, spawner, only):
    only()
    sched = make(db, clock, spawner)
    sched.tick()
    first = state(db, "__scheduler__")
    clock.advance(minutes=1)
    sched.tick()
    second = state(db, "__scheduler__")
    assert first[2] == second[2] == "ok"
    assert second[0] == at(21, 6, 1).isoformat() and first[0] != second[0]


def test_disabled_and_invalid_schedules_are_skipped(db, clock, spawner, only, caplog):
    only(SCHEDULE_INGEST="not a cron", SCHEDULE_BACKUP="30 7 * * *")
    sched = make(db, clock, spawner)
    with caplog.at_level(logging.ERROR):
        sched.tick()
        sched.tick()
    assert caplog.text.count("SCHEDULE_INGEST") == 1  # reported once, not every minute
    assert spawner.names == []  # the bad schedule did not stop the good one from being seeded
    clock.now = at(22, 7, 30)
    sched.tick()
    assert spawner.names == ["backup"]


def test_run_job_now_updates_state_and_returns_the_exit_code(db, clock, spawner, only):
    only()
    spawner.codes["backup"] = 5
    sched = make(db, clock, spawner)
    assert sched.run_job("backup") == 5
    assert state(db, "backup")[2] == "failed"
    assert spawner.calls[0][1][:3] == ["python", "-m", "jobs.run_backup"]


def test_a_manual_run_counts_for_the_schedule(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 10)
    sched.run_job("ingest")
    clock.advance(minutes=5)
    assert sched.tick() == []
    assert spawner.names == ["ingest"]


def test_a_timeout_is_failed_and_leaves_a_job_run_row(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    spawner.codes["ingest"] = loop.TIMEOUT_EXIT
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 1)
    sched.tick()
    assert state(db, "ingest")[2] == "failed"
    row = db.execute("SELECT job, status, error FROM job_runs").fetchone()
    assert row[0] == "ingest" and row[1] == "failed" and "timed out" in row[2]


def test_run_loop_ticks_until_interrupted(db, clock, spawner, only):
    only()
    ticks = []

    def sleep(seconds):
        ticks.append(seconds)
        clock.advance(seconds=seconds)
        if len(ticks) == 36:
            raise KeyboardInterrupt

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawner, sleep=sleep,
                      close_connection=False)
    assert sched.loop() == 0
    # it wakes every 5 seconds for requests; the schedule (heartbeat) still runs once a minute
    assert ticks == [5] * 36
    assert state(db, "__scheduler__")[0] == at(21, 6, 2).isoformat()


def test_a_crashing_tick_does_not_stop_the_loop(db, clock, spawner, only, caplog, monkeypatch):
    only()
    count = []

    def sleep(seconds):
        count.append(1)
        if len(count) == 2:
            raise KeyboardInterrupt

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawner, sleep=sleep,
                      close_connection=False)
    monkeypatch.setattr(sched, "tick", lambda: 1 / 0)
    with caplog.at_level(logging.ERROR):
        assert sched.loop() == 0
    assert len(count) == 2 and "ZeroDivisionError" in caplog.text


# ------------------------------------------------------------ fix round 1: failures stay visible

def job_runs(db):
    return db.execute("SELECT job, status, error FROM job_runs ORDER BY id").fetchall()


def armed(db, clock, spawner, only, **kw):
    only(SCHEDULE_INGEST="0 7 * * *", **kw)
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 7, 5)
    return sched


def test_a_failure_with_no_job_run_row_gets_one(db, clock, spawner, only):
    spawner.codes["ingest"] = 2  # e.g. an argparse error: the job never recorded itself
    armed(db, clock, spawner, only).tick()
    assert job_runs(db) == [("ingest", "failed", "exit code 2")]


def test_a_missing_program_gets_a_job_run_row(db, clock, spawner, only):
    spawner.codes["ingest"] = 127
    armed(db, clock, spawner, only).tick()
    assert job_runs(db) == [("ingest", "failed", "exit code 127")]


def test_no_second_row_when_the_job_recorded_itself(db, clock, spawner, only):
    def during(name):
        db.execute("INSERT INTO job_runs (job, started_at, finished_at, status, error) "
                   "VALUES ('ingest', ?, ?, 'failed', 'its own error')",
                   (at(21, 7, 5, ).isoformat(), at(21, 7, 6).isoformat()))
    spawner.during = during
    spawner.codes["ingest"] = 1
    armed(db, clock, spawner, only).tick()
    assert job_runs(db) == [("ingest", "failed", "its own error")]


def test_an_older_run_does_not_hide_a_new_failure(db, clock, spawner, only):
    db.execute("INSERT INTO job_runs (job, started_at, finished_at, status) "
               "VALUES ('ingest', ?, ?, 'ok')", (at(20, 7, 0).isoformat(), at(20, 7, 5).isoformat()))
    spawner.codes["ingest"] = 1
    armed(db, clock, spawner, only).tick()
    assert [r[1] for r in job_runs(db)] == ["ok", "failed"]


def test_a_successful_job_writes_no_job_run_itself(db, clock, spawner, only):
    armed(db, clock, spawner, only).tick()
    assert job_runs(db) == []


def test_recover_records_a_failure_for_a_run_that_left_none(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (at(21, 7, 0).isoformat(),))
    clock.now = at(21, 10, 0)
    make(db, clock, spawner).recover()
    assert state(db, "ingest")[2] == "failed"
    assert job_runs(db) == [("ingest", "failed", "scheduler stopped while the job was running")]


def test_recover_does_not_duplicate_a_row_the_job_wrote(db, clock, spawner, only):
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (at(21, 7, 0).isoformat(),))
    db.execute("INSERT INTO job_runs (job, started_at, finished_at, status) "
               "VALUES ('ingest', ?, ?, 'ok')", (at(21, 7, 0).isoformat(), at(21, 7, 9).isoformat()))
    clock.now = at(21, 10, 0)
    make(db, clock, spawner).recover()
    assert len(job_runs(db)) == 1


def test_an_error_in_argv_or_spawn_fails_the_job_with_the_real_cause(db, clock, spawner, only,
                                                                     caplog):
    def boom(name, argv, timeout):
        raise RuntimeError("spawn exploded")

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = Scheduler(connect=lambda: db, clock=clock, spawn=boom, sleep=lambda s: None,
                      close_connection=False)
    sched.tick()
    clock.now = at(21, 7, 5)
    with caplog.at_level(logging.ERROR):
        assert sched.tick() == ["ingest"]
    assert state(db, "ingest")[2] == "failed"
    assert job_runs(db) == [("ingest", "failed", "RuntimeError: spawn exploded")]
    assert "spawn exploded" in caplog.text and "database" not in caplog.text.lower()


def test_the_outcome_is_written_on_a_fresh_connection(db, clock, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    opened = []

    def connect():
        opened.append(1)
        return db

    def spawn(name, argv, timeout):
        opened.append("spawned")
        return 0

    sched = Scheduler(connect=connect, clock=clock, spawn=spawn, sleep=lambda s: None,
                      close_connection=False)
    sched.tick()
    clock.now = at(21, 7, 5)
    opened.clear()
    sched.tick()
    assert opened == [1, "spawned", 1]  # tick connection, job, connection for the outcome


def test_a_last_start_in_the_future_is_warned_about_once(db, clock, spawner, only, caplog):
    only(SCHEDULE_INGEST="0 7 * * *")
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'ok')",
               (at(25, 7, 0).isoformat(),))
    sched = make(db, clock, spawner)
    with caplog.at_level(logging.WARNING):
        sched.tick()
        sched.tick()
    assert caplog.text.count("in the future") == 1
    assert spawner.calls == []


# ------------------------------------------------------------------- fix round 1: one job at a time

def test_sqlite_guard_blocks_a_manual_run_while_a_job_runs(db, clock, spawner, only):
    only()
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (at(21, 5, 30).isoformat(),))
    with pytest.raises(loop.Busy):
        make(db, clock, spawner).run_job("backup")
    assert spawner.calls == []


def test_sqlite_guard_ignores_a_run_older_than_the_timeout(db, clock, spawner, only):
    only()
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (at(21, 3, 0).isoformat(),))  # 3 h ago, timeout 2 h
    assert make(db, clock, spawner).run_job("backup") == 0


def test_tick_skips_with_a_log_line_while_another_job_runs(db, clock, spawner, only, caplog):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    db.execute("INSERT INTO scheduler_state VALUES ('backup', ?, NULL, 'running')",
               (at(21, 7, 0).isoformat(),))
    clock.now = at(21, 7, 10)
    with caplog.at_level(logging.INFO):
        assert sched.tick() == []
    assert spawner.calls == [] and "another scheduler is running a job" in caplog.text


class FakePg:
    """Looks like a psycopg connection (not sqlite) and answers the advisory lock."""

    def __init__(self, lock_free, rows=()):
        self.lock_free, self.rows, self.sql = lock_free, list(rows), []

    def execute(self, sql, params=()):
        self.sql.append(sql)
        outer = self

        class Cursor:
            def fetchone(self):
                return (outer.lock_free,)

            def fetchall(self):
                return outer.rows if "FROM scheduler_state" in sql else []
        return Cursor()

    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


def test_postgres_guard_is_an_advisory_lock_taken_and_released(clock, spawner, only):
    only()
    pg = FakePg(True)
    assert make(pg, clock, spawner).run_job("backup") == 0
    locks = [s for s in pg.sql if "advisory" in s]
    assert "pg_try_advisory_lock" in locks[0] and "pg_advisory_unlock" in locks[-1]


def test_postgres_lock_taken_elsewhere_refuses_run_and_skips_tick(clock, spawner, only, caplog):
    only(SCHEDULE_INGEST="0 7 * * *")
    pg = FakePg(False, rows=[("ingest", at(20, 7, 0), None, "ok")])
    sched = make(pg, clock, spawner)
    with pytest.raises(loop.Busy):
        sched.run_job("backup")
    clock.now = at(21, 7, 30)
    with caplog.at_level(logging.INFO):
        assert sched.tick() == []
    assert spawner.calls == [] and "another scheduler" in caplog.text


# ------------------------------------------------------------- fix round 2: interrupted jobs

@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_an_interrupted_job_is_failed_recorded_and_the_interrupt_goes_on(
        db, clock, only, exc):
    only(SCHEDULE_INGEST="0 7 * * *")

    def spawn(name, argv, timeout):
        raise exc()

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawn, sleep=lambda s: None,
                      close_connection=False)
    sched.tick()
    clock.now = at(21, 7, 5)
    with pytest.raises(exc):
        sched.tick()
    assert state(db, "ingest")[2] == "failed"
    assert job_runs(db)[0][:2] == ("ingest", "failed") and "interrupted" in job_runs(db)[0][2]
    # the occurrence was started: nothing reruns it
    assert Scheduler(connect=lambda: db, clock=clock, spawn=lambda *a: 0, sleep=lambda s: None,
                     close_connection=False).tick() == []


def test_an_interrupted_manual_run_releases_nothing_early_and_reraises(db, clock, only):
    only()

    def spawn(name, argv, timeout):
        raise KeyboardInterrupt

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawn, sleep=lambda s: None,
                      close_connection=False)
    with pytest.raises(KeyboardInterrupt):
        sched.run_job("backup")
    assert state(db, "backup")[2] == "failed"


def test_recover_is_not_blocked_by_the_young_running_guard(db, clock, spawner, only):
    only()
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (at(21, 5, 30).isoformat(),))  # 30 minutes ago, younger than the timeout
    make(db, clock, spawner).recover()
    assert state(db, "ingest")[2] == "failed"


# ------------------------------------------- final review: recovery retried, whole-second compare

def test_recover_reports_whether_it_succeeded(db, clock, spawner, only):
    only()
    assert make(db, clock, spawner).recover() is True

    def broken():
        raise OSError("connection refused")

    down = Scheduler(connect=broken, clock=clock, spawn=spawner, sleep=lambda s: None)
    assert down.recover() is False


def test_recover_reports_failure_when_another_scheduler_holds_the_guard(clock, spawner, only):
    only()
    assert make(FakePg(False), clock, spawner).recover() is False


def test_database_down_at_start_recovers_on_a_later_tick_without_a_rerun(
        db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (at(21, 7, 0).isoformat(),))
    clock.now = at(21, 7, 30)
    up = {"yes": False}

    def connect():
        if not up["yes"]:
            raise OSError("connection refused")
        return db

    ticks = []

    def sleep(seconds):
        ticks.append(1)
        clock.advance(seconds=seconds)
        if len(ticks) == 1:
            up["yes"] = True   # Postgres finished starting
        if len(ticks) == 14:   # a little over one minute
            raise KeyboardInterrupt

    sched = Scheduler(connect=connect, clock=clock, spawn=spawner, sleep=sleep,
                      close_connection=False)
    assert sched.loop() == 0
    assert spawner.calls == []
    assert job_runs(db) == [("ingest", "failed", "scheduler stopped while the job was running")]
    assert state(db, "ingest")[2] == "failed"


def test_no_job_starts_before_recovery_succeeded(db, clock, spawner, only, monkeypatch):
    only(SCHEDULE_BACKUP="0 3 * * *")
    make(db, clock, spawner).tick()          # seeds the backup row at 06:00
    clock.now = at(22, 3, 5)                 # an occurrence is owed
    results = iter([False, False, False, True])  # at start, then once a minute
    ticks = []

    sleeps = []

    def sleep(seconds):
        clock.advance(seconds=seconds)
        sleeps.append(1)
        if len(sleeps) % 12 == 0:      # once a minute
            ticks.append(list(spawner.names))
        if len(sleeps) == 36:
            raise KeyboardInterrupt

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawner, sleep=sleep,
                      close_connection=False)
    monkeypatch.setattr(sched, "recover", lambda: next(results))
    sched.loop()
    assert ticks == [[], [], ["backup"]]


def test_a_second_row_does_not_hide_the_real_reason_of_a_backup_failure(db, clock, spawner, only):
    """backup.sh records its start in whole seconds; the scheduler's clock has microseconds."""
    only(SCHEDULE_BACKUP="0 3 * * *")
    make(db, clock, spawner).tick()
    clock.now = at(22, 3, 5).replace(microsecond=700_000)

    def during(name):
        db.execute("INSERT INTO job_runs (job, started_at, finished_at, status, error) "
                   "VALUES ('backup', ?, ?, 'failed', 'the real reason')",
                   (at(22, 3, 5).isoformat(), at(22, 3, 6).isoformat()))
    spawner.during = during
    spawner.codes["backup"] = 1
    make(db, clock, spawner).tick()
    assert job_runs(db) == [("backup", "failed", "the real reason")]


# ------------------------------------------------------------------- the settings file

def test_a_value_saved_between_two_ticks_is_seen_by_the_second(
        db, clock, spawner, only, settings_folder):
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    assert sched.tick() == []                      # 06:00: first sight of the job
    overrides.save({"SCHEDULE_INGEST": ""})        # the page switches the ingest off
    clock.advance(hours=1, minutes=1)              # 07:01: it would be due from .env alone
    assert sched.tick() == []
    assert spawner.names == [] and sched.schedules() == {}


def test_a_schedule_saved_between_two_ticks_moves_the_job(
        db, clock, spawner, only, settings_folder, overrides_clock):
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()                                   # 06:00, seeded
    overrides.save({"SCHEDULE_INGEST": "0 12 * * *"})
    clock.advance(hours=1, minutes=1)              # 07:01: 07:00 no longer counts
    assert sched.tick() == []
    clock.advance(hours=5)                         # 12:01
    assert sched.tick() == ["ingest"]


def test_a_reset_between_two_jobs_of_one_tick_reaches_the_second(
        db, clock, spawner, only, settings_folder, monkeypatch):
    """A tick can run several long jobs: a value reset while the first runs must not be seen
    by the second."""
    import os

    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *", SCHEDULE_BACKUP="0 7 * * *")
    monkeypatch.setenv("NOTIFY_EMAIL_FROM", "env@example.com")
    sched = make(db, clock, spawner)
    sched.tick()                                         # 06:00: both seeded
    overrides.save({"NOTIFY_EMAIL_FROM": "page@example.com"})
    clock.advance(hours=1, minutes=1)
    seen: list[str] = []

    def during(name):
        seen.append(os.environ["NOTIFY_EMAIL_FROM"])
        if len(seen) == 1:
            overrides.save({}, reset=["NOTIFY_EMAIL_FROM"])      # reset while the first job runs

    spawner.during = during
    assert sorted(sched.tick()) == ["backup", "ingest"]
    assert seen == ["page@example.com", "env@example.com"]
