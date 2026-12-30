"""Entrypoint del connettore IBKR: fetch() -> normalize() -> scrittura DB.

Uso (sul server, dopo Docker up + .env riempito):
    python -m connectors.ibkr.run

Modalità from-file: processa un XML Flex LOCALE
attraverso lo STESSO path live (normalize_for_live, guard pre-cutoff
attiva) invece di scaricare dal Flex Web Service. Serve a colmare i buchi
post-cutoff (es. dividendi da un export scaricato a mano):
    python -m connectors.ibkr.run --from-file data/flex-export.xml
oppure via env: IBKR_FLEX_XML_FILE=<path>.

Config e segreti da .env. Carica .env via python-dotenv se presente.
Gli errori dei connettori bancari/broker sono attesi (token scaduti, rate limit):
qui si logga e si fallisce in modo PULITO, con exit code != 0 per il Task Scheduler.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Mapping, Optional

from .config import load_ibkr_config, load_postgres_config
from .backfill import TABELLE, select_tables
from .cutoff import filter_by_cutoff
from .db import DIALECT_POSTGRES, ExportIncoerente, check_export_coherence, write_normalized
from .fetch import FlexError, fetch
from .normalize import NormalizedData, normalize
from .realized import update_realized

logger = logging.getLogger("connectors.ibkr")


def normalize_for_live(xml: str | bytes) -> NormalizedData:
    """normalize() + guard di immutabilità.

    Il run giornaliero possiede SOLO il presente (>= STORICO_CUTOFF): le righe
    pre-2026 sono di competenza esclusiva del backfill manuale e non vanno mai
    sovrascritte dall'ingestione automatica.
    """
    return filter_by_cutoff(normalize(xml), historical=False)


def _load_dotenv() -> None:
    """Carica .env se presente. python-dotenv è opzionale a runtime."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        logger.debug("python-dotenv non installato: si usano le env già presenti.")


def _resolve_from_file(
    cli_value: Optional[str], env: Mapping[str, str] | None = None
) -> Optional[str]:
    """Path dell'XML locale: CLI (--from-file) vince, poi env IBKR_FLEX_XML_FILE.

    None = modalità normale (fetch dal Flex Web Service). Funzione pura,
    testabile senza toccare os.environ.
    """
    if cli_value:
        return cli_value
    env = os.environ if env is None else env
    return env.get("IBKR_FLEX_XML_FILE") or None


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Connettore IBKR: Flex Web Service -> Postgres (path live).",
    )
    parser.add_argument(
        "--from-file",
        dest="from_file",
        default=None,
        metavar="PATH",
        help="Processa un XML Flex locale ATTRAVERSO il path live (guard "
             "pre-cutoff attiva) invece di scaricare dal Flex Web "
             "Service. Env equivalente: IBKR_FLEX_XML_FILE.",
    )
    parser.add_argument(
        "--solo", action="append", choices=TABELLE, default=None, metavar="TABELLA",
        help=("Scrive solo questa tabella (ripetibile). Serve a importare da un XML "
              "locale una sezione nuova (es. corporate_actions) senza riscrivere le "
              f"altre tabelle. Tra: {', '.join(TABELLE)}. Default: tutte."),
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Privacy: httpx/httpcore loggano l'URL della richiesta a livello INFO, e l'URL
    # contiene il token Flex come query param (t=...). Silenziamo a WARNING per
    # non far trapelare il segreto nei log (es. output del Task Scheduler).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    _load_dotenv()

    args = _parse_args(argv)
    from_file = _resolve_from_file(args.from_file)

    try:
        # in modalità from-file il token Flex NON serve (nessuna rete):
        # si carica solo la config Postgres.
        pg_cfg = load_postgres_config()
        ibkr_cfg = load_ibkr_config() if from_file is None else None
    except RuntimeError as exc:
        logger.error("Config mancante: %s", exc)
        return 2

    if from_file is not None:
        # --- lettura XML locale: stesso path live a valle ---
        path = Path(from_file)
        logger.info("Modalità from-file: leggo %s (guard pre-cutoff ATTIVA)", path)
        try:
            xml: str | bytes = path.read_text(encoding="utf-8")
        except OSError as exc:
            logger.error("Lettura XML locale fallita: %s", exc)
            return 3
    else:
        # --- fetch (rete reale: token + account IBKR Pro richiesti, vedi A3) ---
        try:
            logger.info("IBKR Flex: SendRequest + GetStatement...")
            xml = fetch(config=ibkr_cfg)
        except FlexError as exc:
            # fail pulito: token scaduto/invalido, query invalida, o timeout retry
            logger.error("Fetch IBKR fallito: %s", exc)
            return 3

    # --- normalize + controllo di coerenza sull'export INTERO ---
    # prima del filtro pre-cutoff e prima di ogni scrittura: un export incoerente
    # (basi miste, più conti, righe in base senza base dichiarata) non scrive nulla.
    try:
        completo = normalize(xml)
        check_export_coherence(completo)
    except ExportIncoerente as exc:
        logger.error("%s", exc)
        return 5
    data = select_tables(filter_by_cutoff(completo, historical=False), args.solo)
    logger.info(
        "Normalizzate: %d posizioni, %d saldi, %d snapshot, %d movimenti, %d operazioni, "
        "%d azioni societarie",
        len(data.positions), len(data.balances), len(data.snapshots),
        len(data.transactions), len(data.trades), len(data.corporate_actions),
    )

    # --- scrittura idempotente su Postgres ---
    try:
        import psycopg

        with psycopg.connect(pg_cfg.dsn()) as conn:
            counts = write_normalized(conn, data, dialect=DIALECT_POSTGRES)
    except ExportIncoerente as exc:
        # export incoerente -> errore rumoroso, exit dedicato 5 (il job
        # e il watchdog lo vedono come fallimento), nulla scritto. Un CAMBIO di valuta
        # base non arriva qui: è un dato, le serie coesistono.
        logger.error("%s", exc)
        return 5
    except Exception as exc:  # connessione/SQL: fail pulito, non silenzioso
        logger.error("Scrittura su Postgres fallita: %s", exc)
        return 4

    logger.info(
        "Scrittura idempotente OK: positions=%(positions)d balances=%(balances)d "
        "snapshots=%(snapshots)d transactions=%(transactions)d trades=%(trades)d "
        "corporate_actions=%(corporate_actions)d",
        counts,
    )

    # Realized gains live in tables of their own. Whatever happens here, the import above is
    # written and this run is as good as it was without them.
    if args.solo is None:
        try:
            with psycopg.connect(pg_cfg.dsn()) as conn:
                update_realized(conn, xml, ibkr_cfg)
        except Exception as exc:  # noqa: BLE001 - the type only: an HTTP error quotes the token
            logger.warning("Realized gains not updated (%s). Is the database up to date "
                           "(docker compose run --rm cli migrate)?", type(exc).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
