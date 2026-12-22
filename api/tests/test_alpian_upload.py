"""POST /api/alpian/estratto: upload dell'estratto CSV dal Comando rapido iOS.

Estratti SINTETICI del connettore (`connectors/alpiancsv/tests/conftest.py`), nessun dato reale.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from core.i18n import t
from api.main import _get_db_connection, app
from api.tests.test_cassa import build_conn
from connectors.alpiancsv.tests.conftest import STATEMENT_1, STATEMENT_2

URL = "/api/alpian/estratto"
TOKEN = "token-di-prova-0123456789abcdef"


@pytest.fixture()
def conn():
    c = build_conn()
    yield c
    c.close()


@pytest.fixture()
def client(conn, monkeypatch):
    monkeypatch.setenv("ALPIAN_UPLOAD_TOKEN", TOKEN)

    def _override():
        yield conn

    app.dependency_overrides[_get_db_connection] = _override
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _post(client, corpo, token=TOKEN):
    h = {"Content-Type": "text/csv"}
    if token is not None:
        h["X-Vault-Token"] = token
    dati = corpo.encode("utf-8") if isinstance(corpo, str) else corpo
    return client.post(URL, content=dati, headers=h)


def _n_alpian(conn):
    return conn.execute("SELECT count(*) FROM transactions t JOIN accounts a ON a.id = t.account_id "
                        "WHERE a.source = 'alpiancsv'").fetchone()[0]


def test_import_riuscito_messaggio_e_conteggi(client, conn):
    r = _post(client, STATEMENT_1)
    assert r.status_code == 200
    b = r.json()
    assert b["nuovi"] == 9 and b["righe"] == 9
    assert _n_alpian(conn) == 9
    chf = next(v for v in b["per_valuta"] if v["currency"] == "CHF")
    assert chf["nuovi"] == 8 and chf["saldo"] == "3202.2" and chf["saldo_al"] == "2026-10-16"
    assert b["messaggio"].startswith("Alpian: 9 movimenti nuovi")
    assert "CHF 3'202.20 al 16.10.2026" in b["messaggio"]


def test_estratto_sovrapposto_solo_le_nuove(client, conn):
    _post(client, STATEMENT_1)
    b = _post(client, STATEMENT_2).json()
    assert b["nuovi"] == 3 and _n_alpian(conn) == 12


def test_stesso_estratto_due_volte_zero_nuovi(client):
    _post(client, STATEMENT_1)
    b = _post(client, STATEMENT_1).json()
    assert b["nuovi"] == 0
    assert "nessun movimento nuovo" in b["messaggio"]


def test_applica_le_regole_delle_categorie(client, conn):
    _post(client, STATEMENT_2)
    cat = conn.execute("SELECT category_rule FROM transactions WHERE counterparty LIKE 'SBB CFF FFS%'"
                       ).fetchone()
    assert cat is not None and cat[0] == "Trasporti"


@pytest.mark.parametrize("token", [None, "", "sbagliato"])
def test_token_mancante_o_sbagliato_401_nulla_scritto(client, conn, token):
    r = _post(client, STATEMENT_1, token=token)
    assert r.status_code == 401
    assert r.json()["messaggio"].startswith("Token non valido")
    assert _n_alpian(conn) == 0


def test_senza_token_configurato_endpoint_spento(client, conn, monkeypatch):
    monkeypatch.delenv("ALPIAN_UPLOAD_TOKEN")
    r = _post(client, STATEMENT_1)
    assert r.status_code == 503 and _n_alpian(conn) == 0


@pytest.mark.parametrize("corpo", [
    "ciao,questo,non,e\n1,2,3,4\n",                                   # non e' un estratto Alpian
    STATEMENT_1.replace(",3202.2\n", ",9999\n"),                       # saldo che non chiude
    b"\xff\xfe\x00 binario",                                          # non UTF-8
    "",                                                                # vuoto
])
def test_file_non_valido_422_nulla_scritto(client, conn, corpo):
    r = _post(client, corpo)
    assert r.status_code == 422
    assert r.json()["messaggio"] == r.json()["detail"] != ""
    assert _n_alpian(conn) == 0


def test_file_troppo_grande_413(client, conn):
    r = _post(client, STATEMENT_1 + "x" * (600 * 1024))
    assert r.status_code == 413 and _n_alpian(conn) == 0


def test_errore_db_500_con_messaggio(client, conn, monkeypatch):
    import api.alpian_upload as up

    def _rotto(*a, **k):
        raise RuntimeError("db giu'")
    monkeypatch.setattr(up, "import_statement", _rotto)
    r = _post(client, STATEMENT_1)
    assert r.status_code == 500 and r.json()["messaggio"].startswith("Errore sul server")


@pytest.mark.parametrize("corpo,atteso", [
    ("Account statement - 2026-11-02 - 2026-11-20", "solo il nome del file"),   # il titolo al posto del file
    ("", "Nessun file .csv"),
])
def test_nome_file_o_vuoto_messaggio_che_spiega(client, conn, corpo, atteso):
    r = _post(client, corpo)
    assert r.status_code == 422 and atteso in r.json()["messaggio"]
    assert _n_alpian(conn) == 0


# ------------------------------------------------ registro manual_uploads (Task 7)

from pathlib import Path  # noqa: E402

_SCHEMA_MONITOR = Path(__file__).resolve().parents[2] / "core" / "tests" / "schema_monitor_sqlite.sql"


@pytest.fixture()
def registro(conn):
    """Crea le tabelle del monitor sulla connessione di test; ritorna il lettore delle righe."""
    conn.executescript(_SCHEMA_MONITOR.read_text(encoding="utf-8"))

    def leggi():
        return conn.execute("SELECT provider_id, origin, status, http_status, message, rows, "
                            "new_rows, last_movement FROM manual_uploads ORDER BY id").fetchall()
    return leggi


def test_upload_ok_records_accepted(client, registro):
    r = _post(client, STATEMENT_1)
    assert r.status_code == 200 and r.json()["ultimo_movimento"] == "2026-10-16"
    (riga,) = registro()
    assert riga[:4] == ("alpiancsv", "upload", "accepted", 200)
    assert riga[4].startswith("Alpian: 9 movimenti nuovi")
    assert riga[5:] == (9, 9, "2026-10-16")


def test_upload_422_records_rejected_with_message(client, registro):
    r = _post(client, "ciao,questo,non,e\n1,2,3,4\n")
    assert r.status_code == 422
    (riga,) = registro()
    assert riga[:4] == ("alpiancsv", "upload", "rejected", 422)
    assert riga[4].startswith("Non è un estratto Alpian valido")
    assert riga[5:] == (None, None, None)


def test_upload_413_and_500_record_rejected(client, conn, registro, monkeypatch):
    _post(client, STATEMENT_1 + "x" * (600 * 1024))
    import api.alpian_upload as up

    def _rotto(*a, **k):
        raise RuntimeError("db giu'")

    monkeypatch.setattr(up, "import_statement", _rotto)
    _post(client, STATEMENT_1)
    assert [(r[2], r[3]) for r in registro()] == [("rejected", 413), ("rejected", 500)]


@pytest.mark.parametrize("token,status", [(None, 401), ("sbagliato", 401)])
def test_upload_401_records_nothing(client, registro, token, status):
    assert _post(client, STATEMENT_1, token=token).status_code == status
    assert registro() == []


def test_upload_503_records_nothing(client, registro, monkeypatch):
    monkeypatch.delenv("ALPIAN_UPLOAD_TOKEN")
    assert _post(client, STATEMENT_1).status_code == 503
    assert registro() == []


def test_record_failure_keeps_response(client, conn, monkeypatch):
    """Registro rotto (tabella assente, o funzione che esplode): la risposta al telefono non cambia."""
    ok = _post(client, STATEMENT_1)  # niente tabelle del monitor in questa connessione
    assert ok.status_code == 200 and ok.json()["nuovi"] == 9
    from core import jobs

    def esplode(*a, **k):
        raise RuntimeError("registro rotto")

    monkeypatch.setattr(jobs, "record_manual_upload", esplode)
    assert _post(client, STATEMENT_2).status_code == 200
    assert _post(client, "ciao,non,un,estratto\n").status_code == 422


def test_recorded_message_is_redacted(client, registro):
    """Canary: il messaggio salvato passa da redact (file-name/URL con query, numeri lunghi)."""
    _post(client, "Account statement https://x.test/f?token=abc 1234567890123456789")
    (riga,) = registro()
    assert "token=abc" not in riga[4] and "1234567890123456789" not in riga[4]


# ------------------------------------------------ the language in use, plain text

def _answers(client, monkeypatch):
    """Every kind of answer the phone may show: accepted (new, nothing new) and refused."""
    good = [_post(client, STATEMENT_1), _post(client, STATEMENT_1)]
    bad = [_post(client, body) for body in (
        "", "Account statement - 2026-11-02", b"\xff\xfe\x00 binary", "a,b,c\n1,2,3\n",
        STATEMENT_1.replace(",3202.2\n", ",9999\n"), STATEMENT_1 + "x" * (600 * 1024),
        STATEMENT_1.splitlines()[0] + "\n")]
    bad.append(_post(client, STATEMENT_1, token="wrong"))
    monkeypatch.delenv("ALPIAN_UPLOAD_TOKEN")
    bad.append(_post(client, STATEMENT_1))
    return [r.json()["messaggio"] for r in good + bad]


def test_every_answer_is_plain_text_in_the_language_in_use(client, conn, monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    answers = _answers(client, monkeypatch)
    assert answers[0].startswith("Alpian: 9 new transactions")
    assert "sending from the phone is off" in answers[-1].lower()
    for text in answers:
        assert "alpian." not in text                       # no catalog key left
        assert not any(ord(c) > 0x2190 for c in text), text        # no emoji
        assert not re.search(r"\b(?:non|riga|saldo|movimenti|file vuoto|il|nuovi)\b", text), text


def test_every_parser_reason_has_a_text(client):
    from connectors.alpiancsv import normalize

    keys = set(re.findall(r'"(alpian\.parse\.\w+)"', Path(normalize.__file__).read_text("utf-8")))
    assert len(keys) >= 9
    for key in keys:
        for lang in ("en", "it"):
            assert t(key, lang) != key
