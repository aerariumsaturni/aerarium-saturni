"""Test di get_savings (saving rate e cash flow) su SQLite in-memory.

Il seed usa MESI DINAMICI relativi a oggi (M0 = mese corrente, M1 = precedente, ...)
perché la finestra di range e il flag `partial` sono ancorati a clock.today():
con date fisse i test si romperebbero al cambio di mese/anno.

Regole verificate:
- giroconti interni ESCLUSI da entrate e uscite (money box Revolut "To XXX MB:",
  EXCHANGE, "Balance migration", top-up con carta propria, pagamento carta verso
  "Revolut**...");
- bonifici verso IBKR = invested (né entrata né spesa);
- versamenti contante ATM = entrata, marcata a parte in cash_deposits;
- saving_rate = (income - spending) / income, None se income == 0;
- burn_rate = media spese di consumo degli ultimi 3 mesi PIENI (tutto il dataset,
  non solo il range);
- mese corrente incluso ma marcato partial=True;
- transazioni source='ibkr' fuori perimetro.

Quadratura del seed (calcoli a mano):
  M3: spending 480, income 0            -> saving_rate None
  M2: income 1350, spending 210, invested 120     -> saving_rate 1140/1350
  M1: income 2430 (di cui 80 contante), spending 422 (340 + 12 + 70), invested 187.40
      -> saving_rate 2008/2430 = 0.826337...
      + 6 movimenti interni esclusi (+7 MB, -1 EXCHANGE, +10/-10 migration,
        +180 top-up carta propria, -180 carta verso Revolut**)
  M0 (corrente): spending 35, income 0  -> saving_rate None, partial True

  burn_rate = (480 + 210 + 422) / 3 = 370.666...
  avg_saving_rate (MAX, mesi pieni M3..M1) = (3780 - 1112) / 3780 = 0.705820...
"""

from __future__ import annotations

import sqlite3
from datetime import date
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
# Helper mesi dinamici
# ---------------------------------------------------------------------------

def _month_add(d: date, k: int) -> date:
    """Primo giorno del mese di `d` spostato di k mesi (k puo' essere negativo)."""
    y = d.year + (d.month - 1 + k) // 12
    m = (d.month - 1 + k) % 12 + 1
    return date(y, m, 1)


def _ym(d: date) -> str:
    return d.strftime("%Y-%m")


_OGGI = clock.today()
M0 = _month_add(_OGGI, 0)   # mese corrente (parziale)
M1 = _month_add(_OGGI, -1)  # ultimo mese pieno
M2 = _month_add(_OGGI, -2)
M3 = _month_add(_OGGI, -3)


def _d(month_first: date, day: int) -> str:
    """Data ISO nel mese dato (day <= 28: esiste in ogni mese)."""
    return month_first.replace(day=day).isoformat()


# ---------------------------------------------------------------------------
# Fixture: conti bancari EB + movimenti classificabili + 1 conto IBKR escluso
# ---------------------------------------------------------------------------

def _build_conn() -> sqlite3.Connection:
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))

    def _acc(source, name, currency, institution, typ):
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES (?, ?, ?, ?, ?)",
            (source, name, typ, currency, institution),
        )
        return c.execute("SELECT last_insert_rowid()").fetchone()[0]

    buddy = _acc("enablebanking", "EB-BUDDY", "EUR", "Buddy Bank", "bank")
    rev = _acc("enablebanking", "EB-REV", "EUR", "Revolut", "bank")
    ibkr = _acc("ibkr", "U-BROKER", "EUR", "Interactive Brokers", "broker")

    # (account, date, amount, counterparty, description, category, raw_ref)
    # Tutto in EUR: amount_base = amount (fx 1.0).
    movimenti = [
        # --- M3: solo spese -> saving_rate None (income 0) ---
        (buddy, _d(M3, 5), -480.00, "Negozio", "Spesa grande", "CARD_PAYMENT", "eb:s1"),

        # --- M2: entrata esterna + spesa + investimento via Revolut ---
        (buddy, _d(M2, 3), 1350.00, "Datore SRL",
         "BONIFICO A VOSTRO FAVORE DA Datore SRL", "TRANSFER", "eb:s2"),
        (buddy, _d(M2, 10), -210.00, "Ristorante", "Cena", "CARD_PAYMENT", "eb:s3"),
        (rev, _d(M2, 7), -120.00, "IBKR",
         "U1234567 / Jane Example To IBKR", "TRANSFER", "eb:s4"),

        # --- M1: il mese "completo" con tutti i casi ---
        (buddy, _d(M1, 1), 2350.00, "Azienda SpA",
         "BONIFICO A VOSTRO FAVORE DA Azienda SpA", "TRANSFER", "eb:s5"),
        # versamento contante ATM: entrata MA marcata cash_deposits
        (buddy, _d(M1, 2), 80.00, "Versamento contante",
         "VERSAMENTO SU SPORTELLO AUTOMATICO ATM NUM. 00001", None, "eb:s6"),
        # spese di consumo: carta + fee + prelievo ATM
        (buddy, _d(M1, 5), -340.00, "Supermercato", "Spesa", "CARD_PAYMENT", "eb:s7"),
        (buddy, _d(M1, 6), -12.00, None, "IMPOSTA BOLLO", "FEE", "eb:s8"),
        (rev, _d(M1, 8), -70.00, None, "Cash withdrawal", "ATM", "eb:s9"),
        # investimento: bonifico Buddybank verso IBKR
        (buddy, _d(M1, 7), -187.40, "INTERACTIVE BROKERS IRELAND LIMITED",
         "DISPOSIZIONE DI BONIFICO BONIFICO SEPA A  INTERACTIVE BROKERS",
         "TRANSFER", "eb:s10"),
        # giroconti interni: TUTTI esclusi da income/spending
        (rev, _d(M1, 9), 7.00, None,
         "To EUR MB:00000000-0000-0000-0000-000000000000", "TRANSFER", "eb:s11"),
        (rev, _d(M1, 10), -1.00, None,
         "Exchanged to EUR MB:00000000-0000-0000-0000-000000000000",
         "EXCHANGE", "eb:s12"),
        (rev, _d(M1, 11), 10.00, "Jane Example",
         "Balance migration to another region or legal entity", "TRANSFER", "eb:s13"),
        (rev, _d(M1, 11), -10.00, "Jane Example",
         "Balance migration to another region or legal entity", "TRANSFER", "eb:s14"),
        (rev, _d(M1, 12), 180.00, None, "Apple Pay Top-Up by *0000", "TOPUP", "eb:s15"),
        (buddy, _d(M1, 13), -180.00, "Revolut**0000* Dublin",
         "PAGAMENTO APPLE PAY E-Commerce CARTA *0001", "CARD_PAYMENT", "eb:s16"),

        # --- M0 (mese corrente, parziale): solo una spesa ---
        (rev, _d(M0, 1), -35.00, "Bar", "Colazione", "CARD_PAYMENT", "eb:s17"),
    ]
    for acc_id, dt, amount, cp, desc, cat, raw_ref in movimenti:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, 'EUR', ?, 1.0, ?, ?, ?, ?)",
            (acc_id, dt, amount, amount, cp, desc, cat, raw_ref),
        )

    # Transazione IBKR (deposit): FUORI perimetro, non deve toccare i numeri.
    c.execute(
        "INSERT INTO transactions "
        "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
        "VALUES (?, ?, 4200.00, 'EUR', 4200.00, 1.0, 'ibkr:dep1', 'deposit')",
        (ibkr, _d(M1, 3)),
    )

    c.commit()
    return c


@pytest.fixture()
def conn():
    c = _build_conn()
    yield c
    c.close()


def _mese(r: dict, ym: str) -> dict:
    """Estrae la riga del mese ym dalla risposta (fallisce se assente)."""
    for m in r["months"]:
        if m["month"] == ym:
            return m
    raise AssertionError(f"mese {ym} assente in {[m['month'] for m in r['months']]}")


# ---------------------------------------------------------------------------
# get_savings — struttura e validazione
# ---------------------------------------------------------------------------

class TestSavingsStruttura:
    def test_range_invalido_solleva(self, conn):
        from api.queries import get_savings
        with pytest.raises(ValueError):
            get_savings(conn, "INVALIDO")

    def test_chiavi_presenti(self, conn):
        from api.queries import get_savings
        r = get_savings(conn, "MAX")
        assert set(r.keys()) == {
            "range", "months", "burn_rate", "avg_saving_rate", "rules_notes",
            "currency", "fx_stale", "fx_fixing_date",
        }
        assert r["range"] == "MAX"

    def test_struttura_mese(self, conn):
        from api.queries import get_savings
        r = get_savings(conn, "MAX")
        m = r["months"][0]
        assert set(m.keys()) == {
            "month", "income", "spending", "invested", "cash_deposits",
            "saving_rate", "partial",
        }

    def test_mesi_ordinati_crescenti(self, conn):
        from api.queries import get_savings
        r = get_savings(conn, "MAX")
        mesi = [m["month"] for m in r["months"]]
        assert mesi == sorted(mesi)
        assert mesi == [_ym(M3), _ym(M2), _ym(M1), _ym(M0)]


# ---------------------------------------------------------------------------
# get_savings — classificazione e metriche
# ---------------------------------------------------------------------------

class TestSavingsMetriche:
    def test_mese_pieno_completo(self, conn):
        """M1: entrate 2430 (80 contante), spese 422, invested 187.40."""
        from api.queries import get_savings
        m = _mese(get_savings(conn, "MAX"), _ym(M1))
        assert m["income"] == pytest.approx(2430.00)
        assert m["cash_deposits"] == pytest.approx(80.00)
        assert m["spending"] == pytest.approx(422.00)
        assert m["invested"] == pytest.approx(187.40)
        assert m["saving_rate"] == pytest.approx(2008.0 / 2430.0)
        assert m["partial"] is False

    def test_giroconti_interni_esclusi(self, conn):
        """I 6 movimenti interni di M1 non toccano né entrate né uscite.

        Se fossero contati: income conterrebbe +7 (MB) +10 (migration) +180
        (top-up carta propria) e spending -1 (EXCHANGE) -10 -180 (Revolut**).
        La quadratura esatta di test_mese_pieno_completo lo dimostra già;
        qui si verifica esplicitamente che non finiscano in nessun bucket.
        """
        from api.queries import get_savings
        m = _mese(get_savings(conn, "MAX"), _ym(M1))
        assert m["income"] + m["spending"] + m["invested"] == pytest.approx(
            2430.00 + 422.00 + 187.40
        )

    def test_invested_da_revolut(self, conn):
        """M2: il bonifico Revolut con controparte 'IBKR' è investimento."""
        from api.queries import get_savings
        m = _mese(get_savings(conn, "MAX"), _ym(M2))
        assert m["invested"] == pytest.approx(120.00)
        assert m["income"] == pytest.approx(1350.00)
        assert m["spending"] == pytest.approx(210.00)
        assert m["saving_rate"] == pytest.approx(1140.0 / 1350.0)

    def test_saving_rate_none_senza_entrate(self, conn):
        """M3: income 0 -> saving_rate None (niente divisione per zero)."""
        from api.queries import get_savings
        m = _mese(get_savings(conn, "MAX"), _ym(M3))
        assert m["income"] == pytest.approx(0.0)
        assert m["spending"] == pytest.approx(480.00)
        assert m["saving_rate"] is None

    def test_mese_corrente_partial(self, conn):
        from api.queries import get_savings
        r = get_savings(conn, "MAX")
        assert _mese(r, _ym(M0))["partial"] is True
        for ym in (_ym(M3), _ym(M2), _ym(M1)):
            assert _mese(r, ym)["partial"] is False

    def test_ibkr_source_escluso(self, conn):
        """Il deposit da 4200 sul conto IBKR non entra nelle entrate di M1."""
        from api.queries import get_savings
        m = _mese(get_savings(conn, "MAX"), _ym(M1))
        assert m["income"] == pytest.approx(2430.00)  # non 6630

    def test_burn_rate_ultimi_3_mesi_pieni(self, conn):
        """burn_rate = (480 + 210 + 422) / 3, indipendente dal range."""
        from api.queries import get_savings
        assert get_savings(conn, "MAX")["burn_rate"] == pytest.approx(1112.0 / 3)
        assert get_savings(conn, "1M")["burn_rate"] == pytest.approx(1112.0 / 3)

    def test_avg_saving_rate_aggregato_mesi_pieni(self, conn):
        """avg = (ΣI - ΣS) / ΣI sui mesi PIENI del range (il parziale è escluso)."""
        from api.queries import get_savings
        r = get_savings(conn, "MAX")
        assert r["avg_saving_rate"] == pytest.approx((3780.0 - 1112.0) / 3780.0)

    def test_range_1m_filtra_i_mesi(self, conn):
        """1M: solo mese corrente + precedente (finestra oggi-30gg)."""
        from api.queries import get_savings
        mesi = [m["month"] for m in get_savings(conn, "1M")["months"]]
        assert mesi == [_ym(M1), _ym(M0)]

    def test_rules_notes_trasparenza(self, conn):
        """Le esclusioni applicate sono dichiarate in italiano, con i conteggi."""
        from api.queries import get_savings
        note = get_savings(conn, "MAX")["rules_notes"]
        assert isinstance(note, list) and len(note) >= 3
        testo = " ".join(note).lower()
        assert "giroconti" in testo or "interni" in testo
        assert "interactive brokers" in testo or "ibkr" in testo
        assert "contante" in testo


# ---------------------------------------------------------------------------
# Endpoint /api/savings (TestClient, dependency override)
# ---------------------------------------------------------------------------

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


class TestSavingsEndpoint:
    def test_default_range_ytd(self, client):
        resp = client.get("/api/savings")
        assert resp.status_code == 200
        assert resp.json()["range"] == "YTD"

    def test_chiavi_presenti(self, client):
        resp = client.get("/api/savings?range=MAX")
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {
            "range", "months", "burn_rate", "avg_saving_rate", "rules_notes",
            "currency", "fx_stale", "fx_fixing_date",
        }

    def test_range_invalido_422(self, client):
        """Range fuori dal Literal FastAPI -> 422 (come gli altri endpoint)."""
        resp = client.get("/api/savings?range=PIPPO")
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Classificatore: top-up dal PROPRIO nome = giroconto interno
# ---------------------------------------------------------------------------

class TestClassifyTopupTitolare:
    """«Payment from <titolare>» con category TOPUP è un'auto-ricarica Revolut
    dal proprio conto di altra banca: giroconto interno, NON reddito. Contarla
    come income gonfierebbe le entrate.
    I top-up di TERZI (amici, rimborsi) restano income (i dubbi non si
    nascondono)."""

    def test_topup_dal_titolare_interno(self):
        from api.queries import _B_INTERNAL, _classify_bank_movement
        assert _classify_bank_movement(
            1300.0, "TOPUP", None, "Payment from EXAMPLE JANE"
        ) == _B_INTERNAL
        # variante nome-cognome invertito
        assert _classify_bank_movement(
            1700.0, "TOPUP", None, "Payment from JANE EXAMPLE"
        ) == _B_INTERNAL

    def test_topup_dal_titolare_case_insensitive(self):
        from api.queries import _B_INTERNAL, _classify_bank_movement
        assert _classify_bank_movement(
            450.0, "TOPUP", None, "payment from Example Jane"
        ) == _B_INTERNAL

    def test_topup_di_terzi_resta_income(self):
        from api.queries import _B_INCOME, _classify_bank_movement
        assert _classify_bank_movement(
            72.0, "TOPUP", None, "Payment from EXAMPLE PERSON"
        ) == _B_INCOME
        assert _classify_bank_movement(
            45.0, "TOPUP", None, "Payment from EXAMPLE UNIVERSITY - ADMINISTRATION"
        ) == _B_INCOME

    def test_payment_from_titolare_senza_topup_resta_income(self):
        """Fuori dalla category TOPUP la regola non scatta (es. un BONIFICO col
        nome del titolare nella descrizione non è per forza un giroconto)."""
        from api.queries import _B_INCOME, _classify_bank_movement
        assert _classify_bank_movement(
            120.0, "TRANSFER", None, "Payment from EXAMPLE JANE"
        ) == _B_INCOME


# ---------------------------------------------------------------------------
# Call site: get_savings e get_liquidity PASSANO la data al classificatore
# (regola del perimetro sui bonifici verso se stesso)
# ---------------------------------------------------------------------------

def _build_conn_regole_nuove() -> sqlite3.Connection:
    """Fixture mini per le regole del perimetro. Tutti i movimenti sono in M1
    (mese recente, quindi certamente dopo la data di copertura): se il call site NON
    passasse la data, il gate resterebbe spento e l'auto-bonifico verrebbe
    contato come spesa."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('enablebanking', 'EB-BUDDY', 'bank', 'EUR', 'Buddy Bank')"
    )
    buddy = c.execute("SELECT last_insert_rowid()").fetchone()[0]

    movimenti = [
        # entrata e spesa normali (riferimento)
        (_d(M1, 1), 1250.00, "Datore SRL", "BONIFICO A VOSTRO FAVORE", "TRANSFER", "eb:n1"),
        (_d(M1, 2), -85.00, "Bar", "Caffe'", "CARD_PAYMENT", "eb:n2"),
        # auto-bonifico verso se stesso (post-gate perché M1 è recente) -> interno
        (_d(M1, 3), -420.00, None,
         "DISPOSIZIONE DI BONIFICO BONIFICO SEPA A: JANE EXAMPLE",
         "TRANSFER", "eb:n3"),
        # bonifico IBKR con controparte VUOTA, nome solo in descrizione -> invested
        (_d(M1, 4), -190.00, None,
         "A: INTERACTIVE BROKERS IRELAND LIMITED PER: U1234567",
         "TRANSFER", "eb:n4"),
        # salvadanaio Revolut formato statement -> interni (mai gated)
        (_d(M1, 5), -15.00, None, "To pocket EUR Gadget from EUR", "TRANSFER", "eb:n5"),
        (_d(M1, 6), 350.00, None, "Pocket Withdrawal", None, "eb:n6"),
    ]
    for dt, amount, cp, desc, cat, raw_ref in movimenti:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, 'EUR', ?, 1.0, ?, ?, ?, ?)",
            (buddy, dt, amount, amount, cp, desc, cat, raw_ref),
        )
    c.commit()
    return c


@pytest.fixture()
def conn_regole_nuove():
    c = _build_conn_regole_nuove()
    yield c
    c.close()


class TestCallSitePassanoLaData:
    def test_get_savings_applica_le_regole_nuove(self, conn_regole_nuove):
        """M1: income 1250 (Pocket Withdrawal NON è entrata), spending 85
        (auto-bonifico e pocket esclusi), invested 190 (IBKR da descrizione)."""
        from api.queries import get_savings
        m = _mese(get_savings(conn_regole_nuove, "MAX"), _ym(M1))
        assert m["income"] == pytest.approx(1250.00)
        assert m["spending"] == pytest.approx(85.00)
        assert m["invested"] == pytest.approx(190.00)

    def test_get_liquidity_esclude_interni_e_investimenti_dal_cashflow(
        self, conn_regole_nuove
    ):
        """Cashflow M1: inflow 1250 (senza Pocket Withdrawal), outflow 85 —
        solo il consumo: il cash flow e il donut
        escludono SIA gli interni SIA gli investimenti (il bonifico al broker
        non è una spesa). Il donut resta con la sola spesa di consumo."""
        from api.queries import get_liquidity
        r = get_liquidity(conn_regole_nuove, "MAX")
        slot = next(v for v in r["cashflow"] if v["month"] == _ym(M1))
        assert slot["inflow_eur"] == pytest.approx(1250.00)
        assert slot["outflow_eur"] == pytest.approx(85.00)  # invested 190 escluso
        categorie = {c["category"]: c["amount_eur"] for c in r["categories"]}
        assert categorie == {"CARD_PAYMENT": pytest.approx(85.00)}
