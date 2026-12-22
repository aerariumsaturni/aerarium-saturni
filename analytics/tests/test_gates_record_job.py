"""The gates (Postgres runs) record themselves in `job_runs`; stand-in runs do not."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from analytics import check_gate_cassa, check_gate_paypal, check_gate_valuta
from core import jobs

SCHEMA = Path(__file__).resolve().parents[2] / "core" / "tests" / "schema_monitor_sqlite.sql"


@pytest.fixture
def runs(tmp_path, monkeypatch):
    """SQLite file standing in for the monitor tables; returns a reader of `job_runs`."""
    path = tmp_path / "monitor.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    conn.close()
    monkeypatch.setattr(jobs, "_open_postgres", lambda: sqlite3.connect(path))

    def read():
        c = sqlite3.connect(path)
        try:
            return c.execute("SELECT job, status, error FROM job_runs ORDER BY id").fetchall()
        finally:
            c.close()

    return read


def test_gate_records_job_failed(runs, monkeypatch):
    monkeypatch.setattr(check_gate_paypal, "_connect_postgres", lambda: object())
    monkeypatch.setattr(check_gate_paypal, "evaluate",
                        lambda conn, dialect, oggi=None: [{"ok": False}])
    monkeypatch.setattr(check_gate_paypal, "format_report", lambda e: "FAIL")
    assert check_gate_paypal.main([]) == 1
    monkeypatch.setattr(check_gate_paypal, "evaluate",
                        lambda conn, dialect, oggi=None: [{"ok": True}])
    assert check_gate_paypal.main([]) == 0
    assert runs() == [("gate-paypal", "failed", "exit code 1"), ("gate-paypal", "ok", None)]


def test_gate_crash_is_recorded_and_propagates(runs, monkeypatch):
    def down():
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(check_gate_paypal, "_connect_postgres", down)
    with pytest.raises(RuntimeError):
        check_gate_paypal.main([])
    assert runs() == [("gate-paypal", "failed", "RuntimeError: database unreachable")]


def test_valuta_gate_records_only_on_postgres(runs, monkeypatch):
    monkeypatch.setattr(check_gate_valuta, "_connect", lambda: sqlite3.connect(":memory:"))
    monkeypatch.setattr(check_gate_valuta, "esegui",
                        lambda conn, ccy, oggi=None: [{"ok": True, "nome": "x", "dettaglio": ""}])
    assert check_gate_valuta.main(["--ccy", "CHF"]) == 0
    assert runs() == [("gate-valuta", "ok", None)]
    assert check_gate_valuta.main(["--ccy", "CHF"], conn=sqlite3.connect(":memory:")) == 0
    assert len(runs()) == 1  # an injected connection is a test/stand-in run


def test_cassa_gate_standin_run_is_not_recorded(runs, tmp_path, monkeypatch):
    db = tmp_path / "standin.db"
    sqlite3.connect(db).close()
    monkeypatch.setattr(check_gate_cassa, "esegui_valuta", lambda *a, **k: 0)
    assert check_gate_cassa.main(["--start", "2025-12-31", "--end", "2026-09-30",
                                  "--valuta", "EUR", "--sqlite", str(db)]) == 0
    assert runs() == []


def test_cassa_gate_postgres_run_is_recorded(runs, monkeypatch):
    monkeypatch.setattr(check_gate_cassa, "_connect_postgres", lambda: sqlite3.connect(":memory:"))
    monkeypatch.setattr(check_gate_cassa, "valute_presenti", lambda conn: ["EUR"])
    monkeypatch.setattr(check_gate_cassa, "esegui_valuta", lambda *a, **k: 1)
    assert check_gate_cassa.main(["--start", "2025-12-31", "--end", "2026-09-30"]) == 1
    assert runs() == [("gate-cassa", "failed", "exit code 1")]


def test_an_install_without_a_broker_has_nothing_to_check(monkeypatch, capsys):
    """Every week these two would fail, and alert, on an install with banks only."""
    monkeypatch.setenv("DISPLAY_CCY_ALLOWED", "EUR,CHF")

    def empty():
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE net_worth_snapshots (snapshot_date TEXT, currency_ref TEXT)")
        return conn

    monkeypatch.setattr(check_gate_cassa, "_connect_postgres", empty)
    assert check_gate_valuta._main([], conn=empty()) == 0
    assert check_gate_cassa._main(["--start", "2026-01-01", "--end", "2026-02-01"]) == 0
    assert "❌" not in capsys.readouterr().out


def test_the_currency_gate_checks_every_converted_view(monkeypatch):
    checked = []
    monkeypatch.setattr(check_gate_valuta, "_has_returns", lambda conn: True)
    monkeypatch.setattr(check_gate_valuta, "esegui",
                        lambda conn, ccy, oggi=None: checked.append(ccy) or [{"ok": True, "nome": "x", "dettaglio": ""}])
    conn = sqlite3.connect(":memory:")
    for allowed in ("EUR", "EUR,CHF,USD"):
        monkeypatch.setenv("DISPLAY_CCY_ALLOWED", allowed)
        assert check_gate_valuta._main([], conn=conn) == 0
    assert checked == ["CHF", "USD"]
