"""The access log and the stored bank name on a real Postgres (the other tests use SQLite)."""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from connectors.enablebanking import quota
from connectors.enablebanking.db import write_normalized
from connectors.enablebanking.normalize import NormalizedData, aggiungi_conto, normalize_conto

ADMIN = os.environ.get("PG_TEST_ADMIN_DSN")
NAME = "aerarium_test_banks"
NOON = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def pg():
    if not ADMIN:
        pytest.skip("PG_TEST_ADMIN_DSN not set: Postgres run skipped here")
    import psycopg
    from psycopg.conninfo import make_conninfo

    with psycopg.connect(ADMIN, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {NAME}")
        admin.execute(f"CREATE DATABASE {NAME}")
    conn = psycopg.connect(make_conninfo(ADMIN, dbname=NAME))
    try:
        conn.execute((Path(__file__).parents[3] / "db" / "schema.sql").read_text(encoding="utf-8"))
        conn.commit()
        yield conn
    finally:
        conn.close()
        with psycopg.connect(ADMIN, autocommit=True) as admin:
            admin.execute(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")


def test_quota_on_postgres(pg):
    tomorrow = datetime(2026, 12, 23, 7, 0, tzinfo=timezone.utc)
    quota.record(pg, "Example Bank", "ingest", NOON - timedelta(hours=5))
    assert quota.next_manual(pg, "example-bank", NOON, tomorrow) is None
    quota.record(pg, "example-bank", "manual", NOON)
    assert quota.next_manual(pg, "example-bank", NOON + timedelta(hours=1), tomorrow) == tomorrow
    pg.execute("DROP TABLE bank_accesses")
    pg.commit()
    with pytest.raises(quota.NotRecorded):
        quota.record(pg, "example-bank", "manual", NOON)
    assert pg.execute("SELECT 1").fetchone() == (1,)      # the connection is still usable


def test_the_bank_name_changes_in_place(pg):
    def write(name, bic="UNCRITMM"):
        data = NormalizedData()
        aggiungi_conto(data, normalize_conto(
            {"identification_hash": "h-1", "currency": "EUR", "account_servicer": {"bic_fi": bic}},
            {"balances": []}, {"transactions": [
                {"entry_reference": "t1", "status": "BOOK", "credit_debit_indicator": "DBIT",
                 "booking_date": "2026-12-01", "transaction_amount": {"amount": "5", "currency": "EUR"}}]},
            date(2026, 12, 22), institution=name))
        write_normalized(pg, data)
        return pg.execute("SELECT id, name, institution FROM accounts").fetchall()

    (first,) = write(None)
    assert first[1:] == ("h-1", "Buddy Bank")
    assert write("Example Bank") == [(first[0], "h-1", "Example Bank")]
    assert write(None) == write(None, bic="") == [(first[0], "h-1", "Example Bank")]
    assert pg.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
