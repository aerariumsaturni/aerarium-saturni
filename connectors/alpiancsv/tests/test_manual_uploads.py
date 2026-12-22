"""Inbox step: one `manual_uploads` row per file (origin `inbox`), rejections included."""

from __future__ import annotations

from pathlib import Path

import pytest

from connectors.alpiancsv.db import DIALECT_SQLITE
from connectors.alpiancsv.run import run_files
from connectors.alpiancsv.tests.conftest import STATEMENT_1, STATEMENT_2

SCHEMA_MONITOR = Path(__file__).resolve().parents[3] / "core" / "tests" / "schema_monitor_sqlite.sql"


@pytest.fixture()
def uploads(conn):
    conn.executescript(SCHEMA_MONITOR.read_text(encoding="utf-8"))

    def read():
        return conn.execute("SELECT provider_id, origin, status, http_status, rows, new_rows, "
                            "last_movement FROM manual_uploads ORDER BY id").fetchall()

    return read


def test_inbox_records_each_file(conn, write_csv, uploads):
    good1 = write_csv(STATEMENT_1, "one.csv")
    good2 = write_csv(STATEMENT_2, "two.csv")
    bad = write_csv("not,an,account,statement\n1,2,3,4\n", "bad.csv")
    assert run_files(conn, DIALECT_SQLITE, [good1, bad, good2], dry_run=False) == 4
    assert uploads() == [
        ("alpiancsv", "inbox", "accepted", None, 9, 9, "2026-10-16"),
        ("alpiancsv", "inbox", "rejected", None, None, None, None),
        ("alpiancsv", "inbox", "accepted", None, 9, 3, "2026-10-22"),
    ]


def test_inbox_dry_run_records_nothing(conn, write_csv, uploads):
    run_files(conn, DIALECT_SQLITE, [write_csv(STATEMENT_1)], dry_run=True)
    assert uploads() == []


def test_inbox_without_monitor_tables_still_imports(conn, write_csv):
    assert run_files(conn, DIALECT_SQLITE, [write_csv(STATEMENT_1)], dry_run=False) == 0
    assert conn.execute("SELECT count(*) FROM transactions").fetchone()[0] == 9


def test_rejection_message_is_stored(conn, write_csv, uploads):
    run_files(conn, DIALECT_SQLITE, [write_csv("x\n", "bad.csv")], dry_run=False)
    assert conn.execute("SELECT message FROM manual_uploads").fetchone()[0].startswith("rejected: ")
