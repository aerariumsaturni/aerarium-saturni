"""A running control service on an empty settings folder, as the browser reaches it through `web`."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.auth import Auth
from core import providers

PASSWORD = "correct horse 9"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Browser:
    """Sends what `web` sends for a browser that is on `host`."""

    def __init__(self, auth: Auth, clock: Clock, caplog, **app):
        self.auth, self.clock, self.caplog = auth, clock, caplog
        self.guard = create_app(auth, clock=clock, **app)
        self.client = TestClient(self.guard, base_url="https://control:8200",
                                 raise_server_exceptions=False)

    def send(self, method, path, *, host="localhost:3001", proto="http", origin="same", **kwargs):
        headers = {"X-Forwarded-Host": host, "X-Forwarded-Proto": proto}
        if origin == "same":
            origin = f"{proto}://{host}"
        if origin is not None and method != "GET":
            headers["Origin"] = origin
        headers.update(kwargs.pop("headers", {}))
        return self.client.request(method, path, headers=headers, **kwargs)

    def get(self, path, **kwargs):
        return self.send("GET", path, **kwargs)

    def post(self, path, json=None, **kwargs):
        return self.send("POST", path, json=json, **kwargs)

    def put(self, body, **kwargs):
        return self.send("PUT", "/settings", json=body, **kwargs)

    def codes(self) -> list[str]:
        """The setup codes printed so far."""
        found = [re.search(r"setup code: (\S+)$", r.getMessage()) for r in self.caplog.records]
        return [m[1] for m in found if m]

    def setup(self, password=PASSWORD, **kwargs):
        self.get("/state")
        return self.post("/setup", {"code": self.codes()[-1], "password": password}, **kwargs)

    def settings(self, query="") -> dict[str, dict]:
        answer = self.get("/settings" + query)
        assert answer.status_code == 200, answer.text
        return {item["key"]: item for item in answer.json()}


@pytest.fixture
def browser(settings_folder, monkeypatch, caplog):
    for key in ("APP_BASE_URL", "APP_LANGUAGE"):
        monkeypatch.delenv(key, raising=False)
    caplog.set_level(logging.DEBUG)
    clock = Clock()
    return Browser(Auth(clock=clock), clock, caplog)


@pytest.fixture
def signed_in(browser):
    assert browser.setup().status_code == 200
    return browser


# ------------------------------------------------------------------------- the connectors page

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = (ROOT / "core" / "tests" / "schema_monitor_sqlite.sql",
           ROOT / "monitor" / "tests" / "schema_checks_sqlite.sql")
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
MORNING = NOW.replace(hour=7)          # the daily ingest of the test day


class Page:
    """An install as the connectors page sees it: a database, a folder with `secrets/`, a fixed
    clock. Nothing leaves the computer: Enable Banking is `self.bank` (test_banks_api)."""

    def __init__(self, folder: Path, monkeypatch):
        self.folder, self.monkeypatch, self.now = folder, monkeypatch, NOW
        self.path = folder / "db.sqlite"
        with self.db() as conn:
            for schema in SCHEMAS:
                conn.executescript(schema.read_text(encoding="utf-8"))
        self.browser: Browser | None = None

    def db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def sql(self, text: str, *params):
        conn = self.db()
        try:
            rows = conn.execute(text, params).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    # -- what is configured
    def enable(self, *ids: str) -> None:
        for provider in providers.registry().values():
            self.monkeypatch.setenv(provider.enabled_setting, "true" if provider.id in ids else "false")

    def keys(self) -> None:
        self.monkeypatch.setenv("ENABLEBANKING_APP_ID", "app-invented")
        (self.folder / "secrets" / "enablebanking_private.pem").write_text("invented", encoding="utf-8")

    def session(self, loose=(), **banks: dict) -> dict:
        """The session file: `Example_Bank={"until": days, "accounts": n, "updated": days ago}`,
        plus the account ids of `loose`, tied to no bank."""
        records, uids = {}, list(loose)
        for name, given in banks.items():
            name = name.replace("_", " ")
            own = [f"uid-{name}-{n}" for n in range(given.get("accounts", 1))]
            uids += own
            records[name] = {
                "paese": given.get("country", "IT"), "session_id": "session-secret",
                "account_uids": own,
                "valid_until": (NOW + timedelta(days=given.get("until", 60), hours=1)).isoformat(),
                "aggiornato": (NOW - timedelta(days=given.get("updated", 30))).isoformat()}
        state = {"account_uids": uids, "banche": records}
        self.file().write_text(json.dumps(state), encoding="utf-8")
        return state

    def file(self) -> Path:
        return self.folder / "secrets" / "eb_session.json"

    # -- what happened
    def run(self, provider: str, status: str = "ok", error: str | None = None,
            at: datetime = MORNING, job: str = "ingest", minutes: int = 2) -> None:
        end = (at + timedelta(minutes=minutes)).isoformat()
        [(job_id,)] = self.sql("INSERT INTO job_runs (job, started_at, finished_at, status) "
                               "VALUES (?, ?, ?, ?) RETURNING id", job, at.isoformat(), end,
                               "failed" if status == "failed" else "ok")
        self.sql("INSERT INTO provider_runs (job_run_id, provider_id, status, exit_code, error) "
                 "VALUES (?, ?, ?, ?, ?)", job_id, provider, status,
                 3 if status == "failed" else 0, error)

    def bank_run(self, bank: str, status: str = "ok", error: str | None = None,
                 at: datetime = MORNING) -> None:
        """A run asked for one bank, with the access it recorded."""
        self.access(bank, "manual", at + timedelta(seconds=5))
        self.run("enablebanking", status, error, at, "ingest-partial")

    def access(self, bank: str, kind: str = "ingest", at: datetime = MORNING) -> None:
        self.sql("INSERT INTO bank_accesses (bank, at, kind) VALUES (?, ?, ?)", bank,
                 at.isoformat(), kind)

    def account(self, source: str, institution: str | None = None, days_ago: int = 0) -> None:
        self.sql("INSERT INTO accounts (source, name, institution, ultimo_fetch) VALUES (?, ?, ?, ?)",
                 source, f"SECRET-IBAN-{self.sql('SELECT COUNT(*) FROM accounts')[0][0]}",
                 institution, (NOW - timedelta(days=days_ago)).date().isoformat())

    def incident(self, key: str, opened: datetime = MORNING, seen: datetime = NOW) -> None:
        self.sql("INSERT INTO incidents (key, title, detail, fix_steps, opened_at, last_seen_at) "
                 "VALUES (?, 'Monitor title', 'Monitor detail', 'docker compose run', ?, ?)", key,
                 opened.isoformat(), seen.isoformat())

    # -- what the page gets
    def rows(self) -> dict[str, dict]:
        answer = self.browser.get("/connectors")
        assert answer.status_code == 200, answer.text
        for word in ("docker", "SECRET-IBAN", "uid-", "session-secret", "Monitor "):
            assert word not in answer.text
        return {row["id"]: row for row in answer.json()}

    def requests(self) -> list[tuple]:
        return self.sql("SELECT id, job, params, status FROM job_requests ORDER BY id")


@pytest.fixture
def page(tmp_path, settings_folder, monkeypatch, caplog):
    """A signed-in browser on an install with nothing switched on."""
    from connectors.enablebanking import quota
    from control import child, connectors, overview, worker

    (tmp_path / "secrets").mkdir()
    monkeypatch.chdir(tmp_path)
    for key in ("APP_BASE_URL", "SCHEDULE_INGEST", "INGESTION_SKIP", "ENABLEBANKING_BANKS_OFF",
                "ENABLEBANKING_APP_ID", "ENABLEBANKING_PRIVATE_KEY_PATH", "IBKR_FLEX_TOKEN",
                "IBKR_FLEX_QUERY_ID", "ENABLEBANKING_REDIRECT_URL", "CONSENT_WARNING_DAYS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("APP_LANGUAGE", "en")
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    install = Page(tmp_path, monkeypatch)
    install.enable()
    monkeypatch.setattr(connectors, "connect", install.db)
    monkeypatch.setattr(connectors, "now", lambda: install.now)
    monkeypatch.setattr(overview, "now", lambda: install.now)
    monkeypatch.setattr(quota, "connect", install.db)

    class SameProcess(child.Child):
        """Runs the task here, through the same JSON; the real child has its own tests."""
        async def spawn(self, task, payload, timeout):
            return json.loads(json.dumps(worker.handle(task, json.loads(json.dumps(payload)))))

    caplog.set_level(logging.DEBUG)
    clock = Clock()
    install.child = SameProcess()
    install.browser = Browser(Auth(clock=clock), clock, caplog, child=install.child)
    assert install.browser.setup().status_code == 200
    return install
