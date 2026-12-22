# Test del modulo di manutenzione dei consensi EB (rinnovo trimestrale).
# Tutto OFFLINE: nessuna chiamata a Enable Banking (le chiamate vivono in link.py/client.py
# e qui sono iniettate). Privacy: gli assert verificano anche che i segreti non finiscano a video.
from __future__ import annotations

import datetime as dt
import json
import os

import pytest

from connectors.enablebanking import consenso

OGGI = dt.datetime(2026, 9, 2, 12, 0, tzinfo=dt.timezone.utc)


@pytest.fixture(autouse=True)
def _lingua_italiana(monkeypatch):
    """Gli assert di questo file leggono il testo italiano; i test per lingua stanno in fondo."""
    monkeypatch.setenv("APP_LANGUAGE", "it")

STATO_LEGACY = {
    "auth_state": "stato-uuid",
    "aspsp": {"name": "Buddy Bank", "country": "IT"},
    "valid_until": "2026-12-20T10:00:00Z",
    "session_id": "sess-buddy-segreto",
    "account_uids": ["u1", "u2", "u3", "u4", "u5", "u6", "b1"],
    "_merged_note": "MULTI-BANCA: Revolut(6) + Buddy Bank(1).",
    "_revolut_session_id": "sess-revolut-segreto",
    "_revolut_valid_until": "2026-09-10T15:00:00Z",
    "_buddybank_session_id": "sess-buddy-segreto",
}


def _scrivi(tmp_path, stato):
    p = tmp_path / "eb_session.json"
    p.write_text(json.dumps(stato))
    return p


# --- lettura dei consensi -------------------------------------------------

def test_consensi_dal_formato_legacy_trova_entrambe_le_banche(tmp_path):
    p = _scrivi(tmp_path, STATO_LEGACY)
    elenco = consenso.consensi(consenso.carica(p))
    nomi = sorted(c.banca for c in elenco)
    assert nomi == ["Buddy Bank", "Revolut"]
    per_nome = {c.banca: c for c in elenco}
    assert per_nome["Revolut"].valid_until.date() == dt.date(2026, 9, 10)
    assert per_nome["Buddy Bank"].valid_until.date() == dt.date(2026, 12, 20)


def test_giorni_rimanenti_e_soglia():
    rev = consenso.Consenso(banca="Revolut", paese=None, valid_until=dt.datetime(2026, 9, 10, tzinfo=dt.timezone.utc), n_conti=None)
    assert consenso.giorni_rimanenti(rev, OGGI) == 7
    assert rev.in_scadenza(OGGI, soglia=21) is True
    assert rev.in_scadenza(OGGI, soglia=3) is False
    scaduto = consenso.Consenso(banca="X", paese=None, valid_until=dt.datetime(2026, 8, 20, tzinfo=dt.timezone.utc), n_conti=None)
    assert consenso.giorni_rimanenti(scaduto, OGGI) < 0
    assert scaduto.scaduto(OGGI) is True


def test_stato_senza_file_non_esplode(tmp_path):
    assert consenso.consensi(consenso.carica(tmp_path / "manca.json")) == []


# --- il cuore: il merge non deve perdere i conti dell'altra banca ---------

def test_unisci_sessione_conserva_i_conti_delle_altre_banche(tmp_path):
    stato = dict(STATO_LEGACY)
    nuovo = consenso.unisci_sessione(
        stato, banca="Revolut", paese="IT", session_id="sess-nuova",
        uids=["u1", "u2", "u3", "u4", "u5", "u6"],
        valid_until="2027-03-15T10:00:00Z", oggi=OGGI,
    )
    # il conto Buddybank NON deve sparire (il bug di link.py)
    assert "b1" in nuovo["account_uids"]
    assert set(nuovo["account_uids"]) == set(STATO_LEGACY["account_uids"])
    assert nuovo["banche"]["Revolut"]["valid_until"] == "2027-03-15T10:00:00Z"
    assert nuovo["banche"]["Revolut"]["account_uids"] == ["u1", "u2", "u3", "u4", "u5", "u6"]
    # lo stato originale non viene mutato sul posto
    assert "banche" not in stato


def test_unisci_sessione_aggiunge_conti_nuovi_senza_duplicati(tmp_path):
    stato = dict(STATO_LEGACY)
    nuovo = consenso.unisci_sessione(
        stato, banca="Revolut", paese="IT", session_id="s", uids=["u1", "u7"],
        valid_until="2027-03-15T10:00:00Z", oggi=OGGI,
    )
    assert nuovo["account_uids"].count("u1") == 1
    assert "u7" in nuovo["account_uids"] and "b1" in nuovo["account_uids"]


def test_dopo_il_merge_i_consensi_leggono_il_formato_nuovo(tmp_path):
    nuovo = consenso.unisci_sessione(
        dict(STATO_LEGACY), banca="Revolut", paese="IT", session_id="s", uids=["u1"],
        valid_until="2027-03-15T10:00:00Z", oggi=OGGI,
    )
    per_nome = {c.banca: c for c in consenso.consensi(nuovo)}
    assert per_nome["Revolut"].valid_until.date() == dt.date(2027, 3, 15)
    assert per_nome["Revolut"].n_conti == 1
    assert per_nome["Buddy Bank"].valid_until.date() == dt.date(2026, 12, 20)  # legacy preservato


# --- salvataggio: backup automatico, scrittura atomica, permessi ----------

@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes: Windows has no 0600")
def test_salva_crea_backup_e_non_perde_il_precedente(tmp_path):
    p = _scrivi(tmp_path, STATO_LEGACY)
    backup = consenso.salva_con_backup(p, {"account_uids": ["solo-questo"]}, oggi=OGGI)
    assert backup.exists()
    assert json.loads(backup.read_text()) == STATO_LEGACY      # il vecchio è al sicuro
    assert json.loads(p.read_text()) == {"account_uids": ["solo-questo"]}
    assert oct(p.stat().st_mode)[-3:] == "600"                  # Privacy: solo il proprietario


def test_salva_senza_file_preesistente_non_crea_backup(tmp_path):
    p = tmp_path / "eb_session.json"
    assert consenso.salva_con_backup(p, {"a": 1}, oggi=OGGI) is None
    assert json.loads(p.read_text()) == {"a": 1}


# --- CLI: stato leggibile, exit code utilizzabile da un timer -------------

def test_cli_stato_elenca_le_banche_e_segnala_la_scadenza(tmp_path, capsys):
    p = _scrivi(tmp_path, STATO_LEGACY)
    codice = consenso.main(["stato", "--file", str(p), "--giorni", "21"], oggi=OGGI)
    out = capsys.readouterr().out
    assert "Revolut" in out and "Buddy Bank" in out
    # 02/09 12:00Z -> 10/09 15:00Z = 8 giorni pieni (non 7: la scadenza è nel pomeriggio)
    assert "IN SCADENZA fra 8 giorni" in out
    assert codice == 1                     # 1 = c'è almeno un consenso in scadenza
    # Privacy: nessun segreto a video
    assert "sess-revolut-segreto" not in out and "sess-buddy-segreto" not in out
    assert "u1" not in out and "b1" not in out


def test_cli_stato_esce_zero_se_nulla_scade(tmp_path, capsys):
    stato = dict(STATO_LEGACY, _revolut_valid_until="2027-01-01T00:00:00Z")
    p = _scrivi(tmp_path, stato)
    assert consenso.main(["stato", "--file", str(p), "--giorni", "21"], oggi=OGGI) == 0


def test_cli_completa_usa_il_merge_e_scrive_il_backup(tmp_path, monkeypatch, capsys):
    p = _scrivi(tmp_path, STATO_LEGACY)
    monkeypatch.setattr(
        consenso, "_crea_sessione",
        lambda code: {"session_id": "nuova", "uids": ["u1", "u2"], "valid_until": "2027-03-15T10:00:00Z"},
    )
    codice = consenso.main(
        ["completa", "--file", str(p), "--banca", "Revolut", "--paese", "IT", "codice-abc"], oggi=OGGI
    )
    assert codice == 0
    finale = json.loads(p.read_text())
    assert "b1" in finale["account_uids"]                       # Buddybank salva
    assert finale["banche"]["Revolut"]["account_uids"] == ["u1", "u2"]
    assert list(tmp_path.glob("eb_session.*.bak.json"))          # backup creato
    out = capsys.readouterr().out
    assert "nuova" not in out                                    # Privacy: session_id mai a video


def test_cli_rinnova_stampa_url_e_non_tocca_il_file(tmp_path, monkeypatch, capsys):
    p = _scrivi(tmp_path, STATO_LEGACY)
    prima = p.read_text()
    monkeypatch.setattr(
        consenso, "_avvia_auth",
        lambda banca, paese, giorni: {"url": "https://consenso.example/abc", "valid_until": "2027-03-15T10:00:00Z"},
    )
    codice = consenso.main(["rinnova", "--file", str(p), "--banca", "Revolut", "--paese", "IT"], oggi=OGGI)
    assert codice == 0
    out = capsys.readouterr().out
    assert "https://consenso.example/abc" in out
    assert "completa" in out                                     # dice il passo successivo
    assert p.read_text() == prima                                # nessuna scrittura prima della SCA


def test_cli_comando_sconosciuto(tmp_path):
    with pytest.raises(SystemExit):
        consenso.main(["boh", "--file", str(tmp_path / "x.json")], oggi=OGGI)


def test_cli_senza_file_usa_il_default(monkeypatch, capsys, tmp_path):
    # regressione: con --file dichiarata sia nel parser padre sia nei sottocomandi,
    # l'invocazione `consenso stato` (senza --file) esplodeva con TypeError.
    default = tmp_path / "eb_session.json"
    default.write_text(json.dumps(STATO_LEGACY))
    monkeypatch.setattr(consenso, "STATE_FILE", default)
    assert consenso.main(["stato"], oggi=OGGI) == 1
    assert "Revolut" in capsys.readouterr().out


def test_consenso_avvisa_uses_consent_expiring(tmp_path, monkeypatch, capsys):
    inviate = []
    import core.notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda msg: inviate.append(msg) or ["email"])

    # nulla in scadenza -> nessun avviso, exit 0, nessun rumore
    p = _scrivi(tmp_path, dict(STATO_LEGACY, _revolut_valid_until="2027-01-01T00:00:00Z"))
    assert consenso.main(["avvisa", "--file", str(p)], oggi=OGGI) == 0
    assert inviate == [] and capsys.readouterr().out == ""

    # Revolut in scadenza -> un avviso `consent_expiring` con istruzioni, exit 1
    sotto = tmp_path / "b"
    sotto.mkdir()
    p2 = _scrivi(sotto, STATO_LEGACY)
    assert consenso.main(["avvisa", "--file", str(p2)], oggi=OGGI) == 1
    assert len(inviate) == 1
    msg = inviate[0]
    assert msg.type == "consent_expiring"
    assert "consensi bancari in scadenza" in msg.title.lower()
    assert "Revolut" in msg.text and "rinnova --banca" in msg.text
    assert "sess-revolut-segreto" not in msg.text          # mai a video


def test_cli_avvisa_solo_stampa_non_invia(tmp_path, monkeypatch, capsys):
    import core.notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify",
                        lambda *a, **k: pytest.fail("non deve inviare con --solo-stampa"))
    p = _scrivi(tmp_path, STATO_LEGACY)
    assert consenso.main(["avvisa", "--file", str(p), "--solo-stampa"], oggi=OGGI) == 1
    assert "Revolut" in capsys.readouterr().out


# --- potatura degli uid morti dopo un rinnovo ---
# Rinnovando UNA banca, l'ASPSP emette uid NUOVI per i suoi conti: i vecchi tornano 401.
# Il merge additivo (giusto tra banche diverse) li accumulerebbe, vivi e morti insieme.

def test_pota_rimuove_solo_gli_uid_definitivamente_invalidi():
    sonda = {"a": 200, "b": 401, "c": 403, "d": 404, "e": 200}.get
    tenuti, rimossi = consenso.pota_uids_non_validi(["a", "b", "c", "d", "e"], sonda)
    assert tenuti == ["a", "e"]
    assert sorted(rimossi) == ["b", "c", "d"]


def test_pota_non_rimuove_mai_su_errori_transitori():
    # 429/5xx/None = non lo sappiamo: si TIENE (togliere un conto buono e' peggio)
    sonda = {"a": 429, "b": 500, "c": None, "d": 401}.get
    tenuti, rimossi = consenso.pota_uids_non_validi(["a", "b", "c", "d"], sonda)
    assert tenuti == ["a", "b", "c"]
    assert rimossi == ["d"]


def test_completa_pota_i_vecchi_uid_della_stessa_banca(tmp_path, monkeypatch, capsys):
    p = _scrivi(tmp_path, STATO_LEGACY)          # 7 uid: u1..u6 (Revolut) + b1 (Buddy)
    monkeypatch.setattr(
        consenso, "_crea_sessione",
        lambda code: {"session_id": "s", "uids": ["n1", "n2"], "valid_until": "2026-12-24T10:00:00Z"},
    )
    # i vecchi Revolut sono morti, il Buddybank e i nuovi sono vivi
    monkeypatch.setattr(consenso, "_sonda_uid",
                        lambda uid: 401 if uid.startswith("u") else 200)
    assert consenso.main(["completa", "--file", str(p), "--banca", "Revolut", "codice"], oggi=OGGI) == 0
    finale = json.loads(p.read_text())
    assert finale["account_uids"] == ["b1", "n1", "n2"]     # niente u1..u6
    assert finale["banche"]["Revolut"]["account_uids"] == ["n1", "n2"]
    out = capsys.readouterr().out
    assert "6" in out and "validi" in out.lower()


def test_completa_senza_pulizia_conserva_tutto(tmp_path, monkeypatch):
    p = _scrivi(tmp_path, STATO_LEGACY)
    monkeypatch.setattr(consenso, "_crea_sessione",
                        lambda code: {"session_id": "s", "uids": ["n1"], "valid_until": None})
    monkeypatch.setattr(consenso, "_sonda_uid",
                        lambda uid: pytest.fail("con --no-pulizia non deve sondare nulla"))
    assert consenso.main(["completa", "--file", str(p), "--banca", "Revolut", "--no-pulizia", "codice"],
                         oggi=OGGI) == 0
    assert len(json.loads(p.read_text())["account_uids"]) == 8


def test_durata_default_e_90_giorni_non_180():
    # 180 giorni -> Revolut rispose `error=invalid_request` (PSD2: ri-autenticazione a 90 giorni)
    assert consenso.DURATA_GIORNI_DEFAULT == 90


def test_cli_pulisci_rimuove_i_morti_e_fa_il_backup(tmp_path, monkeypatch, capsys):
    p = _scrivi(tmp_path, dict(STATO_LEGACY, banche={"Revolut": {"account_uids": ["u1", "u2"]}}))
    monkeypatch.setattr(consenso, "_sonda_uid", lambda uid: 401 if uid.startswith("u") else 200)
    assert consenso.main(["pulisci", "--file", str(p)], oggi=OGGI) == 0
    finale = json.loads(p.read_text())
    assert finale["account_uids"] == ["b1"]
    assert finale["banche"]["Revolut"]["account_uids"] == []   # ripulito anche per-banca
    assert list(tmp_path.glob("eb_session.*.bak.json"))


def test_cli_pulisci_dry_run_non_scrive(tmp_path, monkeypatch, capsys):
    p = _scrivi(tmp_path, STATO_LEGACY)
    prima = p.read_text()
    monkeypatch.setattr(consenso, "_sonda_uid", lambda uid: 401)
    assert consenso.main(["pulisci", "--file", str(p), "--dry-run"], oggi=OGGI) == 0
    assert p.read_text() == prima
    assert "dry-run" in capsys.readouterr().out


def test_cli_codice_sbagliato_messaggio_leggibile_non_traceback(tmp_path, monkeypatch, capsys):
    p = _scrivi(tmp_path, STATO_LEGACY)
    def _boom(code):
        raise RuntimeError('EB /sessions HTTP 422: {"error":"WRONG_AUTHORIZATION_CODE"}')
    monkeypatch.setattr(consenso, "_crea_sessione", _boom)
    assert consenso.main(["completa", "--file", str(p), "--banca", "Revolut", "x"], oggi=OGGI) == 2
    out = capsys.readouterr().out
    assert "ERRORE" in out and "redirect" in out
    assert p.read_text() == json.dumps(STATO_LEGACY)      # nulla scritto


# --- durata per banca e sonda limitata alla stessa banca -------------

STATO_TRE_BANCHE = {
    "account_uids": ["r-old-1", "r-old-2", "b1", "p1"],
    "banche": {
        "Revolut": {"paese": "IT", "session_id": "sess-rev-segreto",
                    "account_uids": ["r-old-1", "r-old-2"], "valid_until": "2026-12-24T10:00:00Z"},
        "Buddy Bank": {"paese": "IT", "session_id": "sess-buddy-segreto",
                       "account_uids": ["b1"], "valid_until": "2027-03-24T10:00:00Z"},
        "PayPal": {"paese": "IT", "session_id": "sess-paypal-segreto",
                   "account_uids": ["p1"], "valid_until": "2027-04-25T10:00:00Z"},
    },
}


def test_durata_per_banca_paypal_180_revolut_90():
    assert consenso.durata_giorni("PayPal") == 180
    assert consenso.durata_giorni("Revolut") == 90
    assert consenso.durata_giorni("Banca Sconosciuta") == consenso.DURATA_GIORNI_DEFAULT == 90


@pytest.mark.parametrize("argv, attesi", [
    (["--banca", "PayPal"], 180),
    (["--banca", "Revolut"], 90),
    (["--banca", "PayPal", "--giorni-durata", "60"], 60),       # il flag esplicito vince
])
def test_rinnova_chiede_la_durata_della_banca(tmp_path, monkeypatch, capsys, argv, attesi):
    p = _scrivi(tmp_path, STATO_TRE_BANCHE)
    chiesti = []
    monkeypatch.setattr(consenso, "_avvia_auth", lambda banca, paese, giorni: (
        chiesti.append(giorni) or {"url": "https://consenso.example/x", "valid_until": None}))
    assert consenso.main(["rinnova", "--file", str(p), *argv], oggi=OGGI) == 0
    assert chiesti == [attesi]


def test_completa_revolut_sonda_solo_gli_uid_revolut(tmp_path, monkeypatch, capsys):
    p = _scrivi(tmp_path, STATO_TRE_BANCHE)
    monkeypatch.setattr(consenso, "_crea_sessione", lambda code: {
        "session_id": "sess-nuova-segreta", "uids": ["r-new"], "valid_until": "2027-01-25T10:00:00Z"})
    sondati = []
    monkeypatch.setattr(consenso, "_sonda_uid", lambda uid: sondati.append(uid) or 401)
    assert consenso.main(["completa", "--file", str(p), "--banca", "Revolut", "codice"],
                         oggi=OGGI) == 0
    assert sorted(sondati) == ["r-old-1", "r-old-2"]            # 0 uid PayPal, 0 Buddy
    finale = json.loads(p.read_text())
    assert finale["account_uids"] == ["b1", "p1", "r-new"]
    assert finale["banche"]["PayPal"]["account_uids"] == ["p1"]
    out = capsys.readouterr().out
    for segreto in ("sess-nuova-segreta", "sess-paypal-segreto", "r-new", "p1"):
        assert segreto not in out                                # canarino


def test_completa_banca_nuova_senza_record_non_sonda_le_altre_banche(tmp_path, monkeypatch):
    stato = json.loads(json.dumps(STATO_TRE_BANCHE))
    del stato["banche"]["PayPal"]
    stato["account_uids"].remove("p1")
    p = _scrivi(tmp_path, stato)
    monkeypatch.setattr(consenso, "_crea_sessione", lambda code: {
        "session_id": "s", "uids": ["p1"], "valid_until": "2027-04-25T10:00:00Z"})
    monkeypatch.setattr(consenso, "_sonda_uid",
                        lambda uid: pytest.fail(f"non doveva sondare {uid}: è di un'altra banca"))
    assert consenso.main(["completa", "--file", str(p), "--banca", "PayPal", "codice"],
                         oggi=OGGI) == 0
    assert json.loads(p.read_text())["account_uids"] == ["r-old-1", "r-old-2", "b1", "p1"]


def test_innesto_paypal_dalla_sessione_della_sonda_senza_chiamate(tmp_path):
    # Riusa la sessione buona della sonda: unisci_sessione + salva_con_backup, 0 chiamate
    p = _scrivi(tmp_path, {k: v for k, v in STATO_TRE_BANCHE.items()})
    stato = consenso.carica(p)
    del stato["banche"]["PayPal"]
    stato["account_uids"].remove("p1")
    nuovo = consenso.unisci_sessione(stato, banca="PayPal", paese="IT", session_id="s-sonda",
                                     uids=["p1"], valid_until="2027-04-25T10:00:00Z", oggi=OGGI)
    consenso.salva_con_backup(p, nuovo, oggi=OGGI)
    finale = consenso.carica(p)
    assert finale["account_uids"] == ["r-old-1", "r-old-2", "b1", "p1"]
    assert {c.banca for c in consenso.consensi(finale)} == {"Revolut", "Buddy Bank", "PayPal"}
    assert list(tmp_path.glob("eb_session.*.bak.json"))


# --- rinnovo ANTICIPATO (vecchi uid ancora vivi) e comandi da container ------
# In un rinnovo prima della scadenza gli uid vecchi rispondono ancora 200: la sonda li tiene,
# ma il record della banca non li ha piu' e resterebbero orfani in `account_uids`.
# Restano «in uscita» fino alla scadenza del vecchio consenso, e nessun run li chiama.

def _rinnovo_anticipato(tmp_path, monkeypatch):
    p = _scrivi(tmp_path, STATO_TRE_BANCHE)          # Revolut vecchio: valido fino al 2026-12-24
    monkeypatch.setattr(consenso, "_crea_sessione", lambda code: {
        "session_id": "s", "uids": ["r-new"], "valid_until": "2027-03-18T10:00:00Z"})
    monkeypatch.setattr(consenso, "_sonda_uid", lambda uid: 200)   # i vecchi sono ancora vivi
    assert consenso.main(["completa", "--file", str(p), "--banca", "Revolut", "codice"],
                         oggi=OGGI) == 0
    return p


def test_completa_anticipato_mette_i_vecchi_uid_in_uscita(tmp_path, monkeypatch):
    finale = json.loads(_rinnovo_anticipato(tmp_path, monkeypatch).read_text())
    rev = finale["banche"]["Revolut"]
    assert rev["account_uids"] == ["r-new"]
    assert rev["in_uscita"] == {"account_uids": ["r-old-1", "r-old-2"],
                                "valid_until": "2026-12-24T10:00:00Z"}
    assert finale["account_uids"] == ["r-old-1", "r-old-2", "b1", "p1", "r-new"]


def test_uids_attivi_scarta_subito_gli_uid_in_uscita(tmp_path, monkeypatch):
    finale = json.loads(_rinnovo_anticipato(tmp_path, monkeypatch).read_text())
    assert consenso.uids_attivi(finale) == ["b1", "p1", "r-new"]


def test_pulisci_dopo_la_scadenza_toglie_gli_uid_in_uscita_senza_sondarli(tmp_path, monkeypatch, capsys):
    p = _rinnovo_anticipato(tmp_path, monkeypatch)
    sondati = []
    monkeypatch.setattr(consenso, "_sonda_uid", lambda uid: sondati.append(uid) or 200)
    dopo = dt.datetime(2026, 12, 25, tzinfo=dt.timezone.utc)
    assert consenso.main(["pulisci", "--file", str(p)], oggi=dopo) == 0
    finale = json.loads(p.read_text())
    assert finale["account_uids"] == ["b1", "p1", "r-new"]
    assert "in_uscita" not in finale["banche"]["Revolut"]
    assert not set(sondati) & {"r-old-1", "r-old-2"}          # scaduti: niente quota PSD2 sprecata


def test_completa_successivo_toglie_gli_uid_in_uscita_scaduti(tmp_path, monkeypatch):
    p = _rinnovo_anticipato(tmp_path, monkeypatch)
    monkeypatch.setattr(consenso, "_crea_sessione", lambda code: {
        "session_id": "s2", "uids": ["b2"], "valid_until": "2027-06-20T10:00:00Z"})
    dopo = dt.datetime(2027, 3, 20, tzinfo=dt.timezone.utc)
    assert consenso.main(["completa", "--file", str(p), "--banca", "Buddy Bank", "codice"],
                         oggi=dopo) == 0
    finale = json.loads(p.read_text())
    assert not {"r-old-1", "r-old-2"} & set(finale["account_uids"])
    assert "in_uscita" not in finale["banche"]["Revolut"]


def test_stato_mostra_gli_uid_in_uscita(tmp_path, monkeypatch, capsys):
    p = _rinnovo_anticipato(tmp_path, monkeypatch)
    capsys.readouterr()
    consenso.main(["stato", "--file", str(p)], oggi=OGGI)
    out = capsys.readouterr().out
    assert "2 vecchi fino al 2026-12-24" in out
    assert "r-old" not in out                                    # canarino


def test_i_comandi_suggeriti_passano_dal_servizio_cli_di_compose(tmp_path, monkeypatch, capsys):
    # i suggerimenti stampati sono comandi `docker compose run --rm cli` (nessuno script che non esiste)
    p = _scrivi(tmp_path, STATO_TRE_BANCHE)
    monkeypatch.setattr(consenso, "_avvia_auth", lambda banca, paese, giorni: {
        "url": "https://consenso.example/x", "valid_until": None})
    consenso.main(["stato", "--file", str(p), "--giorni", "120"], oggi=OGGI)
    consenso.main(["avvisa", "--file", str(p), "--giorni", "120", "--solo-stampa"], oggi=OGGI)
    consenso.main(["rinnova", "--file", str(p), "--banca", "Revolut"], oggi=OGGI)
    (tmp_path / "completa").mkdir()
    _rinnovo_anticipato(tmp_path / "completa", monkeypatch)
    out = capsys.readouterr().out
    assert ".venv/bin/python" not in out
    assert "scripts/eb.sh" not in out
    assert 'docker compose run --rm cli enablebanking consenso rinnova --banca "Revolut"' in out
    assert "docker compose run --rm cli enablebanking consenso completa --banca" in out
    assert "docker compose run --rm cli enablebanking link fetch" in out


# --- i18n: ogni messaggio passa dal catalogo, in en e in it ---------------------------

_TUTTE_LE_LINGUE = ("en", "it")


def _uscita_di_tutti_i_comandi(tmp_path, monkeypatch, capsys) -> str:
    """Stampa dei comandi che parlano all'utente, con le chiamate alla banca simulate."""
    import core.notify as notify_mod

    monkeypatch.setattr(notify_mod, "notify", lambda msg: ["email"])
    monkeypatch.setattr(consenso, "_avvia_auth", lambda banca, paese, giorni: {
        "url": "https://consenso.example/x", "valid_until": "2026-12-01T00:00:00Z"})
    monkeypatch.setattr(consenso, "_sonda_uid", lambda uid: 404)
    p = _scrivi(tmp_path, STATO_TRE_BANCHE)
    capsys.readouterr()
    for argv in (["stato", "--giorni", "120"], ["avvisa", "--giorni", "120", "--solo-stampa"],
                 ["avvisa", "--giorni", "120"], ["pulisci", "--dry-run"], ["pulisci"],
                 ["rinnova", "--banca", "Revolut"]):
        consenso.main([argv[0], "--file", str(p), *argv[1:]], oggi=OGGI)
    (tmp_path / "completa").mkdir()
    _rinnovo_anticipato(tmp_path / "completa", monkeypatch)
    return capsys.readouterr().out


@pytest.mark.parametrize("lang", _TUTTE_LE_LINGUE)
def test_i_messaggi_non_nominano_la_macchina_dell_autore(tmp_path, monkeypatch, capsys, lang):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    out = _uscita_di_tutti_i_comandi(tmp_path, monkeypatch, capsys)
    assert "Sul Pi" not in out and "On the Pi" not in out
    assert "~/" not in out and "aerarium-saturni" not in out
    assert 'docker compose run --rm cli enablebanking consenso rinnova --banca "' in out


def test_in_inglese_il_testo_e_inglese(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    out = _uscita_di_tutti_i_comandi(tmp_path, monkeypatch, capsys)
    assert "Enable Banking consents (today 2026-09-02, threshold 120 days):" in out
    assert "EXPIRING in" in out or "EXPIRED" in out
    assert "Requested expiry:" in out and "complete strong authentication" in out
    assert "Suggested check:" in out and "Bank consents (Enable Banking) to renew:" in out
    for italiano in ("Consensi", "scadenza", "Apri questo", "Nessun", "Rimossi", "Verifica consigliata"):
        assert italiano not in out


def test_in_italiano_il_testo_e_italiano(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("APP_LANGUAGE", "it")
    out = _uscita_di_tutti_i_comandi(tmp_path, monkeypatch, capsys)
    assert "Consensi Enable Banking (oggi 2026-09-02, soglia 120 giorni):" in out
    assert "Apri questo URL" in out and "Verifica consigliata:" in out
    assert "Dalla cartella del progetto, per ciascuna banca in elenco:" in out
    for inglese in ("Requested expiry", "Suggested check", "To renew:", "EXPIRING"):
        assert inglese not in out


@pytest.mark.parametrize("lang", _TUTTE_LE_LINGUE)
def test_nessun_segnaposto_resta_vuoto(tmp_path, monkeypatch, capsys, lang):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    out = _uscita_di_tutti_i_comandi(tmp_path, monkeypatch, capsys)
    assert "{" not in out and "enablebanking.consenso." not in out


def test_ogni_chiave_usata_esiste_nei_due_cataloghi():
    import re
    from pathlib import Path

    sorgente = Path(consenso.__file__).read_text(encoding="utf-8")
    usate = set(re.findall(r"""\bt\(\s*["'](enablebanking\.consenso\.[a-z_.0-9]+)["']""", sorgente))
    assert len(usate) > 30                                  # la scansione non e' cieca
    cataloghi = Path(consenso.__file__).parent / "locales"
    for lang in _TUTTE_LE_LINGUE:
        voci = json.loads((cataloghi / f"{lang}.json").read_text(encoding="utf-8"))
        assert not usate - set(voci), f"{lang}: chiavi mancanti {sorted(usate - set(voci))}"
        # `<chiave>_one` e' la forma singolare, scelta in codice accanto a `<chiave>`
        proprie = {k for k in voci if k.startswith("enablebanking.consenso.")
                   and not (k.endswith("_one") and k[:-4] in usate)}
        assert not proprie - usate, f"{lang}: chiavi mai usate {sorted(proprie - usate)}"


@pytest.mark.parametrize("lang", _TUTTE_LE_LINGUE)
def test_il_codice_sbagliato_spiega_dove_trovarlo(tmp_path, monkeypatch, capsys, lang):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    p = _scrivi(tmp_path, STATO_LEGACY)

    def _boom(code):
        raise RuntimeError('EB /sessions HTTP 422: {"error":"WRONG_AUTHORIZATION_CODE"}')

    monkeypatch.setattr(consenso, "_crea_sessione", _boom)
    assert consenso.main(["completa", "--file", str(p), "--banca", "Revolut", "x"], oggi=OGGI) == 2
    out = capsys.readouterr().out
    assert out.startswith("ERROR:" if lang == "en" else "ERRORE:")
    assert "`code=`" in out and "`rinnova`" in out


@pytest.mark.parametrize("lang", _TUTTE_LE_LINGUE)
def test_la_guida_dei_comandi_e_nella_lingua_scelta(monkeypatch, capsys, lang):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    with pytest.raises(SystemExit):
        consenso.main(["--help"], oggi=OGGI)
    out = capsys.readouterr().out
    attesa = "Expiry dates and renewal" if lang == "en" else "Scadenze e rinnovo"
    assert attesa in out


@pytest.mark.parametrize("lang, atteso", [("en", "EXPIRING in 1 day"), ("it", "IN SCADENZA fra 1 giorno")])
def test_il_singolare_non_dice_1_giorni(tmp_path, monkeypatch, capsys, lang, atteso):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    p = _scrivi(tmp_path, STATO_LEGACY)
    # 2026-09-10T15:00Z (Revolut) is 1 full day after this instant
    consenso.main(["stato", "--file", str(p)], oggi=dt.datetime(2026, 9, 9, 12, 0, tzinfo=dt.timezone.utc))
    assert atteso in capsys.readouterr().out
