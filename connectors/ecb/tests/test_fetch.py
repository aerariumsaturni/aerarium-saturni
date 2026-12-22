"""Test di fetch() del connettore FX BCE — transport iniettabile, niente rete."""

from __future__ import annotations

import pytest

from connectors.ecb.fetch import EcbFetchError, fetch


def test_fetch_uses_injected_transport():
    """fetch() ritorna il corpo del transport iniettato senza toccare la rete."""
    captured = {}

    def fake_transport(url: str) -> str:
        captured["url"] = url
        return "<xml>ok</xml>"

    body = fetch(transport=fake_transport, url="https://example.test/feed.xml")
    assert body == "<xml>ok</xml>"
    assert captured["url"] == "https://example.test/feed.xml"


def test_fetch_wraps_transport_errors():
    """Un errore del transport diventa EcbFetchError (fail pulito)."""
    def boom(url: str) -> str:
        raise RuntimeError("connessione rifiutata")

    with pytest.raises(EcbFetchError):
        fetch(transport=boom, url="https://example.test/feed.xml")
