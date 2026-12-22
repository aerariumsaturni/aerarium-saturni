"""Monitor cycle: delivery bookkeeping, resend of the monthly report, loop, Compose shape.
Every value is invented; notification and resend are fakes."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from core import providers
from core.providers import Incident
from core.notify import DeliveryError, Message
from core.state import last_monitor_run
from monitor import run
from monitor.tests.conftest import NOW, add_job, add_provider_run

ROOT = Path(__file__).resolve().parents[2]


class FakeNotify:
    """Records messages; `plan` is a list of outcomes consumed in order: a list of channel ids
    (delivered), or an exception to raise. Past the end, delivers on `email`."""

    def __init__(self, *plan):
        self.plan = list(plan)
        self.attempts: list[Message] = []
        self.delivered: list[Message] = []

    def __call__(self, message: Message) -> list[str]:
        self.attempts.append(message)
        outcome = self.plan.pop(0) if self.plan else ["email"]
        if isinstance(outcome, Exception):
            raise outcome
        if outcome:
            self.delivered.append(message)
        return outcome


class FakeResend:
    def __init__(self, code: int = 0):
        self.code = code
        self.months: list[str] = []

    def __call__(self, month: str) -> int:
        self.months.append(month)
        return self.code


@pytest.fixture
def broken_ibkr(db, enable):
    """IBKR failed in the last nightly ingest; only ibkr is enabled."""
    enable("ibkr")
    job = add_job(db, "ingest", NOW - timedelta(hours=2), "failed", "steps failed: ibkr")
    add_provider_run(db, job, "ibkr", "failed", "ERROR connectors.ibkr: [1012] Token has expired")
    add_job(db, "backup", NOW - timedelta(hours=3))
    db.commit()


def _cycle(db, notify_fn, resend_fn=None, at=NOW, **kw):
    return run.cycle(db, at, notify_fn=notify_fn, resend_fn=resend_fn or FakeResend(), **kw)


def _incident_rows(db):
    return db.execute("SELECT key, notified_open_at, notified_close_at, closed_at "
                      "FROM incidents ORDER BY id").fetchall()


def test_first_cycle_sends_initial_state_once(db, broken_ibkr):
    notify = FakeNotify()
    assert _cycle(db, notify) == 0
    assert len(notify.delivered) == 1
    assert notify.delivered[0].type == "source_broken"
    assert "Initial check" in notify.delivered[0].title
    assert "[1012] Token has expired" in notify.delivered[0].text
    assert _incident_rows(db)[0][1] is not None  # notified_open_at set
    later = FakeNotify()
    assert _cycle(db, later, at=NOW + timedelta(minutes=15)) == 0
    assert later.attempts == []  # same incident, nothing more to say


def test_several_incidents_one_message_per_type(db, enable):
    enable("ibkr", "enablebanking")
    job = add_job(db, "ingest", NOW - timedelta(hours=1), "failed", "steps failed")
    add_provider_run(db, job, "ibkr", "failed", "[1012] Token has expired")
    add_provider_run(db, job, "enablebanking", "failed", "HTTP 401")
    add_job(db, "backup", NOW - timedelta(hours=2), "failed", "disk full")
    db.commit()
    # not the first cycle: incidents are grouped per alert type
    db.execute("INSERT INTO monitor_heartbeat (id, last_run_at) VALUES (1, ?)",
               ((NOW - timedelta(minutes=15)).isoformat(),))
    db.commit()
    notify = FakeNotify()
    _cycle(db, notify)
    assert [m.type for m in notify.delivered] == ["source_broken"]
    count = re.match(r"(\d+) things need fixing", notify.delivered[0].title)
    assert count and int(count.group(1)) >= 3  # all in one message, not one per incident


def test_quiet_cycle_sends_nothing(db, enable):
    enable("ecb")
    add_job(db, "ingest", NOW - timedelta(hours=1))
    add_job(db, "backup", NOW - timedelta(hours=1))
    db.execute("INSERT INTO fx_rates (date) VALUES (?)", (NOW.date().isoformat(),))
    db.commit()
    notify = FakeNotify()
    assert _cycle(db, notify) == 0
    assert notify.attempts == []


def test_failed_delivery_retried_next_cycle(db, broken_ibkr):
    down = DeliveryError([], {"email": "ConnectionError: refused"})
    notify = FakeNotify(down)
    assert _cycle(db, notify) == 4
    assert notify.delivered == [] and _incident_rows(db)[0][1] is None  # still pending
    assert last_monitor_run(db) is not None  # the monitor itself is alive
    assert _cycle(db, notify, at=NOW + timedelta(minutes=15)) == 0
    assert len(notify.attempts) == 2 and len(notify.delivered) == 1
    assert _incident_rows(db)[0][1] is not None
    assert _cycle(db, notify, at=NOW + timedelta(minutes=30)) == 0
    assert len(notify.attempts) == 2  # never repeated once delivered


def test_partial_delivery_marks_notified(db, broken_ibkr, caplog):
    notify = FakeNotify(DeliveryError(["webhook"], {"email": "ConnectionError: refused"}))
    with caplog.at_level("WARNING"):
        assert _cycle(db, notify) == 0
    assert _incident_rows(db)[0][1] is not None
    assert "email" in caplog.text
    assert _cycle(db, notify, at=NOW + timedelta(minutes=15)) == 0
    assert len(notify.attempts) == 1  # not retried: the working channel got it


def test_disabled_type_or_no_channel_counts_as_handled(db, broken_ibkr):
    notify = FakeNotify([])  # notify() returned [] — type disabled or no channels
    assert _cycle(db, notify) == 0
    assert _incident_rows(db)[0][1] is not None
    _cycle(db, notify, at=NOW + timedelta(minutes=15))
    assert len(notify.attempts) == 1  # not retried forever


def test_unexpected_notify_error_leaves_pending(db, broken_ibkr):
    notify = FakeNotify(RuntimeError("boom"))
    assert _cycle(db, notify) == 4
    assert _incident_rows(db)[0][1] is None


def test_recovery_is_announced_after_two_clean_cycles(db, broken_ibkr):
    notify = FakeNotify()
    _cycle(db, notify)
    db.execute("INSERT INTO provider_runs (job_run_id, provider_id, status, exit_code) "
               "SELECT id, 'ibkr', 'ok', 0 FROM job_runs WHERE job = 'ingest'")
    db.execute("DELETE FROM provider_runs WHERE status = 'failed'")
    db.execute("UPDATE job_runs SET status = 'ok', error = NULL WHERE job = 'ingest'")
    db.execute("INSERT INTO accounts (source, name, ultimo_fetch) VALUES ('ibkr', 'x', ?)",
               (NOW.date().isoformat(),))
    db.commit()
    _cycle(db, notify, at=NOW + timedelta(minutes=15))
    assert len(notify.delivered) == 1
    _cycle(db, notify, at=NOW + timedelta(minutes=30))
    assert [m.type for m in notify.delivered] == ["source_broken", "source_recovered"]
    assert _incident_rows(db)[0][2] is not None


def test_a_provider_whose_check_crashes_keeps_its_incidents_open(db, enable, monkeypatch):
    """The check crashing says nothing about the incident: no "recovered" message, and no new
    alert when the check works again."""
    enable("ibkr", "enablebanking")
    add_job(db, "backup", NOW - timedelta(hours=3))
    add_job(db, "ingest", NOW - timedelta(hours=2))
    db.commit()
    state = {"crash": False}

    def consent_check(ctx):
        if state["crash"]:
            raise RuntimeError("bug in the provider")
        return [Incident("consent:enablebanking:Invented Bank", "Consent expires", "d", "f",
                         "consent_expiring")]

    eb = providers.registry()["enablebanking"]
    monkeypatch.setattr(providers, "enabled", lambda: [dataclasses.replace(eb, extra_checks=consent_check)])
    notify = FakeNotify()
    _cycle(db, notify)
    assert len(notify.delivered) == 1 and "Consent expires" in notify.delivered[0].text  # initial state
    state["crash"] = True
    for step in range(1, 6):
        _cycle(db, notify, at=NOW + timedelta(minutes=15 * step))
    assert len(notify.delivered) == 1  # no "recovered"
    consent_rows = [r for r in _incident_rows(db) if r[0].startswith("consent:")]
    assert len(consent_rows) == 1 and consent_rows[0][3] is None  # still open
    state["crash"] = False
    _cycle(db, notify, at=NOW + timedelta(minutes=120))
    assert len(notify.delivered) == 1  # nothing new announced
    assert [r for r in _incident_rows(db) if r[0].startswith("consent:")] == consent_rows


def test_dry_run_writes_nothing(db, broken_ibkr, capsys):
    notify = FakeNotify()
    resend = FakeResend()
    assert _cycle(db, notify, resend, dry_run=True) == 0
    out = capsys.readouterr().out
    assert "[1012] Token has expired" in out and "source_broken" in out
    assert notify.attempts == [] and resend.months == []
    assert db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 0
    assert last_monitor_run(db) is None


def test_heartbeat_updated(db, enable):
    enable("ecb")
    db.commit()
    _cycle(db, FakeNotify())
    assert last_monitor_run(db) == NOW
    later = NOW + timedelta(minutes=15)
    _cycle(db, FakeNotify(), at=later)
    assert last_monitor_run(db) == later
    assert db.execute("SELECT COUNT(*) FROM monitor_heartbeat").fetchone()[0] == 1


# --- resend of the monthly report ---------------------------------------------------------

def _sent(db, month: str, version: str, flagged: list[str], at: datetime = NOW):
    db.execute("INSERT INTO reports_sent (month, sent_at, version, manual_incomplete, open_incidents) "
               "VALUES (?, ?, ?, ?, 0)", (month, at.isoformat(), version, json.dumps(flagged)))
    db.commit()


def _accept(db, provider_id: str, received: datetime):
    db.execute("INSERT INTO manual_uploads (provider_id, received_at, origin, status) "
               "VALUES (?, ?, 'upload', 'accepted')", (provider_id, received.isoformat()))
    db.commit()


@pytest.fixture
def manual(db, enable, monkeypatch):
    enable("ecb", "alpiancsv")
    monkeypatch.setenv("APP_TIMEZONE", "UTC")


def test_resend_after_manual_upload_once(db, manual):
    _sent(db, "2026-11", "normal", ["alpiancsv"], at=datetime(2026, 12, 1, 8, tzinfo=timezone.utc))
    resend = FakeResend()
    assert run.resend_if_due(db, NOW, resend) is None and resend.months == []  # still missing
    _accept(db, "alpiancsv", datetime(2026, 12, 3, 9, tzinfo=timezone.utc))
    assert run.resend_if_due(db, NOW, resend) == "2026-11"
    assert resend.months == ["2026-11"]
    _sent(db, "2026-11", "updated", [])  # what report.run records after sending
    assert run.resend_if_due(db, NOW, resend) is None and resend.months == ["2026-11"]


def test_cycle_runs_the_resend(db, manual):
    _sent(db, "2026-11", "normal", ["alpiancsv"], at=datetime(2026, 12, 1, 8, tzinfo=timezone.utc))
    _accept(db, "alpiancsv", datetime(2026, 12, 3, 9, tzinfo=timezone.utc))
    resend = FakeResend()
    _cycle(db, FakeNotify(), resend)
    assert resend.months == ["2026-11"]
    assert _cycle(db, FakeNotify(), FakeResend(4), at=NOW + timedelta(minutes=15)) == 4


@pytest.mark.parametrize("version,flagged", [
    ("updated", ["alpiancsv"]),   # the last report is already the updated one
    ("normal", []),               # nothing was flagged (or the banner was off)
])
def test_no_resend_if_not_needed(db, manual, version, flagged):
    _sent(db, "2026-11", version, flagged)
    _accept(db, "alpiancsv", datetime(2026, 12, 3, tzinfo=timezone.utc))
    resend = FakeResend()
    assert run.resend_if_due(db, NOW, resend) is None and resend.months == []


def test_no_resend_if_already_complete_means_updated_row_exists(db, manual):
    _sent(db, "2026-11", "normal", ["alpiancsv"])
    _sent(db, "2026-11", "updated", [])
    _sent(db, "2026-11", "normal", ["alpiancsv"])  # a manual rerun after the updated one
    _accept(db, "alpiancsv", datetime(2026, 12, 3, tzinfo=timezone.utc))
    resend = FakeResend()
    assert run.resend_if_due(db, NOW, resend) is None


def test_no_resend_for_an_old_month_or_a_disabled_flagged_provider(db, manual, enable):
    _sent(db, "2026-11", "normal", ["alpiancsv"])
    _sent(db, "2026-10", "normal", ["alpiancsv"])  # an older month re-run by hand, recorded last
    _accept(db, "alpiancsv", datetime(2026, 12, 3, tzinfo=timezone.utc))
    resend = FakeResend()
    assert run.resend_if_due(db, NOW, resend) is None
    db.execute("DELETE FROM reports_sent WHERE month = '2026-10'")
    db.commit()
    enable("ecb")  # the flagged provider is off now: it can never be complete
    assert run.resend_if_due(db, NOW, resend) is None and resend.months == []


def test_no_resend_when_the_resend_type_is_disabled(db, manual, monkeypatch):
    monkeypatch.setenv("NOTIFY_MONTHLY_REPORT_RESEND_ENABLED", "false")
    _sent(db, "2026-11", "normal", ["alpiancsv"])
    _accept(db, "alpiancsv", datetime(2026, 12, 3, tzinfo=timezone.utc))
    resend = FakeResend()
    assert run.resend_if_due(db, NOW, resend) is None and resend.months == []


def test_failed_resend_is_reported_not_recorded(db, manual):
    _sent(db, "2026-11", "normal", ["alpiancsv"])
    _accept(db, "alpiancsv", datetime(2026, 12, 3, tzinfo=timezone.utc))
    resend = FakeResend(4)
    assert run.resend_if_due(db, NOW, resend) is None and resend.months == ["2026-11"]


class RecordingResend(FakeResend):
    """Like `report.run`: every attempt records a `report` job run, `failed` when the code is not 0."""

    def __init__(self, db, code: int, at: datetime = NOW):
        super().__init__(code)
        self.db, self.at = db, at

    def __call__(self, month: str) -> int:
        add_job(self.db, "report", self.at, "ok" if self.code == 0 else "failed",
                None if self.code == 0 else f"exit code {self.code}")
        self.db.commit()
        return super().__call__(month)


def test_failed_resend_waits_before_trying_again(db, manual):
    """With every channel down each attempt rebuilds the whole report and fails: it is tried
    again after RESEND_RETRY_HOURS, not at every cycle."""
    _sent(db, "2026-11", "normal", ["alpiancsv"], at=datetime(2026, 12, 1, 8, tzinfo=timezone.utc))
    _accept(db, "alpiancsv", datetime(2026, 12, 3, 9, tzinfo=timezone.utc))
    resend = RecordingResend(db, 4)
    assert run.resend_if_due(db, NOW, resend) is None and resend.months == ["2026-11"]
    for minutes in (15, 30, 60 * run.RESEND_RETRY_HOURS - 1):
        assert run.resend_if_due(db, NOW + timedelta(minutes=minutes), resend) is None
    assert resend.months == ["2026-11"]
    retry = NOW + timedelta(hours=run.RESEND_RETRY_HOURS)
    resend.code, resend.at = 0, retry
    assert run.resend_if_due(db, retry, resend) == "2026-11"
    assert resend.months == ["2026-11", "2026-11"]


def test_default_resend_calls_the_report_job(monkeypatch):
    seen = {}
    import report.run as report_run
    monkeypatch.setattr(report_run, "main", lambda argv: seen.setdefault("argv", argv) and 0)
    assert run._resend("2026-11") == 0
    assert seen["argv"] == ["--mese", "2026-11", "--updated"]


# --- main / loop ---------------------------------------------------------------------------

def test_main_once_runs_one_cycle(db, enable, monkeypatch):
    enable("ecb")
    seen = []
    monkeypatch.setattr(run, "cycle", lambda conn, now, **kw: seen.append(kw) or 0)
    closed = []
    fake = types.SimpleNamespace(close=lambda: closed.append(True), rollback=lambda: None)
    assert run.main([], connect=lambda: fake) == 0
    assert seen == [{"dry_run": False}] and closed == [True]
    assert run.main(["--dry-run"], connect=lambda: fake) == 0
    assert seen[-1] == {"dry_run": True}


def test_main_once_reports_database_down(monkeypatch):
    def down():
        raise OSError("connection refused")
    assert run.main([], connect=down) == 3


def test_main_once_survives_a_crashing_cycle(db, monkeypatch):
    def crash(conn, now, **kw):
        raise RuntimeError("boom")
    monkeypatch.setattr(run, "cycle", crash)
    assert run.main([], connect=lambda: db) == 1


def test_loop_survives_a_crashing_cycle(db, monkeypatch, caplog):
    calls = {"cycle": 0, "sleep": []}

    def flaky(conn, now, **kw):
        calls["cycle"] += 1
        if calls["cycle"] == 1:
            raise RuntimeError("boom")
        return 0

    def sleep(seconds):
        calls["sleep"].append(seconds)
        if len(calls["sleep"]) == 3:
            raise KeyboardInterrupt

    monkeypatch.setenv("MONITOR_INTERVAL_MINUTES", "5")
    monkeypatch.setattr(run, "cycle", flaky)
    attempts = []

    def connect():
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("db down")
        return db

    with caplog.at_level("ERROR"):
        assert run.main(["--loop"], connect=connect, sleep=sleep) == 0
    assert calls["sleep"] == [300, 300, 300]       # one sleep after every iteration, good or bad
    assert len(attempts) == 3 and calls["cycle"] == 2
    assert "db down" in caplog.text and "boom" in caplog.text


# --- Compose -------------------------------------------------------------------------------

def _compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def test_compose_monitor_service_shape():
    monitor = _compose()["services"]["monitor"]
    assert monitor["build"]["dockerfile"] == "worker/Dockerfile"
    assert monitor["restart"] == "unless-stopped"
    assert monitor["entrypoint"] == ["python", "-u", "-m", "monitor.run"]
    assert monitor["command"] == ["--loop"]
    assert monitor["env_file"] in (".env", [".env"])
    assert "profiles" not in monitor  # starts with `docker compose up -d`
    assert "ports" not in monitor
    assert "./secrets:/app/secrets:ro" in monitor["volumes"]
    assert "./data:${MONITOR_DISK_PATH:-/data}:ro" in monitor["volumes"]
    assert monitor["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert monitor["environment"]["POSTGRES_HOST"] == "postgres"


def test_compose_is_host_neutral():
    for name, service in _compose()["services"].items():
        for volume in service.get("volumes", []):
            source = volume.split(":")[0]
            assert not re.match(r"^(/|~|[A-Za-z]:[\\/])", source), f"{name}: host path in volume {volume!r}"
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name}: port {port!r} not on loopback"
        if "build" in service:
            context = service["build"] if isinstance(service["build"], str) else service["build"]["context"]
            assert context.startswith("."), f"{name}: build context {context!r} is not relative"
    for dockerfile in ROOT.glob("*/Dockerfile"):
        for line in dockerfile.read_text(encoding="utf-8").splitlines():
            if line.startswith("FROM "):
                image = line.split()[1]
                assert re.match(r"^(python:[\w.-]+|node:[\w.-]+|postgres:[\w.-]+)$", image), \
                    f"{dockerfile.parent.name}: base image {image!r} is not an official multi-arch image"


def test_report_image_ships_the_monitor():
    dockerfile = (ROOT / "worker" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY monitor /app/monitor" in dockerfile


def test_loop_reads_the_interval_saved_between_two_cycles(db, monkeypatch, settings_folder):
    from core import overrides

    monkeypatch.setenv("MONITOR_INTERVAL_MINUTES", "5")
    monkeypatch.setattr(run, "cycle", lambda conn, now, **kw: 0)
    sleeps: list[int] = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            overrides.save({"MONITOR_INTERVAL_MINUTES": "7"})    # saved from the page
        if len(sleeps) == 3:
            raise KeyboardInterrupt

    assert run.main(["--loop"], connect=lambda: db, sleep=sleep) == 0
    assert sleeps == [300, 420, 420]


def test_a_value_saved_between_two_cycles_is_seen_by_the_second(db, monkeypatch, settings_folder):
    from core import overrides

    monkeypatch.setenv("NOTIFY_EMAIL_FROM", "env@example.com")
    seen: list[str] = []
    monkeypatch.setattr(run, "cycle", lambda conn, now, **kw: seen.append(
        os.environ.get("NOTIFY_EMAIL_FROM", "")) or 0)
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            overrides.save({"NOTIFY_EMAIL_FROM": "page@example.com"})
        else:
            raise KeyboardInterrupt

    run.main(["--loop"], connect=lambda: db, sleep=sleep)
    assert seen == ["env@example.com", "page@example.com"]
