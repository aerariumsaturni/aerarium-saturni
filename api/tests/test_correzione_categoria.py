"""Test di POST /api/movimenti/{id}/categoria. Registro SINTETICO
di test_cassa (importi inventati)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from analytics.regole_categorie import applica_regole
from api.cassa import get_cassa
from api.main import _get_db_connection, app
from api.tests.test_cassa import OGGI, build_conn, freeze_today


@pytest.fixture()
def conn():
    c = build_conn()
    yield c
    c.close()


@pytest.fixture()
def client(conn, monkeypatch):
    freeze_today(monkeypatch, OGGI)

    def _override():
        yield conn

    app.dependency_overrides[_get_db_connection] = _override
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _id(conn, controparte, mese="2026-03"):
    return conn.execute("SELECT id FROM transactions WHERE counterparty = ? AND date LIKE ? "
                        "ORDER BY id LIMIT 1", (controparte, f"{mese}%")).fetchone()[0]


def _url(i):
    return f"/api/movimenti/{i}/categoria?ccy=EUR"


def test_correzione_ritorna_il_movimento_aggiornato(client, conn):
    i = _id(conn, "Hotel Lago")                       # AI: Viaggi
    r = client.post(_url(i), json={"categoria": "Altro"})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["id"] == i and m["category"] == "Altro" and m["category_source"] == "manuale"
    assert m["counterparty"] == "Hotel Lago" and m["amount"] == -80.0
    assert set(m) >= {"date", "account", "amount_value", "bucket", "tipo", "category_tech"}
    # la home vede la stessa categoria
    mov = next(x for x in get_cassa(conn, "EUR", oggi=OGGI)["movements"] if x["id"] == i)
    assert (mov["category"], mov["category_source"]) == ("Altro", "manuale")


def test_manuale_batte_regola_e_ai_e_resiste_ai_run_successivi(client, conn):
    i = _id(conn, "Coop")                             # AI: Spesa alimentare; seed: Spesa alim.
    assert client.post(_url(i), json={"categoria": "Shopping"}).status_code == 200
    applica_regole(conn)                              # run notturno delle regole
    # un run AI successivo non la riseleziona ne' la sovrascrive
    from ai.categorize import seleziona, scrivi, DIALECT_SQLITE
    assert i not in {r["id"] for r in seleziona(conn, limit=1000)}
    scrivi(conn, {i: "Viaggi"}, dialect=DIALECT_SQLITE)   # anche forzando l'AI su quella riga
    row = conn.execute("SELECT category_manual, category_rule, category_ai FROM transactions "
                       "WHERE id = ?", (i,)).fetchone()
    assert row[0] == "Shopping"
    mov = next(x for x in get_cassa(conn, "EUR", oggi=OGGI)["movements"] if x["id"] == i)
    assert (mov["category"], mov["category_source"]) == ("Shopping", "manuale")


def test_crea_regola_si_applica_agli_altri_movimenti_della_controparte(client, conn):
    i = _id(conn, "Bottega", "2026-02")               # non categorizzato in tutti i mesi
    r = client.post(_url(i), json={"categoria": "Shopping", "crea_regola": True})
    assert r.status_code == 200
    altri = conn.execute("SELECT category_manual, category_rule FROM transactions "
                         "WHERE counterparty = 'Bottega' AND id <> ?", (i,)).fetchall()
    assert altri and all(m is None and rr == "Shopping" for m, rr in altri)
    gen = get_cassa(conn, "EUR", month="2026-01", oggi=OGGI)
    b = next(x for x in gen["movements"] if x["counterparty"] == "Bottega")
    assert (b["category"], b["category_source"]) == ("Shopping", "regola")


@pytest.mark.parametrize("corpo", [
    {"categoria": "Categoria Inventata"},
    {"categoria": "altro"},                           # maiuscole: tassonomia esatta
    {"categoria": ""},
])
def test_categoria_fuori_tassonomia_400(client, conn, corpo):
    i = _id(conn, "Hotel Lago")
    r = client.post(_url(i), json=corpo)
    assert r.status_code == 400
    assert conn.execute("SELECT category_manual FROM transactions WHERE id = ?",
                        (i,)).fetchone()[0] is None


def test_regola_senza_controparte_400(client, conn):
    i = conn.execute("SELECT id FROM transactions WHERE counterparty IS NULL AND amount < 0 "
                     "LIMIT 1").fetchone()[0]
    r = client.post(_url(i), json={"categoria": "Altro", "crea_regola": True})
    assert r.status_code == 400
    assert conn.execute("SELECT category_manual FROM transactions WHERE id = ?",
                        (i,)).fetchone()[0] is None


def test_id_sconosciuto_o_ibkr_404(client, conn):
    assert client.post(_url(99999), json={"categoria": "Altro"}).status_code == 404
    ibkr = conn.execute("SELECT t.id FROM transactions t JOIN accounts a ON a.id = t.account_id "
                        "WHERE a.source = 'ibkr'").fetchone()[0]
    assert client.post(_url(ibkr), json={"categoria": "Altro"}).status_code == 404


def test_nessun_altro_campo_scrivibile_422(client, conn):
    i = _id(conn, "Hotel Lago")
    prima = conn.execute("SELECT amount, counterparty FROM transactions WHERE id = ?", (i,)).fetchone()
    for corpo in ({"categoria": "Altro", "amount": 1}, {"categoria": "Altro", "counterparty": "X"},
                  {"crea_regola": True}):
        assert client.post(_url(i), json=corpo).status_code == 422
    assert conn.execute("SELECT amount, counterparty, category_manual FROM transactions "
                        "WHERE id = ?", (i,)).fetchone() == (*prima, None)


def test_get_resta_senza_scritture(client):
    # solo POST su quella rotta: GET non esiste
    assert client.get(_url(1)).status_code == 405


def test_crea_regola_solo_booleano_422(client, conn):
    """Come il proxy di web/: «yes», 1, "true" non diventano True (StrictBool)."""
    i = _id(conn, "Hotel Lago")
    for valore in ("yes", "true", 1, 0, None):
        r = client.post(_url(i), json={"categoria": "Altro", "crea_regola": valore})
        assert r.status_code == 422, (valore, r.status_code)
    assert client.post(_url(i), json={"categoria": "Altro", "crea_regola": False}).status_code == 200
