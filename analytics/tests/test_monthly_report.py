"""Test del fact-pack mensile (stadio 1) su SQLite in-memory.

Contratto di riferimento: la versione 1 del fact-pack.
Il modulo sotto test e' READ-ONLY sul DB e ancorato ESPLICITAMENTE al mese
richiesto (nessun date.today() nel calcolo): i test usano quindi DATE FISSE
(mese di riferimento "2026-06") senza fragilita' al cambio di mese.

Due fixture:
  1. `_conn_giugno()`  — scenario inventato "giugno 2026" con copertura bancaria
     dal 31/03: verifica contratto, numeri di patrimonio,
     liquidita', spese, note di perimetro oneste e ASSENZA di anomalie.
  2. `_conn_storico()` — storia ricca gen→giu (copertura piena da gennaio, passata
     come parametro): un caso noto per OGNI regola anomalia + benchmark con
     prezzi + posizione Monte Carlo calcolabile.

Quadrature a mano (fixture 1):
  NAV: 30/04 11600 · 31/05 12000 · 15/06 12800 (deposito 600 il 15/06) · 30/06 12900
  TWR giugno = (12800/12600)·(12900/12800) − 1 = 12900/12600 − 1 = 2,3810%
  spese giu: entrate 2600+150 (contante) = 2750; uscite 415; saving 84,91%
  storia piena = apr+mag (2 mesi < 3) → medie categoria null
  burn = (415+507+460)/3 = 460,67 →  spese annue 5528 → FIRE 138.200
  patrimonio fine = 12900 + (3550+240) = 16690 → progress 12,08%
  patrimonio inizio = 12000 + (3300+180) = 15480 → delta +0,88 pp
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pytest

from analytics.monthly_report import (
    _bounds,
    _classifica_posizione_mc,
    _mese_precedente,
    costruisci_fact_pack,
)

@pytest.fixture(autouse=True)
def _italian_sentences(monkeypatch):
    """The wording these tests read is Italian; the language tests below set APP_LANGUAGE
    themselves."""
    monkeypatch.setenv("APP_LANGUAGE", "it")


SCHEMA_IBKR = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)
SCHEMA_BENCHMARK = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "benchmark" / "tests" / "schema_sqlite.sql"
)

# fx_rates: DDL inline perche' lo stand-in ECB ricrea anche accounts/transactions
# e non e' combinabile con quello IBKR via executescript (tabelle duplicate).
DDL_FX_RATES = """
CREATE TABLE fx_rates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    currency    TEXT NOT NULL,
    date        TEXT NOT NULL,
    rate_to_eur NUMERIC NOT NULL,
    UNIQUE (currency, date)
);
"""


# ---------------------------------------------------------------------------
# Helper fixture
# ---------------------------------------------------------------------------

def _base_conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_IBKR.read_text(encoding="utf-8"))
    c.executescript(SCHEMA_BENCHMARK.read_text(encoding="utf-8"))
    c.executescript(DDL_FX_RATES)
    return c


def _acc(c: sqlite3.Connection, source: str, name: str, institution: str, typ: str) -> int:
    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES (?, ?, ?, 'EUR', ?)",
        (source, name, typ, institution),
    )
    return c.execute("SELECT last_insert_rowid()").fetchone()[0]


def _tx(c, account_id, giorno, amount, counterparty, description, category, raw_ref,
        amount_base="=", currency="EUR"):
    """Inserisce una transazione; amount_base '=' significa uguale ad amount."""
    base = amount if amount_base == "=" else amount_base
    c.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "counterparty, description, category, raw_ref) VALUES (?,?,?,?,?,?,?,?,?)",
        (account_id, giorno, amount, currency, base, counterparty, description,
         category, raw_ref),
    )


def _nav(c, giorno, valore):
    c.execute(
        "INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES (?, ?)",
        (giorno, valore),
    )


def _saldo(c, account_id, giorno, eur):
    c.execute(
        "INSERT INTO balances (account_id, balance, currency, balance_base, as_of_date) "
        "VALUES (?, ?, 'EUR', ?, ?)",
        (account_id, eur, eur, giorno),
    )


# ---------------------------------------------------------------------------
# Fixture 1 — giugno 2026 (copertura bancaria dal 31/03)
# ---------------------------------------------------------------------------

def _conn_giugno() -> sqlite3.Connection:
    c = _base_conn()
    ibkr = _acc(c, "ibkr", "U-TEST", "Interactive Brokers", "broker")
    buddy = _acc(c, "enablebanking", "EB-BUDDY", "Example Bank", "bank")
    rev = _acc(c, "enablebanking", "EB-REV", "Demo Bank", "bank")

    # NAV IBKR (con deposito il 15/06 → TWR neutralizzato)
    _nav(c, "2026-04-30", 11600.0)
    _nav(c, "2026-05-31", 12000.0)
    _nav(c, "2026-06-15", 12800.0)
    _nav(c, "2026-06-30", 12900.0)
    _tx(c, ibkr, "2026-06-15", 600.0, None, "Deposito", "deposit", "ib:d1")

    # Dividendi giugno: lordo 12, ritenuta -1.8 → netto 10.2
    _tx(c, ibkr, "2026-06-20", 12.0, "EXWD", "Dividendo", "DIVIDEND", "ib:dv1")
    _tx(c, ibkr, "2026-06-20", -1.8, "EXWD", "Ritenuta", "DIVIDEND_TAX", "ib:dv2")

    # Saldi bancari: fine maggio (per il delta FIRE), fine giugno, e uno DOPO
    # fine mese che NON deve essere usato.
    _saldo(c, buddy, "2026-05-31", 3300.0)
    _saldo(c, buddy, "2026-06-28", 3550.0)
    _saldo(c, buddy, "2026-07-10", 3700.0)
    _saldo(c, rev, "2026-05-30", 180.0)
    _saldo(c, rev, "2026-06-30", 240.0)

    # Movimenti bancari: marzo = copertura parziale (1 solo movimento)
    _tx(c, buddy, "2026-03-30", -25.0, "Bar", "Caffe'", "CARD_PAYMENT", "eb:m1")
    # aprile
    _tx(c, buddy, "2026-04-01", 2600.0, "Datore SRL", "BONIFICO A VOSTRO FAVORE",
        "TRANSFER", "eb:a1")
    _tx(c, buddy, "2026-04-07", -340.0, "Supermercato", "Spesa", "CARD_PAYMENT", "eb:a2")
    _tx(c, buddy, "2026-04-12", -120.0, "Sample Restaurant", "Cena", "CARD_PAYMENT", "eb:a3")
    # maggio
    _tx(c, buddy, "2026-05-01", 2600.0, "Datore SRL", "BONIFICO A VOSTRO FAVORE",
        "TRANSFER", "eb:g1")
    _tx(c, buddy, "2026-05-06", -360.0, "Supermercato", "Spesa", "CARD_PAYMENT", "eb:g2")
    _tx(c, buddy, "2026-05-11", -135.0, "Sample Restaurant", "Cena", "CARD_PAYMENT", "eb:g3")
    _tx(c, buddy, "2026-05-16", -12.0, None, "IMPOSTA BOLLO", "FEE", "eb:g4")
    # giugno (mese del report)
    _tx(c, buddy, "2026-06-01", 2600.0, "Datore SRL", "BONIFICO A VOSTRO FAVORE",
        "TRANSFER", "eb:j1")
    _tx(c, buddy, "2026-06-03", 150.0, "Versamento contante",
        "VERSAMENTO SU SPORTELLO AUTOMATICO ATM", None, "eb:j2")
    _tx(c, buddy, "2026-06-06", -415.0, "Supermercato", "Spesa", "CARD_PAYMENT", "eb:j3")
    # investimento (escluso dalle spese) e giroconto interno (escluso)
    _tx(c, rev, "2026-06-09", -140.0, "IBKR", "To IBKR", "TRANSFER", "eb:j4")
    _tx(c, rev, "2026-06-10", -70.0, None, "Cambio EUR-USD", "EXCHANGE", "eb:j5")
    # movimento senza controvalore EUR: escluso + dichiarato in nota
    _tx(c, rev, "2026-06-25", -30.0, "Shop USA", "Acquisto USD", "CARD_PAYMENT",
        "eb:j6", amount_base=None, currency="USD")

    c.commit()
    return c


ADESSO = datetime(2026, 7, 12, 20, 30, 0)


def _fp_giugno(conn=None):
    conn = conn or _conn_giugno()
    # copertura esplicita: lo scenario modella la copertura EB piena da aprile
    # 2026 (marzo parziale). Senza, varrebbe
    # l'impostazione condivisa (analytics/bank_movements).
    return costruisci_fact_pack(
        conn, "2026-06", adesso=ADESSO, copertura_bancaria_piena_da="2026-04",
    )


# ---------------------------------------------------------------------------
# Fixture 2 — storia ricca gen→giu: un caso per ogni regola anomalia
# ---------------------------------------------------------------------------

RISTORANTI_STORIA = {1: 120.0, 2: 130.0, 3: 110.0, 4: 125.0, 5: 115.0}


def _conn_storico() -> sqlite3.Connection:
    c = _base_conn()
    buddy = _acc(c, "enablebanking", "EB-BUDDY", "Example Bank", "bank")

    # NAV giornaliero dal 15/04 al 20/06 (11000 + 12·i): 46 rendimenti prima di
    # giugno (≥ 20, Monte Carlo calcolabile) e ultimi 10 giorni SCOPERTI.
    d0 = date(2026, 4, 15)
    for i in range(67):  # 15/04 + 66 giorni = 20/06
        giorno = date.fromordinal(d0.toordinal() + i)
        _nav(c, giorno.isoformat(), 11000.0 + 12.0 * i)

    # Storia bancaria gen→mag: entrate + categorie stabili
    for m in range(1, 6):
        _tx(c, buddy, f"2026-{m:02d}-01", 2400.0, "Datore", "Stipendio",
            "TRANSFER", f"eb:i{m}")
        _tx(c, buddy, f"2026-{m:02d}-03", -350.0, "Supermercato Big", "Spesa",
            "ALIMENTARI", f"eb:al{m}")
        _tx(c, buddy, f"2026-{m:02d}-04", -RISTORANTI_STORIA[m], "Ristorante Grande",
            "Cena", "RISTORANTI", f"eb:ri{m}")
    _tx(c, buddy, "2026-02-15", -12.0, None, "IMPOSTA BOLLO", "FEE", "eb:fe2")
    # coppia duplicata a cavallo del mese: 30/05 + 01/06 stessi importo/controparte
    _tx(c, buddy, "2026-05-30", -45.0, "EXAMPLE GYM", "Abbonamento",
        "CARD_PAYMENT", "eb:pa1")

    # Giugno: casi noti
    _tx(c, buddy, "2026-06-01", 2400.0, "Datore", "Stipendio", "TRANSFER", "eb:i6")
    _tx(c, buddy, "2026-06-01", -45.0, "EXAMPLE GYM", "Abbonamento",
        "CARD_PAYMENT", "eb:pa2")                      # duplicato cross-mese
    _tx(c, buddy, "2026-06-05", -13.0, "EXAMPLE STREAMING", "Abbonamento",
        "SUBSCRIPTION", "eb:nf1")
    _tx(c, buddy, "2026-06-07", -13.0, "EXAMPLE STREAMING", "Abbonamento",
        "SUBSCRIPTION", "eb:nf2")                      # duplicato entro 3 giorni
    _tx(c, buddy, "2026-06-08", -350.0, "Supermercato Big", "Spesa",
        "ALIMENTARI", "eb:al6")                        # NON outlier (== media)
    _tx(c, buddy, "2026-06-10", -700.0, "Ristorante Grande", "Cena di gala",
        "RISTORANTI", "eb:ri6")                        # outlier (media 120, σ 7.07)
    _tx(c, buddy, "2026-06-12", -280.0, "EXAMPLE FURNITURE", "Sedia",
        "CARD_PAYMENT", "eb:mo6")                      # merchant nuovo ≥ 100
    _tx(c, buddy, "2026-06-15", -12.0, None, "IMPOSTA BOLLO", "FEE", "eb:fe6")
    _tx(c, buddy, "2026-06-16", -4.20, None, "COMMISSIONE BONIFICO ISTANTANEO",
        "FEE", "eb:fn6")                               # fee mai vista prima
    _tx(c, buddy, "2026-06-18", -35.0, "BAR NUOVO", "Caffe'",
        "CARD_PAYMENT", "eb:ba6")                      # nuovo ma < 100: NON flaggato

    # Saldi: fine maggio e fine giugno
    _saldo(c, buddy, "2026-05-31", 1100.0)
    _saldo(c, buddy, "2026-06-30", 1250.0)

    # Benchmark: indici MSCI net return, livelli GIA' in EUR
    for sym, ccy, mag, giu in (("MSCI_ACWI_NR_EUR", "EUR", 100.0, 106.0),
                               ("MSCI_USA_NR_EUR", "EUR", 4000.0, 4120.0)):
        c.execute(
            "INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
            "VALUES (?, '2026-05-29', ?, ?, 'test')", (sym, mag, ccy))
        c.execute(
            "INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
            "VALUES (?, '2026-06-30', ?, ?, 'test')", (sym, giu, ccy))
    c.execute(
        "INSERT INTO fx_rates (currency, date, rate_to_eur) "
        "VALUES ('USD', '2026-05-01', 1.25)")

    c.commit()
    return c


def _fp_storico(conn=None):
    conn = conn or _conn_storico()
    return costruisci_fact_pack(
        conn, "2026-06", adesso=ADESSO, copertura_bancaria_piena_da="2026-01",
    )


def _per_tipo(fp, tipo):
    return [a for a in fp["anomalie"] if a["tipo"] == tipo]


# ---------------------------------------------------------------------------
# Helper puri (mese, CLI default, classificazione MC)
# ---------------------------------------------------------------------------

def test_mese_precedente():
    assert _mese_precedente(date(2026, 7, 12)) == "2026-06"
    assert _mese_precedente(date(2026, 1, 3)) == "2025-12"


def test_bounds():
    assert _bounds("2026-06") == (date(2026, 6, 1), date(2026, 6, 30))
    assert _bounds("2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
    assert _bounds("2028-02") == (date(2028, 2, 1), date(2028, 2, 29))  # bisestile


@pytest.mark.parametrize("mese", ["2026-13", "giugno", "26-06", "2026-00", "2026/06"])
def test_mese_non_valido(mese):
    with pytest.raises(ValueError):
        costruisci_fact_pack(sqlite3.connect(":memory:"), mese)


def test_classifica_posizione_mc():
    assert _classifica_posizione_mc(1.05, 1.00, 1.02) == "avanti"
    assert _classifica_posizione_mc(0.99, 1.00, 1.02) == "indietro"
    assert _classifica_posizione_mc(1.01, 1.00, 1.02) == "in linea"
    assert _classifica_posizione_mc(1.00, 1.00, 1.02) == "in linea"  # bordi inclusi
    assert _classifica_posizione_mc(1.02, 1.00, 1.02) == "in linea"


# ---------------------------------------------------------------------------
# Contratto: chiavi esatte, serializzabilita', read-only
# ---------------------------------------------------------------------------

def test_contratto_chiavi_e_json():
    fp = _fp_giugno()
    assert set(fp) == {
        "meta", "patrimonio", "liquidita", "spese", "obiettivi", "salute", "anomalie",
    }
    assert set(fp["meta"]) == {
        "mese", "generato_il", "perimetro_completo", "note_perimetro",
        "manual_sources", "open_incidents",
    }
    assert set(fp["patrimonio"]) == {
        "nav_inizio_eur", "nav_fine_eur", "delta_eur", "delta_pct", "twr_mese_pct",
        "versamenti_eur", "dividendi_netti_eur", "patrimonio_totale_fine_eur",
        "benchmark",
    }
    assert set(fp["liquidita"]) == {"saldo_fine_eur", "per_banca"}
    for r in fp["liquidita"]["per_banca"]:
        assert set(r) == {"banca", "saldo_eur"}
    assert set(fp["spese"]) == {
        "entrate_eur", "uscite_eur", "netto_eur", "saving_rate_pct",
        "saving_rate_medio_pct", "per_categoria", "top_spese",
    }
    for r in fp["spese"]["per_categoria"]:
        assert set(r) == {"categoria", "eur", "media_storica_eur", "delta_pct"}
    for r in fp["spese"]["top_spese"]:
        assert set(r) == {"data", "controparte", "eur"}
    assert set(fp["obiettivi"]) == {
        "fire_target_eur", "fire_progress_pct", "fire_progress_delta_pp_mese",
        "montecarlo_posizione", "note",
    }
    assert set(fp["salute"]) == {
        "ultimo_snapshot_nav", "giorni_scoperti_fine_mese", "buchi_serie", "note",
    }
    for a in fp["anomalie"]:
        assert set(a) == {"tipo", "severita", "descrizione", "dettagli"}
    # Serializzabile cosi' com'e' (i consumatori ricevono JSON)
    json.dumps(fp, ensure_ascii=False)
    assert fp["meta"]["mese"] == "2026-06"
    assert fp["meta"]["generato_il"].startswith("2026-07-12T20:30")


def test_read_only_sul_db():
    conn = _conn_giugno()
    prima = conn.total_changes
    _fp_giugno(conn)
    assert conn.total_changes == prima


# ---------------------------------------------------------------------------
# Fixture 1: patrimonio, liquidita', spese, obiettivi, salute, note oneste
# ---------------------------------------------------------------------------

def test_patrimonio_giugno():
    p = _fp_giugno()["patrimonio"]
    assert p["nav_inizio_eur"] == pytest.approx(12000.0)
    assert p["nav_fine_eur"] == pytest.approx(12900.0)
    assert p["delta_eur"] == pytest.approx(900.0)
    assert p["delta_pct"] == pytest.approx(7.5)
    # TWR neutralizza il deposito di 600: 12900/12600 − 1 = 2,3810% → 2,38
    assert p["twr_mese_pct"] == pytest.approx(round((12900 / 12600 - 1) * 100, 2))
    assert p["versamenti_eur"] == pytest.approx(600.0)
    assert p["dividendi_netti_eur"] == pytest.approx(10.2)
    assert p["patrimonio_totale_fine_eur"] == pytest.approx(16690.0)


def test_benchmark_vuoto_con_nota():
    fp = _fp_giugno()
    assert fp["patrimonio"]["benchmark"] == []
    assert any("enchmark" in n for n in fp["meta"]["note_perimetro"])
    assert fp["meta"]["perimetro_completo"] is False


def test_liquidita_fine_mese():
    liq = _fp_giugno()["liquidita"]
    # Usa l'ultimo saldo ≤ 30/06 per conto (il saldo del 10/07 NON conta)
    assert liq["saldo_fine_eur"] == pytest.approx(3790.0)
    assert liq["per_banca"] == [
        {"banca": "Example Bank", "saldo_eur": 3550.0},
        {"banca": "Demo Bank", "saldo_eur": 240.0},
    ]


def test_spese_giugno():
    s = _fp_giugno()["spese"]
    assert s["entrate_eur"] == pytest.approx(2750.0)   # 2600 + 150 contante
    assert s["uscite_eur"] == pytest.approx(415.0)     # invested/interni esclusi
    assert s["netto_eur"] == pytest.approx(2335.0)
    assert s["saving_rate_pct"] == pytest.approx(84.91)   # 2335 / 2750
    # media storica su apr+mag (marzo escluso: copertura parziale):
    # (5200 − 967) / 5200 = 81,40%
    assert s["saving_rate_medio_pct"] == pytest.approx(81.40)
    # storia piena di 2 mesi < 3 → medie di categoria null
    assert s["per_categoria"] == [
        {"categoria": "CARD_PAYMENT", "eur": 415.0,
         "media_storica_eur": None, "delta_pct": None},
    ]
    assert s["top_spese"] == [
        {"data": "2026-06-06", "controparte": "Supermercato", "eur": 415.0},
    ]


def test_note_perimetro_oneste():
    note = _fp_giugno()["meta"]["note_perimetro"]
    assert any("2026-03" in n for n in note)           # mese a copertura parziale
    assert any("3 mesi" in n or "storia" in n.lower() for n in note)  # storia corta
    assert any("USD" in n for n in note)               # movimento senza EUR escluso
    assert any("Monte Carlo" in n for n in note)       # posizione MC non calcolabile


def test_obiettivi_giugno():
    o = _fp_giugno()["obiettivi"]
    assert o["fire_target_eur"] == pytest.approx(138200.0)  # (415+507+460)/3×12×25
    assert o["fire_progress_pct"] == pytest.approx(round(16690 / 138200 * 100, 2))
    assert o["fire_progress_delta_pp_mese"] == pytest.approx(
        round((16690 - 15480) / 138200 * 100, 2))
    # 3 soli rendimenti giornalieri < 20 → posizione MC onestamente null
    assert o["montecarlo_posizione"] is None
    assert o["note"]  # provenienza parametri dichiarata


def test_salute_giugno():
    sal = _fp_giugno()["salute"]
    assert sal["ultimo_snapshot_nav"] == "2026-06-30"
    assert sal["giorni_scoperti_fine_mese"] == 0
    # due buchi > 5 giorni: 31/05→15/06 e 15/06→30/06
    assert len(sal["buchi_serie"]) == 2


def test_nessuna_anomalia_su_giugno_pulito():
    assert _fp_giugno()["anomalie"] == []


# ---------------------------------------------------------------------------
# Fixture 2: una anomalia per regola + benchmark + Monte Carlo
# ---------------------------------------------------------------------------

def test_anomalia_categoria_outlier():
    fp = _fp_storico()
    out = _per_tipo(fp, "categoria_outlier")
    assert len(out) == 1                       # SOLO Ristoranti (storia ≥ 3 mesi)
    a = out[0]
    assert a["severita"] == "attenzione"
    assert a["dettagli"]["categoria"] == "RISTORANTI"
    assert a["dettagli"]["media_storica_eur"] == pytest.approx(120.0)
    assert a["dettagli"]["eur"] == pytest.approx(700.0)
    assert "RISTORANTI" in a["descrizione"] and "700" in a["descrizione"]


def test_anomalia_duplicati():
    fp = _fp_storico()
    dup = _per_tipo(fp, "duplicato")
    assert len(dup) == 2
    controparti = {a["dettagli"]["controparte"] for a in dup}
    assert controparti == {"EXAMPLE STREAMING", "EXAMPLE GYM"}   # anche a cavallo del mese
    for a in dup:
        assert a["severita"] == "attenzione"
        assert a["descrizione"]


def test_anomalia_fee_nuova():
    fp = _fp_storico()
    fee = _per_tipo(fp, "fee_nuova")
    assert len(fee) == 1                       # IMPOSTA BOLLO gia' vista: non flaggata
    a = fee[0]
    assert a["severita"] == "attenzione"
    assert "COMMISSIONE BONIFICO ISTANTANEO" in a["descrizione"]
    assert a["dettagli"]["eur"] == pytest.approx(4.20)


def test_anomalia_merchant_nuovo():
    fp = _fp_storico()
    mer = _per_tipo(fp, "merchant_nuovo")
    assert len(mer) == 1                       # BAR NUOVO (35 < 100) e EXAMPLE STREAMING esclusi
    a = mer[0]
    assert a["severita"] == "info"
    assert a["dettagli"]["controparte"] == "EXAMPLE FURNITURE"
    assert a["dettagli"]["eur"] == pytest.approx(280.0)


def test_anomalia_dati_stantii():
    fp = _fp_storico()
    sta = _per_tipo(fp, "dati_stantii")
    assert len(sta) == 1
    assert sta[0]["severita"] == "attenzione"
    assert "2026-06-20" in sta[0]["descrizione"]
    assert fp["salute"]["giorni_scoperti_fine_mese"] == 10
    assert fp["meta"]["perimetro_completo"] is False


def test_descrizioni_autosufficienti_e_severita():
    fp = _fp_storico()
    assert len(fp["anomalie"]) == 6            # 1 outlier + 2 dup + 1 fee + 1 merchant + 1 stantii
    for a in fp["anomalie"]:
        assert a["tipo"] in {"categoria_outlier", "duplicato", "fee_nuova",
                             "merchant_nuovo", "dati_stantii"}
        assert a["severita"] in {"info", "attenzione"}
        assert len(a["descrizione"]) > 20      # frase leggibile, non un codice
        assert isinstance(a["dettagli"], dict)


def test_benchmark_con_prezzi():
    fp = _fp_storico()
    twr = fp["patrimonio"]["twr_mese_pct"]
    assert twr == pytest.approx(round((11792 / 11552 - 1) * 100, 2))  # 2,08
    bench = fp["patrimonio"]["benchmark"]
    assert [b["simbolo"] for b in bench] == ["MSCI_ACWI_NR_EUR", "MSCI_USA_NR_EUR"]
    vwce, sp = bench
    assert vwce["rendimento_mese_pct"] == pytest.approx(6.0)   # 100 → 106
    assert sp["rendimento_mese_pct"] == pytest.approx(3.0)     # 4000 → 4120 in EUR
    # delta = benchmark − portafoglio (positivo: il benchmark ha reso di piu')
    assert vwce["delta_vs_portafoglio_pp"] == pytest.approx(3.92)
    assert sp["delta_vs_portafoglio_pp"] == pytest.approx(0.92)


def test_montecarlo_posizione_deterministica():
    conn = _conn_storico()
    fp1 = costruisci_fact_pack(conn, "2026-06", adesso=ADESSO,
                               copertura_bancaria_piena_da="2026-01")
    fp2 = costruisci_fact_pack(conn, "2026-06", adesso=ADESSO,
                               copertura_bancaria_piena_da="2026-01")
    pos = fp1["obiettivi"]["montecarlo_posizione"]
    assert pos in {"in linea", "avanti", "indietro"}
    assert fp2["obiettivi"]["montecarlo_posizione"] == pos     # seed fisso
    assert "Monte Carlo" in fp1["obiettivi"]["note"]


def test_spese_e_fire_storico():
    fp = _fp_storico()
    s = fp["spese"]
    assert s["uscite_eur"] == pytest.approx(1452.20)
    assert len(s["top_spese"]) == 5            # cap a 5, ordinate per importo
    assert s["top_spese"][0]["eur"] == pytest.approx(700.0)
    o = fp["obiettivi"]
    # burn = media uscite giu/mag/apr: giu 1452.20, mag 510 (350+115+45 palestra),
    # apr 475 (350+125) → ×12×25
    assert o["fire_target_eur"] == pytest.approx(
        round((1452.20 + 510.0 + 475.0) / 3 * 12 * 25, 2))
    # patrimonio: fine 11792+1250, inizio 11552+1100, stesso numero FIRE
    attesa = round((13042 - 12652) / ((1452.20 + 510.0 + 475.0) / 3 * 12 * 25) * 100, 2)
    assert o["fire_progress_delta_pp_mese"] == pytest.approx(attesa)


# ---------------------------------------------------------------------------
# costante di copertura condivisa, nota compatta, soglia fee
# ---------------------------------------------------------------------------

def test_copertura_default_dalla_costante_condivisa():
    """Il default del modulo deriva dall'impostazione CONDIVISA."""
    from analytics.bank_movements import coverage_start_month

    assert coverage_start_month() == "2022-05"


def test_nota_mesi_esclusi_compatta():
    """Con molti mesi pre-copertura la nota NON li elenca uno a uno."""
    c = _base_conn()
    buddy = _acc(c, "enablebanking", "EB-BUDDY", "Example Bank", "bank")
    for i, ym in enumerate(("2021-11", "2021-12", "2022-01", "2022-02", "2022-03")):
        _tx(c, buddy, f"{ym}-10", -35.0, "Bar", "Caffe'", "CARD_PAYMENT", f"eb:pre{i}")
    _tx(c, buddy, "2022-05-10", -35.0, "Bar", "Caffe'", "CARD_PAYMENT", "eb:post")
    c.commit()

    fp = costruisci_fact_pack(c, "2022-05", adesso=ADESSO)
    note = fp["meta"]["note_perimetro"]
    nota = next(n for n in note if "copertura bancaria parziale" in n)
    assert "da 2021-11 a 2022-03 (5 mesi)" in nota
    assert "2021-12, " not in nota      # niente elenco mese-per-mese


def test_nota_mesi_esclusi_pochi_resta_esplicita():
    """Con pochi mesi esclusi l'elenco puntuale resta (fixture 1: '2026-03')."""
    note = _fp_giugno()["meta"]["note_perimetro"]
    nota = next(n for n in note if "copertura bancaria parziale" in n)
    assert "2026-03" in nota


def test_fee_nuova_sotto_soglia_non_flaggata():
    """Una micro-commissione (< 1 €) mai vista NON genera fee_nuova; la soglia
    e' dichiarata (SOGLIA_FEE_NUOVA_EUR) e sovrascrivibile."""
    from analytics.monthly_report import SOGLIA_FEE_NUOVA_EUR

    assert SOGLIA_FEE_NUOVA_EUR == 1.0

    c = _conn_storico()
    buddy_id = c.execute(
        "SELECT id FROM accounts WHERE name = 'EB-BUDDY'"
    ).fetchone()[0]
    _tx(c, buddy_id, "2026-06-17", -0.03, None, "COMMISSIONE MICRO SDD",
        "FEE", "eb:fmicro")
    c.commit()

    fp = costruisci_fact_pack(
        c, "2026-06", adesso=ADESSO, copertura_bancaria_piena_da="2026-01",
    )
    fee = _per_tipo(fp, "fee_nuova")
    assert len(fee) == 1                        # solo la 4,20 € sopra soglia
    assert "COMMISSIONE MICRO SDD" not in json.dumps(fee)

    # Con soglia azzerata la micro-fee torna visibile (parametro dichiarato).
    fp0 = costruisci_fact_pack(
        c, "2026-06", adesso=ADESSO, copertura_bancaria_piena_da="2026-01",
        soglia_fee_nuova_eur=0.0,
    )
    assert len(_per_tipo(fp0, "fee_nuova")) == 2


def test_fee_nuova_sopra_soglia_resta_flaggata():
    """La commissione da 4,20 € (>= 1 €) resta flaggata (fixture 2)."""
    fee = _per_tipo(_fp_storico(), "fee_nuova")
    assert len(fee) == 1
    assert fee[0]["dettagli"]["eur"] == pytest.approx(4.20)


# ---------------------------------------------------------------------------
# DB vuoto: degrado onesto, nessun crash
# ---------------------------------------------------------------------------

def test_db_vuoto_degrado_onesto():
    fp = costruisci_fact_pack(_base_conn(), "2026-06", adesso=ADESSO)
    assert fp["patrimonio"] is None
    assert fp["liquidita"] is None
    assert fp["spese"] is None
    o = fp["obiettivi"]
    assert o["fire_target_eur"] is None
    assert o["fire_progress_pct"] is None
    assert o["montecarlo_posizione"] is None
    assert fp["salute"]["ultimo_snapshot_nav"] is None
    assert fp["meta"]["perimetro_completo"] is False
    assert fp["meta"]["note_perimetro"]        # i limiti sono dichiarati
    # niente NAV per tutto il mese = dati stantii (l'email deve dirlo)
    sta = _per_tipo(fp, "dati_stantii")
    assert len(sta) == 1
    json.dumps(fp, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Guardiano: fonti manuali e incidenti aperti nel meta (tabelle migrazione 014)
# ---------------------------------------------------------------------------

SCHEMA_MONITOR = (
    Path(__file__).resolve().parents[2] / "core" / "tests" / "schema_monitor_sqlite.sql"
)


@pytest.fixture()
def guardiano_env(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    monkeypatch.setenv("APP_LANGUAGE", "en")
    monkeypatch.setenv("PROVIDER_ALPIANCSV_ENABLED", "true")
    for altro in ("REVOLUTCSV", "BUDDYBANKPDF"):
        monkeypatch.setenv(f"PROVIDER_{altro}_ENABLED", "false")


def _conn_con_monitor() -> sqlite3.Connection:
    c = _conn_giugno()
    c.executescript(SCHEMA_MONITOR.read_text(encoding="utf-8"))
    return c


def test_fact_pack_has_manual_sources_and_incidents(guardiano_env):
    c = _conn_con_monitor()
    _acc(c, "alpiancsv", "ALP-TEST", "Alpian Test Bank", "bank")
    c.execute(
        "INSERT INTO manual_uploads (provider_id, received_at, origin, status, last_movement) "
        "VALUES ('alpiancsv', '2026-06-29T10:00:00+00:00', 'upload', 'accepted', '2026-06-28')"
    )
    c.execute(
        "INSERT INTO incidents (key, title, detail, fix_steps, opened_at, last_seen_at) "
        "VALUES ('ingest:ibkr', 'IBKR is failing', 'token expired', 'step one', "
        "'2026-07-10T08:00:00+00:00', '2026-07-12T08:00:00+00:00')"
    )
    fp = _fp_giugno(c)
    [src] = fp["meta"]["manual_sources"]
    assert src["provider_id"] == "alpiancsv"
    assert src["complete"] is False
    assert src["last_upload"].startswith("2026-06-29T10:00")
    assert src["last_movement"] == "2026-06-28"
    assert src["banks"] == ["Alpian Test Bank"]
    [inc] = fp["meta"]["open_incidents"]
    assert inc["key"] == "ingest:ibkr" and inc["fix_steps"] == "step one"
    assert inc["opened_at"].startswith("2026-07-10")
    json.dumps(fp, ensure_ascii=False)


def test_fact_pack_without_monitor_tables_unchanged(guardiano_env):
    fp = _fp_giugno()
    assert fp["meta"]["manual_sources"] is None
    assert fp["meta"]["open_incidents"] == []


def test_monitor_stale_becomes_incident(guardiano_env):
    c = _conn_con_monitor()
    c.execute("INSERT INTO monitor_heartbeat (id, last_run_at) VALUES (1, '2026-07-10T20:00:00+00:00')")
    fp = _fp_giugno(c)
    [inc] = fp["meta"]["open_incidents"]
    assert inc["key"] == "monitor:stale"
    assert "monitor" in inc["fix_steps"]
    assert inc["opened_at"].startswith("2026-07-10T20:00")


def test_recent_monitor_run_is_not_an_incident(guardiano_env):
    c = _conn_con_monitor()
    c.execute("INSERT INTO monitor_heartbeat (id, last_run_at) VALUES (1, '2026-07-12T19:00:00+00:00')")
    assert _fp_giugno(c)["meta"]["open_incidents"] == []


# --- the generated sentences follow APP_LANGUAGE ------------------------------------------

def test_sentences_follow_app_language(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    fp = _fp_giugno()
    notes = fp["meta"]["note_perimetro"]
    assert any("partial bank coverage" in n and "2026-03" in n for n in notes), notes
    assert not any("copertura" in n for n in notes)
    assert "Net worth = IBKR NAV" in fp["obiettivi"]["note"]
    assert fp["salute"]["note"] and all(n.startswith("Balance ") for n in fp["salute"]["note"])
    anomalies = _fp_storico()["anomalie"]
    assert anomalies and not any("Uscite" in a["descrizione"] for a in anomalies)
    assert any("Spending out of scale" in a["descrizione"] for a in anomalies)


def test_italian_wording_is_unchanged(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "it")
    notes = _fp_giugno()["meta"]["note_perimetro"]
    assert any(n.startswith("Mesi con copertura bancaria parziale esclusi") for n in notes)


def test_fact_pack_catalogs_are_complete_in_both_languages():
    from core import i18n
    from analytics import monthly_report

    monthly_report._t("factpack.unknown_label")          # registers the catalog
    assert i18n.catalog_problems() == []
    for lang in ("en", "it"):
        assert i18n.t("factpack.note.one_snapshot", lang, month="2026-06") != \
            "factpack.note.one_snapshot"
