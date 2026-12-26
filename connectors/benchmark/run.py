"""Entrypoint del connettore benchmark: fetch -> normalize -> write per fondo.

Uso:
    python -m connectors.benchmark.run

Flusso (per ogni fondo in config.BENCHMARKS), UNA richiesta per fondo:
    1. finestra: se il simbolo non ha righe -> storico da BENCHMARK_START_DATE
       (default 2023-01-01) a oggi; altrimenti incrementale da
       (ultima data in tabella - OVERLAP_DAYS) a oggi;
    2. scarica il file delle quote dal sito del gestore (max 1 retry, fetch.py);
    3. normalizza e tiene la finestra (severo: forma inattesa, fondo diverso da quello
       chiesto o nessuna quota = errore);
    4. upsert idempotente su benchmark_prices.

ISOLAMENTO PER FONDO + FALLIMENTO RUMOROSO: un fondo che fallisce non blocca
l'altro (che viene scritto), ma il run esce != 0 se ANCHE UNO SOLO fallisce.
Il file può cambiare forma o indirizzo, e deve far diventare rosso il job notturno
(e quindi il watchdog), non passare in silenzio. I dati già scritti restano
(mai DELETE).

Exit code: 0 tutti OK · 3 almeno un fondo fallito · 2 config · 4 DB.
Nessun segreto. About the website's terms: see fetch.py.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import date, timedelta
from typing import Callable, Optional, Sequence

from .config import (
    BENCHMARKS,
    OVERLAP_DAYS,
    BenchmarkSpec,
    benchmark_start_date,
    load_postgres_config,
)
from .db import DIALECT_POSTGRES, last_price_date, write_prices
from .fetch import BenchmarkFetchError, Transport, fetch
from .normalize import NavFormatError, normalize

logger = logging.getLogger("connectors.benchmark")


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        logger.debug("python-dotenv non installato: si usano le env già presenti.")


def window_start(conn, spec: BenchmarkSpec, *, dialect: str, history_start: date) -> date:
    """Inizio della finestra per un fondo: storico al primo run, coda poi."""
    last = last_price_date(conn, spec.symbol, dialect=dialect)
    if last is None:
        return history_start
    return last - timedelta(days=OVERLAP_DAYS)


def import_benchmarks(
    conn,
    *,
    dialect: str = DIALECT_POSTGRES,
    transport: Optional[Transport] = None,
    benchmarks: Sequence[BenchmarkSpec] = BENCHMARKS,
    start: Optional[date] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, dict]:
    """Importa tutti i fondi con isolamento per fondo.

    `start` = inizio dello storico per un fondo ancora VUOTO in tabella
    (default: benchmark_start_date()). Ritorna {symbol: {"ok": bool, "rows": int}}.
    """
    history_start = start or benchmark_start_date()
    results: dict[str, dict] = {}
    for spec in benchmarks:
        win_start = window_start(conn, spec, dialect=dialect, history_start=history_start)
        try:
            body = fetch(spec.ticker, transport=transport, sleep=sleep)
            data = normalize(body, symbol=spec.symbol, isin=spec.isin,
                             currency=spec.currency, start=win_start)
        except BenchmarkFetchError as exc:
            logger.error("Fondo %s (%s) FALLITO in download: %s. I dati già in "
                         "tabella restano.", spec.symbol, spec.ticker, exc)
            results[spec.symbol] = {"ok": False, "rows": 0}
            continue
        except NavFormatError as exc:
            logger.error("Fondo %s (%s) FALLITO: la forma del file delle quote non è "
                         "quella attesa o è vuota — %s. Va ricontrollato.", spec.symbol, spec.ticker, exc)
            results[spec.symbol] = {"ok": False, "rows": 0}
            continue

        counts = write_prices(conn, data.rows, dialect=dialect)
        logger.info(
            "Fondo %s (%s): %d quote upsert (%s, %s -> %s; finestra da %s).",
            spec.symbol, spec.ticker, counts["prices"], data.currency,
            data.rows[0].date.isoformat(), data.rows[-1].date.isoformat(),
            win_start.isoformat(),
        )
        results[spec.symbol] = {"ok": True, "rows": counts["prices"]}
    return results


def exit_code_from_results(results: dict[str, dict]) -> int:
    """0 se TUTTI i fondi sono riusciti; 3 se anche uno solo è fallito."""
    if results and all(r["ok"] for r in results.values()):
        return 0
    return 3


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    _load_dotenv()

    try:
        pg_cfg = load_postgres_config()
        start = benchmark_start_date()
    except RuntimeError as exc:
        logger.error("Config mancante o non valida: %s", exc)
        return 2

    logger.info("Importo le quote di %d fondi (storico dal %s al primo run): %s",
                len(BENCHMARKS), start.isoformat(),
                ", ".join(f"{b.symbol}={b.ticker}" for b in BENCHMARKS))

    try:
        import psycopg

        with psycopg.connect(pg_cfg.dsn()) as conn:
            results = import_benchmarks(conn, dialect=DIALECT_POSTGRES, start=start)
    except Exception as exc:  # connessione/SQL: fail pulito, non silenzioso
        logger.error("Scrittura su Postgres fallita: %s", exc)
        return 4

    rc = exit_code_from_results(results)
    ko = [s for s, r in results.items() if not r["ok"]]
    if rc != 0:
        logger.error("Connettore benchmark FALLITO per: %s (exit=%d).", ", ".join(ko), rc)
    else:
        logger.info("Connettore benchmark completato.")
    return rc


if __name__ == "__main__":
    sys.exit(main())
