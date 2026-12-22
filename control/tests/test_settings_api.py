"""The settings the page reads and writes. Every value is invented."""

from __future__ import annotations

import json
import os

import pytest

from control import language, settings_api
from control.__main__ import config
from control.tests.conftest import PASSWORD
from core import doctor, i18n, overrides, settings
from core.redact import install_secret_filter

FIELDS = {"key", "group", "type", "label", "help", "set", "secret", "source", "env_only",
          "allow_empty", "optional", "error"}


def _all_secrets():
    overrides.load_registry()
    return [s for s in settings.all_settings() if s.secret]


def test_list_shape_and_group_filter(signed_in):
    items = signed_in.settings()
    assert set(items) == {s.key for s in settings.all_settings()}
    for item in items.values():
        assert set(item) == FIELDS | {"masked" if item["secret"] else "value"}
    ibkr = signed_in.settings("?group=provider:ibkr")
    assert ibkr and {i["group"] for i in ibkr.values()} == {"provider:ibkr"}
    assert signed_in.settings("?group=nope") == {}


def test_only_registered_settings_are_listed(signed_in, monkeypatch):
    monkeypatch.setenv("SOMETHING_ELSE", "Zq0xKv0Rw9Lm0Tb")
    assert "SOMETHING_ELSE" not in signed_in.get("/settings").text


def test_put_reset_and_remove(signed_in, monkeypatch):
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "111")
    monkeypatch.setenv("SCHEDULE_INGEST", "0 7 * * *")
    answer = signed_in.put({"set": {"IBKR_FLEX_QUERY_ID": "222", "SCHEDULE_INGEST": ""}})
    assert answer.status_code == 200
    items = {i["key"]: i for i in answer.json()}
    assert (items["IBKR_FLEX_QUERY_ID"]["value"], items["IBKR_FLEX_QUERY_ID"]["source"]) == ("222", "page")
    assert items["SCHEDULE_INGEST"]["value"] == "" and not items["SCHEDULE_INGEST"]["error"]
    signed_in.put({"remove": ["IBKR_FLEX_QUERY_ID"], "reset": ["SCHEDULE_INGEST"]})
    items = signed_in.settings()
    assert (items["IBKR_FLEX_QUERY_ID"]["value"], items["IBKR_FLEX_QUERY_ID"]["set"]) == ("", False)
    assert items["SCHEDULE_INGEST"]["value"] == "0 7 * * *"
    signed_in.put({"reset": ["IBKR_FLEX_QUERY_ID"]})
    assert signed_in.settings()["IBKR_FLEX_QUERY_ID"]["value"] == "111"


def test_a_setting_without_a_standard_value_may_be_absent(signed_in, monkeypatch):
    """The page sends such a field, emptied, as `remove`: a value of `.env` can be cleared."""
    items = signed_in.settings()
    assert items["APP_BASE_URL"]["optional"] and items["TOPUP_OWNER_NAMES"]["optional"]
    assert not items["APP_NAME"]["optional"] and not items["BACKUP_RETENTION_DAYS"]["optional"]
    monkeypatch.setenv("TOPUP_OWNER_NAMES", "Mario Rossi")
    assert signed_in.put({"remove": ["TOPUP_OWNER_NAMES"]}).status_code == 200
    assert signed_in.settings()["TOPUP_OWNER_NAMES"]["value"] == ""


def test_put_is_all_or_nothing_and_names_each_field(signed_in, settings_folder):
    answer = signed_in.put({"set": {"IBKR_FLEX_QUERY_ID": "222", "BACKUP_RETENTION_DAYS": "-1",
                                    "DISPLAY_CCY_DEFAULT": "euro", "NOPE": "x", "APP_NAME": 5},
                            "remove": ["IBKR_FLEX_TOKEN"], "reset": ["IBKR_FLEX_TOKEN"]})
    assert answer.status_code == 422 and answer.json()["error"] == "invalid_settings"
    assert set(answer.json()["fields"]) == {"BACKUP_RETENTION_DAYS", "DISPLAY_CCY_DEFAULT", "NOPE",
                                            "APP_NAME", "IBKR_FLEX_TOKEN"}
    assert not (settings_folder / "settings.json").exists()


@pytest.mark.parametrize("body", [[], "x", {"set": []}, {"remove": "KEY"}, {"reset": [1]},
                                  {"sett": {}}, {"set": None}])
def test_put_with_another_shape_is_refused(signed_in, body):
    assert signed_in.put(body).status_code == 400


def test_env_only_key_cannot_be_written(signed_in, settings_folder):
    overrides.load_registry()
    for key in [s.key for s in settings.all_settings() if s.env_only]:
        for body in ({"set": {key: "x"}}, {"remove": [key]}, {"reset": [key]}):
            answer = signed_in.put(body)
            assert answer.status_code == 422 and ".env" in answer.json()["fields"][key], key
    assert not (settings_folder / "settings.json").exists()
    assert signed_in.settings()["POSTGRES_PASSWORD"]["env_only"] is True


def test_secret_never_appears(signed_in, monkeypatch, capsys):
    install_secret_filter(signed_in.caplog.handler)
    secrets = [s.key for s in _all_secrets()]
    assert len(secrets) >= 7
    in_env = {key: f"Zq{i}xKv{i}Rw9Lm{i}Tb" for i, key in enumerate(secrets)}
    typed = {key: f"Hj{i}yNw{i}Pc7Dk{i}Fs" for i, key in enumerate(secrets)}
    for key, value in in_env.items():
        monkeypatch.setenv(key, value)
    writable = [s.key for s in _all_secrets() if not s.env_only]
    answers = [signed_in.get(path) for _, path in
               ((r.methods, r.path) for r in signed_in.guard.app.routes if "GET" in r.methods)]
    # refused: wrong type, several lines, env-only, unknown keys, a body cut short
    for key in secrets:
        for value in (typed[key] + "\nx", " ", [typed[key]], {"a": typed[key]}, "http://" + "\0" + typed[key]):
            answer = signed_in.put({"set": {key: value}})
            assert answer.status_code == 422, key
            answers.append(answer)
    answers.append(signed_in.put({"set": {"NOTIFY_WEBHOOK_URL": typed["NOTIFY_WEBHOOK_URL"]}}))
    assert answers[-1].status_code == 422
    answers.append(signed_in.send("PUT", "/settings", content=b'{"set": {"IBKR_FLEX_TOKEN": "'
                                  + typed["IBKR_FLEX_TOKEN"].encode()))
    # accepted, then removed and reset; and one that breaks while saving
    good = {key: ("https://hooks.example.test/" if "URL" in key else "") + typed[key] for key in writable}
    answers.append(signed_in.put({"set": good}))
    assert answers[-1].status_code == 200
    assert os.environ["IBKR_FLEX_TOKEN"] == typed["IBKR_FLEX_TOKEN"]
    answers.append(signed_in.get("/settings"))
    with monkeypatch.context() as patch:
        def leaky(*args, **kwargs):
            raise RuntimeError(f"cannot store {typed['IBKR_FLEX_TOKEN']}")
        patch.setattr(overrides, "save", leaky)
        answers.append(signed_in.put({"set": good}))
        assert (answers[-1].status_code, answers[-1].json()["error"]) == (500, "internal")
    answers.append(signed_in.put({"remove": writable[:2], "reset": writable[2:]}))
    answers.append(signed_in.post("/login", {"password": typed["IBKR_FLEX_TOKEN"]}))

    output = capsys.readouterr()
    logs = "\n".join(signed_in.caplog.handler.format(r) for r in signed_in.caplog.records)
    everything = "\n".join([a.text + str(a.headers) for a in answers] + [logs, output.out, output.err])
    assert "RuntimeError" in logs                                  # the failure is still visible
    assert "••••" in everything
    for value in [*in_env.values(), *typed.values()]:
        for start in range(len(value) - 4):
            assert value[start:start + 5] not in everything, value
    assert PASSWORD not in everything


def test_secret_is_shown_as_its_last_two_characters(signed_in, monkeypatch):
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "Zq0xKv0Rw9")
    monkeypatch.setenv("ALPIAN_UPLOAD_TOKEN", "abc")
    items = signed_in.settings()
    assert (items["IBKR_FLEX_TOKEN"]["masked"], items["IBKR_FLEX_TOKEN"]["set"]) == ("••••w9", True)
    assert items["ALPIAN_UPLOAD_TOKEN"]["masked"] == "••••"
    assert (items["ANTHROPIC_API_KEY"]["masked"], items["ANTHROPIC_API_KEY"]["set"]) == ("", False)


def test_a_wrong_value_does_not_break_the_list(signed_in, monkeypatch, settings_folder):
    monkeypatch.setenv("MONITOR_INTERVAL_MINUTES", "often")
    monkeypatch.setenv("POSTGRES_PORT", "x")
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "Zq0xKv0Rw9Lm0Tb")
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "111")
    overrides.save({"IBKR_FLEX_QUERY_ID": "222", "BACKUP_RETENTION_DAYS": "7"})
    path = settings_folder / "settings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["values"].update(BACKUP_RETENTION_DAYS="-1", UNKNOWN_KEY="x")
    path.write_text(json.dumps(data), encoding="utf-8")
    items = signed_in.settings()
    assert items["MONITOR_INTERVAL_MINUTES"]["error"] == "Enter a whole number, 1 or more."
    assert items["POSTGRES_PORT"]["error"] == "Enter a whole number from 1 to 65535."
    assert items["NOTIFY_WEBHOOK_URL"]["error"] and items["NOTIFY_WEBHOOK_URL"]["masked"] == "••••Tb"
    assert "ignored" in items["BACKUP_RETENTION_DAYS"]["error"]
    assert items["BACKUP_RETENTION_DAYS"]["value"] == "14"
    assert (items["IBKR_FLEX_QUERY_ID"]["value"], items["IBKR_FLEX_QUERY_ID"]["error"]) == ("222", None)


def test_a_clean_install_has_no_errors(signed_in, monkeypatch):
    for setting in settings.all_settings():
        monkeypatch.delenv(setting.key, raising=False)
    assert {k: i["error"] for k, i in signed_in.settings().items() if i["error"]} == {}


def test_a_corrupt_settings_file_is_reported_and_never_overwritten(signed_in, settings_folder):
    path = settings_folder / "settings.json"
    path.write_text("{nope", encoding="utf-8")
    assert signed_in.get("/state").json()["settings_unreadable"] is True
    assert signed_in.settings()["DISPLAY_CCY_DEFAULT"]["value"]
    answer = signed_in.put({"set": {"APP_NAME": "x"}})
    assert (answer.status_code, answer.json()["error"]) == (409, "settings_unreadable")
    assert path.read_text(encoding="utf-8") == "{nope"


def test_a_failed_copy_for_the_api_says_the_change_was_saved(signed_in, monkeypatch, settings_folder):
    real = overrides.write_atomic

    def only_the_first(path, data):
        if path.parent.name == "api":
            raise PermissionError("no")
        real(path, data)
    monkeypatch.setattr(overrides, "write_atomic", only_the_first)
    answer = signed_in.put({"set": {"DISPLAY_CCY_DEFAULT": "EUR"}})
    assert (answer.status_code, answer.json()["error"]) == (500, "api_copy")
    assert signed_in.settings()["DISPLAY_CCY_DEFAULT"]["value"] == "EUR"


# --- rules between settings -------------------------------------------------------------------

DEFAULT, ALLOWED = "DISPLAY_CCY_DEFAULT", "DISPLAY_CCY_ALLOWED"


@pytest.mark.parametrize("env,saved,body,field", [
    ({}, {}, {"set": {DEFAULT: "USD"}}, DEFAULT),
    ({DEFAULT: "CHF"}, {}, {"set": {ALLOWED: "EUR,USD"}}, ALLOWED),   # the default stays CHF
    ({}, {}, {"set": {DEFAULT: "USD", ALLOWED: "EUR,GBP"}}, DEFAULT),
    ({}, {DEFAULT: "USD", ALLOWED: "USD,GBP"}, {"remove": [DEFAULT]}, DEFAULT),   # back to EUR
    ({}, {DEFAULT: "USD", ALLOWED: "USD,EUR"}, {"remove": [ALLOWED]}, ALLOWED),
    ({DEFAULT: "GBP", ALLOWED: "GBP"}, {DEFAULT: "USD", ALLOWED: "USD,EUR"},
     {"reset": [DEFAULT]}, DEFAULT),                               # back to GBP, from .env
    ({}, {DEFAULT: "USD", ALLOWED: "USD,EUR"}, {"reset": [ALLOWED]}, ALLOWED),
])
def test_the_first_currency_must_be_one_of_the_allowed(signed_in, monkeypatch, settings_folder,
                                                       env, saved, body, field):
    for key in (DEFAULT, ALLOWED):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    if saved:
        overrides.save(saved)
    answer = signed_in.put(body)
    assert answer.status_code == 422, answer.text
    assert list(answer.json()["fields"]) == [field]
    assert overrides.load() == saved


@pytest.mark.parametrize("body", [
    {"set": {DEFAULT: "USD", ALLOWED: "USD,EUR"}},
    {"set": {ALLOWED: "CHF,GBP"}},
    {"reset": [DEFAULT, ALLOWED]},
    {"remove": [DEFAULT, ALLOWED]},
    {"set": {DEFAULT: "GBP"}, "reset": [ALLOWED]},                 # .env allows GBP
])
def test_currencies_that_fit_together_are_saved(signed_in, monkeypatch, body):
    monkeypatch.setenv(DEFAULT, "chf")                             # the API accepts lower case
    monkeypatch.setenv(ALLOWED, "CHF,GBP")
    if "remove" in body or "reset" in body:
        overrides.save({DEFAULT: "USD", ALLOWED: "USD"})
    answer = signed_in.put(body)
    assert answer.status_code == 200, answer.text


def test_another_setting_is_not_held_up_by_currencies_already_wrong(signed_in, monkeypatch):
    monkeypatch.setenv(DEFAULT, "USD")
    monkeypatch.setenv(ALLOWED, "CHF")
    assert signed_in.put({"set": {"APP_NAME": "x"}}).status_code == 200


def test_the_page_cannot_exclude_the_address_it_is_used_from(signed_in, monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", "http://dash.example.com")
    overrides.save({"APP_BASE_URL": "https://new.example.com"})
    new = {"host": "new.example.com", "proto": "https"}
    for body in ({"set": {"APP_BASE_URL": "https://other.example.com"}},
                 {"remove": ["APP_BASE_URL"]}, {"reset": ["APP_BASE_URL"]}):
        answer = signed_in.put(body, **new)
        assert answer.status_code == 422, body
        assert "new.example.com" in answer.json()["fields"]["APP_BASE_URL"]
    assert signed_in.put({"set": {"APP_BASE_URL": "https://new.example.com/dash"}}, **new).status_code == 200
    # from localhost every address is fine: localhost is never excluded
    assert signed_in.put({"set": {"APP_BASE_URL": "https://other.example.com"}}).status_code == 200


def test_a_very_long_value_is_refused(signed_in, settings_folder):
    assert signed_in.put({"set": {"APP_NAME": "x" * 4096}}).status_code == 200
    for value in ("x" * 4097, "\u00e8" * 2049):                    # counted in bytes
        answer = signed_in.put({"set": {"APP_NAME": value}})
        assert answer.status_code == 422
        assert "4096" in answer.json()["fields"]["APP_NAME"] and value not in answer.text
    with pytest.raises(overrides.OverridesError):
        overrides.save({"APP_NAME": "x" * 4097})


# --- texts ----------------------------------------------------------------------------------

@pytest.mark.parametrize("lang", ["en", "it"])
def test_connector_and_display_settings_have_label_and_help(signed_in, monkeypatch, lang):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    for key, item in signed_in.settings().items():
        if item["group"].startswith("provider:") or item["group"] == "display":
            assert item["label"] != key and item["help"], key
            assert "{" not in item["label"] + item["help"], key


@pytest.mark.parametrize("lang", ["en", "it"])
def test_every_setting_the_page_offers_has_a_plain_label_and_help(signed_in, monkeypatch, lang):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    for key, item in signed_in.settings().items():
        if item["env_only"]:         # shown read-only, with the reason
            continue
        assert item["label"] != key and item["help"], key
        assert "{" not in item["label"] + item["help"], key
        assert not item["label"].isupper() and "_" not in item["label"], key


def test_the_new_registrations_check_their_values(signed_in):
    for key, bad in (("AI_LLM_PROVIDER", "gpt"), ("PAYPAL_TOLLERANZA_CAMBIO", "1"),
                     ("PAYPAL_TOLLERANZA_CAMBIO", "x"), ("PAYPAL_FINESTRA_GIORNI", "31"),
                     ("PAYPAL_MATURAZIONE_GIORNI", "0"), ("DASHBOARD_LOGIN_REQUIRED", "maybe"),
                     ("AI_CLAUDE_TIMEOUT_S", "0")):
        answer = signed_in.put({"set": {key: bad}})
        assert answer.status_code == 422 and key in answer.json()["fields"], key
    ok = signed_in.put({"set": {"AI_LLM_PROVIDER": "claude", "PAYPAL_TOLLERANZA_CAMBIO": "0.08"}})
    assert ok.status_code == 200


def test_the_dashboard_password_switch_is_off_by_default_and_reaches_the_api(signed_in):
    item = signed_in.settings()["DASHBOARD_LOGIN_REQUIRED"]
    assert item["value"] == "false" and item["source"] == "default"
    assert "DASHBOARD_LOGIN_REQUIRED" in overrides.API_KEYS


def test_a_setting_without_texts_shows_its_key(signed_in):
    item = signed_in.settings()["MB_ADMIN_EMAIL"]
    assert (item["label"], item["help"]) == ("MB_ADMIN_EMAIL", "")


def test_every_code_and_rule_has_a_text():
    import re
    from pathlib import Path

    folder = Path(settings_api.__file__).parent
    code = "\n".join(p.read_text(encoding="utf-8") for p in folder.glob("*.py"))
    used = set(re.findall(r'(?:AuthError|Rejected|problem|SaveFailed)\((?:\d+, )?"(\w+)"', code))
    used |= {"unreadable", "already_configured", "not_configured", "not_found", "bad_request"}
    assert {"wrong_code", "forbidden_origin", "internal", "cannot_save"} <= used
    for name in used:
        assert i18n.t(f"control.error.{name}", "en") != f"control.error.{name}", name
    for rule in {*settings_api._RULES.values(), "single_line", "empty", "schedule", "int_min",
                 "int_range", "bool", "url", "email", "list", "other", "too_long",
                 "currency_not_offered", "currency_list_lacks_first", "excludes_you"}:
        assert i18n.t(f"control.invalid.{rule}", "en") != f"control.invalid.{rule}", rule


def test_catalogs_are_complete():
    assert i18n.catalog_problems() == []
    assert language() in ("en", "it")


# --- the process ----------------------------------------------------------------------------

def test_the_server_logs_no_requests_and_does_not_rewrite_them(settings_folder):
    server = config()
    assert server.access_log is False and server.proxy_headers is False
    assert server.log_config is None and server.port == 8200 and server.workers == 1


# --- doctor ---------------------------------------------------------------------------------

def _doctor(monkeypatch, answers):
    monkeypatch.setattr(doctor, "_control_answers", lambda: answers)

    def no_database():
        raise ConnectionError
    return {c.id: c for c in doctor.run(no_database, {"APP_LANGUAGE": "en"})}


def test_doctor_reports_the_service_and_the_password(settings_folder, monkeypatch):
    from control import auth

    checks = _doctor(monkeypatch, False)
    assert checks["control.reachable"].status == "warn"
    assert "docker compose up -d control" in checks["control.reachable"].fix
    assert checks["control.password"].status == "warn"
    assert "docker compose logs control" in checks["control.password"].fix
    auth.create_admin(PASSWORD)
    checks = _doctor(monkeypatch, True)
    assert checks["control.reachable"].status == checks["control.password"].status == "pass"
    (settings_folder / "admin.json").write_text("{", encoding="utf-8")
    check = _doctor(monkeypatch, True)["control.password"]
    assert check.status == "fail" and "reset-password" in check.fix


def test_state_tells_web_whether_the_whole_dashboard_asks_for_the_password(browser):
    """`web` reads this without a session, to decide for every page: off unless switched on."""
    assert browser.get("/state").json()["dashboard_protected"] is False
    assert browser.setup().status_code == 200
    assert browser.put({"set": {"DASHBOARD_LOGIN_REQUIRED": "true"}}).status_code == 200
    browser.post("/logout")
    state = browser.get("/state").json()
    assert state["dashboard_protected"] is True and state["authenticated"] is False


def test_state_is_closed_when_the_switch_cannot_be_read(browser, monkeypatch):
    monkeypatch.setenv("DASHBOARD_LOGIN_REQUIRED", "maybe")
    assert browser.get("/state").json()["dashboard_protected"] is True


def test_encryption_needs_the_file_of_the_public_key(page, monkeypatch):
    """Without it every backup would fail after writing copies that are not encrypted."""
    for key in ("BACKUP_GPG_RECIPIENT", "BACKUP_GPG_PUBKEY_FILE"):
        monkeypatch.delenv(key, raising=False)
    wanted = {"set": {"BACKUP_GPG_RECIPIENT": "me@example.com"}}
    refused = page.browser.put(wanted)
    assert refused.status_code == 422
    assert "BACKUP_GPG_PUBKEY_FILE" in refused.json()["fields"]["BACKUP_GPG_RECIPIENT"]
    monkeypatch.setenv("BACKUP_GPG_PUBKEY_FILE", "/keys/public.asc")
    assert page.browser.put(wanted).status_code == 200
    monkeypatch.delenv("BACKUP_GPG_PUBKEY_FILE")
    assert page.browser.put({"set": {"BACKUP_RETENTION_DAYS": "30"}}).status_code == 200
    assert page.browser.put({"remove": ["BACKUP_GPG_RECIPIENT"]}).status_code == 200
