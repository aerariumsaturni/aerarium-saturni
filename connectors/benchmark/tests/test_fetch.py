"""Test di fetch.py: URL del file, transport iniettabile, UN solo retry, errori puliti.

Nessuna rete: il transport è un callable finto; l'attesa del retry è iniettata
(nessuno sleep reale nei test).
"""

from __future__ import annotations

import pytest

from core.version import VERSION
from connectors.benchmark.fetch import HEADERS, BenchmarkFetchError, build_nav_url, fetch


def test_build_nav_url():
    assert build_nav_url("spyy-gy") == (
        "https://www.ssga.com/library-content/products/fund-data/etfs/emea/"
        "navhist-emea-en-spyy-gy.xlsx")


@pytest.mark.parametrize("ticker", ["", "../x", "SPYY GY", "spyy-gy.xlsx?a=1"])
def test_build_nav_url_rifiuta_altro(ticker):
    with pytest.raises(ValueError):
        build_nav_url(ticker)


def test_headers_have_honest_user_agent():
    """User-Agent ONESTO: niente travestimento da browser."""
    ua = HEADERS.get("User-Agent", "")
    assert ua
    assert "Mozilla" not in ua
    assert ua.startswith(f"aerarium-saturni/{VERSION} ")
    assert "personal" not in ua and "commercial" not in ua      # nothing about who runs it


def test_fetch_uses_injected_transport_once_on_success():
    seen: list[str] = []

    def transport(url: str) -> bytes:
        seen.append(url)
        return b'file'

    body = fetch("spyy-gy", transport=transport, sleep=lambda s: None)
    assert body == b'file'
    assert len(seen) == 1
    assert "spyy-gy" in seen[0]


def test_fetch_retries_once_then_succeeds():
    calls: list[str] = []
    slept: list[float] = []

    def transport(url: str) -> bytes:
        calls.append(url)
        if len(calls) == 1:
            raise ConnectionError("rete giù")
        return b'{}'

    body = fetch("spyy-gy", transport=transport, sleep=slept.append)
    assert body == b'{}'
    assert len(calls) == 2
    assert len(slept) == 1 and slept[0] > 0  # un'attesa prima del retry


def test_fetch_gives_up_after_one_retry():
    """Nessun retry aggressivo: al massimo 2 tentativi, poi errore pulito."""
    calls: list[str] = []

    def transport(url: str) -> bytes:
        calls.append(url)
        raise ConnectionError("HTTP 503")

    with pytest.raises(BenchmarkFetchError) as exc:
        fetch("spyy-gy", transport=transport, sleep=lambda s: None)
    assert len(calls) == 2
    assert "spyy-gy" in str(exc.value)
