"""Paginazione di GET /accounts/{uid}/transactions via `continuation_key`.

Prima di questo test il connettore leggeva solo la PRIMA pagina: un conto con più
movimenti di quanti EB ne mette in una pagina perdeva il resto in silenzio. Ora si segue
`continuation_key` finché la risposta ne porta una; una chiave ripetuta o troppe pagine
sono un errore di fetch del conto (isolamento per-conto: il conto si salta, gli altri no).
"""

from __future__ import annotations

from connectors.enablebanking.run import MAX_PAGINE_TRANSAZIONI, _fetch_accounts


class FakeResp:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = ""

    def json(self):
        return self._payload


def _tx(ref: str) -> dict:
    return {
        "entry_reference": ref, "status": "BOOK", "credit_debit_indicator": "DBIT",
        "transaction_amount": {"amount": "1.00", "currency": "EUR"},
        "booking_date": "2026-10-01",
    }


class ClientPaginato:
    """Client finto: le transazioni arrivano in pagine; `pagine[k]` = (righe, chiave successiva)."""

    def __init__(self, pagine: dict, *, prima: str = "", conto: str = "a"):
        self.pagine = pagine
        self.prima = prima
        self.conto = conto
        self.calls: list[tuple] = []

    def get(self, path: str, params=None):
        self.calls.append((path, dict(params or {})))
        endpoint = path.rsplit("/", 1)[1]
        if endpoint == "details":
            return FakeResp(200, {"identification_hash": f"h-{self.conto}", "currency": "EUR"})
        if endpoint == "balances":
            return FakeResp(200, {"balances": []})
        righe, succ = self.pagine[(params or {}).get("continuation_key", self.prima)]
        payload = {"transactions": righe}
        if succ is not None:
            payload["continuation_key"] = succ
        return FakeResp(200, payload)


def _chiamate_tx(c) -> list[dict]:
    return [p for (path, p) in c.calls if path.endswith("/transactions")]


def test_segue_continuation_key_fino_all_ultima_pagina():
    c = ClientPaginato({
        "": ([_tx("r1"), _tx("r2")], "k2"),
        "k2": ([_tx("r3")], "k3"),
        "k3": ([_tx("r4")], None),
    })
    data = _fetch_accounts(c, ["a"])
    assert data.skipped_accounts == 0
    assert len(data.transactions) == 4
    assert len(_chiamate_tx(c)) == 3


def test_ogni_pagina_porta_date_from_e_la_chiave():
    c = ClientPaginato({"": ([_tx("r1")], "k2"), "k2": ([_tx("r2")], None)})
    _fetch_accounts(c, ["a"])
    prima, seconda = _chiamate_tx(c)
    assert "date_from" in prima and "continuation_key" not in prima
    assert seconda["continuation_key"] == "k2"
    assert seconda["date_from"] == prima["date_from"]


def test_una_sola_pagina_una_sola_chiamata():
    c = ClientPaginato({"": ([_tx("r1")], None)})
    data = _fetch_accounts(c, ["a"])
    assert len(_chiamate_tx(c)) == 1
    assert len(data.transactions) == 1


def test_chiave_vuota_chiude_la_paginazione():
    c = ClientPaginato({"": ([_tx("r1")], "")})
    data = _fetch_accounts(c, ["a"])
    assert len(_chiamate_tx(c)) == 1
    assert len(data.transactions) == 1


def test_chiave_ripetuta_salta_il_conto_senza_ciclare():
    c = ClientPaginato({"": ([_tx("r1")], "k2"), "k2": ([_tx("r2")], "k2")})
    data = _fetch_accounts(c, ["a"])
    assert data.skipped_accounts == 1
    assert data.accounts == []
    assert len(_chiamate_tx(c)) == 2


def test_troppe_pagine_salta_il_conto():
    pagine = {"": ([_tx("r0")], "k1")}
    for i in range(1, MAX_PAGINE_TRANSAZIONI + 5):
        pagine[f"k{i}"] = ([_tx(f"r{i}")], f"k{i + 1}")
    c = ClientPaginato(pagine)
    data = _fetch_accounts(c, ["a"])
    assert data.skipped_accounts == 1
    assert len(_chiamate_tx(c)) == MAX_PAGINE_TRANSAZIONI


def test_errore_http_su_una_pagina_successiva_salta_il_conto():
    class ClientRotto(ClientPaginato):
        def get(self, path, params=None):
            if (params or {}).get("continuation_key") == "k2":
                self.calls.append((path, dict(params)))
                return FakeResp(429, {})
            return super().get(path, params)

    c = ClientRotto({"": ([_tx("r1")], "k2")})
    data = _fetch_accounts(c, ["a"])
    assert data.skipped_accounts == 1
    assert data.transactions == []


def test_chiave_ripetuta_e_troppe_pagine_hanno_un_motivo_per_il_riepilogo():
    ripetuta = ClientPaginato({"": ([_tx("r1")], "k2"), "k2": ([_tx("r2")], "k2")})
    assert _fetch_accounts(ripetuta, ["a"]).skipped_reasons == ["repeated continuation_key"]
    pagine = {"": ([_tx("r0")], "k1")}
    for i in range(1, MAX_PAGINE_TRANSAZIONI + 5):
        pagine[f"k{i}"] = ([_tx(f"r{i}")], f"k{i + 1}")
    assert _fetch_accounts(ClientPaginato(pagine), ["a"]).skipped_reasons == ["too many pages"]


class ClientDueConti:
    """Due conti: 'a' va a buon fine in una pagina, 'b' ha due pagine e la seconda fallisce."""

    def __init__(self, status_seconda: int):
        self.status_seconda = status_seconda

    def get(self, path: str, params=None):
        _, uid, endpoint = path.strip("/").split("/")
        if endpoint == "details":
            return FakeResp(200, {"identification_hash": f"h-{uid}", "currency": "EUR"})
        if endpoint == "balances":
            return FakeResp(200, {"balances": []})
        if uid == "a":
            return FakeResp(200, {"transactions": [_tx("a1")]})
        if (params or {}).get("continuation_key"):
            return FakeResp(self.status_seconda, {})
        return FakeResp(200, {"transactions": [_tx("b1"), _tx("b2")], "continuation_key": "k2"})


def test_conto_che_fallisce_a_meta_paginazione_e_saltato_con_il_suo_motivo():
    data = _fetch_accounts(ClientDueConti(429), ["a", "b"])
    assert (data.accounts_total, data.skipped_accounts) == (2, 1)
    assert data.skipped_reasons == ["HTTP 429"]
    # il conto fallito non e' scritto nemmeno in parte: né il conto né la sua prima pagina
    assert [a.identification_hash for a in data.accounts] == ["h-a"]
    assert [t.raw_ref for t in data.transactions] == ["eb:h-a:a1"]


def test_pagina_mancata_finisce_nella_riga_provider_partial(monkeypatch, capsys):
    import contextlib

    import psycopg

    from connectors.enablebanking import run
    from core import jobs

    class Cfg:
        def dsn(self):
            return "unused"

    monkeypatch.setattr(run, "_load_dotenv", lambda: None)
    monkeypatch.setattr(run, "load_postgres_config", lambda: Cfg())
    monkeypatch.setattr(run, "fetch_and_normalize",
                        lambda bank: _fetch_accounts(ClientDueConti(503), ["a", "b"]))
    monkeypatch.setattr(run, "write_normalized", lambda conn, data, dialect: {
        "accounts": 1, "balances": 0, "transactions": 1, "anticamera": 0})
    monkeypatch.setattr(psycopg, "connect", lambda dsn: contextlib.nullcontext(object()))

    assert run.main() == 0
    errore = capsys.readouterr().err
    assert "PROVIDER_PARTIAL skipped=1 total=2 reasons=HTTP 503 x1" in errore
    # e' la riga che l'ingestione registra come `partial`
    assert jobs.extract_partial(errore.splitlines()) == (
        "PROVIDER_PARTIAL skipped=1 total=2 reasons=HTTP 503 x1")
