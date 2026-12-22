"""Backfill una-tantum dello storico Buddybank dal PDF «LISTA MOVIMENTI».

Pipeline:
estrazione pdfplumber per coordinate -> segmentazione record -> CHECKSUM al
centesimo (fail loud, ZERO scritture se non chiude) -> cutoff = prima data EB
del conto Buddy Bank -> upsert idempotente delle sole righe pre-cutoff.

Uso (stack Docker su, .env riempito):
    .venv/bin/python -m connectors.buddybankpdf.run data/<export>.PDF --dry-run
    .venv/bin/python -m connectors.buddybankpdf.run data/<export>.PDF

Exit code: 0 ok · 2 config (file/dipendenze/env) ·
3 DB (connessione, più di un conto) · 4 dati/checksum · 6 banca non collegata o
senza movimenti Enable Banking (nessun conto, cutoff mancante).
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

from core.jobs import REFUSED_EXIT, report_new_rows

from .db import (
    DIALECT_POSTGRES,
    AccountResolutionError,
    BankMissingError,
    compute_cutoff,
    count_transactions,
    resolve_account_id,
    upsert_rows,
)
from .normalize import (
    StatementParseError,
    TransactionRow,
    normalize_records,
    parse_lines,
    verify_checksum,
)

logger = logging.getLogger("connectors.buddybankpdf.run")

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_DB = 3
EXIT_DATA = 4


@dataclass
class RunReport:
    """Esito del backfill (o della sua simulazione in dry-run)."""
    account_id: int
    cutoff: date
    total_rows: int                # record nel PDF (checksum già verificato)
    importable: int = 0            # righe con date < cutoff
    written: int = 0               # upsert eseguiti
    new: int = 0                   # righe davvero nuove (after - before)
    skipped_post_cutoff: int = 0   # righe >= cutoff (competenza EB, MAI scritte)


def run_backfill(conn, dialect: str, rows: list[TransactionRow], *,
                 dry_run: bool = False) -> RunReport:
    """Applica il backfill al DB (o lo simula: NESSUNA scrittura in dry-run).

    Risolve l'unico conto Buddy Bank, calcola il cutoff EB e scrive SOLO le
    righe pre-cutoff (confine STRETTO: date < cutoff). Commit unico a fine run;
    in dry-run rollback per igiene. Solleva AccountResolutionError, o la sua
    BankMissingError (nessun conto, cutoff mancante): la traduzione in exit code sta in main().
    """
    account_id = resolve_account_id(conn, dialect)
    cutoff = compute_cutoff(conn, dialect, account_id)
    if cutoff is None:
        raise BankMissingError(
            "Nessuna transazione Enable Banking sul conto Buddy Bank: cutoff "
            "non calcolabile, backfill rifiutato (nessun confine sicuro)")

    report = RunReport(account_id=account_id, cutoff=cutoff, total_rows=len(rows))
    importable = [r for r in rows if r.date < cutoff]
    report.importable = len(importable)
    report.skipped_post_cutoff = len(rows) - len(importable)

    if not dry_run and importable:
        before = count_transactions(conn)
        report.written = upsert_rows(conn, dialect, account_id, importable)
        report.new = count_transactions(conn) - before

    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return report


def _log_report(report: RunReport, *, dry_run: bool) -> None:
    mode = "DRY-RUN (nessuna scrittura)" if dry_run else "run"
    logger.info(
        "Esito %s: %d record nel PDF | %d importabili (pre-cutoff %s) | "
        "%d scritti (%d nuovi) | %d saltati post-cutoff (competenza EB) "
        "[conto id=%s]",
        mode, report.total_rows, report.importable, report.cutoff.isoformat(),
        report.written, report.new, report.skipped_post_cutoff, report.account_id)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        description=("Backfill una-tantum storico Buddybank dal PDF «LISTA "
                     "MOVIMENTI» (pre-finestra EB, pattern)."),
    )
    parser.add_argument("pdf_file", help="Path del PDF «LISTA MOVIMENTI» (.PDF)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Calcola e stampa i conteggi SENZA scrivere sul DB.")
    args = parser.parse_args(argv)

    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        logger.debug("python-dotenv non installato: si usano le env già presenti.")

    path = Path(args.pdf_file)
    if not path.is_file():
        logger.error("File non trovato: %s", path)
        return EXIT_CONFIG

    try:
        from .extract import extract_pdf_lines
        lines = extract_pdf_lines(path)
    except ImportError:
        logger.error("pdfplumber non installato (vedi requirements.txt): "
                     "impossibile estrarre il PDF.")
        return EXIT_CONFIG
    except Exception as exc:  # PDF illeggibile/struttura estranea: fail pulito
        logger.error("Estrazione PDF fallita per %s: %s", path, exc)
        return EXIT_DATA

    # Parse + CHECKSUM: qualunque anomalia strutturale ferma TUTTO prima del DB.
    try:
        parsed = parse_lines(lines)
        verify_checksum(parsed)
    except StatementParseError as exc:
        logger.error("Parse/checksum FALLITO (zero scritture): %s", exc)
        return EXIT_DATA
    if not parsed.records:
        logger.error("Nessun record trovato in %s: import rifiutato.", path)
        return EXIT_DATA
    logger.info(
        "Parsati %d record da %s (%s -> %s) | saldo iniziale %s + somma importi "
        "= saldo finale %s: CHECKSUM OK | %d righe fuori record scartate",
        len(parsed.records), path.name,
        min(r.date for r in parsed.records).isoformat(),
        max(r.date for r in parsed.records).isoformat(),
        parsed.saldo_iniziale[1], parsed.saldo_finale[1],
        parsed.skipped_outside_records)

    rows = normalize_records(parsed.records)
    with_category = sum(1 for r in rows if r.category is not None)
    logger.info("Normalizzate %d righe: %d con categoria tecnica dal parser "
                "italiano, %d a NULL (le coprirà ai/categorize).",
                len(rows), with_category, len(rows) - with_category)

    try:
        import psycopg
    except ImportError:
        logger.error("psycopg non installato: impossibile scrivere su Postgres.")
        return EXIT_CONFIG

    # Config DB: stesso pattern degli altri connettori (env/.env, mai segreti
    # nel codice).
    from connectors.ibkr.config import load_postgres_config

    try:
        pg_cfg = load_postgres_config()
    except Exception as exc:
        logger.error("Config Postgres mancante/invalida (.env): %s", exc)
        return EXIT_CONFIG

    try:
        with psycopg.connect(pg_cfg.dsn()) as conn:
            report = run_backfill(conn, DIALECT_POSTGRES, rows,
                                  dry_run=args.dry_run)
    except BankMissingError as exc:
        logger.error("Nothing imported: connect Buddy Bank through Enable Banking and run its "
                     "first update, then import the statement again. (%s)", exc)
        return REFUSED_EXIT
    except (AccountResolutionError, ValueError) as exc:
        logger.error("Backfill rifiutato: %s", exc)
        return EXIT_DB
    except Exception as exc:  # connessione/SQL: fail pulito, non silenzioso
        logger.error("Backfill su Postgres fallito: %s", exc)
        return EXIT_DB

    _log_report(report, dry_run=args.dry_run)
    if not args.dry_run:
        report_new_rows(report.new)
    logger.info("Backfill %s OK (idempotente): %d righe nuove.",
                "simulato" if args.dry_run else "eseguito", report.new)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
