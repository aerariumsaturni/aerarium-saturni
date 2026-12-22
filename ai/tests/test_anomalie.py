# Test delle osservazioni AI sui movimenti (ai/anomalie.py).
#
# Regole ferme rispettate qui:
# - il motore LLM è SEMPRE finto (MotoreFinto): nessuna chiamata reale;
# - il DB è sqlite in-memory con lo schema stand-in dei test IBKR
#   (stesso pattern di api/tests/test_queries.py);
# - Privacy: si verifica che nel prompt NON finiscano IBAN/nomi conto/raw_ref.
#
# Seed (mese target 2026-06, contesto = 2026-03/04/05):
#   NETFLIX      -12,99 € il 10 di feb(fuori finestra)/mar/apr/mag + giu (nel mese)
#   SUPERMERCATO -80 € ad apr; -40 € e -60 € a mag  → media mensile -90 su 2 mesi
#   (senza controparte) -30 € a mag                → esclusa dagli aggregati
#   giu: stipendio +2000, fee -2,50, riga CHF senza amount_base (esclusa),
#        riga IBKR (fonte non bancaria, esclusa)

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest

import ai.anomalie as anomalie
from ai.anomalie import carica_movimenti, osservazioni_ai

# Schema SQLite condiviso col connettore IBKR (stand-in del Postgres reale).
SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)

# Dato SENSIBILE piantato apposta nel seed: NON deve mai arrivare al prompt.
IBAN_FINTO = "DE89370400440532013000"
NOME_CONTO_IBKR = "U1234567"


class MotoreFinto:
    """Motore che cattura gli input e restituisce una risposta pilotata."""

    def __init__(self, risposta: str = "[]", exc: Exception | None = None) -> None:
        self.risposta, self.exc = risposta, exc
        self.chiamate: list[tuple[str, str]] = []

    def genera(self, sistema: str, messaggio: str) -> str:
        self.chiamate.append((sistema, messaggio))
        if self.exc is not None:
            raise self.exc
        return self.risposta


@pytest.fixture()
def seed():
    """Connessione sqlite in-memory seedata. Ritorna (conn, ids per chiave)."""
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))

    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('enablebanking', ?, 'bank', 'EUR', 'Buddybank')",
        (IBAN_FINTO,),
    )
    eb = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('ibkr', ?, 'broker', 'EUR', 'IBKR')",
        (NOME_CONTO_IBKR,),
    )
    ibkr = c.execute("SELECT last_insert_rowid()").fetchone()[0]

    ids: dict[str, int] = {}

    def tx(account_id, chiave, data, eur, cp, desc, cat, *, base_nullo=False,
           valuta="EUR"):
        cur = c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, ?, ?, 1.0, ?, ?, ?, ?)",
            (account_id, data, eur, valuta, None if base_nullo else eur,
             cp, desc, cat, f"EB-RAW-{chiave}"),
        )
        ids[chiave] = cur.lastrowid

    # --- fuori finestra (4 mesi prima): NON deve contare nel contesto ---
    tx(eb, "netflix-feb", "2026-02-10", -12.99, "NETFLIX", "Netflix.com", "SUBSCRIPTION")
    # --- contesto: 3 mesi precedenti ---
    tx(eb, "netflix-mar", "2026-03-10", -12.99, "NETFLIX", "Netflix.com", "SUBSCRIPTION")
    tx(eb, "netflix-apr", "2026-04-10", -12.99, "NETFLIX", "Netflix.com", "SUBSCRIPTION")
    tx(eb, "netflix-mag", "2026-05-10", -12.99, "NETFLIX", "Netflix.com", "SUBSCRIPTION")
    tx(eb, "super-apr", "2026-04-05", -80.0, "SUPERMERCATO", "Spesa", "GROCERIES")
    tx(eb, "super-mag-1", "2026-05-03", -40.0, "SUPERMERCATO", "Spesa", "GROCERIES")
    tx(eb, "super-mag-2", "2026-05-20", -60.0, "SUPERMERCATO", "Spesa", "GROCERIES")
    tx(eb, "senza-cp-mag", "2026-05-15", -30.0, None, "PRELIEVO ATM", "ATM")
    # Giroconto verso se stesso nel CONTESTO: interno, NON deve produrre
    # aggregati per controparte (classificatore condiviso).
    tx(eb, "autobonifico-mag", "2026-05-25", -1000.0, "JANE EXAMPLE",
       "DISPOSIZIONE DI BONIFICO A: JANE EXAMPLE", "TRANSFER")
    # --- mese target 2026-06 ---
    tx(eb, "stipendio-giu", "2026-06-01", 2000.0, "ACME SRL", "Stipendio giugno", "SALARY")
    tx(eb, "netflix-giu", "2026-06-10", -12.99, "NETFLIX", "Netflix.com", "SUBSCRIPTION")
    tx(eb, "fee-giu", "2026-06-15", -2.5, "BUDDYBANK", "Commissione bonifico", "FEE")
    tx(eb, "chf-giu", "2026-06-20", -55.0, "HOTEL ESEMPIO", "Soggiorno", "TRAVEL",
       base_nullo=True, valuta="CHF")
    # Interno (salvadanaio) e investimento (bonifico al broker) nel MESE:
    # esclusi PRIMA del prompt (non sono spese/entrate, l'LLM non li vede).
    tx(eb, "pocket-giu", "2026-06-05", -50.0, None,
       "To pocket EUR Gadget from EUR", "TRANSFER")
    tx(eb, "ibkr-giu-eb", "2026-06-06", -200.0, None,
       "A: INTERACTIVE BROKERS IRELAND LIMITED PER: U1234567", "TRANSFER")
    # Fonte NON bancaria: mai caricata (le osservazioni sono sui movimenti banca).
    tx(ibkr, "ibkr-giu", "2026-06-11", -500.0, "IBKR", "Buy VWCE", "BUY")

    c.commit()
    yield c, ids
    c.close()


# ------------------------------------------------------- carica_movimenti

def test_carica_solo_il_mese_giusto_e_solo_fonte_bancaria(seed) -> None:
    conn, ids = seed
    movimenti, _ = carica_movimenti(conn, "2026-06")

    # Solo le righe EB di giugno con controvalore EUR (CHF senza base esclusa).
    assert [m["id"] for m in movimenti] == [
        ids["stipendio-giu"], ids["netflix-giu"], ids["fee-giu"],
    ]
    # Campi esposti: SOLO quelli ammessi dalla regola di privacy.
    riga = movimenti[1]
    assert riga == {
        "id": ids["netflix-giu"],
        "data": "2026-06-10",
        "eur": -12.99,
        "controparte": "NETFLIX",
        "descrizione": "Netflix.com",
        "categoria": "SUBSCRIPTION",
    }


def test_contesto_aggrega_i_tre_mesi_precedenti(seed) -> None:
    conn, ids = seed
    _, contesto = carica_movimenti(conn, "2026-06")

    assert contesto["mesi"] == ["2026-03", "2026-04", "2026-05"]
    per_cp = {r["controparte"]: r for r in contesto["per_controparte"]}

    # NETFLIX: 3 movimenti in 3 mesi (feb FUORI finestra), media -12,99 €/mese.
    assert per_cp["NETFLIX"] == {
        "controparte": "NETFLIX", "movimenti": 3, "mesi_presenti": 3,
        "totale_mensile_medio_eur": -12.99,
    }
    # SUPERMERCATO: 3 movimenti in 2 mesi, media (-80 + -100) / 2 = -90.
    assert per_cp["SUPERMERCATO"] == {
        "controparte": "SUPERMERCATO", "movimenti": 3, "mesi_presenti": 2,
        "totale_mensile_medio_eur": -90.0,
    }
    # La riga senza controparte non produce aggregati.
    assert set(per_cp) == {"NETFLIX", "SUPERMERCATO"}
    # Una sola riga della finestra senza controvalore EUR (chf-giu), dichiarata.
    assert contesto["movimenti_senza_eur_esclusi"] == 1


def test_contesto_attraversa_il_cambio_anno(seed) -> None:
    conn, _ = seed
    _, contesto = carica_movimenti(conn, "2026-01")
    assert contesto["mesi"] == ["2025-10", "2025-11", "2025-12"]


def test_interni_e_investimenti_esclusi_prima_del_prompt(seed, caplog) -> None:
    """Giroconti interni e bonifici al broker NON arrivano
    all'LLM (classificatore condiviso, con la data). Una sola riga di log
    dichiara quante righe sono state escluse e perché."""
    conn, ids = seed
    with caplog.at_level(logging.INFO, logger="ai.anomalie"):
        movimenti, contesto = carica_movimenti(conn, "2026-06")

    # Ne' il pocket ne' il bonifico IBKR sono tra i movimenti del mese.
    ids_mese = {m["id"] for m in movimenti}
    assert ids["pocket-giu"] not in ids_mese
    assert ids["ibkr-giu-eb"] not in ids_mese
    # L'auto-bonifico di maggio non produce aggregati di contesto.
    assert "JANE EXAMPLE" not in {
        r["controparte"] for r in contesto["per_controparte"]
    }
    # Una riga di log (non per-riga) con conteggi e motivo.
    righe_log = [r for r in caplog.records if "esclusi" in r.getMessage().lower()]
    assert len(righe_log) == 1
    msg = righe_log[0].getMessage()
    assert "2 giroconti interni" in msg and "1 bonifici verso il broker" in msg

    # E quindi non arrivano nel prompt (privacy, anti-rumore).
    motore = MotoreFinto("[]")
    osservazioni_ai(motore, movimenti, contesto)
    _, messaggio = motore.chiamate[0]
    assert "To pocket" not in messaggio
    assert "INTERACTIVE BROKERS" not in messaggio
    assert "JANE EXAMPLE" not in messaggio


def test_mese_malformato_errore_chiaro(seed) -> None:
    conn, _ = seed
    for cattivo in ("2026-13", "06-2026", "giugno", "2026-6"):
        with pytest.raises(ValueError, match="AAAA-MM"):
            carica_movimenti(conn, cattivo)


# ------------------------------------------------------- osservazioni_ai

def _dati(seed):
    conn, ids = seed
    movimenti, contesto = carica_movimenti(conn, "2026-06")
    return ids, movimenti, contesto


def test_prompt_senza_campi_vietati_p5(seed) -> None:
    ids, movimenti, contesto = _dati(seed)
    motore = MotoreFinto("[]")
    osservazioni_ai(motore, movimenti, contesto)

    assert len(motore.chiamate) == 1
    sistema, messaggio = motore.chiamate[0]
    # Vietati: IBAN/numeri di conto, nomi conto, raw_ref, nome della fonte.
    for vietato in (IBAN_FINTO, NOME_CONTO_IBKR, "EB-RAW", "enablebanking"):
        assert vietato not in sistema
        assert vietato not in messaggio
    # Ammessi e presenti: id riga, controparte, importi, contesto.
    assert '"movimenti_mese"' in messaggio
    assert str(ids["netflix-giu"]) in messaggio
    assert "NETFLIX" in messaggio and "-12.99" in messaggio
    # Il prompt di sistema vincola dominio e divieti.
    assert "array JSON" in sistema
    assert "consigli" in sistema.lower()


def test_zero_osservazioni_e_un_esito_valido(seed, caplog) -> None:
    _, movimenti, contesto = _dati(seed)
    with caplog.at_level(logging.WARNING, logger="ai.anomalie"):
        assert osservazioni_ai(MotoreFinto("[]"), movimenti, contesto) == []
    assert not caplog.records


def test_validazione_scarta_voci_fuori_dominio(seed, caplog) -> None:
    ids, movimenti, contesto = _dati(seed)
    risposta = json.dumps([
        {  # VALIDA
            "tipo": "abbonamento",
            "descrizione": "NETFLIX addebita 12,99 € ogni mese da 4 mesi.",
            "severita": "bassa",
            "ids": [ids["netflix-giu"]],
        },
        {"tipo": "regalo", "descrizione": "tipo fuori dominio",
         "severita": "bassa", "ids": []},
        {"tipo": "commissione", "descrizione": "severita fuori dominio",
         "severita": "critica", "ids": []},
        {"tipo": "fuori-scala", "descrizione": "id alieno",
         "severita": "alta", "ids": [999999]},
        {"tipo": "altro", "descrizione": "ids non lista",
         "severita": "media", "ids": 5},
        {"tipo": "altro", "descrizione": "id booleano",
         "severita": "media", "ids": [True]},
        {"tipo": "altro", "descrizione": "   ", "severita": "media", "ids": []},
        "voce non dict",
    ])
    with caplog.at_level(logging.WARNING, logger="ai.anomalie"):
        valide = osservazioni_ai(MotoreFinto(risposta), movimenti, contesto)

    assert valide == [{
        "tipo": "abbonamento",
        "descrizione": "NETFLIX addebita 12,99 € ogni mese da 4 mesi.",
        "severita": "bassa",
        "ids": [ids["netflix-giu"]],
    }]
    # Una segnalazione per ogni voce scartata (7 su 8).
    assert len(caplog.records) == 7


def test_risposta_non_array_errore_motore(seed) -> None:
    _, movimenti, contesto = _dati(seed)
    with pytest.raises(RuntimeError, match="array"):
        osservazioni_ai(MotoreFinto('{"osservazioni": []}'), movimenti, contesto)


# ---------------------------------------------------------------- CLI

def _prepara_cli(monkeypatch, conn, motore) -> None:
    """Cabla la CLI su sqlite + motore finto: nessun Postgres, nessun .env."""
    monkeypatch.setattr(anomalie, "_load_dotenv", lambda: None)
    monkeypatch.setattr(anomalie, "_apri_connessione", lambda: conn)
    monkeypatch.setattr(anomalie, "crea_motore_testo", lambda: motore)


def test_cli_zero_osservazioni_exit_0(seed, monkeypatch, capsys) -> None:
    conn, _ = seed
    _prepara_cli(monkeypatch, conn, MotoreFinto("[]"))
    assert anomalie.main(["--mese", "2026-06"]) == 0
    out = capsys.readouterr().out
    assert "nessuna osservazione" in out


def test_cli_json_stampa_solo_le_voci_valide(seed, monkeypatch, capsys) -> None:
    conn, ids = seed
    risposta = json.dumps([
        {"tipo": "commissione", "descrizione": "Commissione di 2,50 € il 15/06.",
         "severita": "bassa", "ids": [ids["fee-giu"]]},
        {"tipo": "boh", "descrizione": "da scartare", "severita": "bassa", "ids": []},
    ])
    _prepara_cli(monkeypatch, conn, MotoreFinto(risposta))
    assert anomalie.main(["--mese", "2026-06", "--json"]) == 0
    voci = json.loads(capsys.readouterr().out)
    assert voci == [{
        "tipo": "commissione", "descrizione": "Commissione di 2,50 € il 15/06.",
        "severita": "bassa", "ids": [ids["fee-giu"]],
    }]


def test_cli_mese_malformato_exit_2(seed, monkeypatch, capsys) -> None:
    conn, _ = seed
    _prepara_cli(monkeypatch, conn, MotoreFinto("[]"))
    assert anomalie.main(["--mese", "giugno-2026"]) == 2
    assert "AAAA-MM" in capsys.readouterr().err


def test_cli_motore_assente_exit_2(seed, monkeypatch, capsys) -> None:
    conn, _ = seed
    _prepara_cli(monkeypatch, conn, None)   # crea_motore_testo() -> None
    assert anomalie.main(["--mese", "2026-06"]) == 2
    assert "motore" in capsys.readouterr().err.lower()


def test_cli_errore_db_exit_3(seed, monkeypatch, capsys) -> None:
    conn, _ = seed
    _prepara_cli(monkeypatch, conn, MotoreFinto("[]"))

    def _esplode():
        raise ConnectionError("DB irraggiungibile")

    monkeypatch.setattr(anomalie, "_apri_connessione", _esplode)
    assert anomalie.main(["--mese", "2026-06"]) == 3
    assert "DB" in capsys.readouterr().err


def test_cli_errore_motore_exit_4(seed, monkeypatch, capsys) -> None:
    conn, _ = seed
    _prepara_cli(monkeypatch, conn,
                 MotoreFinto(exc=RuntimeError("claude -p oltre il timeout")))
    assert anomalie.main(["--mese", "2026-06"]) == 4
    assert "motore" in capsys.readouterr().err.lower()
