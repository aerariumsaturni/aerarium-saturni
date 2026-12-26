#!/usr/bin/env python3
"""Orchestratore di ingestione one-shot.

Esegue i connettori IN ORDINE FISSO
`ecb -> ibkr -> enablebanking -> alpiancsv -> paypal -> categorie -> benchmark`
come sottoprocessi (`python -m connectors.X.run`). Ordine e accensione dei connettori
vengono dal registro dei provider (core/providers.py, `PROVIDER_<ID>_ENABLED`). L'ordine NON e' arbitrario:
`ecb` per primo popola `fx_rates`, da cui dipende la valorizzazione in EUR base
dei saldi/movimenti non-EUR scritti da `enablebanking`. I benchmark
(quote di ETF in USD) si convertono in lettura con gli stessi cambi.

Comportamento:
- logga inizio/fine/esito di ciascun connettore su stdout con timestamp;
- CONTINUA anche se un connettore fallisce (l'outage di una fonte non deve
  bloccare le altre): degradazione con grazia;
- alla fine stampa un riepilogo OK/FAIL per connettore ed ESCE con codice
  non-zero se UNO QUALUNQUE e' fallito, cosi' il Task Scheduler di Windows
  registra l'esecuzione come errore (punto 2).

Idempotenza: delegata ai singoli connettori (upsert ON CONFLICT). Rieseguire
questo job non duplica i dati.

Privacy: nessun segreto qui. Le credenziali arrivano via env (.env -> compose) e i
file in secrets/ come bind-mount read-only a runtime. Nulla viene loggato dei
valori sensibili: i connettori gia' silenziano httpx/httpcore a WARNING.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# Ordine: ecb prima (popola fx_rates), poi ibkr, poi enablebanking (usa i tassi), poi
# alpiancsv, poi i passi `paypal` e `categorie`, poi benchmark (quote di ETF).
# I connettori sono PROVIDER (core/providers.py): ordine e accensione vengono dal registro
# (`ingest_order`, `PROVIDER_<ID>_ENABLED`), cosi' aggiungere una fonte non tocca questo file.
# I passi qui sotto NON sono provider ma tappe della pipeline, con una posizione fissa
# nella stessa scala di `ingest_order`:
# - `paypal`: abbina i movimenti PayPal dell'anticamera con le gemelle bancarie e
#   promuove in transactions quelli dal saldo. DOPO le banche (servono le gemelle appena
#   scaricate) e PRIMA di `categorie` (le righe promosse prendono subito le regole);
# - `categorie`: regole deterministiche sui movimenti appena scaricati, nessuna AI.
#   DOPO `alpiancsv` (l'inbox Alpian, data/alpian/inbox) perche' le regole vedano anche quelli.
PIPELINE_STEPS: dict[str, int] = {"paypal": 50, "categorie": 60}

# Passi che NON sono connettori: nome -> modulo da eseguire.
MODULI_SPECIALI: dict[str, str] = {
    # idempotente, non tocca mai le correzioni manuali ne' la colonna AI
    "categorie": "analytics.regole_categorie",
    # passo dell'anticamera PayPal (nessuna chiamata di rete)
    "paypal": "connectors.enablebanking.paypal",
}

# Valore sentinella quando il fingerprint non è calcolabile (mai un errore: è
# diagnostica, non deve far fallire l'ingestione).
FINGERPRINT_UNAVAILABLE = "non-disponibile"


def _connectors_dir(start: Optional[Path] = None) -> Optional[Path]:
    """Trova la directory dei connettori accanto o sopra questo script.

    Nel container il layout è /app/run_ingestion.py + /app/connectors (sibling);
    nel repo lo script vive in jobs/ e connectors/ sta un livello sopra.
    """
    here = start or Path(__file__).resolve().parent
    for cand in (here / "connectors", here.parent / "connectors"):
        if cand.is_dir():
            return cand
    return None


def source_fingerprint(connectors_dir: Optional[Path] = None) -> str:
    """SHA-256 (12 hex) dei sorgenti .py dei connettori: path relativi + contenuti.

    Perché esiste: una volta il job è girato con un'immagine
    Docker stantia (senza i fix piu' recenti) e le regressioni che
    ne sono seguite non erano diagnosticabili a posteriori dai log. Loggare questo
    fingerprint all'avvio rende il drift immagine/repo visibile a colpo d'occhio:
    basta confrontarlo con `python jobs/run_ingestion.py --fingerprint` sul repo.

    Ignora bytecode (__pycache__), directory `tests/` e file non-.py; deterministico
    (ordinamento per path). I test vanno esclusi perché .dockerignore (`**/tests`) li
    tiene fuori dall'immagine: includerli renderebbe host e container incomparabili
    anche a codice runtime identico. Qualunque errore -> FINGERPRINT_UNAVAILABLE,
    mai un'eccezione.
    """
    try:
        d = connectors_dir if connectors_dir is not None else _connectors_dir()
        if d is None or not d.is_dir():
            return FINGERPRINT_UNAVAILABLE
        h = hashlib.sha256()
        for p in sorted(d.rglob("*.py")):
            if "__pycache__" in p.parts or "tests" in p.parts:
                continue
            h.update(str(p.relative_to(d)).encode("utf-8"))
            h.update(b"\x00")
            h.update(p.read_bytes())
        return h.hexdigest()[:12]
    except Exception:  # noqa: BLE001 — diagnostica best-effort, mai bloccante
        return FINGERPRINT_UNAVAILABLE


def _ts() -> str:
    """Timestamp ISO-8601 in UTC, per log ordinabili e univoci tra fusi/host."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(msg: str) -> None:
    """Scrive su stdout con timestamp e flush immediato (log leggibili in tempo reale)."""
    print(f"[{_ts()}] {msg}", flush=True)


def _providers():
    """Il registro dei provider. Import tardivo: `--fingerprint` deve girare anche
    lanciando lo script dal repo (`python jobs/run_ingestion.py`), dove `core` non e'
    nel path; nel container /app contiene sia lo script sia core/."""
    try:
        from core import providers
    except ModuleNotFoundError:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from core import providers
    return providers


def _jobs():
    """`core.jobs` (registro dei run). Stesso import tardivo di `_providers`."""
    _providers()
    from core import jobs
    return jobs


def _ordinati(nomi_provider: list[tuple[int, str]]) -> list[str]:
    passi = nomi_provider + [(pos, nome) for nome, pos in PIPELINE_STEPS.items()]
    return [nome for _, nome in sorted(passi)]


def all_steps() -> list[str]:
    """Ogni passo noto (provider accesi o spenti + passi della pipeline), in ordine."""
    reg = _providers().registry().values()
    return _ordinati([(p.ingest_order, p.id) for p in reg if p.ingest_module])


def module_for(name: str) -> str:
    """Modulo da eseguire per un passo: quello del provider o del passo della pipeline."""
    if name in MODULI_SPECIALI:
        return MODULI_SPECIALI[name]
    return _providers().get_provider(name).ingest_module


def plan_steps() -> list[tuple[str, str]]:
    """Ogni passo con il suo destino: `run`, `skipped` (INGESTION_SKIP) o `disabled`
    (provider spento nelle impostazioni). I passi della pipeline girano sempre."""
    accesi = {p.id for p in _providers().enabled()}
    saltati = set(_connettori_da_saltare())
    piano = []
    for nome in all_steps():
        if nome in saltati:
            piano.append((nome, "skipped"))
        elif nome not in PIPELINE_STEPS and nome not in accesi:
            piano.append((nome, "disabled"))
        else:
            piano.append((nome, "run"))
    return piano


# Righe di stderr del connettore tenute per ricavare l'errore (`core.jobs.extract_error`).
STDERR_TAIL_LINES = 50


def run_connector(name: str, extra_args: tuple[str, ...] = ()) -> tuple[int, str | None]:
    """Lancia `python -m connectors.<name>.run [extra_args]` come sottoprocesso.

    Ritorna `(codice_uscita, errore)`. stdout del figlio eredita quello del padre; lo stderr
    viene riversato in tempo reale su quello del padre (stessi log di prima) e le ultime
    `STDERR_TAIL_LINES` righe servono a ricavare il motivo:
    - exit != 0: `errore` = riga ERROR + ultima riga di un Traceback (redatta), o `exit code N`;
    - exit 0 con la riga `PROVIDER_PARTIAL ...` (risultato parziale, es. conti saltati):
      `errore` = quella riga (redatta);
    - exit 0 pulito: `errore` = None.
    """
    jobs = _jobs()
    module = module_for(name)
    _log(f"--- {name}: start ({module}) ---")
    coda: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
    try:
        proc = subprocess.Popen([sys.executable, "-m", module, *extra_args], stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        for riga in proc.stderr:
            sys.stderr.write(riga)
            sys.stderr.flush()
            coda.append(riga.rstrip("\n"))
        rc = proc.wait()
    except Exception as exc:  # noqa: BLE001 — qualunque errore di spawn = FAIL pulito
        _log(f"--- {name}: execution ERROR: {exc} ---")
        return 1, jobs.extract_error([f"ERROR {type(exc).__name__}: {exc}"])
    esito = "OK" if rc == 0 else f"FAIL (exit={rc})"
    _log(f"--- {name}: end -> {esito} ---")
    if rc == 0:
        return rc, jobs.extract_partial(coda)
    return rc, jobs.extract_error(coda) or f"exit code {rc}"


def _connettori_da_saltare() -> list[str]:
    """Nomi da NON eseguire, da `INGESTION_SKIP` (separati da virgola).

    Per una fonte in avaria che dura: un job rosso ogni notte abitua a ignorare gli
    allarmi e nasconde i guasti veri (es. consenso bancario scaduto). Saltarla
    esplicitamente e' piu' onesto che convivere con un rosso permanente.
    """
    import os

    grezzo = os.environ.get("INGESTION_SKIP", "")
    return [n.strip() for n in grezzo.split(",") if n.strip()]


def _registra(inizio: datetime, piano: list[tuple[str, str]],
              results: dict[str, tuple[int, str | None]], failed: list[str],
              job: str = "ingest", stopped: str | None = None) -> None:
    """Scrive `job_runs` (job `ingest`, o `ingest-partial` per un'esecuzione parziale) e un `provider_runs` per passo: `ok`, `failed`,
    `partial` (exit 0 con riga PROVIDER_PARTIAL), `skipped` (INGESTION_SKIP), `disabled`.
    Fail-soft: un DB giu' non cambia l'esito dell'ingestione."""
    jobs = _jobs()
    righe: list[tuple[str, str, int | None, str | None]] = []
    for name, esito in piano:
        if esito != "run":
            righe.append((name, esito, None, None))
            continue
        rc, errore = results[name]
        stato = "failed" if rc != 0 else ("partial" if errore else "ok")
        righe.append((name, stato, rc, errore))
    errore_job = f"failed steps: {', '.join(failed)}" if failed else None
    if stopped:
        errore_job = f"stopped before {stopped}: another job is running"
    job_id = jobs.record_job_run(job, inizio, "failed" if failed or stopped else "ok", errore_job)
    if job_id is not None:
        jobs.record_provider_runs(job_id, righe)


# Run partial: `--only <provider>` runs one provider and then the pipeline steps; it is recorded
# as `ingest-partial`, a job the daily-ingest checks of the monitor never look at.
PARTIAL_JOB = "ingest-partial"
BANK_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run_ingestion.py", description="Run the ingestion.")
    parser.add_argument("--fingerprint", action="store_true",
                        help="print the fingerprint of the connectors' sources and exit")
    parser.add_argument("--only", metavar="PROVIDER",
                        help="run only this provider, then the pipeline steps (paypal, categorie)")
    parser.add_argument("--bank", metavar="SLUG",
                        help="with --only enablebanking: update only this bank")
    parser.add_argument("--exit-partial", action="store_true",
                        help="exit with core.jobs.PARTIAL_EXIT when no step failed but one was "
                             "partial (the scheduler reads it as the status `partial`)")
    return parser


def _take_lock():
    """The guard "a job is running", for a run started by hand. Returns `(connection, True)`
    with the lock held on `connection` until it is closed, `(None, True)` when there is nothing to
    take (the scheduler holds it for this process, or the database cannot be reached: the
    ingestion must work as it always did without a database), `(None, False)` when another job
    holds it."""
    from core import joblock
    if joblock.held_by_parent():
        return None, True
    # A database that does not answer must not hold up an ingestion that would have worked.
    patient = "PGCONNECT_TIMEOUT" not in os.environ
    if patient:
        os.environ["PGCONNECT_TIMEOUT"] = "10"
    try:
        conn = _jobs()._open_postgres()
    except Exception as exc:  # noqa: BLE001
        _log(f"    job lock not checked (database unreachable: {type(exc).__name__})")
        return None, True
    finally:
        if patient:
            os.environ.pop("PGCONNECT_TIMEOUT", None)
    try:
        got = joblock.try_lock(conn)
    except Exception as exc:  # noqa: BLE001
        _log(f"    job lock not checked ({type(exc).__name__})")
        _close(conn)
        return None, True
    if not got:
        _close(conn)
        return None, False
    return conn, True


def _close(conn) -> None:
    try:
        conn.close()
    except Exception:  # noqa: BLE001
        pass


def _guard_for_step(lock):
    """Before each step of a run started by hand: is the lock still ours? A restart of Postgres
    closes the connection that holds it. Returns `(connection, True)` to go on (the lock is held
    again if it was lost; or there is no database to ask, and the run goes on as it would have
    without the guard), `(None, False)` when another job holds it now: stop before the next step.
    A run started by the scheduler is covered by the scheduler (its own limit is described in
    `scheduler/loop.py`)."""
    from core import joblock
    if joblock.held_by_parent():
        return lock, True
    if lock is not None:
        try:
            lock.execute("SELECT 1")
            lock.commit()
            return lock, True
        except Exception:  # noqa: BLE001
            _close(lock)
    return _take_lock()


def main(argv=()) -> int:
    try:
        args = _parser().parse_args(list(argv))
    except SystemExit as exc:      # bad arguments (2) or --help (0)
        return int(exc.code or 0)
    # `--fingerprint`: stampa solo il fingerprint dei sorgenti ed esce. Serve al
    # confronto host-vs-container (vedi docstring di source_fingerprint).
    if args.fingerprint:
        print(source_fingerprint())
        return 0
    if args.bank is not None and (args.only != "enablebanking"
                                  or not BANK_SLUG.fullmatch(args.bank)):
        print("--bank takes a bank name (lowercase letters, digits, - and _) and needs "
              "--only enablebanking", file=sys.stderr)
        return 2

    _providers()
    from core import joblock, overrides
    from core.i18n import t
    # `docker compose run ingestion` takes the same lock as the scheduler (a run started by the
    # scheduler is covered by the scheduler's own).
    lock, free = _take_lock()
    if not free:
        print(t("ingestion.busy"), file=sys.stderr)
        return joblock.BUSY_EXIT
    holder = {"lock": lock}
    try:
        return _ingest(args, overrides, holder)
    finally:
        if holder["lock"] is not None:
            _close(holder["lock"])


def _ingest(args, overrides, holder) -> int:
    # Values saved from the settings page (INGESTION_SKIP, the connectors' keys): the connectors
    # run as subprocesses and inherit this environment.
    overrides.apply()

    saltati = _connettori_da_saltare()
    validi = all_steps()
    sconosciuti = [n for n in saltati if n not in validi]
    if sconosciuti:
        # fail-loud: un refuso non deve silenziosamente "non saltare niente"
        _log(f"=== Ingestion: ABORT — INGESTION_SKIP has unknown names: "
             f"{', '.join(sconosciuti)} (valid: {', '.join(validi)}) ===")
        return 2

    piano = plan_steps()
    if args.only:
        provider_steps = [n for n in validi if n not in PIPELINE_STEPS]
        if args.only not in provider_steps:
            _log(f"=== Ingestion: ABORT — --only {args.only}: unknown provider "
                 f"(valid: {', '.join(provider_steps)}) ===")
            return 2
        piano = [(n, e) for n, e in piano if n == args.only or n in PIPELINE_STEPS]
        if dict(piano)[args.only] != "run":
            # switched off, or in INGESTION_SKIP: nothing would run, and that is not a success
            _log(f"=== Ingestion: NOTHING TO DO — {args.only} is switched off or skipped "
                 f"(PROVIDER_{args.only.upper()}_ENABLED, INGESTION_SKIP) ===")
            from core.jobs import REFUSED_EXIT
            return REFUSED_EXIT
    inizio = datetime.now(timezone.utc)
    _log(f"=== Ingestion: START (connectors code: {source_fingerprint()}) ===")
    if saltati:
        _log(f"    connectors skipped by configuration: {', '.join(saltati)}")
    spenti = [n for n, esito in piano if esito == "disabled"]
    if spenti:
        _log(f"    providers switched off in the settings (PROVIDER_<ID>_ENABLED): {', '.join(spenti)}")
    results: dict[str, tuple[int, str | None]] = {}
    stopped = None
    for name, esito in piano:
        if esito == "run":
            holder["lock"], free = _guard_for_step(holder["lock"])
            if not free:
                stopped = name
                break
            if args.bank and name == "enablebanking":
                results[name] = run_connector(name, ("--bank", args.bank))
            else:
                results[name] = run_connector(name)

    if stopped:
        # another job took the lock while this run was between two steps: what ran stays recorded
        piano = [(n, e) for n, e in piano if e != "run" or n in results]
        _log(f"=== Ingestion: STOPPED before {stopped}: another job is running ===")

    # Riepilogo finale leggibile (una riga per connettore).
    _log("=== Ingestion summary ===")
    for name, esito in piano:
        if esito == "skipped":
            _log(f"    {name:<14} : SKIPPED (INGESTION_SKIP)")
            continue
        if esito == "disabled":
            _log(f"    {name:<14} : OFF (PROVIDER_{name.upper()}_ENABLED)")
            continue
        rc, errore = results[name]
        if rc == 0 and errore:
            _log(f"    {name:<14} : PARTIAL ({errore})")
            continue
        _log(f"    {name:<14} : {'OK' if rc == 0 else f'FAIL (exit={rc})'}")

    failed = [n for n, (rc, _) in results.items() if rc != 0]
    _registra(inizio, piano, results, failed, PARTIAL_JOB if args.only else "ingest", stopped)
    if stopped:
        from core import joblock
        from core.i18n import t
        print(t("ingestion.busy"), file=sys.stderr)
        return joblock.BUSY_EXIT
    if failed:
        _log(f"=== Ingestion: FINISHED WITH ERRORS ({', '.join(failed)}) ===")
        return 1
    if args.exit_partial and any(rc == 0 and errore for rc, errore in results.values()):
        from core.jobs import PARTIAL_EXIT
        _log("=== Ingestion: FINISHED, PART OF IT SKIPPED ===")
        return PARTIAL_EXIT
    _log("=== Ingestion: OK (all connectors) ===" if not args.only else
         f"=== Partial ingestion: OK ({args.only} and the pipeline steps) ===")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
