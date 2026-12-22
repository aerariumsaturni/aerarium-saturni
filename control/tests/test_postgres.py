"""The connectors page on the real schema: types and SQL that SQLite does not check. Skipped
without `PG_TEST_ADMIN_DSN`; each test gets its own throwaway database. Invented data."""

from __future__ import annotations

import base64
import os
import uuid
from datetime import timedelta
from pathlib import Path

import pytest

from connectors.alpiancsv.tests.conftest import STATEMENT_1
from control.tests.conftest import NOW

PG_DSN = os.environ.get("PG_TEST_ADMIN_DSN", "").strip()
ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")


@pytest.fixture
def real(page, monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    from connectors.enablebanking import quota
    from control import connectors, worker

    name = f"test_page_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    dsn = f"{PG_DSN.rsplit('/', 1)[0]}/{name}"
    with psycopg.connect(dsn) as conn:
        conn.execute((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
    for module in (connectors, quota, worker):
        monkeypatch.setattr(module, "connect", lambda: psycopg.connect(dsn))
    page.pg = lambda: psycopg.connect(dsn, autocommit=True)
    yield page
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_rows_and_update(real):
    real.enable("enablebanking", "ibkr", "alpiancsv", "benchmark")
    real.keys()
    real.session(loose=["uid-old"], Example_Bank={}, Other_Bank={})
    with real.pg() as conn:
        for name, source, bank in (("a", "enablebanking", "Example Bank"),
                                   ("b", "enablebanking", "Other Bank"), ("c", "ibkr", None)):
            conn.execute("INSERT INTO accounts (source, name, institution, ultimo_fetch) "
                         "VALUES (%s, %s, %s, %s)", (source, name, bank, NOW.date()))
        [run] = conn.execute("INSERT INTO job_runs (job, started_at, finished_at, status) VALUES "
                             "('ingest-partial', %s, %s, 'ok') RETURNING id",
                             (NOW - timedelta(hours=1), NOW - timedelta(minutes=55))).fetchone()
        conn.execute("INSERT INTO provider_runs (job_run_id, provider_id, status, exit_code, error) VALUES "
                     "(%s, 'enablebanking', 'failed', 3, 'ERROR reasons=HTTP 403 x1')", (run,))
        conn.execute("INSERT INTO bank_accesses (bank, at, kind) VALUES ('example-bank', %s, 'manual')",
                     (NOW - timedelta(minutes=59),))
        conn.execute("INSERT INTO incidents (key, title, detail, fix_steps, alert_type, opened_at, "
                     "last_seen_at) VALUES ('ingest:enablebanking', 't', 'd', 'f', 'source_broken', %s, %s)",
                     (NOW, NOW))
    rows = real.rows()
    assert rows["bank:example-bank"]["state"] == "attention"
    assert rows["bank:other-bank"]["state"] == "works"
    first = real.browser.post("/connectors/bank:other-bank/update").json()["request_id"]
    assert real.browser.post("/connectors/bank:other-bank/update").json()["request_id"] == first
    assert real.rows()["bank:other-bank"]["request_id"] == first
    assert real.browser.get(f"/requests/{first}").json() == {"status": "queued", "detail": None}


def test_closing_an_account(real):
    real.enable("enablebanking")
    real.keys()
    real.session(Example_Bank={"updated": 1})
    with real.pg() as conn:
        for name, day in (("a", NOW.date()), ("b", NOW.date() - timedelta(days=1))):
            conn.execute("INSERT INTO accounts (source, name, institution, ultimo_fetch) "
                         "VALUES ('enablebanking', %s, 'Example Bank', %s)", (name, day))
        conn.execute("INSERT INTO balances (account_id, balance, currency, as_of_date, base_currency) "
                     "SELECT id, 12.5, 'USD', '2026-12-01', 'EUR' FROM accounts WHERE name = 'b'")
    with real.pg() as conn:
        [run] = conn.execute("INSERT INTO job_runs (job, started_at, finished_at, status) VALUES "
                             "('ingest', %s, %s, 'ok') RETURNING id", (NOW, NOW)).fetchone()
        conn.execute("INSERT INTO provider_runs (job_run_id, provider_id, status, exit_code) "
                     "VALUES (%s, 'enablebanking', 'ok', 0)", (run,))
    [left] = real.rows()["bank:example-bank"]["left_out"]
    assert (left["currency"], left["balance"], left["date"]) == ("USD", 12.5, "2026-12-01")
    answer = real.browser.post("/connectors/bank:example-bank/closed", {"accounts": [left["id"]]})
    assert answer.status_code == 200
    assert real.rows()["bank:example-bank"]["state"] == "works"
    with real.pg() as conn:
        assert conn.execute("SELECT balance::float, balance_base::float, as_of_date FROM balances "
                            "ORDER BY id DESC LIMIT 1").fetchone() == (0, 0, NOW.date())


def test_alpian_import_is_stored(real):
    from control import worker

    given = {"csv": base64.b64encode(STATEMENT_1.encode()).decode()}
    assert worker.handle("import-alpian", given) == {
        "ok": {"rows": 9, "new_rows": 9, "last_movement": "2026-10-16"}}
    assert worker.handle("import-alpian", {"csv": ""}) == {"error": "not_a_statement"}
    with real.pg() as conn:
        assert conn.execute("SELECT status, new_rows FROM manual_uploads ORDER BY id").fetchall() == [
            ("accepted", 9), ("rejected", None)]
        assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone() == (9,)


def test_a_database_error_in_the_middle_is_still_recorded(real, monkeypatch):
    """After an error Postgres refuses everything until the rollback."""
    import api.alpian_upload as module
    from control import worker

    monkeypatch.setattr(module, "applica_regole", lambda conn: conn.execute("SELECT nonsense"))
    given = {"csv": base64.b64encode(STATEMENT_1.encode()).decode()}
    assert worker.handle("import-alpian", given) == {"error": "import_failed"}
    with real.pg() as conn:
        assert conn.execute("SELECT status, http_status FROM manual_uploads").fetchall() == [("rejected", 500)]


# --- the database update and the job lock, on the real lock and the real migrations -----------

def test_migrate_waits_for_the_job_lock_and_works_without_job_requests(real, monkeypatch, tmp_path):
    """A running job holds the advisory lock: the update is refused, nothing is applied. Once the
    lock is free it applies 016 on a database that has no `job_requests`, and gives the lock back."""
    from control import worker
    from core import joblock

    with real.pg() as conn:                           # as a database from before 016
        conn.execute("DROP TABLE job_requests")
        conn.execute("DROP TABLE bank_accesses")
        conn.execute("DELETE FROM schema_migrations WHERE filename = '016-control.sql'")
    dsn_connect = real.pg

    def fresh():
        conn = dsn_connect()
        conn.autocommit = False
        return conn
    monkeypatch.setattr(worker, "migration_connection", fresh)

    holder = dsn_connect()                            # "the scheduler is running a job"
    assert joblock.try_lock(holder) is True
    with pytest.raises(worker.Refused) as refused:
        worker.migrate_database({})
    assert refused.value.code == "job_running"
    with real.pg() as conn:
        assert conn.execute("SELECT to_regclass('job_requests')").fetchone()[0] is None

    joblock.unlock(holder)
    holder.close()
    assert worker.migrate_database({}) == {"applied": ["016-control.sql"]}
    with real.pg() as conn:
        assert conn.execute("SELECT to_regclass('job_requests')").fetchone()[0] is not None
        assert joblock.try_lock(conn) is True         # the update gave the lock back
        joblock.unlock(conn)
    assert worker.migrate_database({}) == {"applied": []}
