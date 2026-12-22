"""The settings overlay: precedence, removal, a corrupt file, atomic private writes, the API's
copy, refusals, and an install with no `config/` folder. Every value is invented."""

from __future__ import annotations

import json
import logging
import os
import stat
import threading
from pathlib import Path

import pytest

from core import overrides, settings
from core.notify.channels.email import SmtpConfig
from core.overrides import OverridesError

EMAIL_ENV = {"NOTIFY_EMAIL_SMTP_HOST": "smtp.example.test", "NOTIFY_EMAIL_FROM": "a@example.com",
             "NOTIFY_EMAIL_TO": "b@example.com"}


def stored(folder: Path) -> dict:
    return json.loads((folder / "settings.json").read_text(encoding="utf-8"))


def test_page_value_wins_over_env_and_reset_restores_it(settings_folder, monkeypatch):
    monkeypatch.setenv("APP_NAME", "From env")
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    assert overrides.source("APP_NAME") == "env" and overrides.source("APP_BASE_URL") == "default"
    overrides.save({"APP_NAME": "From page", "APP_BASE_URL": "https://dash.example.test"})
    assert overrides.apply() is True
    assert os.environ["APP_NAME"] == "From page"
    assert settings.get("APP_BASE_URL") == "https://dash.example.test"
    assert overrides.source("APP_NAME") == "page"
    assert overrides.apply() is False            # unchanged file: nothing to do

    overrides.save({}, reset=["APP_NAME", "APP_BASE_URL"])
    assert overrides.apply() is True
    assert os.environ["APP_NAME"] == "From env"  # .env value is back
    assert "APP_BASE_URL" not in os.environ      # and a key .env never had is gone again
    assert overrides.source("APP_NAME") == "env" and overrides.source("APP_BASE_URL") == "default"


def test_deleting_the_file_restores_everything(settings_folder, monkeypatch):
    monkeypatch.setenv("APP_NAME", "From env")
    overrides.save({"APP_NAME": "From page"})
    overrides.apply()
    (settings_folder / "settings.json").unlink()
    assert overrides.apply() is True
    assert os.environ["APP_NAME"] == "From env"


def test_removed_secret_hides_env_and_alias(settings_folder, monkeypatch):
    for key, value in EMAIL_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("NOTIFY_EMAIL_SMTP_PASSWORD", "env-password")
    monkeypatch.setenv("REPORT_SMTP_PASSWORD", "alias-password")
    assert SmtpConfig.from_settings().password == "env-password"

    overrides.save({"NOTIFY_EMAIL_SMTP_PASSWORD": None})
    overrides.apply()
    assert os.environ["NOTIFY_EMAIL_SMTP_PASSWORD"] == ""
    assert overrides.is_removed("NOTIFY_EMAIL_SMTP_PASSWORD")
    assert SmtpConfig.from_settings().password is None      # not the alias either
    assert overrides.source("NOTIFY_EMAIL_SMTP_PASSWORD") == "page"

    overrides.save({}, reset=["NOTIFY_EMAIL_SMTP_PASSWORD"])
    overrides.apply()
    assert SmtpConfig.from_settings().password == "env-password"


def test_removed_value_does_not_come_back_from_dotenv(settings_folder, monkeypatch, tmp_path):
    from dotenv import load_dotenv

    monkeypatch.delenv("NOTIFY_WEBHOOK_URL", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("NOTIFY_WEBHOOK_URL=https://hook.example.test/secret\n", encoding="utf-8")
    overrides.save({"NOTIFY_WEBHOOK_URL": None})
    overrides.apply()
    load_dotenv(dotenv)                          # what every module does, without override
    assert os.environ["NOTIFY_WEBHOOK_URL"] == ""
    assert settings.get("NOTIFY_WEBHOOK_URL") is None


def test_page_value_is_not_replaced_by_dotenv(settings_folder, monkeypatch, tmp_path):
    from dotenv import load_dotenv

    monkeypatch.delenv("APP_NAME", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("APP_NAME=From dotenv\n", encoding="utf-8")
    overrides.save({"APP_NAME": "From page"})
    overrides.apply()
    load_dotenv(dotenv)
    assert os.environ["APP_NAME"] == "From page"


def test_corrupt_file_keeps_env_logs_once_and_save_refuses(settings_folder, monkeypatch, caplog):
    monkeypatch.setenv("APP_NAME", "From env")
    settings_folder.mkdir()
    broken = settings_folder / "settings.json"
    broken.write_text('{"version": 1, "values": {"APP_NAME": "x"', encoding="utf-8")  # cut short
    with caplog.at_level(logging.ERROR, logger="core.overrides"):
        assert overrides.apply() is False
        assert overrides.apply() is False
        assert overrides.apply() is False
    assert os.environ["APP_NAME"] == "From env"
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1
    before = broken.read_bytes()
    with pytest.raises(OverridesError):
        overrides.save({"APP_NAME": "From page"})
    assert broken.read_bytes() == before
    with pytest.raises(OverridesError):
        overrides.load()
    assert overrides.changed_at("APP_NAME") is None


@pytest.mark.parametrize("text", ["[]", '{"version": 2, "values": {}}',
                                  '{"version": 1, "values": {"APP_NAME": 5}}'])
def test_a_file_of_the_wrong_shape_is_corrupt(settings_folder, text):
    settings_folder.mkdir()
    (settings_folder / "settings.json").write_text(text, encoding="utf-8")
    assert overrides.apply() is False
    with pytest.raises(OverridesError):
        overrides.save({"APP_NAME": "x"})


def test_a_file_fixed_by_hand_is_applied_on_the_next_call(settings_folder, monkeypatch, caplog):
    monkeypatch.setenv("APP_NAME", "From env")
    settings_folder.mkdir()
    path = settings_folder / "settings.json"
    path.write_text("{", encoding="utf-8")
    assert overrides.apply() is False
    path.write_text(json.dumps({"version": 1, "values": {"APP_NAME": "Fixed"}}), encoding="utf-8")
    assert overrides.apply() is True
    assert os.environ["APP_NAME"] == "Fixed"


@pytest.mark.skipif(os.name == "nt", reason="file modes are a POSIX notion")
def test_save_is_private(settings_folder):
    overrides.save({"APP_NAME": "x", "DISPLAY_CCY_DEFAULT": "EUR"})
    for path in (settings_folder / "settings.json", settings_folder / "api" / "settings.json"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_failing_replace_leaves_the_old_file_and_no_leftover(settings_folder, monkeypatch):
    overrides.save({"APP_NAME": "First"})
    before = (settings_folder / "settings.json").read_bytes()

    def boom(src, dst):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(overrides.os, "replace", boom)
        with pytest.raises(OverridesError):
            overrides.save({"APP_NAME": "Second"})
    assert (settings_folder / "settings.json").read_bytes() == before
    assert sorted(p.relative_to(settings_folder).as_posix()
                  for p in settings_folder.rglob("*") if p.is_file()) == [
        "api/settings.json", "settings.json", "settings.lock"]     # no temporary file left


def test_save_is_atomic_for_a_reader(settings_folder):
    """The target is only ever replaced whole: it is never open for writing."""
    overrides.save({"APP_NAME": "First"})
    inode = (settings_folder / "settings.json").stat().st_ino
    overrides.save({"APP_NAME": "Second"})
    assert stored(settings_folder)["values"]["APP_NAME"] == "Second"
    if os.name != "nt":
        assert (settings_folder / "settings.json").stat().st_ino != inode   # a new file moved in


def test_a_second_writer_waits_for_the_lock(settings_folder, monkeypatch):
    monkeypatch.setattr(overrides, "LOCK_TIMEOUT_SECONDS", 0.3)
    holding, release = threading.Event(), threading.Event()

    def hold():
        with overrides._locked(settings_folder):
            holding.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert holding.wait(5)
        with pytest.raises(OverridesError, match="in progress"):
            overrides.save({"APP_NAME": "x"})
    finally:
        release.set()
        thread.join()
    overrides.save({"APP_NAME": "x"})            # free again


def test_api_file_holds_only_api_keys(settings_folder, monkeypatch):
    overrides.save({"DISPLAY_CCY_DEFAULT": "EUR", "DISPLAY_CCY_ALLOWED": "EUR,USD",
                    "ALPIAN_UPLOAD_TOKEN": "tok-123", "TOPUP_OWNER_NAMES": None,
                    "COPERTURA_BANCARIA_PIENA_DA": "2024-01-01",
                    "APP_LANGUAGE": "it", "APP_TIMEZONE": "Europe/Rome",
                    "DASHBOARD_LOGIN_REQUIRED": "true",
                    "APP_NAME": "Not for the API", "NOTIFY_EMAIL_SMTP_PASSWORD": "mail-secret"})
    full = stored(settings_folder)
    api = stored(settings_folder / "api")
    assert set(api["values"]) == set(overrides.API_KEYS)
    assert set(api["changed_at"]) == set(overrides.API_KEYS)
    assert api["values"]["TOPUP_OWNER_NAMES"] is None
    assert "APP_NAME" in full["values"] and "NOTIFY_EMAIL_SMTP_PASSWORD" in full["values"]
    assert "mail-secret" not in (settings_folder / "api" / "settings.json").read_text(encoding="utf-8")

    monkeypatch.setenv("DISPLAY_CCY_DEFAULT", "CHF")
    assert overrides.apply(settings_folder / "api") is True     # what the API process does
    assert os.environ["DISPLAY_CCY_DEFAULT"] == "EUR" and os.environ["ALPIAN_UPLOAD_TOKEN"] == "tok-123"

    overrides.save({}, reset=["DISPLAY_CCY_DEFAULT"])           # a reset drops it from both
    assert "DISPLAY_CCY_DEFAULT" not in stored(settings_folder / "api")["values"]


def test_changed_at_moves_only_when_the_value_changes(settings_folder):
    assert overrides.changed_at("SCHEDULE_INGEST") is None
    overrides.save({"SCHEDULE_INGEST": "0 12 * * *"})
    first = overrides.changed_at("SCHEDULE_INGEST")
    assert first is not None and first.tzinfo is not None
    overrides.save({"SCHEDULE_INGEST": "0 12 * * *", "APP_NAME": "x"})
    assert overrides.changed_at("SCHEDULE_INGEST") == first
    overrides.save({"SCHEDULE_INGEST": "0 13 * * *"})
    assert overrides.changed_at("SCHEDULE_INGEST") > first
    before = overrides.changed_at("SCHEDULE_INGEST")
    overrides.save({}, reset=["SCHEDULE_INGEST"])
    # a reset is a change of the schedule too: the scheduler must know when it happened
    assert overrides.changed_at("SCHEDULE_INGEST") >= before
    assert "SCHEDULE_INGEST" not in overrides.load()
    overrides.save({}, reset=["SCHEDULE_BACKUP"])        # nothing to reset: nothing changed
    assert overrides.changed_at("SCHEDULE_BACKUP") is None


@pytest.mark.parametrize("key, value", [
    ("NOT_A_SETTING", "x"),
    ("POSTGRES_PASSWORD", "x"),                        # .env only
    ("ENABLEBANKING_PRIVATE_KEY_PATH", "/tmp/k.pem"),  # a path in the container: .env only
    ("SCHEDULER_JOB_TIMEOUT_MINUTES", "abc"),
    ("SCHEDULER_JOB_TIMEOUT_MINUTES", "0"),
    ("NOTIFY_EMAIL_SMTP_STARTTLS", "maybe"),
    ("NOTIFY_EMAIL_FROM", "not-an-email"),
    ("APP_BASE_URL", "ftp://files.example.test"),
    ("APP_TIMEZONE", "Mars/Olympus"),
    ("APP_NAME", ""),                                  # clearing means removing, not ""
    ("APP_NAME", "two\nlines"),
    ("SCHEDULE_INGEST", "every day"),
    ("DISPLAY_CCY_DEFAULT", "swiss francs"),
    ("INGESTION_SKIP", "no-such-step"),
])
def test_unknown_or_invalid_value_is_refused(settings_folder, key, value):
    with pytest.raises(OverridesError):
        overrides.save({"APP_LANGUAGE": "it", key: value})
    assert not (settings_folder / "settings.json").exists()      # all or nothing


def test_refusal_never_echoes_a_secret(settings_folder):
    with pytest.raises(OverridesError) as caught:
        overrides.save({"IBKR_FLEX_TOKEN": "tok-abc\ndef"})
    assert "tok-abc" not in str(caught.value)


def test_values_that_are_fine(settings_folder):
    overrides.save({"SCHEDULE_REPORT": "", "SCHEDULE_INGEST": "15 6 * * *", "INGESTION_SKIP": "benchmark",
                    "DISPLAY_CCY_ALLOWED": "CHF,EUR,USD", "NOTIFY_EMAIL_FROM": "me@example.com",
                    "NOTIFY_WEBHOOK_URL": "https://hook.example.test/x", "ENABLEBANKING_APP_ID": None})
    assert overrides.load()["SCHEDULE_REPORT"] == ""
    overrides.apply()
    assert os.environ["SCHEDULE_REPORT"] == ""                   # an empty schedule: the job is off
    assert not overrides.is_removed("SCHEDULE_REPORT")


def test_apply_ignores_what_a_hand_edit_must_not_set(settings_folder, monkeypatch, caplog):
    monkeypatch.setenv("POSTGRES_PASSWORD", "real-password")
    monkeypatch.setenv("SCHEDULER_JOB_TIMEOUT_MINUTES", "30")
    settings_folder.mkdir()
    (settings_folder / "settings.json").write_text(json.dumps({"version": 1, "values": {
        "POSTGRES_PASSWORD": "evil", "SOMETHING_ELSE": "x", "SCHEDULER_JOB_TIMEOUT_MINUTES": "abc",
        "APP_NAME": "Fine"}}), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="core.overrides"):
        overrides.apply()
    assert os.environ["POSTGRES_PASSWORD"] == "real-password"
    assert os.environ["SCHEDULER_JOB_TIMEOUT_MINUTES"] == "30"
    assert "SOMETHING_ELSE" not in os.environ and os.environ["APP_NAME"] == "Fine"
    assert "evil" not in caplog.text


def test_no_config_folder_changes_nothing(settings_folder, caplog):
    before = dict(os.environ)
    with caplog.at_level(logging.DEBUG, logger="core.overrides"):
        assert overrides.apply() is False
        assert overrides.apply() is False
    assert dict(os.environ) == before
    assert not settings_folder.exists()                          # reading never creates it
    assert overrides.load() == {} and overrides.changed_at("APP_NAME") is None
    assert overrides.source("APP_NAME") in ("env", "default")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_folder_that_is_a_file_is_harmless(settings_folder):
    settings_folder.parent.mkdir(parents=True, exist_ok=True)
    settings_folder.write_text("not a folder", encoding="utf-8")
    assert overrides.apply() is False
    assert overrides.load() == {}


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs POSIX permissions and a non-root user")
def test_an_unreadable_file_is_corrupt_for_apply_and_save(settings_folder, monkeypatch, caplog):
    monkeypatch.setenv("APP_NAME", "From env")
    overrides.save({"APP_NAME": "From page"})
    path = settings_folder / "settings.json"
    path.chmod(0)                                    # root-owned, as a container leaves it
    try:
        with caplog.at_level(logging.ERROR, logger="core.overrides"):
            assert overrides.apply() is False
        assert os.environ["APP_NAME"] == "From env"
        with pytest.raises(OverridesError):
            overrides.save({"APP_NAME": "x"})
    finally:
        path.chmod(0o600)


# --- a child process after a reset in the parent's lifetime ---------------------------------

REPO = Path(__file__).resolve().parents[2]
CHILD = ("import os; from core import overrides; overrides.apply(); "
         "print(repr(os.environ.get('{key}')), overrides.source('{key}'), "
         "overrides.is_removed('{key}'))")


def _child(env: dict, key: str) -> str:
    import subprocess
    import sys

    result = subprocess.run([sys.executable, "-c", CHILD.format(key=key)], env=env, cwd=REPO,
                            capture_output=True, text=True, check=True)
    return result.stdout.strip()


@pytest.fixture
def child_env(settings_folder, monkeypatch):
    monkeypatch.setenv("CONFIG_DIR", str(settings_folder))
    monkeypatch.delenv(overrides.HANDOVER_VAR, raising=False)


def test_a_child_restores_a_value_the_page_reset_after_the_parent_applied_it(
        settings_folder, child_env, monkeypatch):
    monkeypatch.setenv("APP_NAME", "From env")
    overrides.save({"APP_NAME": "From page"})
    overrides.apply()
    env = overrides.child_environment()
    assert _child(env, "APP_NAME") == "'From page' page False"      # file unchanged: still page
    overrides.save({}, reset=["APP_NAME"])                           # reset during a long job
    assert _child(env, "APP_NAME") == "'From env' env False"         # not the stale page value
    assert overrides.HANDOVER_VAR not in os.environ                  # only the child's environment


def test_a_child_restores_a_removed_key_and_a_key_env_never_had(settings_folder, child_env,
                                                               monkeypatch):
    monkeypatch.setenv("NOTIFY_EMAIL_FROM", "env@example.com")
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    overrides.save({"NOTIFY_EMAIL_FROM": None, "APP_BASE_URL": "https://dash.example.com"})
    overrides.apply()
    env = overrides.child_environment()
    assert env["NOTIFY_EMAIL_FROM"] == "" and env["APP_BASE_URL"] == "https://dash.example.com"
    assert _child(env, "NOTIFY_EMAIL_FROM") == "'' page True"
    overrides.save({}, reset=["NOTIFY_EMAIL_FROM", "APP_BASE_URL"])
    assert _child(env, "NOTIFY_EMAIL_FROM") == "'env@example.com' env False"
    assert _child(env, "APP_BASE_URL") == "None default False"


def test_a_child_that_never_applies_inherits_the_overlaid_values(settings_folder, monkeypatch):
    monkeypatch.setenv("APP_NAME", "From env")
    overrides.save({"APP_NAME": "From page"})
    overrides.apply()
    assert overrides.child_environment()["APP_NAME"] == "From page"


def test_without_an_overlay_the_child_gets_the_plain_environment(settings_folder):
    assert overrides.HANDOVER_VAR not in overrides.child_environment()


def test_originals_are_never_written_to_a_file(settings_folder, monkeypatch):
    monkeypatch.setenv("NOTIFY_EMAIL_SMTP_PASSWORD", "env-secret-value")
    overrides.save({"NOTIFY_EMAIL_SMTP_PASSWORD": "page-secret-value"})
    overrides.apply()
    assert overrides.child_environment()[overrides.HANDOVER_VAR]     # in the child's environment
    for path in settings_folder.rglob("*"):
        if path.is_file():
            assert "env-secret-value" not in path.read_text(encoding="utf-8")


def test_source_of_an_empty_schedule_in_env_is_env(settings_folder, monkeypatch):
    monkeypatch.setenv("SCHEDULE_INGEST", "")
    monkeypatch.delenv("SCHEDULE_REPORT", raising=False)
    monkeypatch.setenv("APP_NAME", "")
    assert overrides.source("SCHEDULE_INGEST") == "env"              # `.env` switched the job off
    assert overrides.source("SCHEDULE_REPORT") == "default"
    assert overrides.source("APP_NAME") == "default"                 # empty elsewhere = unset


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs POSIX permissions and a non-root user")
def test_a_permission_fix_is_picked_up_and_the_failure_is_logged_once(
        settings_folder, monkeypatch, caplog):
    monkeypatch.setenv("APP_NAME", "From env")
    overrides.save({"APP_NAME": "From page"})
    path = settings_folder / "settings.json"
    path.chmod(0)
    try:
        with caplog.at_level(logging.ERROR, logger="core.overrides"):
            overrides.apply()
            overrides.apply()
        assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1
    finally:
        path.chmod(0o600)
    assert overrides.apply() is True and os.environ["APP_NAME"] == "From page"


def test_concurrent_saves_and_applies_do_not_corrupt_the_file(settings_folder):
    errors = []

    def worker(n):
        try:
            for i in range(15):
                overrides.save({"APP_NAME": f"name {n}-{i}"})
                overrides.apply()
                overrides.source("APP_NAME")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert overrides.load()["APP_NAME"].startswith("name ")


@pytest.mark.parametrize("key", ["REPORT_SMTP_HOST", "REPORT_SMTP_PASSWORD", "REPORT_EMAIL_TO"])
def test_deprecated_aliases_cannot_be_set_from_the_page(settings_folder, key):
    with pytest.raises(OverridesError):
        overrides.save({key: "x"})


def test_a_list_with_text_but_no_item_is_refused(settings_folder):
    for value in (",", " , ,"):
        with pytest.raises(OverridesError):
            overrides.save({"DISPLAY_CCY_ALLOWED": value})
    overrides.save({"DISPLAY_CCY_ALLOWED": "CHF, EUR"})


@pytest.mark.parametrize("key, value", [
    ("BACKUP_RETENTION_DAYS", "0"), ("BACKUP_RETENTION_DAYS", "-1"),
    ("BACKUP_RETENTION_DAYS", "1_4"), ("BACKUP_RETENTION_DAYS", "+3"),
    ("BACKUP_RETENTION_DAYS", "٣"), ("BACKUP_RETENTION_DAYS", "3.0"),
    ("MONITOR_INTERVAL_MINUTES", "0"), ("MONITOR_INTERVAL_MINUTES", "-5"),
    ("MONITOR_INTERVAL_MINUTES", "1_5"),
    ("SCHEDULER_JOB_TIMEOUT_MINUTES", "0"), ("MONITOR_DISK_ALERT_PERCENT", "0"),
    ("MONITOR_DISK_ALERT_PERCENT", "101"), ("CONSENT_WARNING_DAYS", "-1"),
    ("NOTIFY_EMAIL_SMTP_PORT", "0"), ("NOTIFY_EMAIL_SMTP_PORT", "70000"),
    ("ENABLEBANKING_TX_HISTORY_DAYS", "90"), ("PROVIDER_ECB_FRESHNESS_DAYS", "0"),
])
def test_integers_have_a_floor_and_plain_digits(settings_folder, key, value):
    with pytest.raises(OverridesError):
        overrides.save({key: value})
    assert not (settings_folder / "settings.json").exists()


def test_integers_in_range_are_stored(settings_folder):
    overrides.save({"BACKUP_RETENTION_DAYS": "1", "MONITOR_INTERVAL_MINUTES": "1",
                    "MONITOR_DISK_ALERT_PERCENT": "100", "CONSENT_WARNING_DAYS": "0"})
    assert overrides.load()["BACKUP_RETENTION_DAYS"] == "1"
