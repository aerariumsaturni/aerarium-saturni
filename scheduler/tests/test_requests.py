"""Job requests: queueing, the fixed list, running one at a time under the guard, the polling
loop, and what they must never do to the schedule. SQLite stands in for Postgres here; the
concurrency and lock tests that need the real thing are in `test_requests_postgres.py`."""

from __future__ import annotations

import logging
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

import pytest

from core import joblock
from core.jobs import PARTIAL_EXIT, REFUSED_EXIT
from scheduler import loop, requests
from scheduler.loop import Scheduler

UTC = timezone.utc


def at(d, h, m=0, s=0):
    return datetime(2026, 12, d, h, m, s, tzinfo=UTC)


def make(db, clock, spawner, **kw):
    return Scheduler(connect=lambda: db, clock=clock, spawn=spawner, sleep=lambda s: None,
                     close_connection=False, **kw)


def row(db, request_id):
    return db.execute("SELECT job, status, started_at, finished_at, detail FROM job_requests "
                      "WHERE id = ?", (request_id,)).fetchone()


def count(db):
    return db.execute("SELECT COUNT(*) FROM job_requests").fetchone()[0]


# ------------------------------------------------------------------------------- outcomes

@pytest.mark.parametrize("code, status", [(0, "ok"), (1, "failed"), (PARTIAL_EXIT, "partial"),
                                          (loop.TIMEOUT_EXIT, "failed"),
                                          (REFUSED_EXIT, "refused")])
def test_request_runs_once_and_reports_its_outcome(db, clock, spawner, code, status):
    request_id = requests.enqueue(db, "ingest-provider", {"provider": "ecb"})
    seen = {}

    def during(name):
        seen["row"] = row(db, request_id)       # what the page sees while it runs
    spawner.during = during
    spawner.codes["ingest-provider"] = code
    spawner.runtimes["ingest-provider"] = timedelta(seconds=30)

    assert requests.run_next(db, spawner, clock) is True
    assert requests.run_next(db, spawner, clock) is False        # nothing else queued
    assert seen["row"][1] == "running" and seen["row"][2] is not None
    assert len(spawner.calls) == 1                                  # run once
    done = requests.get(db, request_id)
    assert done["status"] == status
    assert done["finished_at"] - done["started_at"] == timedelta(seconds=30)
    if status == "ok":
        assert done["detail"] is None
    else:
        assert done["detail"]                                         # said in words
    if code == 1:
        assert "1" in done["detail"]
    assert db.execute("SELECT COUNT(*) FROM scheduler_state").fetchone()[0] == 0


def test_the_command_is_built_from_the_fixed_table(db, clock, spawner):
    requests.enqueue(db, "ingest-provider", {"provider": "ibkr"})
    requests.enqueue(db, "ingest-bank", {"bank": "buddy-bank"})
    requests.enqueue(db, "ingest-all", {})
    while requests.run_next(db, spawner, clock):
        pass
    argvs = [argv for _, argv in spawner.calls]
    assert argvs[0] == ["python", "-u", "run_ingestion.py", "--exit-partial", "--only", "ibkr"]
    assert argvs[1] == ["python", "-u", "run_ingestion.py", "--exit-partial",
                        "--only", "enablebanking", "--bank", "buddy-bank"]
    assert argvs[2] == ["python", "-u", "run_ingestion.py", "--exit-partial"]


@pytest.mark.parametrize("job, params", [("ingest-provider", {"provider": "enablebanking"}),
                                         ("ingest-bank", {"bank": "example-bank"}), ("ingest-all", {})])
def test_the_run_knows_it_was_asked_from_the_page(db, clock, spawner, job, params):
    """The bank connector then refuses to call a bank whose access it cannot record."""
    requests.enqueue(db, job, params)
    requests.run_next(db, spawner, clock)
    assert spawner.env == {joblock.REQUESTED_VAR: "1"}


def test_requests_run_oldest_first_one_at_a_time(db, clock, spawner):
    first = requests.enqueue(db, "ingest-provider", {"provider": "ecb"})
    second = requests.enqueue(db, "ingest-provider", {"provider": "ibkr"})
    states = []
    spawner.during = lambda name: states.append(row(db, second)[1])
    assert requests.run_next(db, spawner, clock)
    assert states == ["queued"] and row(db, first)[1] == "ok"
    assert requests.run_next(db, spawner, clock)
    assert row(db, second)[1] == "ok"


# ------------------------------------------------------------------------ queueing

def test_double_click_returns_the_same_request(db):
    one = requests.enqueue(db, "ingest-bank", {"bank": "revolut"})
    two = requests.enqueue(db, "ingest-bank", {"bank": "revolut"})
    other = requests.enqueue(db, "ingest-bank", {"bank": "buddy-bank"})
    assert one == two and other != one and count(db) == 2
    db.execute("UPDATE job_requests SET status = 'running' WHERE id = ?", (one,))
    assert requests.enqueue(db, "ingest-bank", {"bank": "revolut"}) == one   # running counts
    db.execute("UPDATE job_requests SET status = 'ok' WHERE id = ?", (one,))
    assert requests.enqueue(db, "ingest-bank", {"bank": "revolut"}) not in (one, other)


def test_the_database_itself_refuses_a_second_open_identical_request(db):
    requests.enqueue(db, "ingest-all", {})
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO job_requests (job, params) VALUES ('ingest-all', '{}')")


@pytest.mark.parametrize("job, params", [
    ("rm-rf", {}),
    ("ingest-provider", {}),
    ("ingest-provider", {"provider": "nope"}),
    ("ingest-provider", {"provider": "paypal"}),               # a pipeline step, not a provider
    ("ingest-provider", {"provider": "ecb", "extra": "1"}),
    ("ingest-provider", {"provider": ["ecb"]}),
    ("ingest-provider", {"provider": "ecb; rm -rf /"}),
    ("ingest-bank", {"bank": "x; rm -rf /"}),
    ("ingest-bank", {"bank": "$(reboot)"}),
    ("ingest-bank", {"bank": "../../etc"}),
    ("ingest-bank", {"bank": "Revolut"}),
    ("ingest-bank", {"bank": ""}),
    ("ingest-bank", {"bank": "a" * 41}),
    ("ingest-bank", {"bank": 3}),
    ("ingest-bank", {"bank": "revolut", "provider": "ecb"}),
    ("ingest-bank", "revolut"),
    ("ingest-all", {"provider": "ecb"}),
])
def test_unknown_job_or_param_is_refused(db, job, params):
    with pytest.raises(ValueError):
        requests.enqueue(db, job, params)
    assert count(db) == 0


def test_a_row_written_by_someone_else_is_validated_again_at_run_time(db, clock, spawner):
    db.execute("INSERT INTO job_requests (job, params) VALUES ('shell', '{\"cmd\": \"id\"}')")
    db.execute("INSERT INTO job_requests (job, params) VALUES "
               "('ingest-bank', '{\"bank\": \"x; rm -rf /\"}')")
    db.execute("INSERT INTO job_requests (job, params) VALUES ('ingest-bank', 'not json')")
    while requests.run_next(db, spawner, clock):
        pass
    assert spawner.calls == []
    rows = db.execute("SELECT status, detail FROM job_requests ORDER BY id").fetchall()
    assert [r[0] for r in rows] == ["refused"] * 3 and all(r[1] for r in rows)


def test_get_returns_none_for_an_unknown_id(db):
    assert requests.get(db, 999) is None


# ----------------------------------------------------------------------- precheck hook

def test_a_precheck_text_ends_the_request_as_refused_without_a_spawn(
        db, clock, spawner, monkeypatch):
    seen = []

    def precheck(conn, params, now):
        seen.append((params, now))
        return "No bank access left today."

    monkeypatch.setitem(requests.REQUESTS, "ingest-bank",
                        requests.RequestType(requests.REQUESTS["ingest-bank"].validate,
                                             requests.REQUESTS["ingest-bank"].build, precheck))
    request_id = requests.enqueue(db, "ingest-bank", {"bank": "revolut"})
    assert requests.run_next(db, spawner, clock)
    assert spawner.calls == []
    assert row(db, request_id)[1] == "refused" and row(db, request_id)[4] == "No bank access left today."
    assert seen == [({"bank": "revolut"}, clock.now)]


def test_a_precheck_that_returns_nothing_lets_the_request_run(db, clock, spawner, monkeypatch):
    spec = requests.REQUESTS["ingest-bank"]
    monkeypatch.setitem(requests.REQUESTS, "ingest-bank",
                        requests.RequestType(spec.validate, spec.build, lambda c, p, n: None))
    request_id = requests.enqueue(db, "ingest-bank", {"bank": "revolut"})
    requests.run_next(db, spawner, clock)
    assert row(db, request_id)[1] == "ok" and len(spawner.calls) == 1


def test_a_crashing_precheck_never_lets_the_run_through(db, clock, spawner, monkeypatch):
    spec = requests.REQUESTS["ingest-bank"]
    monkeypatch.setitem(requests.REQUESTS, "ingest-bank",
                        requests.RequestType(spec.validate, spec.build, lambda c, p, n: 1 / 0))
    request_id = requests.enqueue(db, "ingest-bank", {"bank": "revolut"})
    requests.run_next(db, spawner, clock)
    assert spawner.calls == [] and row(db, request_id)[1] == "failed"


# ------------------------------------------------------------ with the scheduler's guard

def test_request_waits_while_a_job_runs(db, clock, spawner, only):
    only()
    request_id = requests.enqueue(db, "ingest-provider", {"provider": "ecb"})
    db.execute("INSERT INTO scheduler_state VALUES ('backup', ?, NULL, 'running')",
               (clock.now.isoformat(),))
    sched = make(db, clock, spawner)
    assert sched.poll_requests() is False
    assert spawner.calls == [] and row(db, request_id)[1] == "queued"
    db.execute("UPDATE scheduler_state SET last_status = 'ok' WHERE job = 'backup'")
    assert sched.poll_requests() is True
    assert row(db, request_id)[1] == "ok"


def test_polling_is_quiet_when_nothing_is_queued(db, clock, spawner, only, caplog):
    only()
    sched = make(db, clock, spawner)
    with caplog.at_level(logging.DEBUG):
        for _ in range(10):
            assert sched.poll_requests() is False
    assert caplog.text == ""


def test_the_poll_uses_one_connection_and_closes_it(clock, spawner, only):
    only()
    opened, closed = [], []

    class Conn:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def close(self):
            closed.append(1)

    inner = sqlite3.connect(":memory:")
    from scheduler.tests.conftest import SCHEMA
    inner.executescript(SCHEMA.read_text(encoding="utf-8"))

    def connect():
        opened.append(1)
        return Conn(inner)

    sched = Scheduler(connect=connect, clock=clock, spawn=spawner, sleep=lambda s: None)
    sched.poll_requests()
    assert len(opened) == 1 and len(closed) == 1


def test_an_interrupted_request_is_failed_and_the_interrupt_goes_on(db, clock):
    request_id = requests.enqueue(db, "ingest-all", {})

    def spawn(name, argv, timeout, env=None):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        requests.run_next(db, spawn, clock)
    assert row(db, request_id)[1] == "failed"


def test_a_spawn_error_fails_the_request_with_the_cause(db, clock):
    request_id = requests.enqueue(db, "ingest-all", {})

    def spawn(name, argv, timeout, env=None):
        raise RuntimeError("spawn exploded")

    assert requests.run_next(db, spawn, clock)
    assert row(db, request_id)[1] == "failed" and "RuntimeError" in row(db, request_id)[4]


def test_stale_running_requests_become_failed_on_recovery_and_are_not_rerun(
        db, clock, spawner, only):
    only()
    request_id = requests.enqueue(db, "ingest-all", {})
    db.execute("UPDATE job_requests SET status = 'running', started_at = ? WHERE id = ?",
               (at(21, 5).isoformat(), request_id))
    queued = requests.enqueue(db, "ingest-provider", {"provider": "ecb"})
    sched = make(db, clock, spawner)
    assert sched.recover() is True
    assert row(db, request_id)[1] == "failed" and "stopped" in row(db, request_id)[4]
    assert row(db, queued)[1] == "queued"          # waiting ones stay
    assert spawner.calls == []


# ------------------------------------------------------------------ the schedule is separate

def test_partial_ingest_does_not_cancel_an_owed_daily_run(db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()                                         # 06:00 seeded
    before = db.execute("SELECT * FROM scheduler_state WHERE job = 'ingest'").fetchone()
    clock.now = at(21, 7, 0, 5)
    request_id = requests.enqueue(db, "ingest-provider", {"provider": "ecb"})
    sched_b = make(db, clock, spawner)
    sched_b.poll_requests()                              # the request runs first
    assert row(db, request_id)[1] == "ok"
    assert db.execute("SELECT * FROM scheduler_state WHERE job = 'ingest'").fetchone() == before
    assert sched_b.tick() == ["ingest"]                  # the daily run is still owed, and runs
    assert spawner.names == ["ingest-provider", "ingest"]


def test_a_long_request_does_not_make_the_schedule_miss_an_occurrence(
        db, clock, spawner, only):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()                                         # 06:00 seeded
    clock.now = at(21, 6, 58)
    requests.enqueue(db, "ingest-provider", {"provider": "ecb"})
    spawner.runtimes["ingest-provider"] = timedelta(minutes=10)    # runs over 07:00
    assert sched.poll_requests() is True
    assert clock.now == at(21, 7, 8)
    assert sched.tick() == ["ingest"]                    # afterwards, as a late job would


def test_missing_016_leaves_the_schedule_alone(db, clock, spawner, only, caplog):
    only(SCHEDULE_INGEST="0 7 * * *")
    db.execute("DROP TABLE job_requests")
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds=seconds)
        if len(sleeps) == 120 + 12 * 5:      # past 07:00, then a few more minutes
            raise KeyboardInterrupt

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawner, sleep=sleep,
                      close_connection=False)
    clock.now = at(21, 6, 55)
    # the first run is armed by the seed at the first tick (06:55), then 07:00 comes
    with caplog.at_level(logging.INFO):
        assert sched.loop() == 0
    assert spawner.names == ["ingest"]                   # the schedule ran
    assert caplog.text.count("table job_requests is missing") == 1   # said once
    assert state_of(db, "__scheduler__") is not None


def state_of(db, job):
    return db.execute("SELECT last_status FROM scheduler_state WHERE job = ?", (job,)).fetchone()


def test_requests_start_working_once_the_table_exists(db, clock, spawner, only):
    only()
    db.execute("DROP TABLE job_requests")
    sched = make(db, clock, spawner)
    assert sched.poll_requests() is False
    db.executescript(__import__("scheduler.tests.conftest", fromlist=["SCHEMA"]).SCHEMA
                     .read_text(encoding="utf-8").split("-- job_requests (016)")[1]
                     .split("-- bank_accesses")[0].split("\n", 1)[1])
    requests.enqueue(db, "ingest-all", {})
    assert sched.poll_requests() is False                  # waits for the next tick to look again
    clock.advance(seconds=60)
    assert sched.poll_requests() is True


def test_an_error_in_the_requests_path_is_logged_once_and_never_stops_the_tick(
        db, clock, spawner, only, caplog, monkeypatch):
    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    monkeypatch.setattr(requests, "has_open", lambda conn: 1 / 0)
    clock.now = at(21, 7, 1)
    with caplog.at_level(logging.ERROR):
        for _ in range(3):
            assert sched.poll_requests() is False
        clock.advance(seconds=61)
        assert sched.poll_requests() is False
    assert caplog.text.count("ZeroDivisionError") == 1
    assert sched.tick() == ["ingest"]


def test_the_loop_runs_a_request_within_five_seconds_and_the_schedule_once_a_minute(
        db, clock, spawner, only):
    only()
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds=seconds)
        if len(sleeps) == 3:
            requests.enqueue(db, "ingest-provider", {"provider": "ecb"})
        if len(sleeps) == 5:
            raise KeyboardInterrupt

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawner, sleep=sleep,
                      close_connection=False)
    assert sched.loop() == 0
    assert spawner.names == ["ingest-provider"]
    assert set(sleeps) == {5}
    # one heartbeat at the start; the next tick is a minute away
    assert db.execute("SELECT last_started_at FROM scheduler_state WHERE job = '__scheduler__'"
                      ).fetchone()[0] == at(21, 6, 0).isoformat()


def test_ctrl_c_during_a_request_stops_the_loop_after_recording_it(db, clock, only):
    only()
    request_id = requests.enqueue(db, "ingest-all", {})

    def spawn(name, argv, timeout, env=None):
        raise KeyboardInterrupt

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawn, sleep=lambda s: None,
                      close_connection=False)
    assert sched.loop() == 0
    assert row(db, request_id)[1] == "failed"


# --------------------------------------------------------------- schedule changes, the lock

def test_moving_a_schedule_to_an_hour_already_past_runs_nothing_today(
        db, clock, spawner, only, settings_folder, overrides_clock):
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()                                         # 06:00 seeded
    db.execute("UPDATE scheduler_state SET last_started_at = ? WHERE job = 'ingest'",
               (at(20, 7, 0).isoformat(),))              # yesterday's run
    clock.now = at(21, 13, 0)
    overrides.save({"SCHEDULE_INGEST": "0 12 * * *"})    # 12:00 is already past
    clock.advance(minutes=1)
    assert sched.tick() == [] and spawner.calls == []
    clock.now = at(22, 12, 0, 30)                        # tomorrow at 12:00 it runs
    assert sched.tick() == ["ingest"]


def test_an_occurrence_after_the_change_still_counts(
        db, clock, spawner, only, settings_folder, overrides_clock):
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    sched.tick()
    clock.now = at(21, 11, 59)
    overrides.save({"SCHEDULE_INGEST": "0 12 * * *"})
    clock.now = at(21, 12, 1)
    assert sched.tick() == ["ingest"]


def test_the_lock_flag_reaches_the_child_and_nobody_else(monkeypatch, capsys):
    monkeypatch.delenv(joblock.HELD_VAR, raising=False)
    code = loop.spawn_subprocess(
        "probe", [sys.executable, "-c",
                  f"import os; print('held=' + str(os.environ.get('{joblock.HELD_VAR}')) + "
                  "' extra=' + str(os.environ.get('PROBE_EXTRA')))"], 30, {"PROBE_EXTRA": "x"})
    assert code == 0
    assert "held=1 extra=x" in capsys.readouterr().out
    import os
    assert joblock.HELD_VAR not in os.environ          # not in the scheduler itself


# ============================================================ review round 1

import json as _json


def _seed_ingest(db, sched, last_start):
    sched.tick()                                         # seeds the row
    db.execute("UPDATE scheduler_state SET last_started_at = ? WHERE job = 'ingest'",
               (last_start.isoformat(),))


def test_a_reset_is_a_change_of_the_schedule_and_runs_nothing_at_once(
        db, clock, spawner, only, settings_folder, overrides_clock):
    """Page 23:00, `.env` 07:00, last run 23:00, reset at 13:00: today's 07:00 is not owed."""
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    clock.now = at(20, 22, 0)
    overrides.save({"SCHEDULE_INGEST": "0 23 * * *"})
    sched = make(db, clock, spawner)
    _seed_ingest(db, sched, at(20, 23, 0))
    clock.now = at(21, 13, 0)
    overrides.save({}, reset=["SCHEDULE_INGEST"])
    clock.advance(minutes=1)
    assert sched.tick() == [] and spawner.calls == []
    clock.now = at(22, 7, 1)
    assert sched.tick() == ["ingest"]                    # tomorrow's 07:00 is on time


def test_a_timezone_change_runs_nothing_at_once(
        db, clock, spawner, only, settings_folder, overrides_clock):
    """Ingest ran at 07:00 UTC; at 13:00 UTC the zone becomes New York, where 07:00 was 12:00 UTC."""
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    _seed_ingest(db, sched, at(21, 7, 0))
    clock.now = at(21, 13, 0)
    overrides.save({"APP_TIMEZONE": "America/New_York"})
    clock.advance(minutes=1)
    assert sched.tick() == [] and spawner.calls == []
    clock.now = at(22, 12, 1)                            # 07:01 in New York, next day
    assert sched.tick() == ["ingest"]


def test_the_later_of_the_two_stamps_counts(
        db, clock, spawner, only, settings_folder, overrides_clock):
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    clock.now = at(21, 6, 0)
    overrides.save({"APP_TIMEZONE": "Europe/Rome"})      # earlier
    sched = make(db, clock, spawner)
    _seed_ingest(db, sched, at(20, 6, 0))
    clock.now = at(21, 9, 0)
    overrides.save({"SCHEDULE_INGEST": "0 7 * * *"})      # later: 07:00 Rome is before it
    clock.advance(minutes=1)
    assert sched.tick() == []


def test_a_stamp_ahead_of_the_clock_is_not_ignored_and_not_forever(
        db, clock, spawner, only, settings_folder, overrides_clock, caplog):
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    _seed_ingest(db, sched, at(20, 7, 0))
    clock.now = at(25, 12, 0)                            # the stamp is written "in the future"
    overrides.save({"SCHEDULE_INGEST": "0 7 * * *", "APP_NAME": "x"})
    overrides.save({"SCHEDULE_INGEST": "0 7 * * 1-7"})
    clock.now = at(21, 7, 1)                             # the real clock is behind
    with caplog.at_level(logging.WARNING):
        assert sched.tick() == []                        # the owed 07:00 is before first sight
        assert sched.tick() == []
    assert caplog.text.count("in the future") == 1       # said once
    clock.now = at(22, 7, 1)
    assert sched.tick() == ["ingest"]                    # but never suppressed for ever


# -- a request whose outcome could not be written

def test_a_running_row_left_by_a_failed_write_is_closed_at_the_next_poll(
        db, clock, spawner, only, monkeypatch, caplog):
    only()
    request_id = requests.enqueue(db, "ingest-all", {})
    real = requests._finish

    def flaky(conn, rid, status, now, detail):
        if status == "ok":
            raise sqlite3.OperationalError("server closed the connection")
        return real(conn, rid, status, now, detail)

    monkeypatch.setattr(requests, "_finish", flaky)
    sched = make(db, clock, spawner)
    assert sched.poll_requests() is True                 # it ran; the outcome was lost
    assert row(db, request_id)[1] == "running"
    monkeypatch.setattr(requests, "_finish", real)
    # the identical request is still blocked by the dead row until the poll cleans it
    assert sched.poll_requests() is False                # closes it, nothing is rerun
    assert row(db, request_id)[1] == "failed" and "stopped" in row(db, request_id)[4]
    assert spawner.names == ["ingest-all"]
    assert requests.enqueue(db, "ingest-all", {}) != request_id


def test_the_poll_does_not_touch_a_running_row_while_a_job_holds_the_guard(
        db, clock, spawner, only):
    only()
    request_id = requests.enqueue(db, "ingest-all", {})
    db.execute("UPDATE job_requests SET status = 'running' WHERE id = ?", (request_id,))
    db.execute("INSERT INTO scheduler_state VALUES ('backup', ?, NULL, 'running')",
               (clock.now.isoformat(),))
    assert make(db, clock, spawner).poll_requests() is False
    assert row(db, request_id)[1] == "running"


# -- the loop's minute is on a monotonic clock

@pytest.mark.parametrize("jump", [timedelta(days=1), timedelta(days=-1)])
def test_a_wall_clock_step_does_not_stall_or_multiply_ticks(db, clock, spawner, only, jump):
    only()
    mono = [1000.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        mono[0] += seconds
        clock.now += timedelta(seconds=seconds)
        if len(sleeps) == 10:
            clock.now += jump                            # NTP step, a manual change
        if len(sleeps) == 36:
            raise KeyboardInterrupt

    sched = Scheduler(connect=lambda: db, clock=clock, spawn=spawner, sleep=sleep,
                      monotonic=lambda: mono[0], close_connection=False)
    ticks = []
    real_tick = sched.tick
    sched.tick = lambda: ticks.append(mono[0]) or real_tick()
    assert sched.loop() == 0
    assert ticks == [1000.0, 1060.0, 1120.0]


def test_the_default_monotonic_clock_is_the_real_one():
    sched = Scheduler(connect=lambda: None)
    import time
    assert abs(sched.monotonic() - time.monotonic()) < 5


# ============================================================ review round 2

def _daily_restart(db, clock, spawner, day):
    clock.now = at(day, 8, 0)
    return make(db, clock, spawner).tick()               # a host switched on after 07:00


def test_a_future_stamp_is_remembered_across_restarts(
        db, clock, spawner, only, settings_folder, overrides_clock, caplog):
    from core import overrides

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    _seed_ingest(db, sched, at(20, 7, 0))
    clock.now = at(21, 12, 0)
    overrides.save({"SCHEDULE_INGEST": "0 7 * * 1-7"})   # stamped now ...
    stamp = overrides.changed_at("SCHEDULE_INGEST")
    import json
    path = settings_folder / "settings.json"
    data = json.loads(path.read_text())
    data["changed_at"]["SCHEDULE_INGEST"] = (stamp + timedelta(days=365)).isoformat()   # ... a year ahead
    path.write_text(json.dumps(data))
    with caplog.at_level(logging.WARNING):
        assert _daily_restart(db, clock, spawner, 21) == []         # first seen: nothing at once
        assert _daily_restart(db, clock, spawner, 22) == ["ingest"]  # then one run per day
        assert _daily_restart(db, clock, spawner, 23) == ["ingest"]
        assert _daily_restart(db, clock, spawner, 24) == ["ingest"]
    assert caplog.text.count("in the future") == 1        # said once, not at every restart
    # the reserved row is not a job: nothing reads it as one
    assert db.execute("SELECT COUNT(*) FROM scheduler_state WHERE job LIKE '\\_\\_future\\_\\_%' "
                      "ESCAPE '\\'").fetchone()[0] == 1


def test_a_dry_run_does_not_store_the_first_sight_of_a_future_stamp(
        db, clock, spawner, only, settings_folder, overrides_clock):
    from core import overrides
    import json

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    _seed_ingest(db, sched, at(20, 7, 0))
    clock.now = at(21, 12, 0)
    overrides.save({"SCHEDULE_INGEST": "0 7 * * 1-7"})
    path = settings_folder / "settings.json"
    data = json.loads(path.read_text())
    data["changed_at"]["SCHEDULE_INGEST"] = at(21, 12, 0).replace(year=2027).isoformat()
    path.write_text(json.dumps(data))
    before = db.execute("SELECT COUNT(*) FROM scheduler_state").fetchone()[0]
    assert make(db, clock, spawner).due_jobs(db, clock.now, seed=False) == []
    assert db.execute("SELECT COUNT(*) FROM scheduler_state").fetchone()[0] == before


def test_a_new_stamp_gets_a_new_first_seen_and_the_old_row_goes(
        db, clock, spawner, only, settings_folder, overrides_clock):
    from core import overrides
    import json

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    _seed_ingest(db, sched, at(20, 7, 0))
    path = settings_folder / "settings.json"

    def stamp_ahead(days):
        clock.now = at(21, 12, 0)
        overrides.save({"SCHEDULE_INGEST": "0 7 * * *" if days == 1 else "0 7 * * 0-6"})
        data = json.loads(path.read_text())
        data["changed_at"]["SCHEDULE_INGEST"] = at(21, 12, 0).replace(year=2027, day=days).isoformat()
        path.write_text(json.dumps(data))

    stamp_ahead(1)
    assert _daily_restart(db, clock, spawner, 21) == []
    assert _daily_restart(db, clock, spawner, 22) == ["ingest"]
    stamp_ahead(2)                                        # the page is saved again, again ahead
    assert _daily_restart(db, clock, spawner, 22) == []   # nothing owed on its first day
    rows = db.execute("SELECT job FROM scheduler_state WHERE job LIKE '%future%'").fetchall()
    assert len(rows) == 1                                 # the old one was dropped


def test_if_the_first_seen_cannot_be_stored_the_process_remembers_it(
        db, clock, spawner, only, settings_folder, overrides_clock, monkeypatch):
    from core import overrides
    import json

    only(SCHEDULE_INGEST="0 7 * * *")
    sched = make(db, clock, spawner)
    _seed_ingest(db, sched, at(20, 7, 0))
    clock.now = at(21, 12, 0)
    overrides.save({"SCHEDULE_INGEST": "0 7 * * 1-7"})
    path = settings_folder / "settings.json"
    data = json.loads(path.read_text())
    data["changed_at"]["SCHEDULE_INGEST"] = at(21, 12, 0).replace(year=2027).isoformat()
    path.write_text(json.dumps(data))
    monkeypatch.setattr(Scheduler, "_store_first_seen",
                        lambda self, conn, key, stamp, first: 1 / 0)
    clock.now = at(21, 8, 0)
    assert sched.tick() == []                              # no crash, nothing at once
    clock.now = at(22, 8, 0)
    assert sched.tick() == ["ingest"]


def test_a_run_that_could_not_start_names_only_the_kind_of_error(db, clock):
    def broken(*_a, **_k):
        raise RuntimeError("Mario Rossi secret-path")
    request_id = requests.enqueue(db, "ingest-provider", {"provider": "ecb"})
    requests.run_next(db, broken, clock)
    detail = requests.get(db, request_id)["detail"]
    assert "RuntimeError" in detail and "Mario" not in detail and "secret-path" not in detail
