# Quali connettori girano nell'ingestione: selezione via INGESTION_SKIP.
# Una fonte che fallisce sempre fa uscire l'intero job con exit 1, e un job che risulta
# fallito ogni notte abitua a ignorare gli allarmi: il guasto vero (es. consenso bancario
# scaduto) passa inosservato. Saltarla esplicitamente e' meglio che ignorare un rosso.
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_MODULE_PATH = Path(__file__).resolve().parent.parent / "run_ingestion.py"


TUTTI = ["ecb", "ibkr", "enablebanking", "alpiancsv", "paypal", "categorie", "benchmark"]


@pytest.fixture
def ri(monkeypatch):
    """Il job non e' un pacchetto importabile: si carica dal path (come test_fingerprint).
    Tutti i provider accesi (default: solo ecb), come su un'installazione tipica."""
    for pid in ("ecb", "ibkr", "enablebanking", "alpiancsv", "benchmark"):
        monkeypatch.setenv(f"PROVIDER_{pid.upper()}_ENABLED", "true")
    spec = importlib.util.spec_from_file_location("run_ingestion", _MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # niente DB nei test di selezione: la registrazione dei run e' fail-soft
    from core import jobs

    def _giu():
        raise RuntimeError("DB assente nei test")

    monkeypatch.setattr(jobs, "_open_postgres", _giu)
    return mod


def _finti_run(ri, monkeypatch, esiti: dict[str, int]) -> list[str]:
    """Sostituisce l'esecuzione reale; registra l'ordine dei connettori lanciati."""
    lanciati: list[str] = []

    def _fake(name: str) -> tuple[int, str | None]:
        lanciati.append(name)
        return esiti.get(name, 0), None

    monkeypatch.setattr(ri, "run_connector", _fake)
    return lanciati


def test_default_esegue_tutti_i_connettori(ri, monkeypatch, capsys):
    monkeypatch.delenv("INGESTION_SKIP", raising=False)
    lanciati = _finti_run(ri, monkeypatch, {})
    assert ri.main() == 0
    assert lanciati == TUTTI


def test_skip_esclude_il_connettore_e_il_job_resta_verde(ri, monkeypatch, capsys):
    # benchmark fallirebbe (429), ma se e' saltato non deve sporcare l'esito
    monkeypatch.setenv("INGESTION_SKIP", "benchmark")
    lanciati = _finti_run(ri, monkeypatch, {"benchmark": 3})
    assert ri.main() == 0
    assert "benchmark" not in lanciati
    assert "ecb" in lanciati and "enablebanking" in lanciati
    out = capsys.readouterr().out
    assert "SKIPPED" in out and "benchmark" in out


def test_un_guasto_vero_resta_rosso_anche_con_skip(ri, monkeypatch, capsys):
    # il punto dell'esercizio: saltare benchmark NON deve mascherare gli altri
    monkeypatch.setenv("INGESTION_SKIP", "benchmark")
    _finti_run(ri, monkeypatch, {"enablebanking": 3})
    assert ri.main() == 1


def test_skip_multiplo_e_spazi(ri, monkeypatch, capsys):
    monkeypatch.setenv("INGESTION_SKIP", " benchmark , ibkr ")
    lanciati = _finti_run(ri, monkeypatch, {})
    assert ri.main() == 0
    assert lanciati == ["ecb", "enablebanking", "alpiancsv", "paypal", "categorie"]


def test_skip_vuota_non_salta_nulla(ri, monkeypatch, capsys):
    monkeypatch.setenv("INGESTION_SKIP", "   ")
    lanciati = _finti_run(ri, monkeypatch, {})
    assert ri.main() == 0
    assert lanciati == TUTTI


def test_nome_sconosciuto_fallisce_forte(ri, monkeypatch, capsys):
    # un refuso non deve silenziosamente "non saltare niente": si dichiara l'errore
    monkeypatch.setenv("INGESTION_SKIP", "benchmarkk")
    lanciati = _finti_run(ri, monkeypatch, {})
    assert ri.main() == 2
    assert lanciati == []
    assert "benchmarkk" in capsys.readouterr().out


def test_passo_categorie_dopo_le_banche_e_modulo_regole(ri):
    # le regole girano sui movimenti appena scaricati, prima dei benchmark
    ordine = ri.all_steps()
    assert ordine.index("categorie") > ordine.index("enablebanking")
    # le regole devono vedere anche i movimenti Alpian appena importati
    assert ordine.index("categorie") > ordine.index("alpiancsv")
    # ... e le righe PayPal promosse dal passo `paypal` (subito prima)
    assert ordine.index("categorie") == ordine.index("paypal") + 1
    assert ri.MODULI_SPECIALI["categorie"] == "analytics.regole_categorie"


def test_skip_categorie_ammesso(ri, monkeypatch, capsys):
    monkeypatch.setenv("INGESTION_SKIP", "categorie")
    lanciati = _finti_run(ri, monkeypatch, {})
    assert ri.main() == 0
    assert "categorie" not in lanciati


def test_paypal_dopo_le_banche_e_prima_delle_categorie(ri):
    # servono le gemelle bancarie appena scaricate; le righe promosse prendono
    # subito le regole di categoria
    c = ri.all_steps()
    assert c.index("enablebanking") < c.index("paypal") < c.index("categorie")
    assert c.index("alpiancsv") < c.index("paypal")
    assert ri.MODULI_SPECIALI["paypal"] == "connectors.enablebanking.paypal"


def test_un_errore_del_passo_paypal_non_ferma_gli_altri(ri, monkeypatch, capsys):
    monkeypatch.delenv("INGESTION_SKIP", raising=False)
    lanciati = _finti_run(ri, monkeypatch, {"paypal": 4})
    assert ri.main() == 1                       # visibile: il job e' rosso
    assert lanciati == TUTTI      # ma categorie e benchmark girano lo stesso


def test_ingest_order_matches_today(ri):
    # l'ordine viene dal registro dei provider (ingest_order) + i passi della pipeline
    assert ri.all_steps() == TUTTI
    assert [n for n, _ in ri.plan_steps()] == TUTTI


def test_disabled_provider_not_run_and_recorded_disabled(ri, monkeypatch, capsys):
    monkeypatch.delenv("INGESTION_SKIP", raising=False)
    monkeypatch.setenv("PROVIDER_IBKR_ENABLED", "false")
    lanciati = _finti_run(ri, monkeypatch, {})
    assert ri.main() == 0
    assert "ibkr" not in lanciati
    assert dict(ri.plan_steps())["ibkr"] == "disabled"
    assert "ibkr" in capsys.readouterr().out.split("Ingestion summary")[1]


def test_skip_di_un_provider_spento_ammesso(ri, monkeypatch, capsys):
    # un nome valido resta valido anche se il provider e' spento: niente abort
    monkeypatch.setenv("PROVIDER_BENCHMARK_ENABLED", "false")
    monkeypatch.setenv("INGESTION_SKIP", "benchmark")
    _finti_run(ri, monkeypatch, {})
    assert ri.main() == 0


def test_modulo_del_provider_dal_registro(ri):
    assert ri.module_for("ibkr") == "connectors.ibkr.run"
    assert ri.module_for("paypal") == "connectors.enablebanking.paypal"


def test_un_valore_salvato_dalla_pagina_vale_per_l_ingestione(ri, monkeypatch, settings_folder):
    from core import overrides

    monkeypatch.setenv("INGESTION_SKIP", "ibkr")        # .env
    overrides.save({"INGESTION_SKIP": "benchmark"})     # la pagina vince
    lanciati = _finti_run(ri, monkeypatch, {})
    assert ri.main() == 0
    assert "benchmark" not in lanciati and "ibkr" in lanciati
