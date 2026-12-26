"""Test di run.import_benchmarks: incrementale, isolamento per fondo, fallimento RUMOROSO.

- Primo run: storico dal 2023-01-01, UNA richiesta per fondo.
- Run successivi: si scrive solo dall'ultima data in tabella meno un piccolo overlap (le quote
  rettificate dalla fonte vengono riscritte in place).
- Un fondo che fallisce non blocca l'altro, ma il run esce != 0: un cambio di forma del file
  deve vedersi (job rosso), non passare in silenzio.
Nessuna rete: transport finto. DB: sqlite in-memory.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.benchmark.config import (
    BENCHMARKS,
    DEFAULT_START_DATE,
    OVERLAP_DAYS,
    BenchmarkSpec,
)
from connectors.benchmark.run import exit_code_from_results, import_benchmarks
from connectors.benchmark.tests.conftest import make_xlsx

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

sqlite3.register_adapter(Decimal, str)

_BENCH = (
    BenchmarkSpec(symbol="AAA", ticker="aaa-gy", isin="IE00TEST0001", label="Alpha", key="AAA"),
    BenchmarkSpec(symbol="BBB", ticker="bbb-gy", isin="IE00TEST0002", label="Beta", key="BBB"),
)
_ISIN = {"aaa": "IE00TEST0001", "bbb": "IE00TEST0002"}
_QUOTE = [("25-Sep-2026", 101.0), ("24-Sep-2026", 100.0), ("01-Jun-2026", 90.0),
          ("30-Dec-2022", 50.0)]


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _fondo(url: str) -> str:
    return url.rsplit("-", 2)[1]


def _ok_transport(calls: list[str], quote=_QUOTE):
    def transport(url: str) -> bytes:
        calls.append(url)
        return make_xlsx(quote, isin=_ISIN[_fondo(url)])
    return transport


def _run(conn, transport):
    return import_benchmarks(conn, dialect="sqlite", transport=transport, benchmarks=_BENCH,
                             sleep=lambda s: None)


def _righe(conn, symbol: str) -> dict[str, float]:
    return {d: float(c) for d, c in conn.execute(
        "SELECT date, close FROM benchmark_prices WHERE symbol = ? ORDER BY date", (symbol,))}


# --- config del prodotto -------------------------------------------

def test_i_fondi_del_prodotto():
    assert [(b.symbol, b.ticker, b.isin, b.currency) for b in BENCHMARKS] == [
        ("SPYY", "spyy-gy", "IE00B44Z5B48", "USD"),
        ("SPYL", "spyl-gy", "IE000XZSV718", "USD"),
    ]


def test_le_liste_duplicate_sono_allineate():
    """L'API e il report tengono una copia dell'elenco (vedi config.py)."""
    from analytics.monthly_report import _BENCHMARK_SYMBOLS
    from api.queries import _BENCHMARK_SERIES
    assert list(_BENCHMARK_SYMBOLS) == [b.symbol for b in BENCHMARKS]
    assert [(s["symbol"], s["key"], s["label"]) for s in _BENCHMARK_SERIES] == [
        (b.symbol, b.key, b.label) for b in BENCHMARKS]


def test_default_start_is_2023():
    assert DEFAULT_START_DATE == date(2023, 1, 1)


# --- incrementale --------------------------------------------------------------

def test_primo_run_storico_una_richiesta_per_fondo(conn):
    calls: list[str] = []
    results = _run(conn, _ok_transport(calls))
    assert [_fondo(u) for u in calls] == ["aaa", "bbb"]
    assert results["AAA"] == {"ok": True, "rows": 3}
    assert list(_righe(conn, "AAA")) == ["2026-06-01", "2026-09-24", "2026-09-25"]  # non il 2022
    assert exit_code_from_results(results) == 0


def test_run_successivo_scrive_solo_la_coda(conn):
    _run(conn, _ok_transport([]))
    assert 1 <= OVERLAP_DAYS <= 10
    nuove = [("28-Sep-2026", 103.0), ("25-Sep-2026", 101.5), ("01-Jun-2026", 1.0)]
    results = _run(conn, _ok_transport([], nuove))
    assert results["AAA"] == {"ok": True, "rows": 2}
    assert _righe(conn, "AAA") == {"2026-06-01": 90.0, "2026-09-24": 100.0,
                                   "2026-09-25": 101.5, "2026-09-28": 103.0}


def test_finestra_per_fondo(conn):
    conn.execute("INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
                 "VALUES ('AAA', '2026-09-20', 99.0, 'USD', 'ssga')")
    conn.commit()
    results = _run(conn, _ok_transport([]))
    assert results["AAA"]["rows"] == 2      # AAA solo la coda
    assert results["BBB"]["rows"] == 3      # BBB mai scaricato


# --- isolamento e fallimento rumoroso -----------------------------------------

def test_un_fondo_fallisce_l_altro_si_scrive_ma_exit_nonzero(conn, caplog):
    def transport(url: str) -> bytes:
        if "bbb" in url:
            raise ConnectionError("HTTP 503")
        return make_xlsx(_QUOTE, isin=_ISIN["aaa"])

    with caplog.at_level("ERROR"):
        results = _run(conn, transport)
    assert results["AAA"]["ok"] is True and results["BBB"]["ok"] is False
    assert len(_righe(conn, "AAA")) == 3 and not _righe(conn, "BBB")
    assert any("BBB" in r.message for r in caplog.records)
    assert exit_code_from_results(results) != 0


def test_un_file_di_un_altro_fondo_non_si_scrive(conn, caplog):
    with caplog.at_level("ERROR"):
        results = _run(conn, lambda url: make_xlsx(_QUOTE, isin="IE00TEST0009"))
    assert not any(r["ok"] for r in results.values())
    assert not _righe(conn, "AAA") and not _righe(conn, "BBB")
    assert any("forma" in r.message for r in caplog.records)
    assert exit_code_from_results(results) != 0
