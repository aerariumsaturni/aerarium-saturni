"""Test di run.import_benchmarks: incrementale, isolamento per indice,
fallimento RUMOROSO.

- Primo run: storico dal 2023-01-01 in UNA richiesta per indice.
- Run successivi: si chiede solo dall'ultima data in tabella meno un piccolo
  overlap (livelli rettificati dalla fonte vengono ri-scritti in place).
- Un indice che fallisce non blocca l'altro, ma il run esce != 0: l'endpoint non
  è documentato e un cambio di forma deve vedersi (job rosso), non passare in
  silenzio.
Nessuna rete: transport finto. DB: sqlite in-memory.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from connectors.benchmark.config import (
    BENCHMARKS,
    DEFAULT_START_DATE,
    OVERLAP_DAYS,
    BenchmarkSpec,
)
from connectors.benchmark.run import exit_code_from_results, import_benchmarks
from connectors.benchmark.tests.conftest import make_msci_json

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

sqlite3.register_adapter(Decimal, str)

_BENCH = (
    BenchmarkSpec(symbol="AAA", index_code="111111", label="Alpha", key="AAA"),
    BenchmarkSpec(symbol="BBB", index_code="222222", label="Beta", key="BBB"),
)
_TODAY = date(2026, 9, 28)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _q(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def _ok_transport(calls: list[str]):
    def transport(url: str) -> str:
        calls.append(url)
        return make_msci_json([(20260924, 100.0), (20260925, 101.0)],
                              code=_q(url)["index_codes"])
    return transport


def _run(conn, transport, **kw):
    return import_benchmarks(
        conn, dialect="sqlite", transport=transport, benchmarks=_BENCH,
        today=_TODAY, sleep=lambda s: None, **kw,
    )


def _count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM benchmark_prices").fetchone()[0]


# --- config del prodotto -------------------------------------------

def test_benchmarks_are_the_two_msci_indexes():
    assert [(b.index_code, b.symbol) for b in BENCHMARKS] == [
        ("892400", "MSCI_ACWI_NR_EUR"),
        ("984000", "MSCI_USA_NR_EUR"),
    ]
    assert [b.label for b in BENCHMARKS] == [
        "MSCI ACWI Net Return EUR",
        "MSCI USA Net Return EUR",
    ]


def test_default_start_is_2023():
    assert DEFAULT_START_DATE == date(2023, 1, 1)


# --- incrementale --------------------------------------------------------------

def test_first_run_downloads_history_one_request_per_index(conn):
    calls: list[str] = []
    results = _run(conn, _ok_transport(calls))
    assert len(calls) == 2  # UNA richiesta per indice, mai multi-codice
    assert [_q(u)["index_codes"] for u in calls] == ["111111", "222222"]
    for u in calls:
        assert _q(u)["start_date"] == "20230101"
        assert _q(u)["end_date"] == "20260928"
    assert results["AAA"] == {"ok": True, "rows": 2}
    assert _count(conn) == 4
    assert exit_code_from_results(results) == 0


def test_next_run_is_incremental_with_overlap(conn):
    _run(conn, _ok_transport([]))  # ultima data in tabella: 2026-09-25
    calls: list[str] = []
    _run(conn, _ok_transport(calls))
    atteso = date.fromordinal(date(2026, 9, 25).toordinal() - OVERLAP_DAYS)
    assert 1 <= OVERLAP_DAYS <= 10
    for u in calls:
        assert _q(u)["start_date"] == atteso.strftime("%Y%m%d")
    assert _count(conn) == 4  # idempotente: nessun duplicato


def test_incremental_start_is_per_index(conn):
    conn.execute(
        "INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
        "VALUES ('AAA', '2026-09-20', 99.0, 'EUR', 'msci')"
    )
    conn.commit()
    calls: list[str] = []
    _run(conn, _ok_transport(calls))
    starts = {_q(u)["index_codes"]: _q(u)["start_date"] for u in calls}
    assert starts["222222"] == "20230101"  # BBB mai scaricato
    assert starts["111111"] != "20230101"  # AAA solo la coda


# --- isolamento e fallimento rumoroso -----------------------------------------

def test_one_index_fails_other_written_but_exit_nonzero(conn, caplog):
    def transport(url: str) -> str:
        if "222222" in url:
            raise ConnectionError("HTTP 503")
        return make_msci_json([(20260925, 101.0)], code=_q(url)["index_codes"])

    with caplog.at_level("ERROR"):
        results = _run(conn, transport)
    assert results["AAA"]["ok"] is True
    assert results["BBB"]["ok"] is False
    assert _count(conn) == 1
    assert any("BBB" in r.message for r in caplog.records)
    assert exit_code_from_results(results) != 0


def test_shape_change_is_a_failure(conn, caplog):
    def transport(url: str) -> str:
        return '{"data": {"levels": []}}'

    with caplog.at_level("ERROR"):
        results = _run(conn, transport)
    assert not any(r["ok"] for r in results.values())
    assert _count(conn) == 0
    assert any("forma" in r.message.lower() for r in caplog.records)
    assert exit_code_from_results(results) != 0


def test_empty_response_is_a_failure(conn):
    results = _run(conn, lambda url: make_msci_json([], code=_q(url)["index_codes"]))
    assert not any(r["ok"] for r in results.values())
    assert exit_code_from_results(results) != 0


def test_no_yahoo_anywhere_in_connector():
    """Nessuna chiamata a Yahoo. Il connettore non la nomina più come URL."""
    pkg = Path(__file__).resolve().parents[1]
    for f in pkg.glob("*.py"):
        assert "yahoo.com" not in f.read_text(encoding="utf-8").lower(), f


def test_wrong_index_in_response_is_a_failure(conn):
    """Se la fonte risponde con un indice diverso da quello chiesto, niente scrittura."""
    results = _run(conn, lambda url: make_msci_json([(20260925, 1.0)], code="990100"))
    assert not any(r["ok"] for r in results.values())
    assert _count(conn) == 0
