# Test della categorizzazione AI delle transazioni (ai/categorize.py).
#
# Regole ferme:
# - il motore è SEMPRE un mock/spia: la suite non parla mai col mondo esterno;
# - DB = sqlite in-memory (pattern di api/tests), schema minimo con le colonne
#   della migrazione 005 (category_ai, category_ai_at);
# - Privacy verificata a test: nel prompt verso l'LLM vanno SOLO id/data/importo/
#   controparte/descrizione/categoria tecnica — mai account_id, raw_ref, IBAN.

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal

import pytest

from ai.categorize import (
    CAMPI_PROMPT,
    CATEGORIE_AI,
    DIALECT_SQLITE,
    PROMPT_SISTEMA,
    REGOLE_PRE_PASS,
    categorizza_batch,
    esegui,
    pre_pass_deterministico,
    scrivi,
    seleziona,
)

# Schema sqlite MINIMO per questi test: la sola tabella transactions, con le
# stesse colonne di db/schema.sql (incluse category_ai/category_ai_at della
# migrazione 005, assenti nello schema condiviso dei connettori).
SCHEMA_TRANSACTIONS = """
CREATE TABLE transactions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id     INTEGER,
    date           TEXT NOT NULL,
    amount         NUMERIC NOT NULL,
    currency       TEXT NOT NULL,
    amount_base    NUMERIC,
    fx_rate        NUMERIC,
    counterparty   TEXT,
    description    TEXT,
    category       TEXT,
    category_ai    TEXT,
    category_ai_at TEXT,
    is_recurring   INTEGER NOT NULL DEFAULT 0,
    raw_ref        TEXT NOT NULL UNIQUE,
    imported_at    TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


def _inserisci(conn, *, date, amount, counterparty=None, description=None,
               category=None, category_ai=None, raw_ref, amount_base=None):
    """Inserisce una transazione di test e ritorna il suo id."""
    cur = conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "counterparty, description, category, category_ai, raw_ref) "
        "VALUES (42, ?, ?, 'EUR', ?, ?, ?, ?, ?, ?)",
        (date, amount, amount_base if amount_base is not None else amount,
         counterparty, description, category, category_ai, raw_ref),
    )
    return cur.lastrowid


@pytest.fixture()
def conn():
    """SQLite in-memory con schema + seed: 2 uscite da categorizzare, 1 uscita
    già categorizzata dall'AI, 1 entrata da categorizzare."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_TRANSACTIONS)
    ids = {}
    ids["esselunga"] = _inserisci(
        c, date="2026-07-02", amount=-45.30, counterparty="ESSELUNGA ESEMPIO",
        description="PAGAMENTO APPLE PAY NFC", category="CARD_PAYMENT",
        raw_ref="eb:SEGRETO-REF-1",
    )
    ids["netflix"] = _inserisci(
        c, date="2026-07-05", amount=-12.99, counterparty="NETFLIX.COM",
        description="Netflix", category="CARD_PAYMENT",
        raw_ref="eb:SEGRETO-REF-2",
    )
    # già categorizzata dall'AI: NON deve essere riselezionata
    ids["gia_fatta"] = _inserisci(
        c, date="2026-07-03", amount=-8.00, counterparty="BAR CENTRALE",
        category="CARD_PAYMENT", category_ai="Ristoranti e bar",
        raw_ref="eb:SEGRETO-REF-3",
    )
    # entrata: esclusa col default solo_uscite=True
    ids["stipendio"] = _inserisci(
        c, date="2026-07-01", amount=2500.00, counterparty="DATORE SRL",
        description="BONIFICO A VOSTRO FAVORE", category="TRANSFER",
        raw_ref="eb:SEGRETO-REF-4",
    )
    c.commit()
    yield c, ids
    c.close()


class MotoreSpia:
    """Motore finto: cattura (sistema, messaggio) e risponde con testo pilotato."""

    def __init__(self, risposta: str) -> None:
        self.risposta = risposta
        self.chiamate: list[tuple[str, str]] = []

    def genera(self, sistema: str, messaggio: str) -> str:
        self.chiamate.append((sistema, messaggio))
        return self.risposta


# ------------------------------------------------------------------ seleziona

def test_seleziona_solo_null_e_solo_uscite(conn) -> None:
    c, ids = conn
    righe = seleziona(c, limit=100)
    presi = {r["id"] for r in righe}
    # solo le due uscite con category_ai IS NULL; né la già-fatta né l'entrata
    assert presi == {ids["esselunga"], ids["netflix"]}


def test_seleziona_ordina_per_data_desc(conn) -> None:
    c, _ = conn
    date_sel = [r["data"] for r in seleziona(c, limit=100)]
    assert date_sel == sorted(date_sel, reverse=True)


def test_seleziona_rispetta_limit(conn) -> None:
    c, _ = conn
    assert len(seleziona(c, limit=1)) == 1


def test_seleziona_includi_entrate(conn) -> None:
    c, ids = conn
    presi = {r["id"] for r in seleziona(c, limit=100, solo_uscite=False)}
    assert ids["stipendio"] in presi
    assert ids["gia_fatta"] not in presi  # già categorizzata resta fuori


def test_seleziona_espone_solo_campi_ammessi(conn) -> None:
    """Privacy: le righe portano SOLO i campi ammessi al prompt (niente account_id,
    raw_ref, valuta o altro)."""
    c, _ = conn
    for r in seleziona(c, limit=100):
        assert set(r.keys()) == set(CAMPI_PROMPT)


# ---------------------------------------------------------- categorizza_batch

def test_categorizza_batch_happy_path(conn) -> None:
    c, ids = conn
    righe = seleziona(c, limit=100)
    risposta = json.dumps([
        {"id": ids["esselunga"], "categoria": "Spesa alimentare"},
        {"id": ids["netflix"], "categoria": "Abbonamenti e digitale"},
    ])
    mappa, scartate = categorizza_batch(MotoreSpia(risposta), righe)
    assert mappa == {
        ids["esselunga"]: "Spesa alimentare",
        ids["netflix"]: "Abbonamenti e digitale",
    }
    assert scartate == 0


def test_categoria_fuori_tassonomia_scartata(conn, capsys) -> None:
    """Una categoria inventata dal modello NON finisce mai a DB."""
    c, ids = conn
    righe = seleziona(c, limit=100)
    risposta = json.dumps([
        {"id": ids["esselunga"], "categoria": "Pizza e sfizi"},   # inventata
        {"id": ids["netflix"], "categoria": "Abbonamenti e digitale"},
    ])
    mappa, scartate = categorizza_batch(MotoreSpia(risposta), righe)
    assert mappa == {ids["netflix"]: "Abbonamenti e digitale"}
    assert scartate == 1
    assert "Pizza e sfizi" in capsys.readouterr().err  # warning diagnosticabile


def test_id_sconosciuto_scartato(conn) -> None:
    """Un id non presente nel batch (allucinato) viene scartato."""
    c, ids = conn
    righe = seleziona(c, limit=100)
    risposta = json.dumps([
        {"id": 999_999, "categoria": "Altro"},                    # id alieno
        {"id": ids["esselunga"], "categoria": "Spesa alimentare"},
    ])
    mappa, scartate = categorizza_batch(MotoreSpia(risposta), righe)
    assert mappa == {ids["esselunga"]: "Spesa alimentare"}
    assert scartate == 1


def test_voce_malformata_scartata(conn) -> None:
    c, ids = conn
    righe = seleziona(c, limit=100)
    risposta = json.dumps([
        "spazzatura",                                             # non è un dict
        {"categoria": "Altro"},                                   # manca l'id
        {"id": ids["netflix"], "categoria": "Abbonamenti e digitale"},
    ])
    mappa, scartate = categorizza_batch(MotoreSpia(risposta), righe)
    assert mappa == {ids["netflix"]: "Abbonamenti e digitale"}
    assert scartate == 2


def test_risposta_non_array_errore(conn) -> None:
    """Risposta JSON valida ma non array -> errore forte (non si indovina)."""
    c, _ = conn
    righe = seleziona(c, limit=100)
    with pytest.raises(RuntimeError, match="array"):
        categorizza_batch(MotoreSpia('{"id": 1}'), righe)


def test_batch_vuoto_non_chiama_il_motore() -> None:
    spia = MotoreSpia("[]")
    mappa, scartate = categorizza_batch(spia, [])
    assert mappa == {} and scartate == 0
    assert spia.chiamate == []


def test_prompt_contiene_tassonomia_e_formato() -> None:
    """Il prompt di sistema elenca la tassonomia IDENTICA e impone l'array JSON."""
    for categoria in CATEGORIE_AI:
        assert categoria in PROMPT_SISTEMA
    assert "JSON" in PROMPT_SISTEMA
    assert "categoria" in PROMPT_SISTEMA


def test_prompt_senza_campi_vietati(conn) -> None:
    """Privacy: nel messaggio al motore NON passano raw_ref, account_id o chiavi
    diverse da quelle ammesse. Nessun dato reale."""
    c, ids = conn
    righe = seleziona(c, limit=100, solo_uscite=False)
    risposta = json.dumps([{"id": ids["esselunga"], "categoria": "Spesa alimentare"}])
    spia = MotoreSpia(risposta)
    categorizza_batch(spia, righe)

    sistema, messaggio = spia.chiamate[0]
    assert "SEGRETO-REF" not in messaggio       # raw_ref mai nel prompt
    assert "account_id" not in messaggio        # id del conto mai nel prompt
    assert "raw_ref" not in messaggio
    for voce in json.loads(messaggio):          # solo chiavi ammesse
        assert set(voce.keys()) <= set(CAMPI_PROMPT)
    assert "SEGRETO-REF" not in sistema


# --------------------------------------------------------------------- scrivi

def test_scrivi_aggiorna_e_data(conn) -> None:
    c, ids = conn
    n = scrivi(c, {ids["esselunga"]: "Spesa alimentare"}, dialect=DIALECT_SQLITE)
    assert n == 1
    row = c.execute(
        "SELECT category_ai, category_ai_at FROM transactions WHERE id = ?",
        (ids["esselunga"],),
    ).fetchone()
    assert row["category_ai"] == "Spesa alimentare"
    assert row["category_ai_at"] is not None


def test_scrivi_idempotente_secondo_run_zero(conn) -> None:
    """Rieseguire la stessa scrittura non tocca righe già categorizzate."""
    c, ids = conn
    mappa = {ids["esselunga"]: "Spesa alimentare", ids["netflix"]: "Abbonamenti e digitale"}
    assert scrivi(c, mappa, dialect=DIALECT_SQLITE) == 2
    assert scrivi(c, mappa, dialect=DIALECT_SQLITE) == 0  # guardia IS NULL


def test_scrivi_non_sovrascrive_categoria_esistente(conn) -> None:
    c, ids = conn
    n = scrivi(c, {ids["gia_fatta"]: "Altro"}, dialect=DIALECT_SQLITE)
    assert n == 0
    row = c.execute(
        "SELECT category_ai FROM transactions WHERE id = ?", (ids["gia_fatta"],)
    ).fetchone()
    assert row["category_ai"] == "Ristoranti e bar"  # valore originale intatto


# ------------------------------------------------------- pre_pass_deterministico

def test_regole_pre_pass_dentro_la_tassonomia() -> None:
    """Le categorie assegnate dal pre-pass appartengono alla tassonomia chiusa."""
    assert REGOLE_PRE_PASS["EXCHANGE"] == "Trasferimenti e giroconti"
    for categoria in REGOLE_PRE_PASS.values():
        assert categoria in CATEGORIE_AI


def test_pre_pass_separa_exchange_dal_resto(conn) -> None:
    c, ids = conn
    id_cambio = _inserisci(
        c, date="2026-07-06", amount=-1300.00, description="Exchanged to USD",
        category="EXCHANGE", raw_ref="eb:SEGRETO-REF-5",
    )
    c.commit()
    righe = seleziona(c, limit=100)
    mappa, residue = pre_pass_deterministico(righe)
    assert mappa == {id_cambio: "Trasferimenti e giroconti"}
    assert {r["id"] for r in residue} == {ids["esselunga"], ids["netflix"]}


def test_esegui_exchange_non_passa_dal_motore(conn) -> None:
    """Le righe EXCHANGE si scrivono deterministicamente e NON vanno all'LLM
    (radice: in un backfill il modello le splittava tra Commissioni
    bancarie e Trasferimenti, gonfiando le Commissioni)."""
    c, ids = conn
    id_cambio = _inserisci(
        c, date="2026-07-06", amount=-1300.00, description="Exchanged to USD",
        category="EXCHANGE", raw_ref="eb:SEGRETO-REF-5",
    )
    c.commit()
    risposta = json.dumps([
        {"id": ids["esselunga"], "categoria": "Spesa alimentare"},
        {"id": ids["netflix"], "categoria": "Abbonamenti e digitale"},
    ])
    spia = MotoreSpia(risposta)
    esito = esegui(c, spia, limit=100, batch=40, dialect=DIALECT_SQLITE)

    assert esito["deterministiche"] == 1
    assert esito["scritte"] == 3
    row = c.execute(
        "SELECT category_ai FROM transactions WHERE id = ?", (id_cambio,)
    ).fetchone()
    assert row["category_ai"] == "Trasferimenti e giroconti"
    # la riga EXCHANGE non compare in NESSUN messaggio verso il motore
    for _, messaggio in spia.chiamate:
        assert id_cambio not in {v["id"] for v in json.loads(messaggio)}


def test_esegui_solo_exchange_zero_chiamate_motore(conn) -> None:
    """Se restano SOLO righe deterministiche, il motore non viene mai chiamato."""
    c, _ = conn
    c.execute("UPDATE transactions SET category_ai = 'Altro'")  # azzera il seed
    id_cambio = _inserisci(
        c, date="2026-07-06", amount=-0.48, description="Exchanged to EUR",
        category="EXCHANGE", raw_ref="eb:SEGRETO-REF-6",
    )
    c.commit()
    spia = MotoreSpia("[]")
    esito = esegui(c, spia, limit=100, batch=40, dialect=DIALECT_SQLITE)
    assert spia.chiamate == []
    assert esito["deterministiche"] == 1 and esito["scritte"] == 1
    row = c.execute(
        "SELECT category_ai FROM transactions WHERE id = ?", (id_cambio,)
    ).fetchone()
    assert row["category_ai"] == "Trasferimenti e giroconti"


def test_esegui_dry_run_include_le_deterministiche(conn, capsys) -> None:
    """In dry-run le righe del pre-pass compaiono nella mappa stampata ma il DB
    resta intatto (stessa semantica delle righe LLM)."""
    c, _ = conn
    c.execute("UPDATE transactions SET category_ai = 'Altro'")
    id_cambio = _inserisci(
        c, date="2026-07-06", amount=-0.48, description="Exchanged to EUR",
        category="EXCHANGE", raw_ref="eb:SEGRETO-REF-6",
    )
    c.commit()
    esito = esegui(c, MotoreSpia("[]"), limit=100, batch=40,
                   dry_run=True, dialect=DIALECT_SQLITE)
    assert esito["scritte"] == 0 and esito["deterministiche"] == 1
    assert "Trasferimenti e giroconti" in capsys.readouterr().out
    row = c.execute(
        "SELECT category_ai FROM transactions WHERE id = ?", (id_cambio,)
    ).fetchone()
    assert row["category_ai"] is None


# --------------------------------------------------------------------- esegui

def test_esegui_scrive_a_batch(conn) -> None:
    c, ids = conn
    risposta = json.dumps([
        {"id": ids["esselunga"], "categoria": "Spesa alimentare"},
        {"id": ids["netflix"], "categoria": "Abbonamenti e digitale"},
    ])
    esito = esegui(c, MotoreSpia(risposta), limit=100, batch=40,
                   dialect=DIALECT_SQLITE)
    assert esito["scritte"] == 2 and esito["scartate"] == 0
    rimaste = c.execute(
        "SELECT COUNT(*) FROM transactions WHERE category_ai IS NULL AND amount < 0"
    ).fetchone()[0]
    assert rimaste == 0


def test_esegui_dry_run_non_scrive(conn, capsys) -> None:
    c, ids = conn
    # limit=1 + ordinamento data desc -> la riga selezionata è netflix (07-05)
    risposta = json.dumps([{"id": ids["netflix"], "categoria": "Abbonamenti e digitale"}])
    esito = esegui(c, MotoreSpia(risposta), limit=1, batch=40,
                   dry_run=True, dialect=DIALECT_SQLITE)
    assert esito["scritte"] == 0
    # la mappa viene stampata (ispezionabile), ma il DB resta intatto
    assert "Abbonamenti e digitale" in capsys.readouterr().out
    non_scritte = c.execute(
        "SELECT COUNT(*) FROM transactions WHERE category_ai IS NOT NULL"
    ).fetchone()[0]
    assert non_scritte == 1  # solo la riga seedata come già categorizzata


def test_esegui_nulla_da_fare(conn) -> None:
    c, _ = conn
    c.execute("UPDATE transactions SET category_ai = 'Altro'")
    c.commit()
    spia = MotoreSpia("[]")
    esito = esegui(c, spia, limit=100, batch=40, dialect=DIALECT_SQLITE)
    assert esito["selezionate"] == 0 and esito["scritte"] == 0
    assert spia.chiamate == []  # nessuna chiamata al motore a vuoto


# ------------------------------------------------- AI solo sulle righe scoperte

def test_seleziona_salta_righe_coperte_da_manuale_o_regola(conn) -> None:
    c, ids = conn
    c.execute("ALTER TABLE transactions ADD COLUMN category_rule TEXT")
    c.execute("ALTER TABLE transactions ADD COLUMN category_manual TEXT")
    c.execute("UPDATE transactions SET category_rule = 'Spesa alimentare' WHERE id = ?",
              (ids["esselunga"],))
    c.commit()
    assert [r["id"] for r in seleziona(c)] == [ids["netflix"]]
    c.execute("UPDATE transactions SET category_manual = 'Abbonamenti e digitale' WHERE id = ?",
              (ids["netflix"],))
    c.commit()
    assert seleziona(c) == []
