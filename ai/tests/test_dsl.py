# Test del DSL "interroga" (ai/dsl.py): validazione, compilazione, esecuzione.
# Regole ferme: nessun motore LLM qui (solo strutture dati e SQLite); numeri noti.
from __future__ import annotations

from analytics.categorie import COLONNE_CATEGORIA
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from ai import dsl
from ai.dsl import ErroreRouting, valida_intento

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)


# --- validazione: forma minima e default -----------------------------------

def test_valida_intento_riempie_i_default():
    v = valida_intento({})
    assert v["perimetro"] == "tutto"
    assert v["segno"] == "tutto"
    assert v["periodo"] == {"da": None, "a": None}
    assert v["filtri"] == []
    assert v["aggregazione"] is None
    assert v["ordina"] == {"campo": "data", "verso": "desc"}  # default modo righe
    assert v["limite"] == 20


def test_valida_intento_normalizza_le_date():
    v = valida_intento({"periodo": {"da": "2026-01-01", "a": "2026-07-15"}})
    assert v["periodo"]["da"] == date(2026, 1, 1)
    assert v["periodo"]["a"] == date(2026, 7, 15)


def test_valida_intento_default_ordine_modo_aggregato():
    v = valida_intento({"aggregazione": {"metrica": "somma", "per": "categoria"}})
    assert v["ordina"] == {"campo": "valore", "verso": "desc"}


# --- validazione: rifiuti puliti (fuori whitelist = ErroreRouting) ------

def test_valida_intento_campo_filtro_ignoto():
    with pytest.raises(ErroreRouting, match="campo di filtro sconosciuto"):
        valida_intento({"filtri": [{"campo": "iban", "op": "=", "valore": "x"}]})


def test_valida_intento_operatore_ignoto():
    with pytest.raises(ErroreRouting, match="operatore"):
        valida_intento({"filtri": [{"campo": "valuta", "op": "~", "valore": "EUR"}]})


def test_valida_intento_in_richiede_lista():
    with pytest.raises(ErroreRouting, match="lista"):
        valida_intento({"filtri": [{"campo": "valuta", "op": "in", "valore": "EUR"}]})


def test_valida_intento_periodo_invertito():
    with pytest.raises(ErroreRouting, match="invertito"):
        valida_intento({"periodo": {"da": "2026-06-01", "a": "2026-05-01"}})


def test_valida_intento_limite_fuori_dominio():
    with pytest.raises(ErroreRouting, match="limite"):
        valida_intento({"limite": 0})
    with pytest.raises(ErroreRouting, match="limite"):
        valida_intento({"limite": 500})


def test_valida_intento_per_non_raggruppabile():
    with pytest.raises(ErroreRouting, match="raggruppabile"):
        valida_intento({"aggregazione": {"metrica": "somma", "per": "importo"}})


def test_valida_intento_ordine_modo_righe_solo_colonne_note():
    with pytest.raises(ErroreRouting, match="ordinamento"):
        valida_intento({"ordina": {"campo": "iban", "verso": "asc"}})


def test_valida_intento_ordine_modo_aggregato_valore_o_per():
    ok = valida_intento({
        "aggregazione": {"metrica": "somma", "per": "categoria"},
        "ordina": {"campo": "categoria", "verso": "asc"},
    })
    assert ok["ordina"]["campo"] == "categoria"
    with pytest.raises(ErroreRouting, match="ordinamento"):
        valida_intento({
            "aggregazione": {"metrica": "somma", "per": "categoria"},
            "ordina": {"campo": "controparte", "verso": "asc"},
        })


def test_valida_intento_chiave_sconosciuta():
    with pytest.raises(ErroreRouting, match="sconosciut"):
        valida_intento({"tabella": "positions"})


# --- compilazione: intento → (sql, params). Dialetto SQLite per i test. -----

def _compila(intento_grezzo, ha_ai=False):
    # ha_ai=True: DB migrato (011) con tutte le fonti di categoria
    colonne = COLONNE_CATEGORIA if ha_ai else ()
    return dsl.compila_sql(valida_intento(intento_grezzo), e_sqlite=True, colonne_cat=colonne)


def test_compila_superlativo_spesa_piu_grande():
    # «la spesa più grande»: uscite, ordinate per magnitudine desc, 1 riga.
    c = _compila({
        "segno": "uscite",
        "ordina": {"campo": "importo_assoluto", "verso": "desc"},
        "limite": 1,
    })
    assert c["modo"] == "righe"
    assert "t.amount < 0" in c["sql"]
    assert "ORDER BY ABS(t.amount_base) desc" in c["sql"]
    assert "t.amount_base IS NOT NULL" in c["sql"]  # ordina su EUR → esclude i NULL
    assert c["sql"].rstrip().endswith("LIMIT 1")
    assert c["params"] == []
    assert c["esclusi_sql"] is not None  # conteggio dei NULL a parte


def test_compila_perimetro_banca_fa_join():
    c = _compila({"perimetro": "banca"})
    assert "JOIN accounts a ON a.id = t.account_id" in c["sql"]
    assert "a.source IN ('enablebanking', 'alpiancsv')" in c["sql"]


def test_compila_perimetro_tutto_senza_join():
    c = _compila({"perimetro": "tutto"})
    assert "JOIN accounts" not in c["sql"]


def test_compila_filtro_contiene_parametrizzato():
    # Un tentativo di injection nel valore finisce nei PARAMS, mai nel testo SQL.
    veleno = "x'; DROP TABLE transactions; --"
    c = _compila({"filtri": [{"campo": "controparte", "op": "contiene", "valore": veleno}]})
    assert "t.counterparty LIKE ?" in c["sql"]
    assert c["params"] == [f"%{veleno}%"]
    assert "DROP TABLE" not in c["sql"]


def test_compila_filtro_in_parametrizzato():
    c = _compila({"filtri": [{"campo": "valuta", "op": "in", "valore": ["EUR", "USD"]}]})
    assert "t.currency IN (?, ?)" in c["sql"]
    assert c["params"] == ["EUR", "USD"]


def test_compila_filtro_data_inline():
    c = _compila({"filtri": [{"campo": "data", "op": ">=", "valore": "2026-01-01"}]})
    assert "t.date >= '2026-01-01'" in c["sql"]  # data inline (sicura), non param
    assert c["params"] == []


def test_compila_aggregato_somma_per_categoria():
    c = _compila({
        "perimetro": "banca", "segno": "uscite",
        "aggregazione": {"metrica": "somma", "per": "categoria"},
    })
    assert c["modo"] == "aggregato"
    assert "SUM(-t.amount_base) AS valore" in c["sql"]
    assert "GROUP BY t.category" in c["sql"]
    assert "ORDER BY valore desc" in c["sql"]
    assert "t.amount_base IS NOT NULL" in c["sql"]


def test_compila_categoria_usa_category_ai_se_presente():
    c = _compila({"aggregazione": {"metrica": "somma", "per": "categoria"}}, ha_ai=True)
    # categoria effettiva : manuale > regola > ai, poi la tecnica
    assert ("COALESCE(NULLIF(t.category_manual, ''), NULLIF(t.category_rule, ''), "
            "NULLIF(t.category_ai, ''), t.category)") in c["sql"]


# --- esecuzione su SQLite: i numeri vengono SOLO dal DB ---------------------

@pytest.fixture()
def conn():
    """SQLite seedato per il DSL (numeri noti verificati a mano).
    Uscite bancarie (source=enablebanking):
      -50 ESSELUNGA (05-03), -30 ESSELUNGA (05-10), -20 TRENITALIA (05-12),
      -10 USD AMAZON (05-20, amount_base NULL → escluso da EUR).
    Entrata bancaria: +1500 DATORE (05-15).
    Broker (source=ibkr): -200 IBKR (05-18)  ← la vera uscita più grande.
    Fuori maggio: -99 ESSELUNGA (04-20)."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute("INSERT INTO accounts (source, name, type, currency) VALUES ('enablebanking','B','bank','EUR')")
    eb = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    c.execute("INSERT INTO accounts (source, name, type, currency) VALUES ('ibkr','U','broker','EUR')")
    ib = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    righe = [
        (eb, "2026-05-03", -50.0, "EUR", -50.0, "ESSELUNGA", "spesa", "GROCERIES", "R1"),
        (eb, "2026-05-10", -30.0, "EUR", -30.0, "ESSELUNGA", "spesa", "GROCERIES", "R2"),
        (eb, "2026-05-12", -20.0, "EUR", -20.0, "TRENITALIA", "treno", "TRANSPORT", "R3"),
        (eb, "2026-05-15", 1500.0, "EUR", 1500.0, "DATORE", "stipendio", "TRANSFER", "R4"),
        (eb, "2026-05-20", -10.0, "USD", None, "AMAZON", "usd", "SHOPPING", "R5"),
        (ib, "2026-05-18", -200.0, "EUR", -200.0, "IBKR", "prelievo", "withdrawal", "R6"),
        (eb, "2026-04-20", -99.0, "EUR", -99.0, "ESSELUNGA", "aprile", "GROCERIES", "R7"),
    ]
    for acc, d, amt, ccy, base, cp, desc, cat, ref in righe:
        c.execute(
            "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
            "fx_rate, counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, ?, ?, 1.0, ?, ?, ?, ?)",
            (acc, d, amt, ccy, base, cp, desc, cat, ref),
        )
    c.commit()
    yield c
    c.close()


def test_interroga_spesa_piu_grande_di_tutte(conn):
    # Il fix del bug: su TUTTE le fonti, la uscita più grande è IBKR -200,
    # non la più recente. (Vecchio movimenti(date desc) la mancava.)
    ris = dsl.interroga(conn, valida_intento({
        "segno": "uscite",
        "ordina": {"campo": "importo_assoluto", "verso": "desc"},
        "limite": 1,
    }))
    assert ris["modo"] == "righe"
    assert len(ris["movimenti"]) == 1
    assert ris["movimenti"][0]["controparte"] == "IBKR"
    assert ris["movimenti"][0]["importo"] == pytest.approx(-200.0)  # segno onesto
    assert "SELECT" in ris["sql"]


def test_interroga_spesa_piu_grande_solo_banca(conn):
    # Perimetro banca esclude IBKR -200: la max BANCARIA (senza filtro periodo)
    # è ESSELUNGA -99 (aprile), non le uscite di maggio.
    ris = dsl.interroga(conn, valida_intento({
        "perimetro": "banca", "segno": "uscite",
        "ordina": {"campo": "importo_assoluto", "verso": "desc"}, "limite": 1,
    }))
    assert ris["movimenti"][0]["controparte"] == "ESSELUNGA"
    assert ris["movimenti"][0]["importo"] == pytest.approx(-99.0)


def test_interroga_esclude_e_conta_i_null_eur(conn):
    # Ordinando per EUR, la riga USD senza amount_base è esclusa e contata.
    ris = dsl.interroga(conn, valida_intento({
        "perimetro": "banca", "segno": "uscite",
        "ordina": {"campo": "importo_assoluto", "verso": "desc"}, "limite": 50,
    }))
    controparti = [m["controparte"] for m in ris["movimenti"]]
    assert "AMAZON" not in controparti
    assert ris["esclusi_senza_eur"] == 1


def test_interroga_aggregato_somma_per_categoria_banca_maggio(conn):
    ris = dsl.interroga(conn, valida_intento({
        "perimetro": "banca", "segno": "uscite",
        "periodo": {"da": "2026-05-01", "a": "2026-05-31"},
        "aggregazione": {"metrica": "somma", "per": "categoria"},
    }))
    assert ris["modo"] == "aggregato"
    gruppi = {g["chiave"]: g["valore"] for g in ris["gruppi"]}
    assert gruppi["GROCERIES"] == pytest.approx(80.0)   # 50 + 30
    assert gruppi["TRANSPORT"] == pytest.approx(20.0)
    assert "SHOPPING" not in gruppi                     # USD NULL escluso
    assert ris["totale"] == pytest.approx(100.0)
    assert ris["esclusi_senza_eur"] == 1


def test_espr_campo_fuori_whitelist_errore_pulito():
    # Difesa in profondità: campo non mappato → ErroreRouting, non KeyError nudo.
    with pytest.raises(ErroreRouting):
        dsl._espr_campo("iban")


def test_interroga_aggregato_categoria_nulla_etichettata(conn):
    # Una uscita senza categoria non deve diventare un gruppo con chiave None.
    conn.execute("INSERT INTO accounts (source, name, type, currency) VALUES ('enablebanking','C','bank','EUR')")
    acc = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, fx_rate, "
        "counterparty, description, category, raw_ref) "
        "VALUES (?, '2026-05-05', -12.0, 'EUR', -12.0, 1.0, 'X', 'y', NULL, 'RN')",
        (acc,),
    )
    conn.commit()
    ris = dsl.interroga(conn, valida_intento({
        "perimetro": "banca", "segno": "uscite",
        "periodo": {"da": "2026-05-01", "a": "2026-05-31"},
        "aggregazione": {"metrica": "somma", "per": "categoria"},
    }))
    chiavi = {g["chiave"] for g in ris["gruppi"]}
    assert None not in chiavi
    assert "(non specificato)" in chiavi


def test_interroga_categoria_ai_a_runtime(conn):
    conn.execute("ALTER TABLE transactions ADD COLUMN category_ai TEXT")
    conn.execute("UPDATE transactions SET category_ai = 'VIAGGI' WHERE raw_ref = 'R3'")
    conn.commit()
    ris = dsl.interroga(conn, valida_intento({
        "perimetro": "banca", "segno": "uscite",
        "periodo": {"da": "2026-05-01", "a": "2026-05-31"},
        "aggregazione": {"metrica": "somma", "per": "categoria"},
    }))
    gruppi = {g["chiave"]: g["valore"] for g in ris["gruppi"]}
    assert gruppi.get("VIAGGI") == pytest.approx(20.0)  # da category_ai


# --- filtro base_currency SEMPRE presente --------------

_INTENTI_CAMPIONE = [
    {},
    {"perimetro": "banca"},
    {"perimetro": "broker", "segno": "entrate"},
    {"segno": "uscite", "ordina": {"campo": "importo_assoluto", "verso": "desc"}, "limite": 1},
    {"ordina": {"campo": "importo_eur", "verso": "asc"}},
    {"ordina": {"campo": "data", "verso": "asc"}},
    {"filtri": [{"campo": "valuta", "op": "in", "valore": ["EUR", "CHF"]}]},
    {"filtri": [{"campo": "importo_eur", "op": "<", "valore": -10}]},
    {"aggregazione": {"metrica": "somma", "per": "categoria"}},
    {"aggregazione": {"metrica": "media", "per": "controparte"}, "segno": "uscite"},
    {"aggregazione": {"metrica": "conteggio", "per": "valuta"}},
    {"perimetro": "banca", "periodo": {"da": "2026-01-01", "a": "2026-06-30"},
     "aggregazione": {"metrica": "somma", "per": "ricorrente"}},
]


@pytest.mark.parametrize("intento", _INTENTI_CAMPIONE)
@pytest.mark.parametrize("ha_ai", [False, True])
def test_ogni_sql_compilato_filtra_la_valuta_base(intento, ha_ai):
    c = _compila(intento, ha_ai=ha_ai)
    assert "t.base_currency = 'EUR'" in c["sql"]
    if c["esclusi_sql"] is not None:
        assert "t.base_currency = 'EUR'" in c["esclusi_sql"]
    # e il conteggio di cio' che il filtro toglie esiste sempre
    assert "t.base_currency <> 'EUR'" in c["esclusi_base_sql"]


def test_riga_a_base_chf_esclusa_e_dichiarata(conn):
    """Un dividendo IBKR a base CHF (dopo il cambio di base): amount_base e' in
    FRANCHI. Sommarlo con gli euro darebbe un numero falso: escluso e contato."""
    ib = conn.execute("SELECT id FROM accounts WHERE source='ibkr'").fetchone()[0]
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, fx_rate, "
        "counterparty, description, category, raw_ref, base_currency) VALUES "
        "(?, '2026-05-25', -500.0, 'USD', -400.0, 0.8, 'X', 'base chf', 'withdrawal', 'R8', 'CHF')",
        (ib,))
    conn.commit()
    ris = dsl.interroga(conn, valida_intento({
        "segno": "uscite", "ordina": {"campo": "importo_assoluto", "verso": "desc"}, "limite": 1,
    }))
    assert ris["movimenti"][0]["controparte"] == "IBKR"     # non la riga CHF da 400
    assert ris["esclusi_base_non_eur"] == 1
    assert ris["valuta_base"] == "EUR"
    tot = dsl.interroga(conn, valida_intento({
        "perimetro": "broker", "aggregazione": {"metrica": "somma", "per": "valuta"},
    }))
    assert tot["totale"] == pytest.approx(-200.0)           # solo la riga a base EUR
    assert tot["esclusi_base_non_eur"] == 1
