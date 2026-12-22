"""Test di GET /api/cassa e GET /api/spese su SQLite in-memory.

Registro SINTETICO (importi inventati, mai dati reali): 6 mesi pieni (2025-09 →
2026-02) + il mese corrente parziale (marzo 2026, oggi = 2026-03-20). Conti:
Buddy Bank EUR, Revolut EUR, Revolut CHF (base EUR via BCE, come i connettori
bancari esistenti), un conto IBKR fuori perimetro. Ogni mese pieno:
  affitto 1000 CHF (Casa e utenze → fissa), cassa malati 300 CHF (AI «Salute», regola «Assicurazioni» → fissa),
  spesa alimentare 200 EUR, ristoranti 100+10·i EUR, farmacia 30 EUR (Salute → variabile),
  50 EUR non categorizzati, stipendio +3000 CHF, cambio interno (EXCHANGE) e bonifico
  a IBKR (esclusi dal consumo).
Fixing BCE CHF costante 0.95 (1 EUR = 0.95 CHF), cosi' i conti si fanno a mano.

Parita': per un mese pieno, uscite/entrate e totali per categoria tecnica di
/api/cassa coincidono con /api/liquidity sullo stesso periodo; saldi e totale sempre.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from api.cassa import get_cassa, get_spese
from api.main import _get_db_connection, app
from api.queries import get_liquidity
from core import clock
from analytics.tests.categorie_fixture import COLONNE_011, DDL_011
from api.tests.valuta_fixture import _EXTRA_SCHEMA, SCHEMA_SQLITE

R_CHF = 0.95
OGGI = date(2026, 3, 20)
MESI_PIENI = ["2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]


def freeze_today(monkeypatch, day: date) -> None:
    monkeypatch.setattr(clock, "today", lambda now=None: day)


def build_conn() -> sqlite3.Connection:
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.executescript(_EXTRA_SCHEMA)
    # fonti di categoria (migr. 005 + 011); la precedenza la decide analytics/categorie
    c.execute("ALTER TABLE transactions ADD COLUMN category_ai TEXT")
    c.execute("ALTER TABLE transactions ADD COLUMN category_ai_at TEXT")
    c.executescript(DDL_011)
    for col in COLONNE_011:
        c.execute(f"ALTER TABLE transactions ADD COLUMN {col}")

    def acc(source, name, ccy, inst):
        c.execute("INSERT INTO accounts (source, name, type, currency, institution) "
                  "VALUES (?, ?, 'bank', ?, ?)", (source, name, ccy, inst))
        return c.execute("SELECT last_insert_rowid()").fetchone()[0]

    buddy = acc("enablebanking", "opaco-1", "EUR", "Buddy Bank")
    rev_eur = acc("enablebanking", "opaco-2", "EUR", "Revolut")
    rev_chf = acc("enablebanking", "opaco-3", "CHF", "Revolut")
    ibkr = acc("ibkr", "U0", "EUR", "Interactive Brokers")

    d = date(2025, 1, 1)
    while d <= OGGI:
        c.execute("INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES ('CHF', ?, ?)",
                  (d.isoformat(), R_CHF))
        d += timedelta(days=1)

    n = 0

    def tx(acc_id, d, amount, ccy, cat, cat_ai=None, cp=None, desc=None, cat_rule=None):
        nonlocal n
        n += 1
        base = amount if ccy == "EUR" else round(amount / R_CHF, 4)
        c.execute(
            "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
            "base_currency, counterparty, description, category, category_ai, category_rule, "
            "raw_ref) VALUES (?, ?, ?, ?, ?, 'EUR', ?, ?, ?, ?, ?, ?)",
            (acc_id, d.isoformat(), amount, ccy, base, cp, desc, cat, cat_ai, cat_rule, f"r{n}"))

    for i, ym in enumerate(MESI_PIENI):
        y, m = int(ym[:4]), int(ym[5:])
        tx(rev_chf, date(y, m, 1), -1000.0, "CHF", "TRANSFER", "Casa e utenze", "Immobili SA", "Miete")
        tx(rev_chf, date(y, m, 2), -300.0, "CHF", "TRANSFER", "Salute e benessere",
           "Helsana Versicherungen AG", "Praemie", cat_rule="Assicurazioni")
        tx(buddy, date(y, m, 10), -200.0, "EUR", "CARD_PAYMENT", "Spesa alimentare", "Coop")
        tx(rev_eur, date(y, m, 15), -(100.0 + 10 * i), "EUR", "CARD_PAYMENT", "Ristoranti e bar",
           "Trattoria")
        tx(rev_eur, date(y, m, 16), -30.0, "EUR", "CARD_PAYMENT", "Salute e benessere",
           "Farmacia Centrale")
        tx(buddy, date(y, m, 20), -50.0, "EUR", "CARD_PAYMENT", None, "Bottega")
        tx(rev_chf, date(y, m, 25), 3000.0, "CHF", "TRANSFER", None, "ACME AG", "Salary")
        tx(rev_eur, date(y, m, 26), -500.0, "EUR", "EXCHANGE", None, None, "Exchanged to CHF")
        tx(rev_chf, date(y, m, 26), 475.0, "CHF", "EXCHANGE", None, None, "Exchanged from EUR")
        tx(buddy, date(y, m, 27), -400.0, "EUR", "TRANSFER", None, "Interactive Brokers", "IBKR")
    # marzo 2026, in corso al giorno 20
    tx(rev_chf, date(2026, 3, 1), -1000.0, "CHF", "TRANSFER", "Casa e utenze", "Immobili SA", "Miete")
    tx(buddy, date(2026, 3, 5), -250.0, "EUR", "CARD_PAYMENT", "Spesa alimentare", "Coop")
    tx(rev_eur, date(2026, 3, 12), -60.0, "EUR", "CARD_PAYMENT", "Ristoranti e bar", "Migros Restaurant")
    tx(rev_eur, date(2026, 3, 18), -80.0, "EUR", "CARD_PAYMENT", "Viaggi", "Hotel Lago", "Notte 48.35")
    tx(buddy, date(2026, 3, 19), 100.0, "EUR", "ATM", None, "Versamento contante", "Versamento ATM")
    tx(ibkr, date(2026, 3, 3), 5000.0, "EUR", "deposit")

    for acc_id, bal, ccy, as_of in ((buddy, 1500.0, "EUR", "2026-03-20"),
                                    (buddy, 900.0, "EUR", "2026-02-01"),  # vecchio: ignorato
                                    (rev_eur, 700.0, "EUR", "2026-03-19"),
                                    (rev_chf, 2000.0, "CHF", "2026-03-15"),
                                    (ibkr, 9999.0, "EUR", "2026-03-20")):
        base = bal if ccy == "EUR" else round(bal / R_CHF, 4)
        c.execute("INSERT INTO balances (account_id, balance, currency, balance_base, "
                  "base_currency, as_of_date) VALUES (?, ?, ?, ?, 'EUR', ?)",
                  (acc_id, bal, ccy, base, as_of))
    c.commit()
    return c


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


# --- mese corrente parziale ---------------------------------------------------------------

def test_cassa_mese_corrente_chf(conn):
    r = get_cassa(conn, "CHF", oggi=OGGI)
    assert r["month"] == "2026-03" and r["partial"] is True
    assert r["day"] == 20 and r["days_in_month"] == 31
    assert r["month_progress"] == pytest.approx(20 / 31)
    assert r["currency"] == "CHF"
    # conti: IBKR escluso, saldo nativo CHF esatto in vista CHF, EUR x 0.95
    per_nome = {a["name"]: a for a in r["accounts"]}
    assert set(per_nome) == {"Buddy Bank EUR", "Revolut EUR", "Revolut CHF"}
    assert per_nome["Revolut CHF"]["balance_value"] == pytest.approx(2000.0)
    assert per_nome["Buddy Bank EUR"]["balance_value"] == pytest.approx(1500 * R_CHF)
    assert r["total"] == pytest.approx(2000 + 2200 * R_CHF)
    assert r["n_accounts"] == 3
    # freschezza: Buddy 20/03 e Revolut EUR 19/03 freschi; Revolut CHF fermo al 15/03
    assert per_nome["Buddy Bank EUR"]["stale"] is False
    assert per_nome["Revolut EUR"]["stale"] is False
    assert per_nome["Revolut CHF"]["stale"] is True
    assert per_nome["Revolut CHF"]["updated"] == "2026-03-15"
    # nessun identificativo tecnico del conto nella risposta
    assert "opaco" not in str(r)
    # speso: affitto fisso 1000 CHF; variabili 250+60+80 EUR
    assert r["spent"]["fisse"] == pytest.approx(1000.0)
    assert r["spent"]["variabili"] == pytest.approx(390 * R_CHF)
    assert r["spent"]["totale"] == pytest.approx(1000 + 390 * R_CHF)
    assert r["income"] == pytest.approx(100 * R_CHF)   # contante: entrata
    # variabili vs media: media variabili 6 mesi = 200+30+50+ (100..150 → media 125) = 405 EUR
    vv = r["variabili_vs_avg"]
    assert vv["avg"] == pytest.approx(405 * R_CHF)
    assert vv["pct"] == pytest.approx(390 / 405)
    assert vv["avg_months"] == MESI_PIENI
    # curve: mese tagliato al giorno 20, media lunga 31 giorni
    cm, ca = r["cumulative"]["month"], r["cumulative"]["avg"]
    assert len(cm) == 31 and cm[19] == pytest.approx(390 * R_CHF) and cm[20] is None
    assert len(ca) == 31 and ca[-1] == pytest.approx(405 * R_CHF)
    assert vv["avg_to_day"] == pytest.approx(ca[19])
    # categorie: unione mese + media; Viaggi senza media; Non categorizzato a 0 nel mese
    cats = {c["category"]: c for c in r["categories"]}
    assert cats["Viaggi"]["avg"] is None and cats["Viaggi"]["delta_pct"] is None
    assert cats["Spesa alimentare"]["delta_pct"] == pytest.approx(250 / 200 - 1)
    assert cats["Spesa alimentare"]["sopra_media"] is True
    assert cats["Non categorizzato"]["amount"] == 0 and cats["Non categorizzato"]["delta_pct"] == -1
    assert cats["Casa e utenze"]["amount_fisse"] == pytest.approx(1000.0)
    # movimenti del mese: tutti i bucket (IBKR escluso), dal piu' recente
    assert r["n_movements"] == 5
    assert [m["date"] for m in r["movements"]][0] == "2026-03-19"
    assert {m["bucket"] for m in r["movements"]} == {"spending", "cash_deposit"}


def test_cassa_eur_e_chf_coerenti(conn):
    chf = get_cassa(conn, "CHF", oggi=OGGI)
    eur = get_cassa(conn, "EUR", oggi=OGGI)
    assert eur["currency"] == "EUR"
    assert eur["spent"]["variabili"] == pytest.approx(390.0)
    assert eur["spent"]["fisse"] == pytest.approx(1000 / R_CHF, abs=1e-3)
    assert eur["total"] == pytest.approx(2200 + 2000 / R_CHF, abs=1e-3)
    assert chf["total"] == pytest.approx(eur["total"] * R_CHF, abs=1e-3)
    assert chf["fx_stale"] is False and eur["fx_stale"] is False


def test_storico_liquidita_90_giorni(conn):
    r = get_cassa(conn, "CHF", oggi=OGGI)
    serie = r["liquidity_90d"]
    assert len(serie) == 90 and serie[-1]["date"] == "2026-03-20"
    assert serie[-1]["value"] == pytest.approx(r["total"])
    buddy = next(a for a in r["accounts"] if a["name"] == "Buddy Bank EUR")
    # al 18/03 il versamento di contante del 19/03 non c'era ancora
    assert buddy["history"][-3] == pytest.approx(1500 - 100)


def test_un_conto_chiuso_non_si_mostra_e_lo_storico_non_cambia(conn):
    """Conto Enable Banking chiuso dalla pagina delle impostazioni (closed.close)."""
    from connectors.enablebanking import closed

    prima = get_cassa(conn, "EUR", oggi=OGGI)
    chf = next(a for a in prima["accounts"] if a["currency"] == "CHF")
    closed.close(conn, [chf["id"]], OGGI)
    dopo = get_cassa(conn, "EUR", oggi=OGGI)
    assert chf["id"] not in [a["id"] for a in dopo["accounts"]]
    assert dopo["total"] == pytest.approx(prima["total"] - chf["balance_value"])
    assert dopo["liquidity_90d"][:-1] == prima["liquidity_90d"][:-1]
    assert dopo["liquidity_90d"][-1]["value"] == pytest.approx(dopo["total"])


def test_ricerca_movimenti(conn):
    assert [m["counterparty"] for m in get_cassa(conn, "CHF", q="migros", oggi=OGGI)["movements"]] \
        == ["Migros Restaurant"]
    # importo (valore assoluto) e testo della descrizione
    assert [m["counterparty"] for m in get_cassa(conn, "EUR", q="250", oggi=OGGI)["movements"]] \
        == ["Coop"]
    assert [m["counterparty"] for m in get_cassa(conn, "EUR", q="48.35", oggi=OGGI)["movements"]] \
        == ["Hotel Lago"]
    r = get_cassa(conn, "CHF", q="nessuno", oggi=OGGI)
    assert r["movements"] == [] and r["n_movements"] == 5
    # la ricerca non cambia gli aggregati
    assert r["spent"] == get_cassa(conn, "CHF", oggi=OGGI)["spent"]


def test_mese_vuoto(conn):
    r = get_cassa(conn, "CHF", month="2024-05", oggi=OGGI)
    assert r["partial"] is False and r["month_progress"] == 1.0
    assert r["spent"] == {"fisse": 0, "variabili": 0, "totale": 0}
    assert r["income"] == 0 and r["movements"] == [] and r["categories"] == []
    assert r["variabili_vs_avg"]["avg"] is None and r["variabili_vs_avg"]["pct"] is None
    assert r["cumulative"]["avg"] is None and r["cumulative"]["month"][-1] == 0
    # i saldi restano lo snapshot corrente
    assert r["total"] == pytest.approx(get_cassa(conn, "CHF", oggi=OGGI)["total"])


def test_media_solo_sui_mesi_coperti(conn):
    # ottobre 2025: dei 6 mesi precedenti solo settembre ha dati
    r = get_cassa(conn, "EUR", month="2025-10", oggi=OGGI)
    assert r["variabili_vs_avg"]["avg_months"] == ["2025-09"]
    assert r["variabili_vs_avg"]["avg"] == pytest.approx(200 + 100 + 30 + 50)


# --- parita' con /api/liquidity ----------------------------------------------------------

@pytest.mark.parametrize("ccy", ["CHF", "EUR"])
def test_parita_con_liquidity(conn, monkeypatch, ccy):
    # oggi = 31/03: il range 1M di liquidity (oggi - 30 gg) e' esattamente marzo
    fine_marzo = date(2026, 3, 31)
    freeze_today(monkeypatch, fine_marzo)
    liq_1m = get_liquidity(conn, "1M", ccy=ccy)
    liq_max = get_liquidity(conn, "MAX", ccy=ccy)
    marzo = get_cassa(conn, ccy, month="2026-03", oggi=fine_marzo)

    # saldi e totale
    assert marzo["total"] == pytest.approx(liq_1m["total"])
    per_valuta: dict[str, float] = {}
    for a in marzo["accounts"]:
        per_valuta[a["currency"]] = per_valuta.get(a["currency"], 0.0) + a["balance_value"]
    for row in liq_1m["by_currency"]:
        assert per_valuta[row["currency"]] == pytest.approx(row["balance_value"])
    # categorie tecniche del mese == categorie di liquidity 1M
    assert {c["category"]: pytest.approx(c["amount"]) for c in marzo["categories_tech"]} == \
        {c["category"]: c["amount_value"] for c in liq_1m["categories"]}
    assert sum(c["amount"] for c in marzo["categories"]) == pytest.approx(marzo["spent"]["totale"])

    # flussi: per OGNI mese, uscite = speso totale ed entrate = income
    flussi = {r["month"]: r for r in liq_max["cashflow"]}
    for ym in MESI_PIENI + ["2026-03"]:
        r = get_cassa(conn, ccy, month=ym, oggi=fine_marzo)
        assert r["spent"]["totale"] == pytest.approx(flussi[ym]["outflow"]), ym
        assert r["income"] == pytest.approx(flussi[ym]["inflow"]), ym
    assert marzo["fx_stale"] == liq_1m["fx_stale"]


# --- /api/spese ---------------------------------------------------------------------------

def test_spese_elenco_e_dettaglio(conn):
    r = get_spese(conn, "EUR", oggi=OGGI)
    assert r["month"] == "2026-03" and r["detail"]["category"] is None
    assert r["categories"] == get_cassa(conn, "EUR", oggi=OGGI)["categories"]
    d = get_spese(conn, "EUR", month="2026-02", categoria="Ristoranti e bar", oggi=OGGI)["detail"]
    assert d["amount"] == pytest.approx(150.0)
    assert d["avg"] == pytest.approx(120.0)   # coperti set→gen (5 mesi): 100..140
    assert [b["month"] for b in d["months"]] == MESI_PIENI
    assert [b["amount"] for b in d["months"]] == pytest.approx([100, 110, 120, 130, 140, 150])
    assert d["n_movements"] == 1 and d["movements"][0]["counterparty"] == "Trattoria"


def test_spese_senza_categoria_dettaglio_di_tutte(conn):
    # Senza categoria il dettaglio e' «tutte le spese»: totale del mese, barre 6 mesi del
    # totale, media dei totali sui mesi coperti, tutti i movimenti di spesa (ogni categoria).
    r = get_spese(conn, "EUR", month="2026-02", oggi=OGGI)
    d = r["detail"]
    assert d["category"] is None
    assert d["amount"] == pytest.approx(r["spent"]["totale"])
    assert [b["month"] for b in d["months"]] == MESI_PIENI
    totali = {ym: get_cassa(conn, "EUR", month=ym, oggi=OGGI)["spent"]["totale"] for ym in MESI_PIENI}
    for b in d["months"]:
        assert b["amount"] == pytest.approx(totali[b["month"]]), b["month"]
    # media = come le righe categoria: mesi coperti fra i 6 pieni prima del mese (avg_months)
    medie = [get_cassa(conn, "EUR", month=ym, oggi=OGGI)["spent"]["totale"] for ym in r["avg_months"]]
    assert r["avg_months"] and d["avg"] == pytest.approx(sum(medie) / len(medie))
    assert all(m["bucket"] == "spending" for m in d["movements"])
    assert {m["category"] for m in d["movements"]} == {c["category"] for c in r["categories"] if c["amount"] > 0}
    assert sum(-m["amount_value"] for m in d["movements"]) == pytest.approx(d["amount"])
    assert d["n_movements"] == len(d["movements"])


def test_spese_barre_mesi_senza_dati_sono_null(conn):
    d = get_spese(conn, "EUR", month="2025-10", categoria="Spesa alimentare", oggi=OGGI)["detail"]
    assert [b["amount"] for b in d["months"]] == [None, None, None, None, 200, 200]


def test_spese_categoria_sconosciuta(conn):
    with pytest.raises(LookupError):
        get_spese(conn, "EUR", categoria="Inesistente", oggi=OGGI)


# --- route HTTP ---------------------------------------------------------------------------

def test_route_cassa_default_mese_corrente(client):
    r = client.get("/api/cassa?ccy=CHF")
    assert r.status_code == 200
    body = r.json()
    assert body["month"] == "2026-03" and body["currency"] == "CHF"
    assert {"accounts", "total", "spent", "income", "variabili_vs_avg", "categories",
            "categories_tech", "cumulative", "movements", "liquidity_90d", "fx_stale",
            "fx_fixing_date", "fx_incomplete"} <= set(body)


def test_route_spese(client):
    r = client.get("/api/spese", params={"month": "2026-02", "categoria": "Inesistente", "ccy": "EUR"})
    assert r.status_code == 404
    r = client.get("/api/spese", params={"month": "2026-02", "categoria": "Spesa alimentare",
                                         "ccy": "EUR"})
    assert r.status_code == 200 and r.json()["detail"]["amount"] == pytest.approx(200.0)


@pytest.mark.parametrize("url", [
    "/api/cassa?month=2026-13", "/api/cassa?month=2026-3", "/api/cassa?month=abc",
    "/api/cassa?month=2026-04",                 # futuro
    "/api/cassa?ccy=XYZ", "/api/cassa?q=" + "x" * 101,
    "/api/spese?month=2027-01", "/api/spese?categoria=%20", "/api/spese?ccy=usd1",
])
def test_route_parametri_non_validi_400(client, url):
    assert client.get(url).status_code == 400


# --- categoria effettiva -----------------------------------------------------------

def test_categoria_effettiva_e_fonte_nei_movimenti(conn):
    # marzo: «Hotel Lago» (AI Viaggi) corretto a mano in Altro; Helsana di febbraio da regola
    conn.execute("UPDATE transactions SET category_manual = 'Altro', category_rule = 'Shopping' "
                 "WHERE counterparty = 'Hotel Lago'")
    conn.commit()
    r = get_cassa(conn, "EUR", oggi=OGGI)
    hotel = next(m for m in r["movements"] if m["counterparty"] == "Hotel Lago")
    assert (hotel["category"], hotel["category_source"]) == ("Altro", "manuale")
    coop = next(m for m in r["movements"] if m["counterparty"] == "Coop")
    assert (coop["category"], coop["category_source"]) == ("Spesa alimentare", "ai")
    assert {c["category"] for c in r["categories"]} >= {"Altro"}
    feb = get_cassa(conn, "EUR", month="2026-02", oggi=OGGI)
    hel = next(m for m in feb["movements"] if (m["counterparty"] or "").startswith("Helsana"))
    assert (hel["category"], hel["category_source"], hel["tipo"]) == ("Assicurazioni", "regola", "fissa")
    bott = next(m for m in feb["movements"] if m["counterparty"] == "Bottega")
    assert (bott["category"], bott["category_source"]) == ("Non categorizzato", None)


def test_the_current_month_is_the_one_of_the_time_zone(conn, client, monkeypatch):
    """At 00:30 of 1 April in Rome the web asks for April: it is still March in UTC."""
    from datetime import datetime, timezone

    monkeypatch.undo()          # the real clock, with a fixed instant
    real, now = clock.today, datetime(2026, 3, 31, 22, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "today", lambda: real(now))
    monkeypatch.setenv("APP_TIMEZONE", "Europe/Rome")
    assert client.get("/api/cassa?month=2026-04&ccy=EUR").status_code == 200
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    assert client.get("/api/cassa?month=2026-04&ccy=EUR").status_code == 400
