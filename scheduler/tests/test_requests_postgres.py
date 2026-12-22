"""The parts of job requests that only a real Postgres can show: two writers at once, the
advisory lock between processes, `jsonb` equality, a missing table. Skipped without
`PG_TEST_ADMIN_DSN`; each test gets its own throwaway database."""

from __future__ import annotations

import importlib.util
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import pytest

from core import joblock, jobs
from scheduler import requests
from scheduler.loop import Scheduler
from scheduler.tests.conftest import Spawner

PG_DSN = os.environ.get("PG_TEST_ADMIN_DSN", "").strip()
ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")


@pytest.fixture
def pg(monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    base = PG_DSN.rsplit("/", 1)[0]
    name = f"test_req_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    dsn = f"{base}/{name}"
    with psycopg.connect(dsn) as conn:
        conn.execute((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
        conn.commit()
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    monkeypatch.setenv("APP_LANGUAGE", "en")
    opened = []

    def connect():
        conn = psycopg.connect(dsn)
        opened.append(conn)
        return conn

    connect.dsn = dsn
    yield connect
    for conn in opened:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def now():
    return datetime.now(timezone.utc)


def test_two_callers_at_once_get_the_same_request(pg):
    for round_ in range(5):
        bank = f"bank-{round_}"
        ids, errors = [], []
        barrier = threading.Barrier(8)

        def caller():
            conn = pg()
            try:
                barrier.wait()
                ids.append(requests.enqueue(conn, "ingest-bank", {"bank": bank}))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=caller) for _ in range(8)]
        [th.start() for th in threads]
        [th.join() for th in threads]
        assert errors == [] and len(set(ids)) == 1 and len(ids) == 8
        conn = pg()
        assert conn.execute("SELECT COUNT(*) FROM job_requests WHERE params = %s::jsonb",
                            ('{"bank": "%s"}' % bank,)).fetchone()[0] == 1


def test_params_come_back_as_a_dict_and_key_order_does_not_matter(pg):
    conn = pg()
    one = requests.enqueue(conn, "ingest-provider", {"provider": "ecb"})
    conn.execute("UPDATE job_requests SET params = '{\"provider\":   \"ecb\"}'::jsonb")
    conn.commit()
    assert requests.enqueue(conn, "ingest-provider", {"provider": "ecb"}) == one
    got = requests.get(conn, one)
    assert got["params"] == {"provider": "ecb"} and got["status"] == "queued"
    assert got["requested_at"].tzinfo is not None


def test_a_request_waits_while_another_connection_holds_the_lock(pg):
    holder = pg()
    assert joblock.try_lock(holder) is True               # a scheduled job, or a manual ingestion
    conn = pg()
    request_id = requests.enqueue(conn, "ingest-all", {})
    spawner = Spawner()
    sched = Scheduler(connect=pg, spawn=spawner, sleep=lambda s: None)
    assert sched.poll_requests() is False
    assert spawner.calls == [] and requests.get(conn, request_id)["status"] == "queued"
    joblock.unlock(holder)
    assert sched.poll_requests() is True
    assert requests.get(conn, request_id)["status"] == "ok" and spawner.names == ["ingest-all"]
    # and the lock is free again afterwards
    other = pg()
    assert joblock.try_lock(other) is True


def test_the_lock_is_exclusive_and_released_with_the_connection(pg):
    a, b = pg(), pg()
    with joblock.job_lock(a) as got_a:
        with joblock.job_lock(b) as got_b:
            assert got_a is True and got_b is False
    with joblock.job_lock(b) as again:
        assert again is True
    assert joblock.try_lock(a) is True
    assert joblock.try_lock(b) is False
    a.close()                                              # a crashed holder frees it
    assert joblock.try_lock(b) is True


def test_a_stale_running_request_is_failed_on_start(pg):
    conn = pg()
    request_id = requests.enqueue(conn, "ingest-all", {})
    conn.execute("UPDATE job_requests SET status = 'running', started_at = now() WHERE id = %s",
                 (request_id,))
    conn.commit()
    sched = Scheduler(connect=pg, spawn=Spawner(), sleep=lambda s: None)
    assert sched.recover() is True
    done = requests.get(conn, request_id)
    assert done["status"] == "failed" and done["finished_at"] is not None


def test_without_016_the_schedule_goes_on_and_the_buttons_are_off(pg, caplog, monkeypatch):
    for key in ("SCHEDULE_INGEST", "SCHEDULE_BACKUP", "SCHEDULE_GATE_PAYPAL",
                "SCHEDULE_GATE_CASH", "SCHEDULE_GATE_FX", "SCHEDULE_REPORT"):
        monkeypatch.setenv(key, "")
    conn = pg()
    conn.execute("DROP TABLE job_requests")
    conn.commit()
    sched = Scheduler(connect=pg, spawn=Spawner(), sleep=lambda s: None)
    with caplog.at_level(logging.INFO):
        assert sched.recover() is True                    # stale runs are still closed
        assert sched.poll_requests() is False
        assert sched.tick() == []
    assert caplog.text.count("job_requests is missing") == 1
    assert conn.execute("SELECT last_status FROM scheduler_state WHERE job = '__scheduler__'"
                        ).fetchone() == ("ok",)


def test_a_manual_ingestion_waits_its_turn_on_the_real_lock(pg, monkeypatch, capsys):
    url = urlparse(pg.dsn)
    for key, value in (("POSTGRES_HOST", url.hostname), ("POSTGRES_PORT", str(url.port)),
                       ("POSTGRES_USER", url.username), ("POSTGRES_PASSWORD", url.password),
                       ("POSTGRES_DB", url.path.lstrip("/"))):
        monkeypatch.setenv(key, value)
    monkeypatch.delenv(joblock.HELD_VAR, raising=False)
    monkeypatch.delenv("INGESTION_SKIP", raising=False)
    spec = importlib.util.spec_from_file_location("run_ingestion", ROOT / "jobs" / "run_ingestion.py")
    ri = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ri)
    ran = []
    monkeypatch.setattr(ri, "run_connector", lambda name, extra=(): ran.append(name) or (0, None))

    holder = pg()
    assert joblock.try_lock(holder) is True               # the scheduler is running a job
    assert ri.main([]) == 75 and ran == []
    assert "another job is running" in capsys.readouterr().err.lower()
    joblock.unlock(holder)

    assert ri.main(["--only", "ecb"]) == 0                # free: it runs, records, and lets go
    assert ran == ["ecb", "paypal", "categorie"]
    assert pg().execute("SELECT job FROM job_runs").fetchall() == [("ingest-partial",)]
    assert joblock.try_lock(holder) is True


def test_the_first_sight_of_a_future_stamp_survives_a_restart_on_postgres(pg, monkeypatch):
    sched = Scheduler(connect=pg, spawn=Spawner(), sleep=lambda s: None)
    conn = pg()
    stamp = datetime(2027, 12, 1, 12, tzinfo=timezone.utc)
    first = datetime(2026, 12, 21, 8, tzinfo=timezone.utc)
    sched._store_first_seen(conn, "SCHEDULE_INGEST", stamp, first)
    sched._store_first_seen(conn, "SCHEDULE_INGEST", stamp, first.replace(hour=9))   # no overwrite
    other = Scheduler(connect=pg, spawn=Spawner(), sleep=lambda s: None)               # "restart"
    assert other._load_first_seen(conn, "SCHEDULE_INGEST", stamp) == first
    newer = stamp.replace(day=2)
    other._store_first_seen(conn, "SCHEDULE_INGEST", newer, first)
    assert other._load_first_seen(conn, "SCHEDULE_INGEST", stamp) is None            # old one gone
    assert conn.execute("SELECT COUNT(*) FROM scheduler_state").fetchone()[0] == 1
