"""Test dell'isolamento PER-CONTO del fetch EB (un conto che fallisce non ferma gli altri).

Una banca può fallire in più modi (422 WRONG_TRANSACTIONS_PERIOD, 429 RateLimit, 400
ASPSP_ERROR), e un errore su UN conto non deve far perdere quelli delle altre banche.
Qui si verifica che un conto che fallisce viene SALTATO e gli altri proseguono, e che
le transazioni partono con date_from.
"""

from __future__ import annotations

from connectors.enablebanking.run import _fetch_accounts


class FakeResp:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = ""

    def json(self):
        return self._payload


class FakeClient:
    """Client EB finto: instrada GET /accounts/{uid}/{endpoint} su risposte predefinite.
    Registra le chiamate (path, params) per le asserzioni."""

    def __init__(self, responses: dict):
        self.responses = responses  # uid -> {endpoint -> FakeResp}
        self.calls: list[tuple] = []

    def get(self, path: str, params=None):
        self.calls.append((path, params))
        _, uid, endpoint = path.strip("/").split("/")  # accounts/{uid}/{endpoint}
        return self.responses[uid][endpoint]


def _good(uid: str, currency: str = "EUR") -> dict:
    return {
        "details": FakeResp(200, {
            "identification_hash": f"h-{uid}", "name": f"Acc {uid}", "currency": currency,
        }),
        "balances": FakeResp(200, {"balances": []}),
        "transactions": FakeResp(200, {"transactions": []}),
    }


def test_un_conto_fallito_non_aborte_gli_altri():
    # 'bad' simula l'ASPSP_ERROR di Buddy Bank su balances (HTTP 400).
    responses = {
        "good": _good("good"),
        "bad": {**_good("bad"), "balances": FakeResp(400, {})},
    }
    data = _fetch_accounts(FakeClient(responses), ["good", "bad"])
    assert len(data.accounts) == 1
    assert data.accounts[0].identification_hash == "h-good"
    assert data.skipped_accounts == 1


def test_fallimento_su_transactions_isola_il_conto():
    # 429 RateLimit su transactions di un conto -> saltato, non scritto a metà.
    responses = {"x": {**_good("x"), "transactions": FakeResp(429, {})}}
    data = _fetch_accounts(FakeClient(responses), ["x"])
    assert len(data.accounts) == 0
    assert len(data.balances) == 0  # atomicità per-conto: niente saldo senza transazioni
    assert data.skipped_accounts == 1


def test_tutti_i_conti_ok_nessun_salto():
    data = _fetch_accounts(FakeClient({"a": _good("a"), "b": _good("b")}), ["a", "b"])
    assert len(data.accounts) == 2
    assert data.skipped_accounts == 0


def test_transactions_richiesto_con_date_from():
    # Lega il fix della finestra storico: la richiesta transazioni deve portare un date_from.
    c = FakeClient({"a": _good("a")})
    _fetch_accounts(c, ["a"])
    tx_calls = [(p, params) for (p, params) in c.calls if p.endswith("/transactions")]
    assert tx_calls, "nessuna chiamata a /transactions registrata"
    assert tx_calls[0][1] and "date_from" in tx_calls[0][1]
