"""Test di get_montecarlo e GET /api/montecarlo su SQLite in-memory.

Seed della fixture (stessa struttura di test_fire.py, mesi DINAMICI):
  Spese di consumo M1/M2/M3 -> 1.000 EUR/mese
    burn_rate = 1.000 -> fire_number default = 1.000 x 12 x 25 = 300.000.
  Bonifici verso IBKR: M1 500, M2 300, M3 100 -> contributo default = 300.
  NAV IBKR: 11 snapshot giornalieri consecutivi 40.000 -> 44.000 (10 rendimenti
    giornalieri reali da cui il bootstrap campiona; nessun flusso deposit/withdrawal
    quindi indice TWR = rapporti dei NAV).
  Patrimonio W(0) = 44.000 (ultimo NAV) + 6.000 (liquidita' EB) = 50.000
    (il balance sul conto IBKR NON conta: stesso perimetro di FIRE/Hero).
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import clock
from api.main import app, _get_db_connection

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)


# ---------------------------------------------------------------------------
# Helper mesi dinamici (stesso pattern di test_fire.py / test_savings.py)
# ---------------------------------------------------------------------------

def _month_add(d: date, k: int) -> date:
    y = d.year + (d.month - 1 + k) // 12
    m = (d.month - 1 + k) % 12 + 1
    return date(y, m, 1)


_OGGI = clock.today()
M1 = _month_add(_OGGI, -1)
M2 = _month_add(_OGGI, -2)
M3 = _month_add(_OGGI, -3)


def _d(month_first: date, day: int) -> str:
    return month_first.replace(day=day).isoformat()


# Serie NAV: 11 snapshot giornalieri, dal piu' vecchio al piu' recente (ieri).
_NAVS = [
    40_000, 40_200, 40_100, 40_600, 41_000, 40_800,
    41_500, 42_200, 42_000, 43_000, 44_000,
]


def _build_conn(vuoto: bool = False) -> sqlite3.Connection:
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    if vuoto:
        c.commit()
        return c

    def _acc(source, name, currency, institution, typ):
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES (?, ?, ?, ?, ?)",
            (source, name, typ, currency, institution),
        )
        return c.execute("SELECT last_insert_rowid()").fetchone()[0]

    buddy = _acc("enablebanking", "EB-BUDDY", "EUR", "Buddy Bank", "bank")
    ibkr = _acc("ibkr", "U-BROKER", "EUR", "Interactive Brokers", "broker")

    # Movimenti bancari: 1.000 di spese + un bonifico IBKR per M1..M3.
    movimenti = [
        (buddy, _d(M3, 5), -1000.00, "Negozio", "Spesa", "CARD_PAYMENT", "eb:m1"),
        (buddy, _d(M3, 7), -100.00, "INTERACTIVE BROKERS IRELAND LIMITED",
         "BONIFICO SEPA A INTERACTIVE BROKERS", "TRANSFER", "eb:m2"),
        (buddy, _d(M2, 5), -1000.00, "Negozio", "Spesa", "CARD_PAYMENT", "eb:m3"),
        (buddy, _d(M2, 7), -300.00, "IBKR", "To IBKR", "TRANSFER", "eb:m4"),
        (buddy, _d(M1, 5), -1000.00, "Negozio", "Spesa", "CARD_PAYMENT", "eb:m5"),
        (buddy, _d(M1, 7), -500.00, "INTERACTIVE BROKERS IRELAND LIMITED",
         "BONIFICO SEPA A INTERACTIVE BROKERS", "TRANSFER", "eb:m6"),
    ]
    for acc_id, dt, amount, cp, desc, cat, raw_ref in movimenti:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, 'EUR', ?, 1.0, ?, ?, ?, ?)",
            (acc_id, dt, amount, amount, cp, desc, cat, raw_ref),
        )

    # NAV IBKR: 11 snapshot giornalieri consecutivi, ultimo = ieri (44.000).
    for i, nav in enumerate(_NAVS):
        giorno = _OGGI - timedelta(days=len(_NAVS) - i)
        c.execute(
            "INSERT INTO net_worth_snapshots (snapshot_date, net_worth) "
            "VALUES (?, ?)",
            (giorno.isoformat(), nav),
        )

    # Liquidita' EB corrente: 6.000. Il balance sul conto IBKR e' fuori perimetro.
    c.execute(
        "INSERT INTO balances (account_id, balance, currency, balance_base, as_of_date) "
        "VALUES (?, 6000, 'EUR', 6000, ?)",
        (buddy, _OGGI.isoformat()),
    )
    c.execute(
        "INSERT INTO balances (account_id, balance, currency, balance_base, as_of_date) "
        "VALUES (?, 99999, 'EUR', 99999, ?)",
        (ibkr, _OGGI.isoformat()),
    )

    c.commit()
    return c


@pytest.fixture()
def conn():
    c = _build_conn()
    yield c
    c.close()


@pytest.fixture()
def client():
    c = _build_conn()

    def _override_db():
        yield c

    app.dependency_overrides[_get_db_connection] = _override_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    c.close()


@pytest.fixture()
def client_vuoto():
    c = _build_conn(vuoto=True)

    def _override_db():
        yield c

    app.dependency_overrides[_get_db_connection] = _override_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    c.close()


# Chiavi del contratto di risposta (campi di contesto per la UI;
# rendimento_atteso_reale e' stato aggiunto in seguito — solo additivo, retro-compatibile).
_CHIAVI = {
    "percentili", "orizzonti", "prob_fire", "fire_number", "assumptions",
    "elapsed_ms", "patrimonio", "contributo_mensile", "traiettorie",
    "rendimento_atteso_reale",
    # valuta degli importi e freschezza del fixing
    "currency", "fx_stale", "fx_fixing_date",
    # da quale serie NAV vengono i rendimenti
    "nav_segmenti",
}


# ---------------------------------------------------------------------------
# get_montecarlo — default calcolati dai dati
# ---------------------------------------------------------------------------

class TestMontecarloDefaults:
    def test_chiavi_contratto(self, conn):
        from api.queries import get_montecarlo
        r = get_montecarlo(conn, traiettorie=300)
        assert set(r.keys()) == _CHIAVI

    def test_patrimonio_perimetro_t25(self, conn):
        """W(0) = 44.000 (ultimo NAV) + 6.000 (EB); balance IBKR escluso."""
        from api.queries import get_montecarlo
        assert get_montecarlo(conn, traiettorie=300)["patrimonio"] == pytest.approx(50_000.0)

    def test_fire_number_default(self, conn):
        """burn 1.000 x 12 x 25 = 300.000 (stesso default di FIRE)."""
        from api.queries import get_montecarlo
        assert get_montecarlo(conn, traiettorie=300)["fire_number"] == pytest.approx(300_000.0)

    def test_contributo_default_media_investito(self, conn):
        """(500+300+100)/3 mesi con dati = 300 (stesso default di FIRE)."""
        from api.queries import get_montecarlo
        assert get_montecarlo(conn, traiettorie=300)["contributo_mensile"] == pytest.approx(300.0)

    def test_percentili_20_punti_annuali_ordinati(self, conn):
        from api.queries import get_montecarlo
        r = get_montecarlo(conn, traiettorie=300)
        per = r["percentili"]
        assert set(per.keys()) == {"p10", "p50", "p90"}
        for k in per:
            assert [p["anno"] for p in per[k]] == list(range(1, 21))
        for i in range(20):
            assert per["p10"][i]["valore"] <= per["p50"][i]["valore"] <= per["p90"][i]["valore"]

    def test_orizzonti_e_prob_fire(self, conn):
        from api.queries import get_montecarlo
        r = get_montecarlo(conn, traiettorie=300)
        assert [o["anni"] for o in r["orizzonti"]] == [5, 10, 20]
        assert [p["anni"] for p in r["prob_fire"]] == [5, 10, 20]
        for p in r["prob_fire"]:
            assert 0.0 <= p["probabilita"] <= 1.0

    def test_elapsed_ms_misurato(self, conn):
        from api.queries import get_montecarlo
        assert get_montecarlo(conn, traiettorie=300)["elapsed_ms"] > 0.0

    def test_riproducibile_seed_fisso(self, conn):
        """Stessa chiamata -> stessi percentili (seed fisso; elapsed_ms varia)."""
        from api.queries import get_montecarlo
        a = get_montecarlo(conn, traiettorie=300)
        b = get_montecarlo(conn, traiettorie=300)
        assert a["percentili"] == b["percentili"]
        assert a["prob_fire"] == b["prob_fire"]

    def test_assumptions_dichiarano_metodo_e_limiti(self, conn):
        """Bootstrap, 21 giorni, campione corto, seed fisso, nominali."""
        from api.queries import get_montecarlo
        testo = " ".join(get_montecarlo(conn, traiettorie=300)["assumptions"]).lower()
        assert "bootstrap" in testo
        assert "21" in testo
        assert "code" in testo          # campione corto -> code sottostimate
        assert "seed" in testo
        assert "nominali" in testo      # rendimenti storici, non deflazionati

    def test_validazioni_dirette(self, conn):
        from api.queries import get_montecarlo
        with pytest.raises(ValueError):
            get_montecarlo(conn, traiettorie=0)
        with pytest.raises(ValueError):
            get_montecarlo(conn, traiettorie=50_001)
        with pytest.raises(ValueError):
            get_montecarlo(conn, contributo_mensile=-1.0, traiettorie=300)


# ---------------------------------------------------------------------------
# get_montecarlo — override espliciti
# ---------------------------------------------------------------------------

class TestMontecarloOverride:
    def test_override_contributo(self, conn):
        from api.queries import get_montecarlo
        r = get_montecarlo(conn, contributo_mensile=1_000.0, traiettorie=300)
        assert r["contributo_mensile"] == pytest.approx(1_000.0)

    def test_contributo_zero_esplicito_ammesso(self, conn):
        """0 ammesso (coerenza FIRE: e' anche il default senza dati)."""
        from api.queries import get_montecarlo
        assert get_montecarlo(conn, contributo_mensile=0.0, traiettorie=300)[
            "contributo_mensile"] == 0.0

    def test_override_traiettorie_riportato(self, conn):
        from api.queries import get_montecarlo
        assert get_montecarlo(conn, traiettorie=500)["traiettorie"] == 500

    def test_contributo_piu_alto_percentili_piu_alti(self, conn):
        """Piu' contributo -> patrimonio simulato mai inferiore (stesso seed)."""
        from api.queries import get_montecarlo
        basso = get_montecarlo(conn, contributo_mensile=0.0, traiettorie=300)
        alto = get_montecarlo(conn, contributo_mensile=500.0, traiettorie=300)
        for k in ("p10", "p50", "p90"):
            for pb, pa in zip(basso["percentili"][k], alto["percentili"][k]):
                assert pa["valore"] > pb["valore"]


# ---------------------------------------------------------------------------
# Endpoint GET /api/montecarlo
# ---------------------------------------------------------------------------

class TestMontecarloEndpoint:
    def test_default_200_e_contratto(self, client):
        """Chiamata coi DEFAULT VERI (10.000 traiettorie): contratto completo."""
        resp = client.get("/api/montecarlo")
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == _CHIAVI
        assert body["traiettorie"] == 10_000
        assert body["fire_number"] == pytest.approx(300_000.0)
        assert len(body["percentili"]["p50"]) == 20
        assert len(body["orizzonti"]) == 3
        assert body["elapsed_ms"] > 0.0

    def test_override_via_query(self, client):
        resp = client.get("/api/montecarlo?contributo_mensile=1000&traiettorie=400")
        assert resp.status_code == 200
        body = resp.json()
        assert body["contributo_mensile"] == pytest.approx(1_000.0)
        assert body["traiettorie"] == 400

    @pytest.mark.parametrize("qs", [
        "traiettorie=0",
        "traiettorie=-5",
        "traiettorie=abc",
        "traiettorie=50001",        # cap 50.000
        "traiettorie=2.5",          # deve essere un intero
        "contributo_mensile=-1",
        "contributo_mensile=abc",
        "rendimento_atteso=0.6",    # fuori range [-0.5, 0.5]
        "rendimento_atteso=-0.6",
        "rendimento_atteso=abc",
    ])
    def test_valori_non_validi_422(self, client, qs):
        assert client.get(f"/api/montecarlo?{qs}").status_code == 422

    def test_rendimento_atteso_via_query(self, client):
        """Override del target via query param + campo nel payload."""
        resp = client.get("/api/montecarlo?rendimento_atteso=0.08&traiettorie=300")
        assert resp.status_code == 200
        assert resp.json()["rendimento_atteso_reale"] == pytest.approx(0.08)

    def test_db_vuoto_422_onesto(self, client_vuoto):
        """Senza snapshot NAV non esiste storia da campionare: 422, non 500."""
        resp = client_vuoto.get("/api/montecarlo?traiettorie=300")
        assert resp.status_code == 422
        assert "almeno due giorni" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# Default contributo = MEDIANA dei depositi IBKR
# ---------------------------------------------------------------------------
#
# Same invented seed as test_fire.py: depositi IBKR M5 400, M4 400 (+prelievo -5.000
# da ignorare), M3 6.350 (outlier), M2 zero, M1 400, M0 9.999 (parziale,
# escluso) -> mediana [400, 400, 6350, 0, 400] = 400. Il fallback (media
# invested EB) darebbe 300: se esce 400 il default e' davvero la mediana.

def _aggiungi_depositi_ibkr(c: sqlite3.Connection) -> None:
    ibkr_id = c.execute(
        "SELECT id FROM accounts WHERE source = 'ibkr'"
    ).fetchone()[0]
    M5, M4 = _month_add(_OGGI, -5), _month_add(_OGGI, -4)
    M3b = _month_add(_OGGI, -3)
    depositi = [
        (_d(M5, 9), 400.00, "deposit", "ibkr:d1"),
        (_d(M4, 9), 400.00, "deposit", "ibkr:d2"),
        (_d(M4, 20), -5000.00, "withdrawal", "ibkr:w1"),
        (_d(M3b, 9), 6350.00, "deposit", "ibkr:d3"),
        (_d(M1, 9), 400.00, "deposit", "ibkr:d4"),
        (_d(_OGGI.replace(day=1), min(_OGGI.day, 28)), 9999.00, "deposit", "ibkr:d5"),
    ]
    for dt, amount, cat, raw_ref in depositi:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, 'EUR', ?, 1.0, 'CASH RECEIPTS', 'deposito', ?, ?)",
            (ibkr_id, dt, amount, amount, cat, raw_ref),
        )
    c.commit()


@pytest.fixture()
def conn_depositi():
    c = _build_conn()
    _aggiungi_depositi_ibkr(c)
    yield c
    c.close()


# ---------------------------------------------------------------------------
# Drift dichiarato via ri-centraggio
# ---------------------------------------------------------------------------
#
# La fixture NAV cresce del 10% in 10 giorni: SENZA ri-centraggio il drift
# implicito annualizzato sarebbe assurdo (>>100%/anno — la classe di bug
# del drift non dichiarato). Il drift e' DICHIARATO: default 5% reale
# (scenario «base» FIRE), override via parametro.

class TestRendimentoAttesoDichiarato:
    def test_default_5_percento_nel_payload(self, conn):
        """Senza override il target e' il default: 0.05 reale."""
        from api.queries import get_montecarlo
        r = get_montecarlo(conn, traiettorie=300)
        assert r["rendimento_atteso_reale"] == pytest.approx(0.05)

    def test_default_ricentra_il_drift(self, conn):
        """Sanity anti-regressione sui DATI: mediana annualizzata a
        20 anni (contributo 0) in ~[4%, 6%] nonostante lo storico a +10% in
        10 giorni; >= 12% = il bug del drift implicito e' tornato."""
        from api.queries import get_montecarlo
        r = get_montecarlo(conn, contributo_mensile=0.0, traiettorie=2_000)
        p50_20 = next(o for o in r["orizzonti"] if o["anni"] == 20)["p50"]
        annualizzata = (p50_20 / r["patrimonio"]) ** (1.0 / 20.0) - 1.0
        assert 0.04 <= annualizzata <= 0.06
        assert annualizzata < 0.12

    def test_override_rendimento_atteso(self, conn):
        """L'override e' sovrano e piu' drift -> percentili piu' alti."""
        from api.queries import get_montecarlo
        r2 = get_montecarlo(conn, rendimento_atteso=0.02, traiettorie=300)
        r8 = get_montecarlo(conn, rendimento_atteso=0.08, traiettorie=300)
        assert r2["rendimento_atteso_reale"] == pytest.approx(0.02)
        assert r8["rendimento_atteso_reale"] == pytest.approx(0.08)
        p50_2 = r2["percentili"]["p50"][-1]["valore"]
        p50_8 = r8["percentili"]["p50"][-1]["valore"]
        assert p50_8 > p50_2

    def test_validazione_fuori_range(self, conn):
        """Stessi limiti del query param: [-0.5, 0.5], anche in chiamata diretta."""
        from api.queries import get_montecarlo
        with pytest.raises(ValueError, match="rendimento_atteso"):
            get_montecarlo(conn, rendimento_atteso=0.51, traiettorie=300)
        with pytest.raises(ValueError, match="rendimento_atteso"):
            get_montecarlo(conn, rendimento_atteso=-0.51, traiettorie=300)

    def test_assumptions_dichiarano_il_nuovo_metodo(self, conn):
        """Target dichiarato, dispersione dalla volatilita' empirica,
        termini reali, mediana ~ interesse composto."""
        from api.queries import get_montecarlo
        testo = " ".join(get_montecarlo(conn, traiettorie=300)["assumptions"]).lower()
        assert "rendimento atteso" in testo
        assert "reale" in testo
        assert "volatilit" in testo       # dispersione dalla volatilita' empirica
        assert "euro di oggi" in testo
        assert "mediana" in testo


class TestContributoMedianaDepositiIbkr:
    def test_default_e_la_mediana_dei_depositi(self, conn_depositi):
        """Stesso default di get_fire: mediana depositi IBKR = 400."""
        from api.queries import get_montecarlo
        r = get_montecarlo(conn_depositi, traiettorie=300)
        assert r["contributo_mensile"] == pytest.approx(400.0)
        testo = " ".join(r["assumptions"]).lower()
        assert "mediana" in testo and "depositi" in testo and "ibkr" in testo

    def test_override_batte_la_mediana(self, conn_depositi):
        """L'override esplicito resta sovrano anche con depositi IBKR."""
        from api.queries import get_montecarlo
        r = get_montecarlo(conn_depositi, contributo_mensile=1_000.0, traiettorie=300)
        assert r["contributo_mensile"] == pytest.approx(1_000.0)
