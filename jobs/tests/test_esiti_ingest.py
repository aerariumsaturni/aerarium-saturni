# Esiti dell'ingestione registrati su DB (job_runs + provider_runs, migrazione 014).
# SQLite su file temporaneo al posto di Postgres, run_connector finto: nessuna rete.
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

from core import jobs

_MODULE_PATH = Path(__file__).resolve().parent.parent / "run_ingestion.py"
_SCHEMA = Path(__file__).resolve().parents[2] / "core" / "tests" / "schema_monitor_sqlite.sql"


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "monitor.db"
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.close()
    monkeypatch.setattr(jobs, "_open_postgres", lambda: sqlite3.connect(path))
    return path


@pytest.fixture
def ri(monkeypatch, db_path):
    for pid in ("ecb", "ibkr", "enablebanking", "alpiancsv", "benchmark"):
        monkeypatch.setenv(f"PROVIDER_{pid.upper()}_ENABLED", "true")
    monkeypatch.delenv("INGESTION_SKIP", raising=False)
    spec = importlib.util.spec_from_file_location("run_ingestion", _MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _finto(ri, monkeypatch, esiti: dict[str, tuple[int, str | None]]):
    monkeypatch.setattr(ri, "run_connector", lambda name: esiti.get(name, (0, None)))


def _righe(db_path):
    conn = sqlite3.connect(db_path)
    try:
        job = conn.execute("SELECT job, status, error FROM job_runs").fetchall()
        prov = conn.execute("SELECT provider_id, status, exit_code, error FROM provider_runs "
                            "ORDER BY id").fetchall()
    finally:
        conn.close()
    return job, prov


def test_ingest_records_job_and_provider_runs(ri, monkeypatch, db_path):
    _finto(ri, monkeypatch, {"ibkr": (1, "ERROR connectors.ibkr: [1012] Token has expired")})
    assert ri.main() == 1
    job, prov = _righe(db_path)
    assert job == [("ingest", "failed", "failed steps: ibkr")]
    by_id = {p[0]: p for p in prov}
    assert [p[0] for p in prov] == ["ecb", "ibkr", "enablebanking", "alpiancsv", "paypal",
                                    "categorie", "benchmark"]
    assert by_id["ecb"][1:] == ("ok", 0, None)
    assert by_id["ibkr"][1:] == ("failed", 1, "ERROR connectors.ibkr: [1012] Token has expired")


def test_all_ok_records_ok(ri, monkeypatch, db_path):
    _finto(ri, monkeypatch, {})
    assert ri.main() == 0
    job, prov = _righe(db_path)
    assert job == [("ingest", "ok", None)]
    assert {p[1] for p in prov} == {"ok"}


def test_skipped_and_disabled_recorded(ri, monkeypatch, db_path):
    monkeypatch.setenv("PROVIDER_BENCHMARK_ENABLED", "false")
    monkeypatch.setenv("INGESTION_SKIP", "ibkr")
    _finto(ri, monkeypatch, {})
    assert ri.main() == 0
    _, prov = _righe(db_path)
    by_id = {p[0]: p[1:] for p in prov}
    assert by_id["ibkr"] == ("skipped", None, None)
    assert by_id["benchmark"] == ("disabled", None, None)
    assert by_id["ecb"] == ("ok", 0, None)


def test_partial_result_recorded_and_job_stays_ok(ri, monkeypatch, db_path):
    line = "PROVIDER_PARTIAL skipped=2 total=5 reasons=HTTP 400 x1, HTTP 429 x1"
    _finto(ri, monkeypatch, {"enablebanking": (0, line)})
    assert ri.main() == 0  # a partial result does not turn the nightly job red
    job, prov = _righe(db_path)
    assert job == [("ingest", "ok", None)]
    assert {p[0]: p[1:] for p in prov}["enablebanking"] == ("partial", 0, line)


def test_db_down_does_not_change_the_outcome(ri, monkeypatch):
    def boom():
        raise RuntimeError("no database")

    monkeypatch.setattr(jobs, "_open_postgres", boom)
    _finto(ri, monkeypatch, {"ecb": (3, "ERROR x")})
    assert ri.main() == 1


def test_run_connector_keeps_stderr_tail_and_tees_it(ri, monkeypatch, capsys):
    """Real subprocess: stderr reaches the parent AND the failure reason is extracted."""
    script = ("import sys; sys.stderr.write('INFO start\\n'); "
              "sys.stderr.write('ERROR connectors.x: Fetch failed: [1012] Token has expired\\n'); "
              "sys.exit(3)")
    monkeypatch.setattr(ri, "module_for", lambda name: "unused")
    monkeypatch.setattr(ri.sys, "executable", sys.executable)
    real_popen = ri.subprocess.Popen
    monkeypatch.setattr(ri.subprocess, "Popen",
                        lambda argv, **kw: real_popen([sys.executable, "-c", script], **kw))
    rc, error = ri.run_connector("x")
    assert rc == 3 and "[1012] Token has expired" in error
    assert "[1012] Token has expired" in capsys.readouterr().err


def test_run_connector_detects_partial_line_on_exit_zero(ri, monkeypatch):
    script = ("import sys; sys.stderr.write('PROVIDER_PARTIAL skipped=1 total=3 "
              "reasons=HTTP 400 x1\\n')")
    monkeypatch.setattr(ri, "module_for", lambda name: "unused")
    real_popen = ri.subprocess.Popen
    monkeypatch.setattr(ri.subprocess, "Popen",
                        lambda argv, **kw: real_popen([sys.executable, "-c", script], **kw))
    assert ri.run_connector("x") == (0, "PROVIDER_PARTIAL skipped=1 total=3 reasons=HTTP 400 x1")


def test_run_connector_clean_exit_has_no_error(ri, monkeypatch):
    monkeypatch.setattr(ri, "module_for", lambda name: "unused")
    real_popen = ri.subprocess.Popen
    monkeypatch.setattr(ri.subprocess, "Popen",
                        lambda argv, **kw: real_popen([sys.executable, "-c", "pass"], **kw))
    assert ri.run_connector("x") == (0, None)


def test_recorded_error_is_redacted(ri, monkeypatch, db_path):
    """Canary: the real value of a registered secret inside a traceback never reaches a row."""
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "canary-ingest-7731")
    script = ("import sys; sys.stderr.write('Traceback (most recent call last):\\n'); "
              "sys.stderr.write('  File \"x\", line 1\\n'); "
              "sys.stderr.write('RuntimeError: bad credentials canary-ingest-7731\\n'); sys.exit(1)")
    monkeypatch.setattr(ri, "module_for", lambda name: "unused")
    real_popen = ri.subprocess.Popen
    monkeypatch.setattr(ri.subprocess, "Popen",
                        lambda argv, **kw: real_popen([sys.executable, "-c", script], **kw))
    assert ri.main() == 1
    job, prov = _righe(db_path)
    texts = " ".join(str(c) for row in job + prov for c in row)
    assert "canary-ingest-7731" not in texts
    assert "RuntimeError: bad credentials" in texts
