"""The job table, the settings, the subprocess runner and the CLI (`--list`, `--run`, `--dry-run`)."""

from __future__ import annotations

import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from core import settings
from scheduler import __main__ as cli
from scheduler.jobs import JOBS
from scheduler.loop import Scheduler, TIMEOUT_EXIT, spawn_subprocess

ROOT = Path(__file__).resolve().parents[2]
UTC = timezone.utc


def test_job_table_matches_the_old_timers():
    now = datetime(2026, 12, 21, 7, 0, tzinfo=UTC)
    assert {name: job.argv(now) for name, job in JOBS.items()} == {
        "ingest": ["python", "-u", "run_ingestion.py"],
        "backup": ["python", "-m", "jobs.run_backup"],
        "gate-paypal": ["python", "-m", "analytics.check_gate_paypal"],
        "gate-cassa": ["python", "-m", "analytics.check_gate_cassa",
                       "--start", "2025-12-31", "--end", "2026-12-21"],
        "gate-valuta": ["python", "-m", "analytics.check_gate_valuta"],
        "report": ["python", "-m", "report.run"],
    }


def test_job_defaults_are_the_spec_schedules():
    assert {j.setting: j.default for j in JOBS.values()} == {
        "SCHEDULE_INGEST": "0 7 * * *", "SCHEDULE_BACKUP": "30 7 * * *",
        "SCHEDULE_GATE_PAYPAL": "45 7 * * *", "SCHEDULE_GATE_CASH": "0 9 * * 1",
        "SCHEDULE_GATE_FX": "15 9 * * 1", "SCHEDULE_REPORT": "0 8 1 * *"}


def test_every_job_setting_is_registered_with_its_default():
    registered = {s.key: s for s in settings.all_settings()}
    for job in JOBS.values():
        assert registered[job.setting].default == job.default
    assert registered["SCHEDULER_JOB_TIMEOUT_MINUTES"].default == "120"


def test_cash_gate_dates_follow_the_app_timezone(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "Pacific/Auckland")
    # 23:30 UTC on 31 Dec is already 1 Jan in Auckland
    now = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)
    assert JOBS["gate-cassa"].argv(now)[-4:] == ["--start", "2026-12-31", "--end", "2027-01-01"]


def test_an_empty_schedule_disables_the_job_and_unset_uses_the_default(monkeypatch):
    from scheduler.jobs import schedule_of
    monkeypatch.delenv("SCHEDULE_INGEST", raising=False)
    assert schedule_of(JOBS["ingest"]) == "0 7 * * *"
    monkeypatch.setenv("SCHEDULE_INGEST", "")
    assert schedule_of(JOBS["ingest"]) is None
    monkeypatch.setenv("SCHEDULE_INGEST", " 5 4 * * * ")
    assert schedule_of(JOBS["ingest"]) == "5 4 * * *"


def test_env_example_documents_every_schedule_and_the_timeout():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for job in JOBS.values():
        assert re.search(rf"^{job.setting}=", text, re.M), job.setting
    assert re.search(r"^SCHEDULER_JOB_TIMEOUT_MINUTES=", text, re.M)


# ------------------------------------------------------------------------ subprocess runner

def test_spawn_streams_output_with_a_job_prefix(capsys):
    code = spawn_subprocess("demo", [sys.executable, "-c",
                                     "import sys; print('out'); print('err', file=sys.stderr)"], 30)
    out = capsys.readouterr().out
    assert code == 0
    assert "[demo] out" in out and "[demo] err" in out


def test_spawn_returns_the_exit_code():
    assert spawn_subprocess("demo", [sys.executable, "-c", "raise SystemExit(7)"], 30) == 7


def test_spawn_kills_a_job_that_overruns():
    code = spawn_subprocess("demo", [sys.executable, "-c", "import time; time.sleep(60)"], 0.5)
    assert code == TIMEOUT_EXIT


def test_spawn_of_a_missing_program_is_a_failure_not_a_crash():
    assert spawn_subprocess("demo", ["definitely-not-a-program-xyz"], 5) == 127


def test_subprocess_inherits_the_environment(monkeypatch, capsys):
    monkeypatch.setenv("SCHEDULER_TEST_VALUE", "visible")
    spawn_subprocess("demo", [sys.executable, "-c",
                              "import os; print(os.environ['SCHEDULER_TEST_VALUE'])"], 30)
    assert "[demo] visible" in capsys.readouterr().out


# ------------------------------------------------------------------------------------- CLI

def run_cli(argv, db, clock, spawner):
    return cli.main(argv, connect=lambda: db, clock=clock, spawn=spawner,
                    sleep=lambda s: None, close_connection=False)


def test_list_shows_schedule_next_and_last_run_without_secrets(db, clock, spawner, only, capsys,
                                                               monkeypatch):
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "super-secret-token-value")
    only(SCHEDULE_INGEST="0 7 * * *", SCHEDULE_BACKUP="30 7 * * *")
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', '2026-12-20T07:00:05+00:00', "
               "'2026-12-20T07:09:00+00:00', 'ok')")
    assert run_cli(["--list"], db, clock, spawner) == 0
    out = capsys.readouterr().out
    assert "ingest" in out and "0 7 * * *" in out
    assert "2026-12-21 07:00" in out           # next run
    assert "2026-12-20 07:00" in out and "ok" in out
    assert "disabled" in out.lower()           # the gates are off
    assert "super-secret-token-value" not in out
    assert spawner.calls == []


def test_list_survives_an_unreachable_database(clock, spawner, only, capsys):
    only(SCHEDULE_INGEST="0 7 * * *")

    def broken():
        raise OSError("down")

    assert cli.main(["--list"], connect=broken, clock=clock, spawn=spawner) == 0
    assert "ingest" in capsys.readouterr().out


def test_dry_run_prints_what_is_due_and_writes_nothing(db, clock, spawner, only, capsys):
    only(SCHEDULE_INGEST="0 7 * * *")
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', '2026-12-20T06:00:00+00:00', "
               "NULL, 'ok')")
    db.commit()
    clock.now = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
    assert run_cli(["--dry-run"], db, clock, spawner) == 0
    out = capsys.readouterr().out
    assert "ingest" in out and "run_ingestion.py" in out
    assert spawner.calls == []
    assert db.execute("SELECT COUNT(*) FROM scheduler_state").fetchone()[0] == 1
    assert db.execute("SELECT last_status FROM scheduler_state").fetchone()[0] == "ok"


def test_dry_run_with_nothing_due(db, clock, spawner, only, capsys):
    only()
    assert run_cli(["--dry-run"], db, clock, spawner) == 0
    assert "nothing" in capsys.readouterr().out.lower()


def test_run_executes_one_job_now_and_returns_its_exit_code(db, clock, spawner, only):
    only()
    spawner.codes["report"] = 4
    assert run_cli(["--run", "report"], db, clock, spawner) == 4
    assert spawner.names == ["report"]


def test_run_rejects_an_unknown_job(db, clock, spawner, capsys):
    assert run_cli(["--run", "nope"], db, clock, spawner) == 2
    assert "nope" in capsys.readouterr().err and spawner.calls == []


def test_a_mode_is_required():
    with pytest.raises(SystemExit):
        cli.main([])


def test_italian_catalog_has_every_english_key():
    import json
    en = json.loads((ROOT / "scheduler/locales/en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "scheduler/locales/it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it) and all(k.startswith("scheduler.") for k in en)


def test_run_refuses_while_another_job_runs(db, clock, spawner, only, capsys):
    only()
    db.execute("INSERT INTO scheduler_state VALUES ('ingest', ?, NULL, 'running')",
               (clock().isoformat(),))
    assert run_cli(["--run", "backup"], db, clock, spawner) == 4
    assert "another job is running" in capsys.readouterr().err.lower()
    assert spawner.calls == []


def test_timeout_setting_must_be_at_least_one_minute(monkeypatch):
    monkeypatch.setenv("SCHEDULER_JOB_TIMEOUT_MINUTES", "0")
    with pytest.raises(ValueError, match="at least 1"):
        settings.get("SCHEDULER_JOB_TIMEOUT_MINUTES")
    monkeypatch.setenv("SCHEDULER_JOB_TIMEOUT_MINUTES", "1")
    assert settings.get("SCHEDULER_JOB_TIMEOUT_MINUTES") == 1


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_timeout_kills_the_children_of_the_job_too(capfd):
    import os
    import time

    code = spawn_subprocess("demo", ["bash", "-c", "sleep 30 & echo child=$!; wait"], 1)
    assert code == TIMEOUT_EXIT
    pid = int(capfd.readouterr().out.split("child=")[1].split()[0])
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    os.kill(pid, 9)
    pytest.fail("the child of the job survived the timeout")


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_interrupting_the_wait_kills_the_job_and_its_children(capfd, monkeypatch):
    import os
    import subprocess
    import time

    real_wait = subprocess.Popen.wait
    calls = []

    def wait(self, timeout=None):
        if not calls:
            calls.append(1)
            time.sleep(0.6)  # let the job print its child's pid
            raise KeyboardInterrupt
        return real_wait(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", wait)
    with pytest.raises(KeyboardInterrupt):
        spawn_subprocess("demo", ["bash", "-c", "sleep 30 & echo child=$!; wait"], 60)
    pid = int(capfd.readouterr().out.split("child=")[1].split()[0])
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    os.kill(pid, 9)
    pytest.fail("the child of the interrupted job survived")


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM delivery is POSIX")
def test_sigterm_becomes_systemexit_in_loop_and_run_modes(monkeypatch):
    import os
    import signal

    previous = signal.getsignal(signal.SIGTERM)
    try:
        cli.install_sigterm()
        with pytest.raises(SystemExit) as stop:
            os.kill(os.getpid(), signal.SIGTERM)
            import time
            time.sleep(1)
        assert stop.value.code == 143
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_loop_and_run_install_the_sigterm_handler(db, clock, spawner, only, monkeypatch):
    only()
    installed = []
    monkeypatch.setattr(cli, "install_sigterm", lambda: installed.append(1))
    run_cli(["--run", "backup"], db, clock, spawner)
    run_cli(["--list"], db, clock, spawner)
    assert installed == [1]
