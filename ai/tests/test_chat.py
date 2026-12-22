# Test della chat coi propri dati (ai/chat.py, v1 CLI).
#
# Regole ferme rispettate qui:
# - il motore LLM è SEMPRE finto (MotoreCopione): la suite non parla col mondo
#   esterno (il provider claude non si usa mai nei test);
# - DB = sqlite in-memory con lo schema condiviso dei connettori (stesso
#   pattern di api/tests/test_queries.py), numeri noti verificati a mano;
# - Privacy: la fixture contiene IBAN e numero conto CANARINO che NON devono mai
#   comparire nei prompt inviati al motore.

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from core import clock
from ai import chat
from ai.chat import (
    CATALOGO,
    ErroreRouting,
    esegui,
    instrada,
    prompt_stadio1,
    rispondi,
    spiega,
    valida_parametri,
)

# Schema SQLite condiviso col connettore IBKR (stesso path dei test API).
SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)

# Canarini: identificatori di conto che NON devono MAI finire in un prompt.
IBAN_CANARINO = "DE89370400440532013000"
CONTO_IBKR_CANARINO = "U1234567"


# ---------------------------------------------------------------------------
# Motore finto
# ---------------------------------------------------------------------------

class MotoreCopione:
    """Motore finto che risponde secondo un copione (stringhe o eccezioni da
    sollevare), registrando ogni coppia (sistema, messaggio) ricevuta."""

    def __init__(self, risposte: list) -> None:
        self.risposte = list(risposte)
        self.chiamate: list[tuple[str, str]] = []

    def genera(self, sistema: str, messaggio: str) -> str:
        self.chiamate.append((sistema, messaggio))
        risposta = self.risposte.pop(0)
        if isinstance(risposta, Exception):
            raise risposta
        return risposta


def _routing(strumento: str, parametri: dict | None = None, **extra) -> str:
    """Serializza una risposta di routing di stadio 1 come farebbe l'LLM."""
    corpo: dict = {"strumento": strumento, "parametri": parametri or {}}
    corpo.update(extra)
    return json.dumps(corpo)


# ---------------------------------------------------------------------------
# Fixture DB (numeri noti, verificati a mano nel commento)
# ---------------------------------------------------------------------------

@pytest.fixture()
def conn():
    """SQLite in-memory seedato.

    Movimenti bancari EB (source=enablebanking) — maggio 2026:
      TXE1 2026-05-03  -50.00 EUR  ESSELUNGA   GROCERIES
      TXE2 2026-05-10  -30.00 EUR  ESSELUNGA   GROCERIES
      TXE3 2026-05-12  -20.00 EUR  TRENITALIA  TRANSPORT
      TXE4 2026-05-15 +1500.00 EUR DATORE SRL  TRANSFER   (entrata: fuori dalle spese)
      TXE6 2026-05-20  -10.00 USD  AMAZON      SHOPPING   amount_base NULL (esclusa da EUR)
    Fuori range:  TXE5 2026-04-20 -99.00 EUR ESSELUNGA GROCERIES
    IBKR:         TXI1 2026-05-18 -200.00 withdrawal (fuori dalle spese: source)
                  TXI2 2026-03-31  +12.34 DIVIDEND VWCE

    Attese per da=2026-05-01, a=2026-05-31:
      spese_per_categoria: GROCERIES 80.00 (2 mov), TRANSPORT 20.00 (1) — tot 100.00,
                           1 movimento escluso senza controvalore EUR.
      top_controparti:     ESSELUNGA 80.00, TRENITALIA 20.00.
      movimenti (tutte le fonti): 6 righe, data desc → TXE6, TXI1, TXE4, TXE3, TXE2, TXE1.

    Snapshot NAV (per il wiring di `riepilogo`): 2026-01-01 10000 → 2026-06-22 13000.
    """
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))

    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        f"VALUES ('enablebanking', '{IBAN_CANARINO}', 'bank', 'EUR', 'Buddy Bank')"
    )
    eb_id = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        f"VALUES ('ibkr', '{CONTO_IBKR_CANARINO}', 'broker', 'EUR', 'IBKR')"
    )
    ibkr_id = c.execute("SELECT last_insert_rowid()").fetchone()[0]

    for snap_date, worth in (("2026-01-01", 10000.00), ("2026-06-22", 13000.00)):
        c.execute(
            "INSERT INTO net_worth_snapshots "
            "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref) "
            "VALUES (?, ?, 0, ?, 'EUR')",
            (snap_date, worth, worth),
        )

    righe = [
        # (account, data, amount, valuta, amount_base, controparte, descrizione, categoria, raw_ref)
        (eb_id, "2026-05-03", -50.00, "EUR", -50.00, "ESSELUNGA", "Spesa supermercato", "GROCERIES", "TXE1"),
        (eb_id, "2026-05-10", -30.00, "EUR", -30.00, "ESSELUNGA", "Spesa settimanale", "GROCERIES", "TXE2"),
        (eb_id, "2026-05-12", -20.00, "EUR", -20.00, "TRENITALIA", "Biglietto treno", "TRANSPORT", "TXE3"),
        (eb_id, "2026-05-15", 1500.00, "EUR", 1500.00, "DATORE SRL", "Stipendio maggio", "TRANSFER", "TXE4"),
        (eb_id, "2026-04-20", -99.00, "EUR", -99.00, "ESSELUNGA", "Spesa aprile", "GROCERIES", "TXE5"),
        (eb_id, "2026-05-20", -10.00, "USD", None, "AMAZON", "Acquisto in USD", "SHOPPING", "TXE6"),
        (ibkr_id, "2026-05-18", -200.00, "EUR", -200.00, "IBKR", "Prelievo broker", "withdrawal", "TXI1"),
        (ibkr_id, "2026-03-31", 12.34, "EUR", 12.34, "VWCE", "Dividendo", "DIVIDEND", "TXI2"),
    ]
    for acc, d, amount, ccy, base, cp, desc, cat, ref in righe:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, ?, ?, 1.0, ?, ?, ?, ?)",
            (acc, d, amount, ccy, base, cp, desc, cat, ref),
        )

    c.commit()
    yield c
    c.close()


PARAMS_MAGGIO = {"da": "2026-05-01", "a": "2026-05-31"}


# ---------------------------------------------------------------------------
# Stadio 1: prompt e routing
# ---------------------------------------------------------------------------

def test_prompt_stadio1_contiene_il_catalogo():
    prompt = prompt_stadio1()
    for nome in CATALOGO:
        assert nome in prompt, f"strumento '{nome}' assente dal prompt di routing"
    # Contratto di risposta dichiarato nel prompt.
    assert "JSON" in prompt
    assert "nessuno" in prompt
    assert '"strumento"' in prompt


def test_instrada_sceglie_e_valida_lo_strumento():
    motore = MotoreCopione([_routing("spese_per_categoria", PARAMS_MAGGIO)])
    scelta = instrada(motore, "quanto ho speso a maggio per categoria?")
    assert scelta["strumento"] == "spese_per_categoria"
    # Le date sono normalizzate a oggetti date (tipi validati, non stringhe).
    assert scelta["parametri"]["da"].isoformat() == "2026-05-01"
    assert scelta["parametri"]["a"].isoformat() == "2026-05-31"
    # Il prompt di sistema della chiamata è quello di routing (col catalogo).
    sistema, messaggio = motore.chiamate[0]
    assert "spese_per_categoria" in sistema
    assert "quanto ho speso a maggio" in messaggio


def test_instrada_riempie_i_default():
    motore = MotoreCopione([_routing("riepilogo")])
    scelta = instrada(motore, "come va il portafoglio?")
    assert scelta["parametri"]["range"] == "YTD"  # default dal catalogo

    motore = MotoreCopione([_routing("top_controparti", PARAMS_MAGGIO)])
    scelta = instrada(motore, "a chi ho pagato di più a maggio?")
    assert scelta["parametri"]["n"] == 10  # default dal catalogo


def test_instrada_normalizza_il_range():
    # Alias inglese "1Y" e minuscole tollerati → range interno "1A".
    motore = MotoreCopione([_routing("riepilogo", {"range": "1y"})])
    scelta = instrada(motore, "rendimento ultimo anno?")
    assert scelta["parametri"]["range"] == "1A"


def test_instrada_strumento_ignoto_e_errore_pulito():
    motore = MotoreCopione([_routing("saldo_segreto")])
    with pytest.raises(ErroreRouting, match="sconosciuto"):
        instrada(motore, "qual è il saldo?")


def test_instrada_parametro_sconosciuto_e_errore_pulito():
    motore = MotoreCopione([_routing("riepilogo", {"valuta": "USD"})])
    with pytest.raises(ErroreRouting, match="sconosciut"):
        instrada(motore, "riepilogo in dollari")


def test_instrada_data_invalida_e_errore_pulito():
    motore = MotoreCopione(
        [_routing("spese_per_categoria", {"da": "ieri", "a": "2026-05-31"})]
    )
    with pytest.raises(ErroreRouting, match="data"):
        instrada(motore, "spese da ieri")


def test_instrada_range_date_invertito_e_errore_pulito():
    motore = MotoreCopione(
        [_routing("spese_per_categoria", {"da": "2026-06-01", "a": "2026-05-01"})]
    )
    with pytest.raises(ErroreRouting, match="invertito"):
        instrada(motore, "spese")


def test_instrada_parametro_obbligatorio_mancante():
    motore = MotoreCopione([_routing("spese_per_categoria", {"da": "2026-05-01"})])
    with pytest.raises(ErroreRouting, match="obbligatorio"):
        instrada(motore, "spese per categoria")


def test_instrada_nessuno_e_messaggio_onesto():
    motore = MotoreCopione(
        [json.dumps({"strumento": "nessuno", "motivo": "serve il meteo, non i dati"})]
    )
    scelta = instrada(motore, "che tempo fa domani?")
    assert scelta["strumento"] == "nessuno"
    assert "meteo" in scelta["motivo"]


def test_instrada_risposta_non_json_e_errore_pulito():
    motore = MotoreCopione(["volentieri! ecco cosa farei..."])
    with pytest.raises(ErroreRouting, match="routing"):
        instrada(motore, "spese?")


def test_instrada_risposta_json_senza_strumento():
    motore = MotoreCopione(['["riepilogo"]'])
    with pytest.raises(ErroreRouting):
        instrada(motore, "spese?")


def test_instrada_override_cli_applicato_e_ignorato():
    # --range vince sul routing quando lo strumento lo prevede...
    motore = MotoreCopione([_routing("riepilogo", {"range": "YTD"})])
    scelta = instrada(motore, "riepilogo", override={"range": "MAX"})
    assert scelta["parametri"]["range"] == "MAX"
    assert scelta["ignorati"] == []
    # ...ma un override che lo strumento non prevede viene ignorato e dichiarato.
    motore = MotoreCopione([_routing("riepilogo", {"range": "YTD"})])
    scelta = instrada(motore, "riepilogo", override={"da": "2026-01-01"})
    assert scelta["ignorati"] == ["da"]


def test_valida_parametri_intero_fuori_dominio():
    with pytest.raises(ErroreRouting):
        valida_parametri("top_controparti", {**PARAMS_MAGGIO, "n": 0})
    with pytest.raises(ErroreRouting):
        valida_parametri("top_controparti", {**PARAMS_MAGGIO, "n": "molti"})


# ---------------------------------------------------------------------------
# Esecuzione: i numeri vengono SOLO dal DB
# ---------------------------------------------------------------------------

def test_spese_per_categoria_numeri_noti(conn):
    ris = esegui(conn, "spese_per_categoria", valida_parametri(
        "spese_per_categoria", PARAMS_MAGGIO))
    per_cat = {r["categoria"]: r for r in ris["categorie"]}
    assert per_cat["GROCERIES"]["spesa_eur"] == pytest.approx(80.0)
    assert per_cat["GROCERIES"]["movimenti"] == 2
    assert per_cat["TRANSPORT"]["spesa_eur"] == pytest.approx(20.0)
    assert ris["totale_spese_eur"] == pytest.approx(100.0)
    # Ordinamento: la categoria più pesante per prima.
    assert ris["categorie"][0]["categoria"] == "GROCERIES"
    # Onestà: la riga USD senza controvalore EUR è esclusa e dichiarata.
    assert ris["esclusi_senza_eur"] == 1
    # Perimetro dichiarato: solo banche; l'entrata e il prelievo IBKR sono fuori.
    assert "TRANSFER" not in per_cat
    assert "withdrawal" not in per_cat
    # Fonte della categoria dichiarata (colonna category_ai assente nello schema).
    assert "category" in ris["fonte_categoria"]


def test_spese_per_categoria_usa_category_ai_se_presente(conn):
    # Migrazione simulata: colonna category_ai presente e valorizzata su TXE3;
    # stringa vuota su TXE1 → NON valorizzata, si torna a category (NULLIF).
    conn.execute("ALTER TABLE transactions ADD COLUMN category_ai TEXT")
    conn.execute("UPDATE transactions SET category_ai = 'VIAGGI' WHERE raw_ref = 'TXE3'")
    conn.execute("UPDATE transactions SET category_ai = '' WHERE raw_ref = 'TXE1'")
    conn.commit()

    ris = esegui(conn, "spese_per_categoria", valida_parametri(
        "spese_per_categoria", PARAMS_MAGGIO))
    per_cat = {r["categoria"]: r["spesa_eur"] for r in ris["categorie"]}
    assert per_cat["VIAGGI"] == pytest.approx(20.0)     # da category_ai
    assert per_cat["GROCERIES"] == pytest.approx(80.0)  # '' non valorizzata → category
    assert "TRANSPORT" not in per_cat
    assert "category_ai" in ris["fonte_categoria"]


def test_top_controparti_numeri_noti(conn):
    ris = esegui(conn, "top_controparti", valida_parametri(
        "top_controparti", PARAMS_MAGGIO))
    assert [(r["controparte"], r["uscite_eur"]) for r in ris["controparti"]] == [
        ("ESSELUNGA", pytest.approx(80.0)),
        ("TRENITALIA", pytest.approx(20.0)),
    ]
    # n=1 → solo la prima.
    ris = esegui(conn, "top_controparti", valida_parametri(
        "top_controparti", {**PARAMS_MAGGIO, "n": 1}))
    assert len(ris["controparti"]) == 1
    assert ris["controparti"][0]["controparte"] == "ESSELUNGA"


def test_movimenti_filtro_testo_case_insensitive(conn):
    ris = esegui(conn, "movimenti", valida_parametri(
        "movimenti", {**PARAMS_MAGGIO, "testo": "essel"}))
    assert [m["data"] for m in ris["movimenti"]] == ["2026-05-10", "2026-05-03"]
    assert all("ESSELUNGA" == m["controparte"] for m in ris["movimenti"])


def test_movimenti_tutte_le_fonti_ordine_e_limite(conn):
    ris = esegui(conn, "movimenti", valida_parametri("movimenti", PARAMS_MAGGIO))
    assert len(ris["movimenti"]) == 6  # 5 EB di maggio + 1 IBKR (tutte le fonti)
    assert [m["data"] for m in ris["movimenti"][:2]] == ["2026-05-20", "2026-05-18"]
    # La riga USD senza controvalore EUR resta visibile, con importo_eur onesto.
    riga_usd = ris["movimenti"][0]
    assert riga_usd["valuta"] == "USD"
    assert riga_usd["importo_eur"] is None
    # Limite n rispettato.
    ris = esegui(conn, "movimenti", valida_parametri(
        "movimenti", {**PARAMS_MAGGIO, "n": 2}))
    assert len(ris["movimenti"]) == 2


def test_esegui_riepilogo_riusa_get_summary(conn):
    ris = esegui(conn, "riepilogo", valida_parametri("riepilogo", {"range": "MAX"}))
    assert ris["range"] == "MAX"
    assert ris["nav"] == pytest.approx(13000.0)


def test_esegui_strumento_ignoto(conn):
    with pytest.raises(ErroreRouting, match="sconosciuto"):
        esegui(conn, "saldo_segreto", {})


# ---------------------------------------------------------------------------
# Stadio 2 (spiegazione) e pipeline completa
# ---------------------------------------------------------------------------

def test_stadio2_fail_soft_su_motore_rotto():
    motore = MotoreCopione([RuntimeError("claude -p oltre il timeout")])
    assert spiega(motore, "spese?", "spese_per_categoria", {"totale": 1.0}) is None


def test_rispondi_percorso_completo(conn):
    motore = MotoreCopione([
        _routing("spese_per_categoria", PARAMS_MAGGIO),
        "A maggio hai speso 100 euro, di cui 80 in GROCERIES.",
    ])
    risposta = rispondi(motore, conn, "quanto ho speso a maggio?")
    assert risposta["strumento"] == "spese_per_categoria"
    assert risposta["risultato"]["totale_spese_eur"] == pytest.approx(100.0)
    assert "100 euro" in risposta["spiegazione"]
    # Lo stadio 2 riceve la domanda e il JSON del risultato (unica fonte numeri)...
    sistema2, messaggio2 = motore.chiamate[1]
    assert "quanto ho speso a maggio?" in messaggio2
    assert '"totale_spese_eur": 100.0' in messaggio2
    # ...e il suo prompt di sistema vincola ai soli numeri del JSON.
    assert "JSON" in sistema2


def test_rispondi_fail_soft_i_dati_escono_comunque(conn):
    motore = MotoreCopione([
        _routing("spese_per_categoria", PARAMS_MAGGIO),
        RuntimeError("motore esploso allo stadio 2"),
    ])
    risposta = rispondi(motore, conn, "quanto ho speso a maggio?")
    # I dati (stadio DB) sopravvivono all'esplosione dello stadio 2.
    assert risposta["risultato"]["totale_spese_eur"] == pytest.approx(100.0)
    assert risposta["spiegazione"] is None


def test_rispondi_solo_dati_salta_lo_stadio_2(conn):
    motore = MotoreCopione([_routing("spese_per_categoria", PARAMS_MAGGIO)])
    risposta = rispondi(motore, conn, "spese di maggio?", solo_dati=True)
    assert risposta["spiegazione"] is None
    assert len(motore.chiamate) == 1  # nessuna seconda chiamata al motore


def test_rispondi_nessuno_non_tocca_il_db(conn):
    motore = MotoreCopione(
        [json.dumps({"strumento": "nessuno", "motivo": "domanda fuori ambito"})]
    )
    risposta = rispondi(motore, conn, "scrivimi una poesia")
    assert risposta["strumento"] == "nessuno"
    assert "fuori ambito" in risposta["motivo"]


def test_p5_nessun_identificativo_di_conto_nei_prompt(conn):
    """Privacy: nei prompt verso l'LLM non passano MAI IBAN o numeri di conto.
    La fixture ha canarini nei nomi conto: non devono comparire in nessuna
    chiamata al motore (né stadio 1 né stadio 2)."""
    motore = MotoreCopione([
        _routing("movimenti", PARAMS_MAGGIO),
        "Hai 6 movimenti a maggio.",
    ])
    rispondi(motore, conn, "che movimenti ho fatto a maggio?")
    assert len(motore.chiamate) == 2
    for sistema, messaggio in motore.chiamate:
        testo = sistema + messaggio
        assert IBAN_CANARINO not in testo
        assert CONTO_IBKR_CANARINO not in testo


# ---------------------------------------------------------------------------
# CLI (main): trasparenza, exit code, override
# ---------------------------------------------------------------------------

def _prepara_cli(monkeypatch, conn, risposte):
    """Inietta motore finto e connessione sqlite al posto di Postgres."""
    motore = MotoreCopione(risposte)
    monkeypatch.setattr(chat, "crea_motore_testo", lambda: motore)
    monkeypatch.setattr(chat, "_apri_connessione", lambda: conn)
    return motore


def test_main_stampa_strumento_dati_e_spiegazione(monkeypatch, capsys, conn):
    _prepara_cli(monkeypatch, conn, [
        _routing("spese_per_categoria", PARAMS_MAGGIO),
        "A maggio: 100 euro di spese.",
    ])
    assert chat.main(["quanto ho speso a maggio?"]) == 0
    out = capsys.readouterr().out
    assert "spese_per_categoria" in out       # trasparenza: strumento scelto
    assert '"totale_spese_eur": 100.0' in out  # i dati (JSON) prima della prosa
    assert "A maggio: 100 euro" in out


def test_main_json_salta_la_spiegazione(monkeypatch, capsys, conn):
    motore = _prepara_cli(monkeypatch, conn, [
        _routing("spese_per_categoria", PARAMS_MAGGIO),
    ])
    assert chat.main(["spese di maggio?", "--json"]) == 0
    assert len(motore.chiamate) == 1
    assert '"totale_spese_eur": 100.0' in capsys.readouterr().out


def test_main_override_range_passthrough(monkeypatch, capsys, conn):
    _prepara_cli(monkeypatch, conn, [
        _routing("riepilogo", {"range": "YTD"}),
    ])
    assert chat.main(["riepilogo", "--json", "--range", "MAX"]) == 0
    out = capsys.readouterr().out
    assert '"range": "MAX"' in out


def test_main_nessuno_esce_pulito(monkeypatch, capsys, conn):
    _prepara_cli(monkeypatch, conn, [
        json.dumps({"strumento": "nessuno", "motivo": "domanda fuori ambito"}),
    ])
    assert chat.main(["che tempo fa?"]) == 0
    assert "fuori ambito" in capsys.readouterr().out


def test_main_routing_invalido_exit_non_zero(monkeypatch, capsys, conn):
    _prepara_cli(monkeypatch, conn, [_routing("saldo_segreto")])
    assert chat.main(["saldo?"]) == 3
    assert "sconosciuto" in capsys.readouterr().err


def test_main_motore_assente_exit_non_zero(monkeypatch, capsys, conn):
    monkeypatch.setattr(chat, "crea_motore_testo", lambda: None)
    assert chat.main(["spese?"]) == 2
    assert "motore" in capsys.readouterr().err.lower()


def test_main_errore_db_exit_non_zero(monkeypatch, capsys):
    # Connessione a un DB VUOTO (nessuna tabella): l'esecuzione deve fallire
    # in modo pulito con exit != 0, senza traceback non gestito.
    vuoto = sqlite3.connect(":memory:")
    _prepara_cli(monkeypatch, vuoto, [_routing("riepilogo", {"range": "YTD"})])
    assert chat.main(["come va?"]) == 4
    assert "esecuzione" in capsys.readouterr().err.lower()
    vuoto.close()


# ---------------------------------------------------------------------------
# eventi(): pipeline a stadi per lo streaming SSE (superficie web)
# ---------------------------------------------------------------------------

def test_eventi_sequenza_felice(conn):
    motore = MotoreCopione([
        _routing("spese_per_categoria", {"da": "2026-05-01", "a": "2026-05-31"}),
        "Nel periodo hai speso 100 euro in totale.",
    ])
    ev = list(chat.eventi(motore, conn, "quanto ho speso a maggio?"))
    assert [e[0] for e in ev] == ["instradato", "dati", "spiegazione", "fine"]
    assert ev[0][1]["strumento"] == "spese_per_categoria"
    assert "risultato" in ev[1][1]
    assert ev[2][1]["spiegazione"] == "Nel periodo hai speso 100 euro in totale."


def test_eventi_nessuno_strumento(conn):
    motore = MotoreCopione([_routing("nessuno", motivo="fuori catalogo")])
    ev = list(chat.eventi(motore, conn, "che tempo fa domani?"))
    assert [e[0] for e in ev] == ["instradato", "fine"]
    assert ev[0][1]["strumento"] == "nessuno"
    assert ev[0][1]["motivo"] == "fuori catalogo"


def test_eventi_errore_routing(conn):
    motore = MotoreCopione(["questa non è una risposta JSON valida"])
    ev = list(chat.eventi(motore, conn, "??"))
    assert [e[0] for e in ev] == ["errore", "fine"]
    assert ev[0][1]["tipo"] == "routing"


def test_eventi_errore_db(conn, monkeypatch):
    motore = MotoreCopione([_routing("riepilogo", {"range": "YTD"}), "spiegazione"])

    def boom(*a, **k):
        raise RuntimeError("DB giù")

    monkeypatch.setattr(chat, "esegui", boom)
    ev = list(chat.eventi(motore, conn, "come va il portafoglio?"))
    assert [e[0] for e in ev] == ["instradato", "errore", "fine"]
    assert ev[1][1]["tipo"] == "db"


def test_eventi_spiegazione_failsoft(conn):
    motore = MotoreCopione([
        _routing("spese_per_categoria", {"da": "2026-05-01", "a": "2026-05-31"}),
        RuntimeError("stadio 2 giù"),
    ])
    ev = list(chat.eventi(motore, conn, "spese?"))
    assert [e[0] for e in ev] == ["instradato", "dati", "spiegazione", "fine"]
    assert ev[2][1]["spiegazione"] is None


# ---------------------------------------------------------------------------
# Strumento `interroga` (DSL text-to-SQL): wiring nel router
# ---------------------------------------------------------------------------

def test_prompt_stadio1_include_oggi_e_interroga():
    prompt = prompt_stadio1()
    assert "interroga" in prompt                        # 10° strumento nel catalogo
    assert clock.today().isoformat() in prompt          # data odierna per le date relative


def test_instrada_interroga_valida_l_intento(conn):
    intento = {"segno": "uscite",
               "ordina": {"campo": "importo_assoluto", "verso": "desc"}, "limite": 1}
    motore = MotoreCopione([_routing("interroga", {"intento": intento})])
    scelta = instrada(motore, "qual è la spesa più grande?")
    assert scelta["strumento"] == "interroga"
    # L'intento è normalizzato (default riempiti) dalla validazione DSL.
    assert scelta["parametri"]["intento"]["perimetro"] == "tutto"
    assert scelta["parametri"]["intento"]["limite"] == 1


def test_instrada_interroga_intento_invalido_errore_pulito():
    motore = MotoreCopione(
        [_routing("interroga", {"intento": {"filtri": [{"campo": "iban", "op": "=", "valore": "x"}]}})]
    )
    with pytest.raises(ErroreRouting, match="campo di filtro"):
        instrada(motore, "movimenti per iban")


def test_esegui_interroga_spesa_piu_grande(conn):
    intento = {"segno": "uscite",
               "ordina": {"campo": "importo_assoluto", "verso": "desc"}, "limite": 1}
    ris = esegui(conn, "interroga", valida_parametri("interroga", {"intento": intento}))
    assert ris["modo"] == "righe"
    # Su tutte le fonti la max è il prelievo IBKR -200, non la più recente.
    assert ris["movimenti"][0]["controparte"] == "IBKR"


def test_p5_interroga_niente_identificativi_nei_prompt(conn):
    intento = {"segno": "uscite",
               "ordina": {"campo": "importo_assoluto", "verso": "desc"}, "limite": 1}
    motore = MotoreCopione([_routing("interroga", {"intento": intento}),
                            "La spesa più grande è 200 euro verso IBKR."])
    rispondi(motore, conn, "spesa più grande?")
    for sistema, messaggio in motore.chiamate:
        assert IBAN_CANARINO not in sistema + messaggio
        assert CONTO_IBKR_CANARINO not in sistema + messaggio
