"""`cli doctor`: one test per check and status, the exit code, and the no-secret guarantee.
Every value is invented; the database is the SQLite twin of the monitor schema."""

from __future__ import annotations

import re
import sqlite3
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core import cli, doctor, migrate, settings

SCHEMA = Path(__file__).resolve().parent / "schema_monitor_sqlite.sql"
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
BASE_ENV = {"POSTGRES_PASSWORD": "pw-not-a-real-one", "APP_LANGUAGE": "en",
            "APP_TIMEZONE": "Europe/Rome",
            "NOTIFY_EMAIL_SMTP_HOST": "smtp.example.test",
            "NOTIFY_EMAIL_FROM": "from@example.com", "NOTIFY_EMAIL_TO": "to@example.com"}


@pytest.fixture(autouse=True)
def control_service_up(monkeypatch):
    """No test here may look for a real `control` on the network."""
    monkeypatch.setattr(doctor, "_control_answers", lambda: True)


def _stamp(dt: datetime) -> str:
    return dt.isoformat()


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:", factory=_KeepOpen)
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    migrate.baseline(conn, 999)
    conn.execute("INSERT INTO scheduler_state (job, last_started_at, last_finished_at, last_status) "
                 "VALUES ('__scheduler__', ?, ?, 'ok')", (_stamp(NOW), _stamp(NOW)))
    conn.execute("INSERT INTO monitor_heartbeat (id, last_run_at) VALUES (1, ?)", (_stamp(NOW),))
    conn.commit()
    return conn


class _KeepOpen(sqlite3.Connection):
    """doctor closes the connection it opens; the tests run several passes on one database."""

    def close(self):
        pass


def _run(db, env=None, conn_factory=None, now=NOW):
    merged = dict(BASE_ENV if env is None else env)
    checks = doctor.run(conn_factory or (lambda: db), merged, now=now)
    return {c.id: c for c in checks}


def test_healthy_setup_has_no_failure(db):
    checks = _run(db)
    assert not [c for c in checks.values() if c.status == "fail"], doctor.render(list(checks.values()))
    assert checks["config.required"].status == "pass"
    assert checks["db.reachable"].status == "pass"
    assert checks["db.migrations"].status == "pass"
    assert checks["scheduler.heartbeat"].status == "pass"
    assert checks["monitor.heartbeat"].status == "pass"
    assert checks["ai.provider"].status == "pass"
    assert all(c.fix for c in checks.values() if c.status != "pass")


def test_the_docs_give_the_number_and_the_names_of_the_checks(db):
    """A first install, as in the quick start: only `ecb` is on."""
    names = _run(db)
    root = Path(__file__).resolve().parents[2]
    pages = [root / "README.md", root / "README.it.md", *(root / "docs").glob("*/getting-started.md"),
             *(root / "docs").glob("*/hosting/*.md")]
    counts = {m for page in pages for m in re.findall(r"warnings, (\d+) checks", page.read_text(encoding="utf-8"))}
    assert counts == {str(len(names))}
    agents = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert not [name for name in names if f"`{name}`" not in agents]


# config.required

@pytest.mark.parametrize("override,key", [
    ({"POSTGRES_PASSWORD": ""}, "POSTGRES_PASSWORD"),
    ({"APP_LANGUAGE": "xx"}, "APP_LANGUAGE"),
    ({"APP_TIMEZONE": "Nowhere/Land"}, "APP_TIMEZONE"),
])
def test_required_keys_fail(db, override, key):
    check = _run(db, {**BASE_ENV, **override})["config.required"]
    assert check.status == "fail" and key in check.message and check.fix


# db.reachable / db.migrations

def test_database_unreachable_fails_and_skips_dependents():
    def boom():
        raise ConnectionError("connection refused")

    checks = _run(None, conn_factory=boom)
    assert checks["db.reachable"].status == "fail"
    assert "ConnectionError" in checks["db.reachable"].message
    assert "connection refused" not in checks["db.reachable"].message
    for id_ in ("db.migrations", "scheduler.heartbeat", "monitor.heartbeat"):
        assert checks[id_].status == "warn" and checks[id_].fix


def test_pending_migration_fails(db):
    db.execute("DELETE FROM schema_migrations WHERE filename LIKE '015%'")
    db.commit()
    check = _run(db)["db.migrations"]
    assert check.status == "fail" and "015" in check.message and "migrate" in check.fix


def test_missing_migrations_table_fails():
    conn = sqlite3.connect(":memory:")
    check = _run(conn)["db.migrations"]
    assert check.status == "fail" and check.fix


# providers.enabled

def test_only_ecb_warns_and_another_provider_passes(db):
    assert _run(db)["providers.enabled"].status == "warn"
    env = {**BASE_ENV, "PROVIDER_ALPIANCSV_ENABLED": "true", "ALPIAN_UPLOAD_TOKEN": "tok-x-not-real"}
    assert _run(db, env)["providers.enabled"].status == "pass"


# provider.<id>.settings

def test_enabled_provider_with_missing_settings_fails(db):
    env = {**BASE_ENV, "PROVIDER_IBKR_ENABLED": "true", "IBKR_FLEX_QUERY_ID": "123"}
    check = _run(db, env)["provider.ibkr.settings"]
    assert check.status == "fail" and "IBKR_FLEX_TOKEN" in check.message
    assert "IBKR_FLEX_QUERY_ID" not in check.message
    assert "PROVIDER_IBKR_ENABLED" in check.fix


def test_enabled_provider_with_settings_passes(db):
    env = {**BASE_ENV, "PROVIDER_IBKR_ENABLED": "true", "IBKR_FLEX_QUERY_ID": "123",
           "IBKR_FLEX_TOKEN": "tok-not-real"}
    assert _run(db, env)["provider.ibkr.settings"].status == "pass"


def test_missing_optional_provider_setting_warns_not_fails(db):
    env = {**BASE_ENV, "PROVIDER_ALPIANCSV_ENABLED": "true"}
    check = _run(db, env)["provider.alpiancsv.settings"]
    assert check.status == "warn" and "ALPIAN_UPLOAD_TOKEN" in check.message and check.fix
    assert doctor.main([], conn_factory=lambda: db, env=env, now=NOW) == 0


def test_disabled_provider_is_not_checked(db):
    assert "provider.ibkr.settings" not in _run(db)


# notify.source_broken

def test_notification_channel_pass_and_warns(db):
    assert _run(db)["notify.source_broken"].status == "pass"
    no_smtp = {k: v for k, v in BASE_ENV.items() if not k.startswith("NOTIFY_EMAIL")}
    check = _run(db, no_smtp)["notify.source_broken"]
    assert check.status == "warn" and "NOTIFY_SOURCE_BROKEN_CHANNELS" in check.fix
    assert _run(db, {**no_smtp, "NOTIFY_SOURCE_BROKEN_CHANNELS": "webhook",
                     "NOTIFY_WEBHOOK_URL": "https://hooks.example.test/x"}
                )["notify.source_broken"].status == "pass"
    assert _run(db, {**BASE_ENV, "NOTIFY_SOURCE_BROKEN_ENABLED": "false"}
                )["notify.source_broken"].status == "warn"
    assert _run(db, {**BASE_ENV, "NOTIFY_SOURCE_BROKEN_CHANNELS": ","}
                )["notify.source_broken"].status == "warn"


def test_legacy_smtp_keys_count_as_configured(db):
    env = {"POSTGRES_PASSWORD": "pw", "REPORT_SMTP_HOST": "smtp.example.test",
           "REPORT_EMAIL_FROM": "from@example.com", "REPORT_EMAIL_TO": "to@example.com"}
    assert _run(db, env)["notify.source_broken"].status == "pass"


# scheduler.heartbeat

def test_scheduler_heartbeat_fresh_stale_missing(db):
    assert _run(db)["scheduler.heartbeat"].status == "pass"
    assert _run(db, now=NOW + timedelta(minutes=2, seconds=59))["scheduler.heartbeat"].status == "pass"
    stale = _run(db, now=NOW + timedelta(minutes=4))["scheduler.heartbeat"]
    assert stale.status == "fail" and "docker compose up -d scheduler" in stale.fix
    db.execute("DELETE FROM scheduler_state")
    db.commit()
    assert _run(db)["scheduler.heartbeat"].status == "fail"


def test_scheduler_with_a_running_job_inside_the_timeout_is_alive(db):
    db.execute("INSERT INTO scheduler_state (job, last_started_at, last_status) "
               "VALUES ('ingest', ?, 'running')", (_stamp(NOW),))
    db.commit()
    later = NOW + timedelta(minutes=90)  # heartbeat 90 minutes old, job inside 120
    assert _run(db, now=later)["scheduler.heartbeat"].status == "pass"
    too_late = NOW + timedelta(minutes=121)
    assert _run(db, now=too_late)["scheduler.heartbeat"].status == "fail"
    env = {**BASE_ENV, "SCHEDULER_JOB_TIMEOUT_MINUTES": "30"}
    assert _run(db, env, now=later)["scheduler.heartbeat"].status == "fail"


def test_finished_job_does_not_excuse_a_stale_heartbeat(db):
    db.execute("INSERT INTO scheduler_state (job, last_started_at, last_status) "
               "VALUES ('ingest', ?, 'ok')", (_stamp(NOW),))
    db.commit()
    assert _run(db, now=NOW + timedelta(minutes=10))["scheduler.heartbeat"].status == "fail"


def test_scheduler_table_missing_fails(db):
    db.execute("DROP TABLE scheduler_state")
    assert _run(db)["scheduler.heartbeat"].status == "fail"


# monitor.heartbeat

def test_monitor_heartbeat_fresh_stale_missing(db):
    assert _run(db)["monitor.heartbeat"].status == "pass"
    assert _run(db, now=NOW + timedelta(minutes=44))["monitor.heartbeat"].status == "pass"
    assert _run(db, now=NOW + timedelta(minutes=46))["monitor.heartbeat"].status == "warn"
    db.execute("DELETE FROM monitor_heartbeat")
    db.commit()
    check = _run(db)["monitor.heartbeat"]
    assert check.status == "warn" and "docker compose up -d monitor" in check.fix


# ai.provider

def test_ai_provider_consistency(db, monkeypatch):
    for value in ("none", "mock"):
        assert _run(db, {**BASE_ENV, "AI_LLM_PROVIDER": value})["ai.provider"].status == "pass"
    assert _run(db, {**BASE_ENV, "REPORT_LLM_PROVIDER": "mock"})["ai.provider"].status == "pass"

    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    claude = _run(db, {**BASE_ENV, "AI_LLM_PROVIDER": "claude"})["ai.provider"]
    assert claude.status == "fail" and "compose.claude-cli.yml" in claude.fix
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/" + name)
    assert _run(db, {**BASE_ENV, "AI_LLM_PROVIDER": "claude"})["ai.provider"].status == "pass"

    api = {**BASE_ENV, "AI_LLM_PROVIDER": "anthropic-api"}
    assert _run(db, api)["ai.provider"].status == "fail"
    assert _run(db, {**api, "ANTHROPIC_API_KEY": "key-not-real"})["ai.provider"].status == "pass"
    assert _run(db, {**BASE_ENV, "AI_LLM_PROVIDER": "ollama"})["ai.provider"].status == "fail"
    assert _run(db, {**BASE_ENV, "AI_LLM_PROVIDER": "bogus"})["ai.provider"].status == "fail"


# output, exit code, language

def test_italian_output(db):
    checks = _run(db, {**BASE_ENV, "APP_LANGUAGE": "it", "POSTGRES_PASSWORD": ""})
    assert "Mancanti" in checks["config.required"].message


def test_cli_registers_doctor_and_exit_code(db, capsys):
    assert cli.BUILTINS["doctor"]
    assert doctor.main([], conn_factory=lambda: db, env=BASE_ENV, now=NOW) == 0
    out = capsys.readouterr().out
    assert "[PASS] db.reachable" in out and "0 failed" in out
    assert doctor.main([], conn_factory=lambda: db, env={**BASE_ENV, "POSTGRES_PASSWORD": ""}, now=NOW) == 1
    assert "[FAIL] config.required" in capsys.readouterr().out


# secrets

def _canaries(env_keys):
    return {k: f"Zq{i}xKv{i}Rw9Lm{i}Tb" for i, k in enumerate(env_keys)}


def test_never_prints_secret_values(db, capsys):
    secret_keys = sorted({s.key for s in settings.all_settings() if s.secret}
                         | {"POSTGRES_PASSWORD", "ANTHROPIC_API_KEY"})
    canaries = _canaries(secret_keys)
    # Break things so that every check prints its message and fix, error paths included.
    env = {**canaries, "APP_LANGUAGE": "en", "APP_TIMEZONE": "Nowhere/Land",
           "AI_LLM_PROVIDER": "anthropic-api", "PROVIDER_IBKR_ENABLED": "true",
           "PROVIDER_ALPIANCSV_ENABLED": "true", "PROVIDER_ENABLEBANKING_ENABLED": "true",
           "NOTIFY_SOURCE_BROKEN_CHANNELS": "webhook,email"}
    del env["NOTIFY_WEBHOOK_URL"]

    def leaky():
        raise ConnectionError(f"password authentication failed for {canaries['POSTGRES_PASSWORD']}")

    outputs = [doctor.render(doctor.run(leaky, env, now=NOW))]
    # Also with a working database and the secrets present in every setting.
    healthy_env = {**env, "AI_LLM_PROVIDER": "claude", "NOTIFY_WEBHOOK_URL": canaries["NOTIFY_WEBHOOK_URL"]}
    outputs.append(doctor.render(doctor.run(lambda: db, healthy_env, now=NOW + timedelta(hours=3))))
    assert doctor.main([], conn_factory=lambda: db, env=healthy_env, now=NOW + timedelta(hours=3)) == 1
    outputs.append(capsys.readouterr().out)

    text = "\n".join(outputs)
    assert "[FAIL]" in text and "fix:" in text
    for key, canary in canaries.items():
        for size in range(4, len(canary) + 1):
            for start in range(len(canary) - size + 1):
                assert canary[start:start + size] not in text, (key, canary[start:start + size])


def test_exception_text_is_never_printed(db):
    canary = "Zq9xKv7Rw3LmTb5Hd"
    texts = [f"FATAL: password authentication failed (pw={canary[3:11]})",
             f"postgresql://u:{urllib.parse.quote(canary + ' /@:')}@db/x",
             f"postgresql://u:{urllib.parse.quote_plus(canary + ' /@:')}@db/x"]
    outputs = []
    for text in texts:
        def boom(text=text):
            raise ConnectionError(text)

        outputs.append(doctor.render(doctor.run(boom, {**BASE_ENV, "POSTGRES_PASSWORD": canary}, now=NOW)))
        # the error can also come later, from a query on a reachable database
        db.execute("DROP TABLE IF EXISTS scheduler_state")
        broken = sqlite3.connect(":memory:", factory=_KeepOpen)
        broken.execute = lambda *a, text=text, **k: (_ for _ in ()).throw(RuntimeError(text))
        outputs.append(doctor.render(doctor.run(lambda: broken, {**BASE_ENV, "POSTGRES_PASSWORD": canary}, now=NOW)))
    out = "\n".join(outputs)
    assert "ConnectionError" in out and "RuntimeError" in out
    for text in texts:
        assert text not in out
    for size in range(4, len(canary) + 1):
        for start in range(len(canary) - size + 1):
            assert canary[start:start + size] not in out
    for variant in (urllib.parse.quote(canary), urllib.parse.quote_plus(canary), canary[3:11]):
        assert variant not in out


# config.file

def test_config_file_passes_when_absent(db, settings_folder):
    assert _run(db)["config.file"].status == "pass"


def test_config_file_passes_when_readable(db, settings_folder):
    from core import overrides

    overrides.save({"APP_NAME": "x"})
    assert _run(db)["config.file"].status == "pass"


def test_config_file_fails_when_corrupt_and_names_the_fix(db, settings_folder):
    settings_folder.mkdir()
    (settings_folder / "settings.json").write_text("{nope", encoding="utf-8")
    check = _run(db)["config.file"]
    assert check.status == "fail" and "settings.json" in check.fix
    assert "nope" not in check.message + check.fix


def test_a_removed_email_key_does_not_count_through_its_alias(db, settings_folder, monkeypatch):
    from core import overrides

    env = {**BASE_ENV, "REPORT_EMAIL_TO": "old@example.com"}
    env.pop("NOTIFY_EMAIL_TO")
    assert _run(db, env)["notify.source_broken"].status == "pass"      # alias still works
    overrides.save({"NOTIFY_EMAIL_TO": None})
    monkeypatch.setenv("NOTIFY_EMAIL_TO", "")
    overrides.apply()
    assert _run(db, env)["notify.source_broken"].status != "pass"


# config.values

def test_a_value_the_application_refuses_is_named_and_never_shown(db):
    env = {**BASE_ENV, "COPERTURA_BANCARIA_PIENA_DA": "31/12/2024", "BACKUP_RETENTION_DAYS": "1_4"}
    check = _run(db, env)["config.values"]
    assert check.status == "fail"
    assert "COPERTURA_BANCARIA_PIENA_DA" in check.message and "BACKUP_RETENTION_DAYS" in check.message
    assert "31/12" not in check.message + check.fix and "1_4" not in check.message + check.fix


def test_empty_values_and_good_ones_pass(db):
    env = {**BASE_ENV, "COPERTURA_BANCARIA_PIENA_DA": "", "BACKUP_GPG_RECIPIENT": " ",
           "SCHEDULE_BACKUP": "", "DISPLAY_CCY_DEFAULT": "CHF"}
    assert _run(db, env)["config.values"].status == "pass"


def test_an_address_written_another_way_is_a_warning(db):
    """Only the page refuses it: the mail server may well accept `Name <address>`."""
    check = _run(db, {**BASE_ENV, "NOTIFY_EMAIL_FROM": "Me <me@example.com>"})["config.values"]
    assert check.status == "warn" and "NOTIFY_EMAIL_FROM" in check.message
    assert "example.com" not in check.message + check.fix
