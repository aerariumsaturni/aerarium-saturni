"""Test di get_fire e GET /api/fire (FIRE progress) su SQLite in-memory.

Il seed usa MESI DINAMICI (M0 = corrente, M1 = precedente, ...) come
test_savings.py: burn rate e contributo medio sono ancorati a clock.today().

Quadratura del seed (calcoli a mano):
  Spese di consumo: M1/M2/M3 -> 1.000 EUR ciascuno
    burn_rate = 1.000 -> spese_annue default = 12.000 -> fire_number = 300.000.
  Bonifici verso IBKR: M1 500, M2 300, M3 100 (unici mesi con dati fra gli
    ultimi 6 pieni) -> contributo_mensile default = 900/3 = 300.
  Patrimonio: ultimo NAV IBKR 44.000 + liquidita' EB 6.000 = 50.000
    (il balance sul conto IBKR NON conta: fuori perimetro liquidita')
    -> progress = 50.000/300.000 = 1/6.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from analytics.fire import month_after, months_to_fi
from core import clock
from api.main import app, _get_db_connection

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)


# ---------------------------------------------------------------------------
# Helper mesi dinamici (stesso pattern di test_savings.py)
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


# ---------------------------------------------------------------------------
# Fixture: NAV IBKR + saldi EB + movimenti bancari (spese e bonifici IBKR)
# ---------------------------------------------------------------------------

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
        (buddy, _d(M3, 5), -1000.00, "Negozio", "Spesa", "CARD_PAYMENT", "eb:f1"),
        (buddy, _d(M3, 7), -100.00, "INTERACTIVE BROKERS IRELAND LIMITED",
         "BONIFICO SEPA A INTERACTIVE BROKERS", "TRANSFER", "eb:f2"),
        (buddy, _d(M2, 5), -1000.00, "Negozio", "Spesa", "CARD_PAYMENT", "eb:f3"),
        (buddy, _d(M2, 7), -300.00, "IBKR", "To IBKR", "TRANSFER", "eb:f4"),
        (buddy, _d(M1, 5), -1000.00, "Negozio", "Spesa", "CARD_PAYMENT", "eb:f5"),
        (buddy, _d(M1, 7), -500.00, "INTERACTIVE BROKERS IRELAND LIMITED",
         "BONIFICO SEPA A INTERACTIVE BROKERS", "TRANSFER", "eb:f6"),
    ]
    for acc_id, dt, amount, cp, desc, cat, raw_ref in movimenti:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, 'EUR', ?, 1.0, ?, ?, ?, ?)",
            (acc_id, dt, amount, amount, cp, desc, cat, raw_ref),
        )

    # NAV IBKR: due snapshot, l'ultimo (44.000) e' il valore che conta.
    c.execute(
        "INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES (?, 40000)",
        (_d(M1, 1),),
    )
    c.execute(
        "INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES (?, 44000)",
        ((_OGGI - timedelta(days=1)).isoformat(),),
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


# ---------------------------------------------------------------------------
# get_fire — default calcolati dai dati
# ---------------------------------------------------------------------------

class TestFireDefaults:
    def test_chiavi_contratto(self, conn):
        from api.queries import get_fire
        r = get_fire(conn)
        assert set(r.keys()) == {
            "fire_number", "patrimonio", "progress", "spese_annue",
            "contributo_mensile", "multiplo", "scenarios", "assumptions",
            "currency", "fx_stale", "fx_fixing_date",
            "nav_segmenti",
        }

    def test_spese_annue_da_burn_rate(self, conn):
        """spese_annue = burn_rate (1.000) x 12 = 12.000."""
        from api.queries import get_fire
        assert get_fire(conn)["spese_annue"] == pytest.approx(12_000.0)

    def test_fire_number_default(self, conn):
        """12.000 x 25 = 300.000."""
        from api.queries import get_fire
        r = get_fire(conn)
        assert r["multiplo"] == pytest.approx(25.0)
        assert r["fire_number"] == pytest.approx(300_000.0)

    def test_patrimonio_nav_piu_liquidita_eb(self, conn):
        """44.000 (ultimo NAV) + 6.000 (EB); il balance IBKR NON conta."""
        from api.queries import get_fire
        assert get_fire(conn)["patrimonio"] == pytest.approx(50_000.0)

    def test_progress(self, conn):
        from api.queries import get_fire
        assert get_fire(conn)["progress"] == pytest.approx(50_000.0 / 300_000.0)

    def test_contributo_medio_ultimi_6_mesi_pieni(self, conn):
        """(500 + 300 + 100) / 3 mesi con dati = 300."""
        from api.queries import get_fire
        assert get_fire(conn)["contributo_mensile"] == pytest.approx(300.0)

    def test_scenari_coerenti_con_analytics(self, conn):
        """data_fi/anni derivano da months_to_fi sui numeri del seed."""
        from api.queries import get_fire
        r = get_fire(conn)
        assert [s["nome"] for s in r["scenarios"]] == ["prudente", "base", "ottimista"]
        for s in r["scenarios"]:
            mesi = months_to_fi(
                r["patrimonio"], r["fire_number"],
                s["rendimento_annuo"], r["contributo_mensile"],
            )
            if mesi is None:
                assert s["data_fi"] is None and s["anni"] is None
            else:
                assert s["data_fi"] == month_after(clock.today(), mesi)
                assert s["anni"] == pytest.approx(round(mesi / 12.0, 1))

    def test_assumptions_in_italiano(self, conn):
        """Le ipotesi dichiarano termini reali, perimetro e cap 60 anni."""
        from api.queries import get_fire
        testo = " ".join(get_fire(conn)["assumptions"]).lower()
        assert "reali" in testo
        assert "monte carlo" in testo
        assert "60 anni" in testo
        assert "bancario" in testo or "bancari" in testo

    def test_validazioni_dirette(self, conn):
        from api.queries import get_fire
        with pytest.raises(ValueError):
            get_fire(conn, spese_annue=0.0)
        with pytest.raises(ValueError):
            get_fire(conn, multiplo=0.0)
        with pytest.raises(ValueError):
            get_fire(conn, contributo_mensile=-1.0)


# ---------------------------------------------------------------------------
# get_fire — override espliciti
# ---------------------------------------------------------------------------

class TestFireOverride:
    def test_override_spese_annue(self, conn):
        from api.queries import get_fire
        r = get_fire(conn, spese_annue=20_000.0)
        assert r["spese_annue"] == pytest.approx(20_000.0)
        assert r["fire_number"] == pytest.approx(500_000.0)
        assert r["progress"] == pytest.approx(0.1)

    def test_override_multiplo(self, conn):
        from api.queries import get_fire
        r = get_fire(conn, spese_annue=10_000.0, multiplo=30.0)
        assert r["fire_number"] == pytest.approx(300_000.0)
        assert r["multiplo"] == pytest.approx(30.0)

    def test_override_contributo(self, conn):
        from api.queries import get_fire
        r = get_fire(conn, contributo_mensile=1_000.0)
        assert r["contributo_mensile"] == pytest.approx(1_000.0)

    def test_contributo_zero_esplicito_ammesso(self, conn):
        """0 e' un input legittimo (e' anche il default senza dati)."""
        from api.queries import get_fire
        assert get_fire(conn, contributo_mensile=0.0)["contributo_mensile"] == 0.0


# ---------------------------------------------------------------------------
# get_fire — spese default = MEDIANA degli ultimi 12 mesi pieni (robusta
# alle una-tantum, es. un viaggio da 1.000 €).
# ---------------------------------------------------------------------------

class TestFireSpeseMediana:
    def _conn_mesi(self, spese_per_mese: list[float]) -> sqlite3.Connection:
        """Conn con N mesi PIENI di sole spese (un movimento CARD_PAYMENT/mese),
        il piu' recente = M1. Nessun deposito IBKR (contributo irrilevante qui)."""
        c = _build_conn(vuoto=True)
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES ('enablebanking', 'EB-BUDDY', 'bank', 'EUR', 'Buddy Bank')"
        )
        buddy = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        # NAV minimo (serve un patrimonio per il progress, non per le spese)
        c.execute(
            "INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES (?, 50000)",
            ((_OGGI - timedelta(days=1)).isoformat(),),
        )
        for k, spesa in enumerate(spese_per_mese, start=1):
            mese = _month_add(_OGGI, -k)
            c.execute(
                "INSERT INTO transactions "
                "(account_id, date, amount, currency, amount_base, fx_rate, "
                " counterparty, description, category, raw_ref) "
                "VALUES (?, ?, ?, 'EUR', ?, 1.0, 'Negozio', 'Spesa', "
                "'CARD_PAYMENT', ?)",
                (buddy, _d(mese, 10), -spesa, -spesa, f"eb:m{k}"),
            )
        c.commit()
        return c

    def test_mediana_ignora_la_una_tantum(self):
        """4 mesi a 1.000 + 1 mese a 6.000 (una tantum): mediana 1.000, non la
        media 2.000. spese_annue = 1.000 x 12 = 12.000 (non 24.000)."""
        from api.queries import get_fire
        conn = self._conn_mesi([1000.0, 6000.0, 1000.0, 1000.0, 1000.0])
        assert get_fire(conn)["spese_annue"] == pytest.approx(12_000.0)

    def test_usa_al_piu_gli_ultimi_12_mesi(self):
        """Con 15 mesi pieni conta solo la finestra degli ultimi 12: i 3 piu'
        vecchi (valori estremi) NON spostano la mediana."""
        from api.queries import get_fire
        recenti = [1000.0] * 12
        vecchi = [50000.0, 50000.0, 50000.0]   # fuori finestra: ignorati
        conn = self._conn_mesi(recenti + vecchi)
        assert get_fire(conn)["spese_annue"] == pytest.approx(12_000.0)

    def test_assumption_dichiara_mediana(self):
        from api.queries import get_fire
        conn = self._conn_mesi([1000.0, 1000.0, 1000.0])
        testo = " ".join(get_fire(conn)["assumptions"]).lower()
        assert "mediana" in testo and "12 mesi" in testo


# ---------------------------------------------------------------------------
# Endpoint GET /api/fire
# ---------------------------------------------------------------------------

class TestFireEndpoint:
    def test_default_200_e_chiavi(self, client):
        resp = client.get("/api/fire")
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {
            "fire_number", "patrimonio", "progress", "spese_annue",
            "contributo_mensile", "multiplo", "scenarios", "assumptions",
            "currency", "fx_stale", "fx_fixing_date",
            "nav_segmenti",
        }
        assert body["fire_number"] == pytest.approx(300_000.0)
        assert len(body["scenarios"]) == 3

    def test_override_via_query(self, client):
        resp = client.get("/api/fire?spese_annue=20000&multiplo=25&contributo_mensile=500")
        assert resp.status_code == 200
        body = resp.json()
        assert body["fire_number"] == pytest.approx(500_000.0)
        assert body["contributo_mensile"] == pytest.approx(500.0)

    @pytest.mark.parametrize("qs", [
        "spese_annue=0",
        "spese_annue=-5",
        "spese_annue=abc",
        "multiplo=0",
        "multiplo=-1",
        "multiplo=xyz",
        "contributo_mensile=-1",
        "contributo_mensile=abc",
    ])
    def test_valori_non_validi_422(self, client, qs):
        assert client.get(f"/api/fire?{qs}").status_code == 422

    def test_db_vuoto_senza_override_422(self, client_vuoto):
        """Senza movimenti bancari il burn rate non esiste: 422 onesto."""
        resp = client_vuoto.get("/api/fire")
        assert resp.status_code == 422
        assert "importo annuo" in resp.json()["detail"]

    def test_db_vuoto_con_override_degrada_onesto(self, client_vuoto):
        """Override spese: patrimonio 0, progress 0, scenari non raggiungibili."""
        resp = client_vuoto.get("/api/fire?spese_annue=20000")
        assert resp.status_code == 200
        body = resp.json()
        assert body["patrimonio"] == pytest.approx(0.0)
        assert body["progress"] == pytest.approx(0.0)
        assert body["contributo_mensile"] == pytest.approx(0.0)
        for s in body["scenarios"]:
            assert s["data_fi"] is None and s["anni"] is None


# ---------------------------------------------------------------------------
# Default contributo = MEDIANA dei depositi IBKR
# ---------------------------------------------------------------------------
#
# Invented seed of IBKR deposits, not a copy of any real history (months are dynamic, M0 = current):
#   M5 400, M4 400 (+ un prelievo -5.000 da IGNORARE), M3 6.350 (outlier),
#   M2 nessun deposito (conta 0), M1 400, M0 9.999 (mese parziale: ESCLUSO).
#   Finestra M5..M1 = 5 mesi: [400, 400, 6350, 0, 400] → mediana 400.
#   Il fallback (media invested EB = 300) darebbe 300: se esce 400 la
#   mediana è davvero il default in uso.

def _aggiungi_depositi_ibkr(c: sqlite3.Connection) -> None:
    ibkr_id = c.execute(
        "SELECT id FROM accounts WHERE source = 'ibkr'"
    ).fetchone()[0]
    M5, M4, M3 = _month_add(_OGGI, -5), _month_add(_OGGI, -4), _month_add(_OGGI, -3)
    depositi = [
        (_d(M5, 9), 400.00, "deposit", "ibkr:d1"),
        (_d(M4, 9), 400.00, "deposit", "ibkr:d2"),
        (_d(M4, 20), -5000.00, "withdrawal", "ibkr:w1"),  # prelievo: fuori
        (_d(M3, 9), 6350.00, "deposit", "ibkr:d3"),      # outlier una tantum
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


class TestContributoMedianaDepositiIbkr:
    def test_default_e_la_mediana_dei_depositi(self, conn_depositi):
        """Mediana [400, 400, 6350, 0, 400] = 400 (non la media EB = 300)."""
        from api.queries import get_fire
        assert get_fire(conn_depositi)["contributo_mensile"] == pytest.approx(400.0)

    def test_assumption_dichiara_la_mediana(self, conn_depositi):
        """La provenienza dichiarata è la mediana dei depositi IBKR."""
        from api.queries import get_fire
        testo = " ".join(get_fire(conn_depositi)["assumptions"]).lower()
        assert "mediana" in testo
        assert "depositi" in testo
        assert "ibkr" in testo

    def test_override_batte_la_mediana(self, conn_depositi):
        """L'override esplicito resta sovrano anche con depositi IBKR."""
        from api.queries import get_fire
        r = get_fire(conn_depositi, contributo_mensile=1_000.0)
        assert r["contributo_mensile"] == pytest.approx(1_000.0)

    def test_mediana_zero_ricade_sulla_media_invested(self, conn):
        """Depositi radi (mediana 0) → fallback al metodo storico (300).

        Seed: depositi IBKR solo a M5 e M1 → [300, 0, 0, 0, 300], mediana 0.
        """
        from api.queries import get_fire
        ibkr_id = conn.execute(
            "SELECT id FROM accounts WHERE source = 'ibkr'"
        ).fetchone()[0]
        M5 = _month_add(_OGGI, -5)
        for dt, raw_ref in [(_d(M5, 9), "ibkr:r1"), (_d(M1, 9), "ibkr:r2")]:
            conn.execute(
                "INSERT INTO transactions "
                "(account_id, date, amount, currency, amount_base, fx_rate, "
                " counterparty, description, category, raw_ref) "
                "VALUES (?, ?, 300, 'EUR', 300, 1.0, 'CASH RECEIPTS', "
                "'deposito', 'deposit', ?)",
                (ibkr_id, dt, raw_ref),
            )
        conn.commit()
        r = get_fire(conn)
        assert r["contributo_mensile"] == pytest.approx(300.0)
        testo = " ".join(r["assumptions"]).lower()
        assert "media dei bonifici" in testo  # nota del fallback, non mediana

    def test_senza_depositi_ibkr_fallback_media_invested(self, conn):
        """Fixture base (nessuna transazione IBKR) → fallback = 300."""
        from api.queries import get_fire
        assert get_fire(conn)["contributo_mensile"] == pytest.approx(300.0)
