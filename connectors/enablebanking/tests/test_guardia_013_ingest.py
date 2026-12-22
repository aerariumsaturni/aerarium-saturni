"""La guardia «migrazione 013 mancante» vista dall'ingestione e dal monitor.

Senza la 013 lo scrittore EB rifiuta di partire (ChiaviNonMigrate): `run.main()` esce con
codice 4 e una riga ERROR che dice causa e rimedio; l'ingestione (jobs/run_ingestion.py)
la registra come `failed` in `provider_runs`, con l'errore redatto, e il monitor ci costruisce
l'avviso. Qui si prova la catena run.main -> stderr -> run_connector -> _registra.
"""

from __future__ import annotations

import contextlib
import io
from datetime import date, datetime, timezone

import pytest

from connectors.enablebanking import run
from connectors.enablebanking.db import ChiaviNonMigrate
from connectors.enablebanking.normalize import NormalizedData
from core import jobs
from jobs import run_ingestion


@pytest.fixture
def scrittura_rifiutata(monkeypatch):
    monkeypatch.setattr(run, "_load_dotenv", lambda: None)

    class Cfg:
        def dsn(self):
            return "unused"

    data = NormalizedData(fetch_date=date(2026, 12, 1), accounts_total=1)
    data.accounts.append(object())
    monkeypatch.setattr(run, "load_postgres_config", lambda: Cfg())
    monkeypatch.setattr(run, "fetch_and_normalize", lambda bank: data)

    def rifiuta(conn, data, dialect):
        raise ChiaviNonMigrate("transactions: 3 movimenti EB con la chiave vecchia. "
                               "Applicare db/migrations/013-eb-chiave-per-conto.sql prima.")

    import psycopg

    monkeypatch.setattr(run, "write_normalized", rifiuta)
    monkeypatch.setattr(psycopg, "connect", lambda dsn: contextlib.nullcontext(object()))


def test_il_connettore_esce_4_con_causa_e_rimedio(scrittura_rifiutata, caplog):
    assert run.main() == 4
    # sotto pytest il logging va a caplog; in produzione e' la stessa riga ERROR su stderr
    riga = next(r for r in caplog.text.splitlines() if "ERROR" in r)
    assert "013" in riga and "nessuna riga scritta" in riga


def test_l_ingestione_registra_failed_con_errore_redatto(scrittura_rifiutata, caplog,
                                                         monkeypatch):
    assert run.main() == 4
    righe_stderr = caplog.text

    class FakePopen:
        def __init__(self, *a, **k):
            self.stderr = io.StringIO(righe_stderr)

        def wait(self):
            return 4

    monkeypatch.setattr(run_ingestion.subprocess, "Popen", FakePopen)
    rc, errore = run_ingestion.run_connector("enablebanking")
    assert rc == 4
    assert errore and "013" in errore  # causa e rimedio arrivano fino all'avviso

    scritti: dict = {}
    monkeypatch.setattr(jobs, "record_job_run",
                        lambda job, inizio, stato, err=None, **k: scritti.update(job=(stato, err))
                        or 1)
    monkeypatch.setattr(jobs, "record_provider_runs",
                        lambda job_id, righe, **k: scritti.update(righe=righe))
    run_ingestion._registra(datetime.now(timezone.utc), [("enablebanking", "run")],
                            {"enablebanking": (rc, errore)}, ["enablebanking"])
    assert scritti["job"][0] == "failed"
    ((provider, stato, exit_code, errore_registrato),) = scritti["righe"]
    assert (provider, stato, exit_code) == ("enablebanking", "failed", 4)
    assert "013" in errore_registrato

