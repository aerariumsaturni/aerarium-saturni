"""Test di fetch() con transport FINTO (nessuna rete).

Casi:
- 1019 (in generazione) ripetuto poi successo -> il retry funziona.
- 1012 (token scaduto) -> solleva FlexNonTransientError, niente retry.
- 1018 (throttle) -> usa l'attesa lunga.
- A-IBKR-1: GetStatement viene chiamato sull'<Url> restituito da SendRequest.
"""

from __future__ import annotations

import pytest

from connectors.ibkr.config import IbkrConfig
from connectors.ibkr.fetch import (
    FlexNonTransientError,
    FlexTransientError,
    fetch,
)

CONFIG = IbkrConfig(flex_token="TESTTOKEN", flex_query_id="999")

# Risposta SendRequest di successo: ReferenceCode + Url su host arbitrario
# (verifica che l'host NON sia hardcodato, ma preso dall'Url -> A-IBKR-1).
SEND_OK = (
    '<FlexStatementResponse timestamp="x">'
    "<Status>Success</Status>"
    "<ReferenceCode>REF12345</ReferenceCode>"
    "<Url>https://example-host.test/GetStatement</Url>"
    "</FlexStatementResponse>"
)

# Statement pronto (root FlexQueryResponse minimale).
STATEMENT_READY = (
    '<FlexQueryResponse queryName="Q" type="AF">'
    "<FlexStatements count=\"0\"></FlexStatements>"
    "</FlexQueryResponse>"
)


def _error_response(code: str) -> str:
    return (
        '<FlexStatementResponse timestamp="x">'
        f"<Status>Fail</Status><ErrorCode>{code}</ErrorCode>"
        f"<ErrorMessage>err {code}</ErrorMessage>"
        "</FlexStatementResponse>"
    )


class ScriptedTransport:
    """Transport finto: ritorna risposte pre-programmate e registra le chiamate."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []  # lista di (url, params)

    def __call__(self, url, params):
        self.calls.append((url, dict(params)))
        return self._responses.pop(0)


def test_retry_then_success():
    """1019 due volte, poi statement pronto: fetch ritorna lo statement."""
    transport = ScriptedTransport([
        SEND_OK,                 # SendRequest
        _error_response("1019"), # GetStatement #1 -> in generazione
        _error_response("1019"), # GetStatement #2 -> in generazione
        STATEMENT_READY,         # GetStatement #3 -> pronto
    ])
    waits = []
    result = fetch(
        config=CONFIG,
        transport=transport,
        sleep=lambda s: waits.append(s),  # niente attese reali
    )
    assert "FlexQueryResponse" in result
    # 1 SendRequest + 3 GetStatement
    assert len(transport.calls) == 4
    # ha aspettato due volte (tra i tre tentativi GetStatement)
    assert len(waits) == 2


def test_getstatement_uses_url_from_sendrequest():
    """la GET dello statement va sull'Url restituito, non su un host fisso."""
    transport = ScriptedTransport([SEND_OK, STATEMENT_READY])
    fetch(config=CONFIG, transport=transport, sleep=lambda s: None)
    # call[0] = SendRequest; call[1] = GetStatement
    send_url, send_params = transport.calls[0]
    get_url, get_params = transport.calls[1]
    assert get_url == "https://example-host.test/GetStatement"
    # nel passo 2 q = ReferenceCode (non il query id)
    assert get_params["q"] == "REF12345"
    assert get_params["v"] == "3"
    # nel passo 1 q = query id, t = token (da config, non hardcodato)
    assert send_params["q"] == "999"
    assert send_params["t"] == "TESTTOKEN"


def test_expired_token_raises_non_transient():
    """1012 (token scaduto) su GetStatement -> errore non recuperabile, niente retry."""
    transport = ScriptedTransport([SEND_OK, _error_response("1012")])
    with pytest.raises(FlexNonTransientError) as exc:
        fetch(config=CONFIG, transport=transport, sleep=lambda s: None)
    assert exc.value.code == "1012"
    # nessun retry: solo SendRequest + 1 GetStatement
    assert len(transport.calls) == 2


def test_expired_token_in_sendrequest_raises():
    """1012 già nel SendRequest -> errore non transitorio immediato."""
    transport = ScriptedTransport([_error_response("1012")])
    with pytest.raises(FlexNonTransientError):
        fetch(config=CONFIG, transport=transport, sleep=lambda s: None)


def test_throttle_uses_longer_wait():
    """1018 (throttle) -> usa throttle_wait_s, non retry_wait_s."""
    transport = ScriptedTransport([SEND_OK, _error_response("1018"), STATEMENT_READY])
    waits = []
    fetch(
        config=CONFIG,
        transport=transport,
        retry_wait_s=5.0,
        throttle_wait_s=10.0,
        sleep=lambda s: waits.append(s),
    )
    assert waits == [10.0]


def test_retry_exhausted_raises_transient():
    """Statement mai pronto entro max_attempts -> FlexTransientError."""
    transport = ScriptedTransport([SEND_OK] + [_error_response("1019")] * 3)
    with pytest.raises(FlexTransientError) as exc:
        fetch(
            config=CONFIG,
            transport=transport,
            max_attempts=3,
            sleep=lambda s: None,
        )
    assert exc.value.attempts == 3
