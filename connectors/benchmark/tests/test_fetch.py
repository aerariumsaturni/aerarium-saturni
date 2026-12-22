"""Test di fetch.py: URL MSCI, transport iniettabile, UN solo retry, errori puliti.

Nessuna rete: il transport è un callable finto; l'attesa del retry è iniettata
(nessuno sleep reale nei test).
"""

from __future__ import annotations

from datetime import date

import pytest

from core.version import VERSION
from connectors.benchmark.fetch import (
    HEADERS,
    MSCI_ENDPOINT,
    BenchmarkFetchError,
    build_msci_url,
    fetch,
)


def test_build_msci_url_has_all_parameters():
    url = build_msci_url("892400", date(2023, 1, 1), date(2026, 9, 27))
    assert url.startswith(MSCI_ENDPOINT + "?")
    assert MSCI_ENDPOINT == (
        "https://app2.msci.com/products/service/index/indexmaster/"
        "getLevelDataForGraph"
    )
    for part in (
        "currency_symbol=EUR",
        "index_variant=NETR",
        "data_frequency=DAILY",
        "start_date=20230101",
        "end_date=20260927",
        "index_codes=892400",
    ):
        assert part in url


def test_build_msci_url_rejects_multiple_codes():
    """Una richiesta con più indici restituisce SOLO il primo:
    il connettore deve farne una per indice, mai una multipla."""
    with pytest.raises(ValueError):
        build_msci_url("892400,984000", date(2026, 1, 1), date(2026, 1, 2))


def test_headers_have_honest_user_agent():
    """User-Agent ONESTO: niente travestimento da browser."""
    ua = HEADERS.get("User-Agent", "")
    assert ua
    assert "Mozilla" not in ua
    assert ua.startswith(f"aerarium-saturni/{VERSION} ")
    assert "personal" not in ua and "commercial" not in ua      # nothing about who runs it


def test_fetch_uses_injected_transport_once_on_success():
    seen: list[str] = []

    def transport(url: str) -> str:
        seen.append(url)
        return '{"indexes": {"INDEX_LEVELS": []}}'

    body = fetch("892400", date(2026, 1, 1), date(2026, 1, 2),
                 transport=transport, sleep=lambda s: None)
    assert body == '{"indexes": {"INDEX_LEVELS": []}}'
    assert len(seen) == 1
    assert "index_codes=892400" in seen[0]


def test_fetch_retries_once_then_succeeds():
    calls: list[str] = []
    slept: list[float] = []

    def transport(url: str) -> str:
        calls.append(url)
        if len(calls) == 1:
            raise ConnectionError("rete giù")
        return "{}"

    body = fetch("892400", date(2026, 1, 1), date(2026, 1, 2),
                 transport=transport, sleep=slept.append)
    assert body == "{}"
    assert len(calls) == 2
    assert len(slept) == 1 and slept[0] > 0  # un'attesa prima del retry


def test_fetch_gives_up_after_one_retry():
    """Nessun retry aggressivo: al massimo 2 tentativi, poi errore pulito."""
    calls: list[str] = []

    def transport(url: str) -> str:
        calls.append(url)
        raise ConnectionError("HTTP 503")

    with pytest.raises(BenchmarkFetchError) as exc:
        fetch("892400", date(2026, 1, 1), date(2026, 1, 2),
              transport=transport, sleep=lambda s: None)
    assert len(calls) == 2
    assert "892400" in str(exc.value)
