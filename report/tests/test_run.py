# Test del job one-shot del riepilogo mensile (report/run.py).
# NESSUN database e NESSUNA rete: fact-pack dalla fixture (monkeypatch di
# costruisci_fact_pack), connessione DB finta, notify() registrato/forzato
# a fallire. Il motore LLM usato e' il MotoreMock (REPORT_LLM_PROVIDER=mock).

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import pytest

import report.run as run
from core import settings
from core.notify import DeliveryError, get_alert_type
from report.llm import ENV_PROVIDER

FIXTURE = Path(__file__).parent / "fixtures" / "fact_pack_esempio.json"
REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def fact_pack() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture()
def pipeline_finta(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fact_pack: dict
) -> dict:
    """Cabla il job su una pipeline finta: DB finto, fact-pack dalla fixture,
    invio registrato, fallback su tmp. Restituisce il registro delle chiamate."""
    registro: dict = {"mesi_fact_pack": [], "invii": [], "messaggi": [], "registrati": []}

    # Niente .env reale nei test (determinismo): il loader diventa un no-op.
    monkeypatch.setattr(run.monthly_report, "_load_dotenv", lambda: None)

    # Connessione DB finta: un context manager con dentro un oggetto qualsiasi.
    monkeypatch.setattr(
        run, "_apri_connessione",
        lambda sola_lettura=True: contextlib.nullcontext(object()),
    )

    def finto_fact_pack(conn, mese: str) -> dict:
        registro["mesi_fact_pack"].append(mese)
        return fact_pack

    monkeypatch.setattr(run, "costruisci_fact_pack", finto_fact_pack)

    def finto_notify(messaggio) -> list[str]:
        # Come il router: un tipo disattivato non invia nulla.
        if not settings.get(get_alert_type(messaggio.type).enabled_setting):
            return []
        registro["messaggi"].append(messaggio)
        registro["invii"].append((messaggio.title, messaggio.html))
        return ["email"]

    monkeypatch.setattr(run, "notify", finto_notify)

    # Stato operativo: nessun DB. Nessun "updated" gia' inviato; gli invii si registrano qui.
    registro["updated_gia_inviato"] = False
    monkeypatch.setattr(run, "updated_report_exists",
                        lambda conn, mese: registro["updated_gia_inviato"])
    monkeypatch.setattr(run, "record_report_sent",
                        lambda conn, *args: registro["registrati"].append(args))
    monkeypatch.setenv("APP_LANGUAGE", "en")
    monkeypatch.delenv("NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED", raising=False)

    # Fallback d'errore su directory temporanea (mai su data/ reale nei test).
    monkeypatch.setattr(run, "FALLBACK_DIR", tmp_path / "report-fallback")

    # Default: nessun motore LLM configurato (fail-soft gia' a monte).
    monkeypatch.delenv(ENV_PROVIDER, raising=False)

    return registro


# ----------------------------------------------------------------- happy path


def test_happy_path_invia_email_con_mock(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_PROVIDER, "mock")
    esito = run.main(["--mese", "2026-06"])
    assert esito == 0
    assert pipeline_finta["mesi_fact_pack"] == ["2026-06"]
    assert len(pipeline_finta["invii"]) == 1
    titolo, html = pipeline_finta["invii"][0]
    assert titolo == "Monthly summary: June 2026"
    # L'HTML e' il rendering del fact-pack CON il commento del MotoreMock.
    assert "AERARIUM SATURNI" in html
    assert "[MOCK] Test comment for the month 2026-06" in html


def test_mese_default_e_il_mese_precedente(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Senza --mese il job usa il mese solare precedente (delegato ad analytics).
    monkeypatch.setattr(
        run.monthly_report, "_mese_precedente", lambda oggi: "2026-06"
    )
    esito = run.main([])
    assert esito == 0
    assert pipeline_finta["mesi_fact_pack"] == ["2026-06"]


# -------------------------------------------------------------------- dry-run


def test_dry_run_scrive_html_e_non_tocca_smtp(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def invio_vietato(messaggio) -> list[str]:
        raise AssertionError("--dry-run NON deve inviare nulla")

    monkeypatch.setattr(run, "notify", invio_vietato)
    monkeypatch.setenv(ENV_PROVIDER, "mock")

    destinazione = tmp_path / "riepilogo.html"
    esito = run.main(["--mese", "2026-06", "--dry-run", str(destinazione)])
    assert esito == 0
    contenuto = destinazione.read_text(encoding="utf-8")
    assert "AERARIUM SATURNI" in contenuto
    assert "[MOCK] Test comment for the month 2026-06" in contenuto


def test_dry_run_crea_le_directory_intermedie(
    pipeline_finta: dict, tmp_path: Path
) -> None:
    destinazione = tmp_path / "sotto" / "cartella" / "riepilogo.html"
    esito = run.main(["--mese", "2026-06", "--dry-run", str(destinazione)])
    assert esito == 0
    assert destinazione.is_file()


def test_dry_run_funziona_senza_config_smtp(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Nessuna REPORT_SMTP_*: il dry-run non deve chiedere configurazione SMTP.
    from report.send import ENV_FROM, ENV_HOST, ENV_TO

    for chiave in (ENV_HOST, ENV_FROM, ENV_TO):
        monkeypatch.delenv(chiave, raising=False)
    destinazione = tmp_path / "riepilogo.html"
    assert run.main(["--mese", "2026-06", "--dry-run", str(destinazione)]) == 0
    assert destinazione.is_file()


# -------------------------------------------------------------- fail-soft LLM


def test_fail_soft_provider_sconosciuto(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    # crea_motore alza ValueError: il job NON muore, l'email parte senza commento.
    monkeypatch.setenv(ENV_PROVIDER, "frullatore")
    esito = run.main(["--mese", "2026-06"])
    assert esito == 0
    _, html = pipeline_finta["invii"][0]
    assert "AI comment is not available this month" in html


def test_fail_soft_provider_non_implementato(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ollama → NotImplementedError : stessa degradazione.
    # (claude NON si usa qui: ora è un motore REALE — nella suite
    # invocherebbe la CLI vera, vietato.)
    monkeypatch.setenv(ENV_PROVIDER, "ollama")
    esito = run.main(["--mese", "2026-06"])
    assert esito == 0
    _, html = pipeline_finta["invii"][0]
    assert "AI comment is not available this month" in html


def test_fail_soft_motore_che_esplode_a_runtime(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    class MotoreRotto:
        def commenta(self, fact_pack: dict) -> str:
            raise RuntimeError("timeout del modello")

    monkeypatch.setattr(run, "crea_motore", lambda: MotoreRotto())
    esito = run.main(["--mese", "2026-06"])
    assert esito == 0
    _, html = pipeline_finta["invii"][0]
    assert "AI comment is not available this month" in html


def test_fail_soft_nessun_provider_configurato(pipeline_finta: dict) -> None:
    # REPORT_LLM_PROVIDER assente: crea_motore → None, email senza commento.
    esito = run.main(["--mese", "2026-06"])
    assert esito == 0
    _, html = pipeline_finta["invii"][0]
    assert "AI comment is not available this month" in html


# ------------------------------------------------------------- fail-loud SMTP


def test_fail_loud_invio_fallito_salva_fallback(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def invio_rotto(messaggio) -> list[str]:
        raise DeliveryError([], {"email": "connessione rifiutata"})

    monkeypatch.setattr(run, "notify", invio_rotto)
    monkeypatch.setenv(ENV_PROVIDER, "mock")

    esito = run.main(["--mese", "2026-06"])
    assert esito != 0        # visibile al Task Scheduler (LastTaskResult != 0)
    assert esito == 4        # codice dedicato all'invio fallito

    fallback = tmp_path / "report-fallback" / "2026-06.html"
    assert fallback.is_file()
    contenuto = fallback.read_text(encoding="utf-8")
    # Il mese non e' perso: l'HTML completo e' su disco, rieseguibile a mano.
    assert "AERARIUM SATURNI" in contenuto
    assert "[MOCK] Test comment for the month 2026-06" in contenuto


def test_fallback_dir_e_git_ignored() -> None:
    # data/ (e quindi data/report-fallback/) NON va mai versionata.
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    righe = [r.strip() for r in gitignore.splitlines()]
    assert "data/" in righe
    # E il default del job punta proprio li' dentro.
    assert Path("data") in run.FALLBACK_DIR.parents


# ------------------------------------------------------------ errori di input


def test_mese_non_valido_esce_2(pipeline_finta: dict) -> None:
    esito = run.main(["--mese", "2026-13"])
    assert esito == 2
    assert pipeline_finta["mesi_fact_pack"] == []   # mai arrivati al DB


def test_config_db_mancante_esce_2(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def connessione_senza_config():
        raise RuntimeError("Variabili d'ambiente mancanti: POSTGRES_PASSWORD")

    monkeypatch.setattr(run, "_apri_connessione", lambda sola_lettura=True: connessione_senza_config())
    assert run.main(["--mese", "2026-06"]) == 2


def test_errore_db_esce_3(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def connessione_rotta():
        raise ConnectionError("postgres irraggiungibile")

    monkeypatch.setattr(run, "_apri_connessione", lambda sola_lettura=True: connessione_rotta())
    assert run.main(["--mese", "2026-06"]) == 3


# ------------------------------------------------- guardiano: --updated, notify, registrazione


def test_run_updated_already_sent_skips(pipeline_finta: dict) -> None:
    pipeline_finta["updated_gia_inviato"] = True
    assert run.main(["--mese", "2026-06", "--updated"]) == 0
    assert pipeline_finta["mesi_fact_pack"] == [] and pipeline_finta["messaggi"] == []
    assert pipeline_finta["registrati"] == []


def test_run_updated_sends_resend_type_and_records(pipeline_finta: dict, fact_pack: dict) -> None:
    fact_pack["meta"]["manual_sources"] = [
        {"provider_id": "alpiancsv", "name": "Alpian", "last_upload": None,
         "last_movement": None, "complete": True, "banks": []}]
    assert run.main(["--mese", "2026-06", "--updated"]) == 0
    [msg] = pipeline_finta["messaggi"]
    assert msg.type == "monthly_report_resend"
    assert msg.title == "Monthly summary (updated): June 2026"
    assert "Updated summary, sent on" in msg.html
    assert pipeline_finta["registrati"] == [("2026-06", "updated", [], 0)]


def test_run_records_normal_send(pipeline_finta: dict, fact_pack: dict) -> None:
    fact_pack["meta"]["manual_sources"] = [
        {"provider_id": "alpiancsv", "name": "Alpian", "last_upload": None,
         "last_movement": None, "complete": False, "banks": []},
        {"provider_id": "other", "name": "Other", "last_upload": None,
         "last_movement": None, "complete": True, "banks": []}]
    fact_pack["meta"]["open_incidents"] = [{"key": "a", "title": "A", "detail": None,
                                            "fix_steps": None, "opened_at": None}]
    assert run.main(["--mese", "2026-06"]) == 0
    [msg] = pipeline_finta["messaggi"]
    assert msg.type == "monthly_report" and msg.text and msg.url is None
    assert "Updated summary" not in msg.html
    assert pipeline_finta["registrati"] == [("2026-06", "normal", ["alpiancsv"], 1)]


def test_run_banner_disabled_records_no_flagged_source(
    pipeline_finta: dict, fact_pack: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED", "false")
    fact_pack["meta"]["manual_sources"] = [
        {"provider_id": "alpiancsv", "name": "Alpian", "last_upload": None,
         "last_movement": None, "complete": False, "banks": []}]
    assert run.main(["--mese", "2026-06"]) == 0
    assert pipeline_finta["registrati"] == [("2026-06", "normal", [], 0)]


def test_run_url_from_app_base_url(pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_BASE_URL", "https://dash.example.test")
    assert run.main(["--mese", "2026-06"]) == 0
    assert pipeline_finta["messaggi"][0].url == "https://dash.example.test"


def test_run_dry_run_records_nothing(pipeline_finta: dict, tmp_path: Path) -> None:
    assert run.main(["--mese", "2026-06", "--dry-run", str(tmp_path / "r.html")]) == 0
    assert pipeline_finta["registrati"] == [] and pipeline_finta["messaggi"] == []


def test_run_no_channel_delivered_falls_back_and_exits_4(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def nessun_canale(messaggio) -> list[str]:
        raise DeliveryError([], {"email": "SMTP down", "webhook": "timeout"})

    monkeypatch.setattr(run, "notify", nessun_canale)
    assert run.main(["--mese", "2026-06"]) == 4
    assert (tmp_path / "report-fallback" / "2026-06.html").is_file()
    assert pipeline_finta["registrati"] == []


def test_run_partial_delivery_counts_as_sent(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def parziale(messaggio) -> list[str]:
        raise DeliveryError(["webhook"], {"email": "SMTP down"})

    monkeypatch.setattr(run, "notify", parziale)
    assert run.main(["--mese", "2026-06"]) == 0
    assert not (tmp_path / "report-fallback").exists()
    assert len(pipeline_finta["registrati"]) == 1


def test_run_type_disabled_sends_nothing_and_exits_0(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NOTIFY_MONTHLY_REPORT_ENABLED", "false")
    assert run.main(["--mese", "2026-06"]) == 0
    assert pipeline_finta["messaggi"] == [] and pipeline_finta["registrati"] == []


def test_run_record_failure_does_not_fail_the_run(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def registro_rotto(conn, *args) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(run, "record_report_sent", registro_rotto)
    assert run.main(["--mese", "2026-06"]) == 0
    assert len(pipeline_finta["messaggi"]) == 1


def test_run_record_uses_a_writable_connection(
    pipeline_finta: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    aperture: list[bool] = []

    def apri(sola_lettura: bool = True):
        aperture.append(sola_lettura)
        return contextlib.nullcontext(object())

    monkeypatch.setattr(run, "_apri_connessione", apri)
    assert run.main(["--mese", "2026-06"]) == 0
    assert aperture == [True, False]


def test_report_catalogs_are_complete_and_registered() -> None:
    from core import i18n

    assert i18n.catalog_problems() == []
    assert i18n.t("report.subject", "it", month="x") == "Riepilogo mensile: x"


# ------------------------------------------------------------ job_runs (Task 6)


@pytest.fixture()
def job_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """SQLite al posto di Postgres per la registrazione dei run; ritorna il lettore."""
    import sqlite3

    from core import jobs

    percorso = tmp_path / "monitor.db"
    schema = REPO_ROOT / "core" / "tests" / "schema_monitor_sqlite.sql"
    conn = sqlite3.connect(percorso)
    conn.executescript(schema.read_text(encoding="utf-8"))
    conn.close()
    monkeypatch.setattr(jobs, "_open_postgres", lambda: sqlite3.connect(percorso))

    def leggi():
        c = sqlite3.connect(percorso)
        try:
            return c.execute("SELECT job, status, error FROM job_runs ORDER BY id").fetchall()
        finally:
            c.close()

    return leggi


def test_report_run_records_job(pipeline_finta: dict, job_runs, monkeypatch) -> None:
    assert run.main(["--mese", "2026-06"]) == 0

    def invio_fallito(messaggio) -> list[str]:
        raise DeliveryError([], {"email": "smtp giu'"})

    monkeypatch.setattr(run, "notify", invio_fallito)
    assert run.main(["--mese", "2026-06"]) == 4
    assert job_runs() == [("report", "ok", None), ("report", "failed", "exit code 4")]


def test_report_dry_run_records_nothing(pipeline_finta: dict, job_runs, tmp_path: Path) -> None:
    assert run.main(["--mese", "2026-06", "--dry-run", str(tmp_path / "x.html")]) == 0
    assert job_runs() == []


def test_il_report_legge_il_file_delle_impostazioni(pipeline_finta, settings_folder, monkeypatch):
    import os

    from core import overrides

    seen = {}
    monkeypatch.setattr(run, "_commento_fail_soft",
                        lambda fp: seen.setdefault("from", os.environ.get("NOTIFY_EMAIL_FROM")))
    monkeypatch.setenv("NOTIFY_EMAIL_FROM", "env@example.com")
    overrides.save({"NOTIFY_EMAIL_FROM": "page@example.com"})
    run.main(["--mese", "2026-11"])
    assert seen["from"] == "page@example.com"
