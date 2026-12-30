"""Core checks: every rule, with a fixed clock and invented data."""

from __future__ import annotations

import ast
import importlib.util
import logging
from collections import namedtuple
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core import i18n, providers
from core.providers import CheckContext, Fix, Incident
from core.tests.pglike import PgLikeConnection
from monitor import checks
from tools.leakcheck import load_default_terms
from monitor.tests.conftest import NOW, add_account, add_job, add_provider_run

ROOT = Path(__file__).resolve().parents[2]
Usage = namedtuple("Usage", "total used free")
FORBIDDEN = ("ssh", "systemctl", ".ts.net", "/home/", "/Users/", "C:\\", "scripts/",
             ".sh", ".venv", "cp ", "chmod")


def _by_key(incidents):
    return {i.key: i for i in incidents}


def _ago(**kw) -> datetime:
    return NOW - timedelta(**kw)


def _fresh_ibkr(db, days_ago: int = 0):
    add_account(db, "ibkr", "acct-1", "Invented Broker", (NOW.date() - timedelta(days=days_ago)).isoformat())


# ---------------------------------------------------------------- ingest runs

@pytest.mark.parametrize("lang", ["en", "it"])
def test_ibkr_1012_incident_has_token_steps_it_and_en(db, enable, ctx, lang):
    enable("ibkr", "ecb")
    _fresh_ibkr(db)
    run = add_job(db, "ingest", _ago(hours=2), "failed")
    add_provider_run(db, run, "ibkr", "failed", "ERROR connectors.ibkr: Fetch IBKR fallito: [1012] Token has expired")
    add_provider_run(db, run, "ecb", "ok")
    [incident] = checks.provider_failures(ctx(lang))
    assert incident.key == "ingest:ibkr" and incident.alert_type == "source_broken"
    assert "[1012] Token has expired" in incident.detail
    assert "IBKR_FLEX_TOKEN" in incident.fix_steps
    command = re.search(r"docker compose run --rm -e INGESTION_SKIP=(\S+) ingestion", incident.fix_steps)
    assert command, incident.fix_steps
    skipped = set(command.group(1).split(","))
    assert "ibkr" not in skipped and {"ecb", "enablebanking", "paypal", "categorie"} <= skipped
    if lang == "it":
        assert incident.fix_steps != checks.provider_failures(ctx("en"))[0].fix_steps


def test_unknown_error_gets_generic_rerun_fix(db, enable, ctx):
    enable("ecb")
    run = add_job(db, "ingest", _ago(hours=2), "failed")
    add_provider_run(db, run, "ecb", "failed", "ERROR connection reset")
    [incident] = checks.provider_failures(ctx())
    assert "-e INGESTION_SKIP=" in incident.fix_steps and "ingestion" in incident.fix_steps
    assert "connection reset" in incident.detail


def test_only_last_ingest_run_counts(db, enable, ctx):
    enable("ibkr")
    old = add_job(db, "ingest", _ago(days=1, hours=2), "failed")
    add_provider_run(db, old, "ibkr", "failed", "ERROR [1012] Token has expired")
    last = add_job(db, "ingest", _ago(hours=2), "ok")
    add_provider_run(db, last, "ibkr", "ok")
    assert checks.provider_failures(ctx()) == []


def test_provider_skipped_in_the_last_run_keeps_its_last_outcome(db, enable, ctx):
    """The fix steps rerun one provider with INGESTION_SKIP=<every other step>: the others are
    `skipped` in that run, which says nothing about them, so their incidents stay open."""
    enable("ibkr", "enablebanking")
    nightly = add_job(db, "ingest", _ago(hours=5), "failed")
    add_provider_run(db, nightly, "ibkr", "failed", "ERROR [1012] Token has expired")
    add_provider_run(db, nightly, "enablebanking", "partial", "PROVIDER_PARTIAL skipped=1 total=3")
    rerun = add_job(db, "ingest", _ago(hours=1), "ok")
    add_provider_run(db, rerun, "ibkr", "ok")
    add_provider_run(db, rerun, "enablebanking", "skipped")
    assert [i.key for i in checks.provider_failures(ctx())] == ["ingest:enablebanking"]


def test_step_absent_from_the_last_run_is_not_reported(db, enable, ctx):
    enable("ecb")
    old = add_job(db, "ingest", _ago(days=3), "failed")
    add_provider_run(db, old, "retired-step", "failed", "ERROR gone")
    last = add_job(db, "ingest", _ago(hours=2), "ok")
    add_provider_run(db, last, "ecb", "ok")
    assert checks.provider_failures(ctx()) == []


def test_partial_run_is_an_incident_like_failed(db, enable, ctx):
    enable("enablebanking")
    run = add_job(db, "ingest", _ago(hours=2), "ok")
    line = "PROVIDER_PARTIAL skipped=2 total=5 reasons=HTTP 400 x1, HTTP 429 x1"
    add_provider_run(db, run, "enablebanking", "partial", line)
    [incident] = checks.provider_failures(ctx())
    assert incident.key == "ingest:enablebanking"
    assert "skipped" in incident.title.lower()
    assert line in incident.detail
    assert "INGESTION_SKIP=" in incident.fix_steps


def test_pipeline_step_failure_is_reported_without_a_provider(db, enable, ctx):
    enable("ecb")
    run = add_job(db, "ingest", _ago(hours=2), "failed")
    add_provider_run(db, run, "categorie", "failed", "ERROR rule table empty")
    [incident] = checks.provider_failures(ctx())
    assert incident.key == "ingest:categorie" and "categorie" in incident.title


def test_disabled_provider_not_checked(db, enable, ctx):
    enable()  # every provider off
    run = add_job(db, "ingest", _ago(hours=2), "failed")
    add_provider_run(db, run, "ibkr", "failed", "ERROR [1012] Token has expired")
    _fresh_ibkr(db, days_ago=30)
    assert checks.provider_failures(ctx()) == []
    assert checks.stale_providers(ctx()) == []


def test_ingest_not_run_after_26h(db, ctx):
    assert [i.key for i in checks.ingest_not_run(ctx())] == ["ingest:not-run"]  # nothing recorded
    add_job(db, "ingest", _ago(hours=27), "ok")
    assert [i.key for i in checks.ingest_not_run(ctx())] == ["ingest:not-run"]
    add_job(db, "ingest", _ago(hours=25), "ok")
    assert checks.ingest_not_run(ctx()) == []


def test_missing_monitor_tables_give_no_incidents(enable):
    import sqlite3
    enable("ibkr", "ecb")
    empty = CheckContext(conn=sqlite3.connect(":memory:"), now=NOW, lang="en")
    for check in (checks.ingest_not_run, checks.provider_failures, checks.failed_jobs,
                  checks.backup_stale, checks.rejected_uploads):
        assert check(empty) == []


# ------------------------------------------------------------------ staleness

def test_stale_ibkr_threshold_4_days(db, enable, ctx):
    enable("ibkr")
    _fresh_ibkr(db, days_ago=4)
    assert checks.stale_providers(ctx()) == []
    db.execute("UPDATE accounts SET ultimo_fetch = ?", ((NOW.date() - timedelta(days=5)).isoformat(),))
    [incident] = checks.stale_providers(ctx())
    assert incident.key == "stale:ibkr"
    assert "5 days" in incident.detail and "4 days" in incident.detail


def test_stale_data_date_is_the_latest_of_all_sources(db, enable, ctx):
    enable("ibkr")
    _fresh_ibkr(db, days_ago=30)
    db.execute("INSERT INTO net_worth_snapshots VALUES (?)", ((NOW.date() - timedelta(days=1)).isoformat(),))
    assert checks.stale_providers(ctx()) == []


def test_stale_uses_per_provider_tables_and_override(db, enable, ctx, monkeypatch):
    enable("ecb", "benchmark")
    db.execute("INSERT INTO fx_rates VALUES (?)", ((NOW.date() - timedelta(days=8)).isoformat(),))
    db.execute("INSERT INTO benchmark_prices VALUES (?)", ((NOW.date() - timedelta(days=7)).isoformat(),))
    assert [i.key for i in checks.stale_providers(ctx())] == ["stale:ecb"]  # limits: ecb 7, benchmark 7
    monkeypatch.setenv("PROVIDER_ECB_FRESHNESS_DAYS", "9")
    assert checks.stale_providers(ctx()) == []


def test_christmas_and_easter_are_not_stale(db, enable, ctx):
    """Data of 24 December, then of the 29th, read on the morning of the 30th: 6 days old
    until then. One failed run on top (7 days) is `ingest:`'s business, not a stale source."""
    enable("ecb", "benchmark")
    for days, expected in ((6, []), (7, []), (8, ["stale:benchmark", "stale:ecb"])):
        day = (NOW.date() - timedelta(days=days)).isoformat()
        for table in ("fx_rates", "benchmark_prices"):
            db.execute(f"DELETE FROM {table}")
            db.execute(f"INSERT INTO {table} VALUES (?)", (day,))
        assert sorted(i.key for i in checks.stale_providers(ctx())) == expected


def test_provider_without_any_data_is_stale(db, enable, ctx):
    enable("ibkr")
    [incident] = checks.stale_providers(ctx())
    assert incident.key == "stale:ibkr" and "no data" in incident.detail.lower()


def test_stale_with_a_known_last_error_uses_its_diagnosis(db, enable, ctx):
    enable("ibkr")
    _fresh_ibkr(db, days_ago=9)
    run = add_job(db, "ingest", _ago(hours=2), "failed")
    add_provider_run(db, run, "ibkr", "failed", "ERROR [1012] Token has expired")
    [incident] = checks.stale_providers(ctx())
    assert "IBKR_FLEX_TOKEN" in incident.fix_steps


def test_no_alert_when_every_bank_is_switched_off(db, enable, ctx, monkeypatch, tmp_path):
    """Off on purpose: nothing new is expected. The provider itself stays on."""
    import json
    enable("enablebanking")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "secrets").mkdir()
    monkeypatch.delenv("ENABLEBANKING_SESSION_FILE", raising=False)
    session = tmp_path / "secrets" / "eb_session.json"
    session.write_text(json.dumps({"account_uids": ["a", "b"], "banche": {
        "Example Bank": {"account_uids": ["a"]}, "Other Bank": {"account_uids": ["b"]}}}), encoding="utf-8")
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "example-bank")
    assert [i.key for i in checks.stale_providers(ctx())] == ["stale:enablebanking"]
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "example-bank,other-bank")
    assert checks.stale_providers(ctx()) == []
    session.write_text("{", encoding="utf-8")          # unknown is not "off"
    assert [i.key for i in checks.stale_providers(ctx())] == ["stale:enablebanking"]


def test_manual_provider_never_stale(db, enable, ctx):
    enable("alpiancsv")
    add_account(db, "alpiancsv", "acct-9", "Invented Bank", "2020-01-01")
    assert checks.stale_providers(ctx()) == []


# ------------------------------------------------------------ jobs and backup

def test_failed_backup_job_and_stale_backup(db, ctx):
    add_job(db, "backup", _ago(hours=30), "ok")
    add_job(db, "backup", _ago(hours=3), "failed", "ERROR pg_dump: connection refused")
    jobs = _by_key(checks.failed_jobs(ctx()))
    assert set(jobs) == {"job:backup"} and "connection refused" in jobs["job:backup"].detail
    assert "docker compose run --rm backup" in jobs["job:backup"].fix_steps
    assert [i.key for i in checks.backup_stale(ctx())] == ["backup:stale"]  # last ok run is 30 h old
    add_job(db, "backup", _ago(hours=1), "ok")
    assert checks.backup_stale(ctx()) == [] and checks.failed_jobs(ctx()) == []


def test_no_backup_ever_recorded_is_stale(db, ctx):
    add_job(db, "ingest", _ago(hours=1), "ok")
    [incident] = checks.backup_stale(ctx())
    assert incident.key == "backup:stale"


def test_failed_ingest_job_without_provider_row_is_reported_once(db, ctx):
    run = add_job(db, "ingest", _ago(hours=1), "failed", "ERROR could not start")
    assert [i.key for i in checks.failed_jobs(ctx())] == ["job:ingest"]
    add_provider_run(db, run, "ecb", "failed", "ERROR boom")
    assert checks.failed_jobs(ctx()) == []  # provider_failures owns it now


def test_unknown_job_gets_generic_text(db, ctx):
    add_job(db, "gate-example", _ago(hours=1), "failed", "ERROR check failed")
    [incident] = checks.failed_jobs(ctx())
    assert incident.key == "job:gate-example" and "gate-example" in incident.title


# ----------------------------------------------------------------------- disk

def test_disk_check_skipped_when_path_missing(db, ctx, monkeypatch, tmp_path):
    monkeypatch.setenv("MONITOR_DISK_PATH", str(tmp_path / "does-not-exist"))
    assert checks.disk_full(ctx()) == []


def test_disk_full_above_threshold(db, ctx, monkeypatch, tmp_path):
    monkeypatch.setenv("MONITOR_DISK_PATH", str(tmp_path))
    monkeypatch.setenv("MONITOR_DISK_ALERT_PERCENT", "85")
    monkeypatch.setattr(checks.shutil, "disk_usage", lambda path: Usage(100, 86, 14))
    [incident] = checks.disk_full(ctx())
    assert incident.key == "disk:full" and "86%" in incident.detail
    monkeypatch.setattr(checks.shutil, "disk_usage", lambda path: Usage(100, 85, 15))
    assert checks.disk_full(ctx()) == []


# -------------------------------------------------------------------- uploads

def _upload(db, at: datetime, status: str, message: str = "invented message"):
    db.execute("INSERT INTO manual_uploads (provider_id, received_at, origin, status, http_status, "
               "message) VALUES ('alpiancsv', ?, 'upload', ?, ?, ?)",
               (at.isoformat(), status, 200 if status == "accepted" else 422, message))


def test_rejected_upload_cleared_by_later_accept(db, enable, ctx):
    enable("alpiancsv")
    _upload(db, _ago(days=2), "rejected", "the file has no balance column")
    [incident] = checks.rejected_uploads(ctx())
    assert incident.key == "upload-rejected:alpiancsv" and incident.alert_type == "manual_upload_rejected"
    assert "no balance column" in incident.detail
    _upload(db, _ago(days=1), "accepted")
    assert checks.rejected_uploads(ctx()) == []


def test_rejected_upload_of_disabled_provider_ignored(db, enable, ctx):
    enable("ecb")
    _upload(db, _ago(days=2), "rejected")
    assert checks.rejected_uploads(ctx()) == []


# ------------------------------------------------------------------ run_checks

def test_run_checks_runs_core_checks_then_provider_extras(db, enable, ctx, monkeypatch):
    enable("ecb")
    add_job(db, "ingest", _ago(hours=30), "ok")
    calls = []

    def extra(c):
        calls.append(c.lang)
        return [Incident("extra:one", "Extra", "d", "f")]

    fake = providers.Provider(id="fake", name_key="fake.name", kind="automatic",
                              ingest_module=None, extra_checks=extra)
    monkeypatch.setattr(providers, "enabled", lambda: [fake])
    keys = [i.key for i in checks.run_checks(ctx("it"))]
    assert keys[0] == "ingest:not-run" and keys[-1] == "extra:one" and calls == ["it"]


def test_a_crashing_extra_check_does_not_stop_the_others(db, enable, ctx, monkeypatch):
    def boom(c):
        raise RuntimeError("bug in a provider")

    bad = providers.Provider(id="bad", name_key="bad.name", kind="automatic", ingest_module=None,
                             extra_checks=boom)
    good = providers.Provider(id="good", name_key="good.name", kind="automatic", ingest_module=None,
                              extra_checks=lambda c: [Incident("extra:ok", "t", "d", "f")])
    monkeypatch.setattr(providers, "enabled", lambda: [bad, good])
    assert "extra:ok" in [i.key for i in checks.run_checks(ctx())]


def test_collect_checks_names_the_providers_whose_extra_checks_crashed(db, enable, ctx, monkeypatch):
    def boom(c):
        raise RuntimeError("bug in a provider")

    bad = providers.Provider(id="bad", name_key="bad.name", kind="automatic", ingest_module=None,
                             extra_checks=boom)
    good = providers.Provider(id="good", name_key="good.name", kind="automatic", ingest_module=None,
                              extra_checks=lambda c: [Incident("extra:good:ok", "t", "d", "f")])
    monkeypatch.setattr(providers, "enabled", lambda: [bad, good])
    result = checks.collect_checks(ctx())
    assert result.crashed == ("bad",)
    assert "extra:good:ok" in [i.key for i in result.incidents]
    assert checks.collect_checks(ctx()).incidents == checks.run_checks(ctx())


def test_an_extra_check_key_that_does_not_name_its_provider_is_logged(db, enable, ctx, monkeypatch, caplog):
    fake = providers.Provider(id="fake", name_key="fake.name", kind="automatic", ingest_module=None,
                              extra_checks=lambda c: [Incident("extra:one", "t", "d", "f"),
                                                      Incident("extra:fake:two", "t", "d", "f")])
    monkeypatch.setattr(providers, "enabled", lambda: [fake])
    with caplog.at_level(logging.WARNING, logger="monitor.checks"):
        keys = [i.key for i in checks.run_checks(ctx())]
    assert "extra:one" in keys and "extra:fake:two" in keys  # still reported
    assert "extra:one" in caplog.text and "extra:fake:two" not in caplog.text


def test_an_extra_check_failing_on_sql_does_not_abort_the_transaction(db, enable, monkeypatch):
    """On Postgres a failed statement aborts the transaction: without a rollback every later
    query of the cycle failed too, so one provider's SQL bug crashed every monitor cycle."""
    enable()

    def bad_sql(c):
        c.conn.execute("SELECT no_such_column FROM accounts")
        return []

    def reads_accounts(c):
        count = c.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        return [Incident("extra:ok", f"{count} accounts", "d", "f")]

    bad = providers.Provider(id="bad", name_key="bad.name", kind="automatic", ingest_module=None,
                             extra_checks=bad_sql)
    good = providers.Provider(id="good", name_key="good.name", kind="automatic", ingest_module=None,
                              extra_checks=reads_accounts)
    monkeypatch.setattr(providers, "enabled", lambda: [bad, good])
    monkeypatch.setattr(checks, "CORE_CHECKS", ())  # they ask Postgres' catalog; not the point here
    pg = PgLikeConnection(db)
    found = checks.run_checks(CheckContext(conn=pg, now=NOW, lang="en"))
    assert "extra:ok" in [i.key for i in found]
    assert pg.execute("SELECT COUNT(*) FROM incidents").fetchone() == (0,)  # the cycle can go on


def test_no_secret_in_incident_texts(db, enable, ctx, monkeypatch):
    enable("ibkr")
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "abcdef123456")
    _fresh_ibkr(db)
    run = add_job(db, "ingest", _ago(hours=2), "failed")
    add_provider_run(db, run, "ibkr", "failed",
                     "ERROR call failed token=abcdef123456 session 123e4567-e89b-12d3-a456-426614174000")
    add_job(db, "backup", _ago(hours=1), "failed", "ERROR secret abcdef123456 leaked")
    found = checks.run_checks(ctx())
    assert {"ingest:ibkr", "job:backup"} <= {i.key for i in found}
    blob = json.dumps([[i.title, i.detail, i.fix_steps] for i in found])
    assert "abcdef123456" not in blob and "123e4567-e89b-12d3-a456-426614174000" not in blob


def test_fix_steps_have_no_host_specific_text():
    merged = i18n._merged()
    fix_keys = [k for k in merged["en"] if ".fix." in k]
    assert len(fix_keys) >= 8
    for lang in i18n.available_languages():
        for key in fix_keys:
            text = i18n.t(key, lang)
            for bad in (*FORBIDDEN, *(load_default_terms() or [])):
                assert bad.lower() not in text.lower(), f"{key} ({lang}) contains a forbidden term"


def test_diagnoses_return_fixes_that_exist_in_every_language():
    samples = {"ibkr": ["[1012] Token has expired", "[1015] bad token", "[1014] query invalid"],
               "enablebanking": ["HTTP 401 Unauthorized", "reasons=HTTP 403 x2"]}
    for pid, errors in samples.items():
        provider = providers.get_provider(pid)
        for error in errors:
            fix = provider.diagnose(error)
            assert isinstance(fix, Fix), (pid, error)
            for lang in i18n.available_languages():
                for key in (fix.title_key, fix.steps_key):
                    assert i18n.t(key, lang) != key
        assert provider.diagnose("something unrelated") is None
    assert providers.get_provider("ibkr").diagnose("HTTP 401") is None


def test_pipeline_steps_match_the_ingestion_job():
    spec = importlib.util.spec_from_file_location("run_ingestion_under_test",
                                                  ROOT / "jobs" / "run_ingestion.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert set(providers.PIPELINE_STEPS) == set(module.PIPELINE_STEPS)


# ------------------------------------------------------------ alert types in the checks

def _alert_type_values(path: Path):
    """Every `alert_type` a module hands to `Incident(...)` / `_incident(...)`: keyword or fifth
    positional argument."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("Incident", "_incident")):
            continue
        values = [kw.value for kw in node.keywords if kw.arg == "alert_type"]
        values += node.args[4:5]
        for value in values:
            if ast.unparse(value) in ("alert_type", "incident.alert_type"):
                continue  # `_incident` and `_clean` forward a type that is checked where it is set
            yield path, node.lineno, value


def test_every_alert_type_emitted_by_the_checks_is_registered():
    """An unregistered type would make `notify` raise at every cycle (a contributor's typo)."""
    from core.notify import alert_types
    registered = {t.id for t in alert_types()}
    root = Path(checks.__file__).resolve().parents[1]
    modules = [Path(checks.__file__)] + sorted((root / "connectors").glob("*/provider.py"))
    seen = 0
    for module in modules:
        for path, line, value in _alert_type_values(module):
            assert isinstance(value, ast.Constant) and value.value in registered, (
                f"{path.relative_to(root)}:{line}: alert_type {ast.unparse(value)} is not a "
                f"registered alert type (use a literal id from core.notify)")
            seen += 1
    assert seen >= 2  # rejected uploads and consents


# ------------------------------------------------- partial runs asked from the settings page

def test_a_partial_ingest_neither_satisfies_nor_breaks_the_daily_checks(db, enable, ctx):
    """`run_ingestion.py --only` is recorded as `ingest-partial`. A daily ingest that is owed
    stays owed, and a daily failure stays open, whatever the partial runs did after it."""
    enable("ibkr", "enablebanking")
    nightly = add_job(db, "ingest", _ago(hours=30), "failed")
    add_provider_run(db, nightly, "ibkr", "failed", "ERROR [1012] Token has expired")
    add_provider_run(db, nightly, "enablebanking", "ok")
    partial = add_job(db, "ingest-partial", _ago(hours=1), "ok")
    add_provider_run(db, partial, "ibkr", "ok")                  # fixes ibkr, only for the page
    assert [i.key for i in checks.ingest_not_run(ctx())] == ["ingest:not-run"]   # 30 h: still owed
    assert [i.key for i in checks.provider_failures(ctx())] == ["ingest:ibkr"]   # still open


def test_a_failed_partial_ingest_opens_no_incident(db, enable, ctx):
    enable("ibkr", "enablebanking")
    nightly = add_job(db, "ingest", _ago(hours=2), "ok")
    add_provider_run(db, nightly, "ibkr", "ok")
    add_provider_run(db, nightly, "enablebanking", "ok")
    partial = add_job(db, "ingest-partial", _ago(hours=1), "failed", "failed steps: ibkr")
    add_provider_run(db, partial, "ibkr", "failed", "ERROR [1012] Token has expired")
    assert checks.provider_failures(ctx()) == []
    assert checks.failed_jobs(ctx()) == []         # no `job:ingest-partial` that nothing would close
    assert checks.ingest_not_run(ctx()) == []
    assert not [i for i in checks.run_checks(ctx()) if i.key.startswith(("ingest:", "job:"))]


def test_the_error_shown_for_a_stale_provider_comes_from_the_daily_ingest(db, enable):
    enable("ibkr")
    nightly = add_job(db, "ingest", _ago(hours=2), "failed")
    add_provider_run(db, nightly, "ibkr", "failed", "ERROR from the nightly run")
    partial = add_job(db, "ingest-partial", _ago(hours=1), "failed")
    add_provider_run(db, partial, "ibkr", "failed", "ERROR from the page")
    assert "nightly" in checks._last_provider_error(db, "ibkr")
