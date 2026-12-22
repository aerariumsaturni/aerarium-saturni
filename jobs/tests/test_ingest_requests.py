"""`run_ingestion.py` for the settings page: `--only`, `--bank`, `--exit-partial`, the guard for a
run started by hand. Connectors are faked: no network, no Postgres."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

from core import joblock, jobs
from core.jobs import PARTIAL_EXIT

_MODULE_PATH = Path(__file__).resolve().parent.parent / "run_ingestion.py"
_SCHEMA = Path(__file__).resolve().parents[2] / "core" / "tests" / "schema_monitor_sqlite.sql"


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "monitor.db"
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.close()
    monkeypatch.setattr(jobs, "_open_postgres", lambda: sqlite3.connect(path))
    return path


@pytest.fixture
def ri(monkeypatch, db_path):
    for pid in ("ecb", "ibkr", "enablebanking", "alpiancsv", "benchmark"):
        monkeypatch.setenv(f"PROVIDER_{pid.upper()}_ENABLED", "true")
    monkeypatch.delenv("INGESTION_SKIP", raising=False)
    spec = importlib.util.spec_from_file_location("run_ingestion", _MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def ran(ri, monkeypatch):
    """Fake connectors. `ran.outcomes[name] = (rc, error)`; `ran.calls` = (name, extra args)."""
    class Ran:
        calls: list = []
        outcomes: dict = {}
    Ran.calls, Ran.outcomes = [], {}

    def fake(name, extra_args=()):
        Ran.calls.append((name, tuple(extra_args)))
        return Ran.outcomes.get(name, (0, None))

    monkeypatch.setattr(ri, "run_connector", fake)
    return Ran


def _rows(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return (conn.execute("SELECT job, status FROM job_runs").fetchall(),
                [r[0] for r in conn.execute("SELECT provider_id FROM provider_runs ORDER BY id")])
    finally:
        conn.close()


def test_only_runs_one_provider_then_the_pipeline_and_is_recorded_apart(ri, ran, db_path):
    assert ri.main(["--only", "ibkr"]) == 0
    assert [n for n, _ in ran.calls] == ["ibkr", "paypal", "categorie"]
    jobs_, providers_ = _rows(db_path)
    assert jobs_ == [("ingest-partial", "ok")]          # never `ingest`
    assert providers_ == ["ibkr", "paypal", "categorie"]


def test_without_only_nothing_changes(ri, ran, db_path):
    assert ri.main([]) == 0
    assert [n for n, _ in ran.calls] == ["ecb", "ibkr", "enablebanking", "alpiancsv", "paypal",
                                         "categorie", "benchmark"]
    assert _rows(db_path)[0] == [("ingest", "ok")]


def test_bank_goes_to_the_enablebanking_step_only(ri, ran):
    assert ri.main(["--only", "enablebanking", "--bank", "buddy-bank"]) == 0
    assert ran.calls == [("enablebanking", ("--bank", "buddy-bank")), ("paypal", ()),
                         ("categorie", ())]


@pytest.mark.parametrize("argv", [
    ["--bank", "revolut"],
    ["--only", "ibkr", "--bank", "revolut"],
    ["--only", "enablebanking", "--bank", "x; rm -rf /"],
    ["--only", "enablebanking", "--bank", "Revolut"],
    ["--only", "nope"],
    ["--only", "paypal"],
    ["--unknown"],
])
def test_bad_arguments_exit_2_and_run_nothing(ri, ran, argv, db_path):
    assert ri.main(argv) == 2
    assert ran.calls == [] and _rows(db_path) == ([], [])


def test_a_failed_partial_run_is_recorded_as_a_failed_partial_run(ri, ran, db_path):
    ran.outcomes["ibkr"] = (1, "ERROR [1012] Token has expired")
    assert ri.main(["--only", "ibkr"]) == 1
    assert _rows(db_path)[0] == [("ingest-partial", "failed")]


def test_exit_partial_only_when_asked(ri, ran):
    ran.outcomes["enablebanking"] = (0, "PROVIDER_PARTIAL skipped=1 total=3 reasons=HTTP 429 x1")
    assert ri.main(["--only", "enablebanking"]) == 0                  # as the nightly job today
    assert ri.main(["--only", "enablebanking", "--exit-partial"]) == PARTIAL_EXIT
    ran.outcomes["ibkr"] = (1, "ERROR x")
    assert ri.main(["--exit-partial"]) == 1                          # a failure outranks it


# ------------------------------------------------------------------ the guard of a manual run

@pytest.fixture
def by_hand(monkeypatch):
    monkeypatch.delenv(joblock.HELD_VAR, raising=False)


def test_manual_ingestion_without_the_lock_exits_75(ri, ran, by_hand, monkeypatch, capsys):
    monkeypatch.setattr(joblock, "try_lock", lambda conn: False)
    assert ri.main([]) == 75 == joblock.BUSY_EXIT
    assert ran.calls == []
    assert "another job is running" in capsys.readouterr().err.lower()


def test_manual_ingestion_holds_the_lock_for_the_whole_run(ri, monkeypatch):
    events = []

    class Conn:
        def execute(self, sql, params=()):
            return self

        def commit(self):
            pass

        def close(self):
            events.append("closed")

    monkeypatch.setattr(jobs, "_open_postgres", lambda: Conn())
    monkeypatch.setattr(joblock, "try_lock", lambda conn: events.append("locked") or True)
    monkeypatch.setattr(ri, "run_connector", lambda name, extra=(): events.append(name) or (0, None))
    monkeypatch.delenv(joblock.HELD_VAR, raising=False)
    assert ri.main(["--only", "ecb"]) == 0
    # (the fake connection is also what records the run, which closes it: fail-soft)
    assert events[:4] == ["locked", "ecb", "paypal", "categorie"] and events[-1] == "closed"


def test_an_unreachable_database_does_not_stop_an_ingestion_that_would_work(
        ri, ran, by_hand, monkeypatch):
    def down():
        raise OSError("connection refused")

    monkeypatch.setattr(jobs, "_open_postgres", down)
    assert ri.main([]) == 0
    assert len(ran.calls) == 7


def test_a_failing_lock_query_does_not_stop_it_either(ri, ran, by_hand, monkeypatch):
    def boom(conn):
        raise OSError("server closed the connection")

    monkeypatch.setattr(joblock, "try_lock", boom)
    assert ri.main([]) == 0 and len(ran.calls) == 7


def test_a_run_started_by_the_scheduler_opens_no_connection_for_the_guard(
        ri, ran, monkeypatch):
    def never():
        raise AssertionError("the scheduler holds the lock for this process")

    monkeypatch.setattr(jobs, "_open_postgres", never)
    monkeypatch.setenv(joblock.HELD_VAR, "1")
    # recording the run goes through the same function and is fail-soft
    assert ri.main([]) == 0


def test_the_guard_does_not_change_the_environment_of_the_connectors(
        ri, ran, by_hand, monkeypatch):
    import os
    monkeypatch.delenv("PGCONNECT_TIMEOUT", raising=False)
    ri.main([])
    assert "PGCONNECT_TIMEOUT" not in os.environ and joblock.HELD_VAR not in os.environ


# ============================================================ review round 1

class FlakyLock:
    """A lock connection that dies after `alive` probes (Postgres restarted)."""

    def __init__(self, events, alive):
        self.events, self.alive = events, alive

    def execute(self, sql, params=()):
        if self.alive <= 0:
            raise OSError("server closed the connection")
        self.alive -= 1
        return self

    def commit(self):
        pass

    def close(self):
        self.events.append("closed")


def _flaky(ri, monkeypatch, events, *, retake, db_path=None):
    """First lock connection dies after one step; `retake` answers the next `try_lock`
    (True, False, or an exception for a database that is down)."""
    conns = [FlakyLock(events, 1), FlakyLock(events, 99)]

    def open_pg():
        if conns:
            return conns.pop(0)
        if db_path is None:
            raise OSError("connection refused")
        return sqlite3.connect(db_path)        # the connection that records the run

    answers = iter([True, retake])

    def try_lock(conn):
        events.append("try_lock")
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(jobs, "_open_postgres", open_pg)
    monkeypatch.setattr(joblock, "try_lock", try_lock)
    monkeypatch.setattr(ri, "run_connector",
                        lambda name, extra=(): events.append(name) or (0, None))
    monkeypatch.delenv(joblock.HELD_VAR, raising=False)


def test_a_lost_lock_is_retaken_before_the_next_step(ri, by_hand, monkeypatch):
    events = []
    _flaky(ri, monkeypatch, events, retake=True)
    assert ri.main(["--only", "ecb"]) == 0
    assert [e for e in events if e != "closed"][:5] == ["try_lock", "ecb", "try_lock", "paypal",
                                                        "categorie"]


def test_a_lost_lock_taken_by_another_job_stops_the_run_cleanly(
        ri, by_hand, monkeypatch, db_path, capsys):
    events = []
    _flaky(ri, monkeypatch, events, retake=False, db_path=db_path)
    assert ri.main(["--only", "ecb"]) == 75
    assert [e for e in events if e in ("ecb", "paypal", "categorie")] == ["ecb"]
    jobs_, providers_ = _rows(db_path)
    assert jobs_ == [("ingest-partial", "failed")] and providers_ == ["ecb"]   # what ran is kept
    assert "another job is running" in capsys.readouterr().err.lower()


def test_a_lost_lock_with_the_database_down_goes_on_without_it(ri, by_hand, monkeypatch):
    events = []
    _flaky(ri, monkeypatch, events, retake=True)
    monkeypatch.setattr(jobs, "_open_postgres", lambda: (_ for _ in ()).throw(OSError("down")))
    # the first connection was never opened: the run starts without the lock and tries again
    assert ri.main(["--only", "ecb"]) == 0
    assert [e for e in events if e in ("ecb", "paypal", "categorie")] == ["ecb", "paypal", "categorie"]


def test_the_scheduler_side_limit_is_documented():
    from scheduler import loop
    assert "lock" in loop.__doc__.lower() and "connection" in loop.__doc__.lower()
    assert "child" in loop.__doc__.lower()


@pytest.mark.parametrize("env", [{"PROVIDER_IBKR_ENABLED": "false"}, {"INGESTION_SKIP": "ibkr"}])
def test_only_a_provider_that_is_off_or_skipped_is_not_a_success(ri, ran, monkeypatch, env,
                                                                 db_path, capsys):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    code = ri.main(["--only", "ibkr"])
    assert code == jobs.REFUSED_EXIT != 0
    assert ran.calls == [] and _rows(db_path) == ([], [])
