"""Backfill una-tantum dello storico Revolut dallo statement consolidato CSV.

Stesso pattern del confine di immutabilita' di IBKR, applicato alle banche:
si importa SOLO il pre-finestra Enable Banking (date < cutoff per-valuta, calcolato
dal DB), su conti Revolut GIA' esistenti. Idempotente: rieseguire = 0 righe nuove.

Uso (stack Docker su, .env riempito):
    .venv/bin/python -m connectors.revolutcsv.run data/consolidated-statement-....csv
    .venv/bin/python -m connectors.revolutcsv.run <path.csv> --dry-run

Dopo il run reale, per valorizzare amount_base/fx_rate delle righe NON-EUR:
    .venv/bin/python -m connectors.ecb.run
(il backfill BCE aggiorna le transactions non-EUR con amount_base NULL).
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

from core.jobs import REFUSED_EXIT, report_new_rows

from .db import (
    DIALECT_POSTGRES,
    compute_cutoff,
    count_transactions,
    resolve_account_id,
    upsert_rows,
)
from .normalize import ParsedStatement, parse_statement_file

logger = logging.getLogger("connectors.revolutcsv.run")


@dataclass
class CurrencyReport:
    """Esito per singola valuta (sezione 'Personal Account (CCY)')."""
    currency: str
    rows_in_file: int
    importable: int = 0            # righe con date < cutoff
    written: int = 0               # upsert eseguiti
    new: int = 0                   # righe davvero nuove in tabella (after - before)
    skipped_post_cutoff: int = 0   # righe >= cutoff (competenza EB, MAI scritte)
    cutoff: Optional[date] = None
    account_id: Optional[int] = None
    skip_reason: Optional[str] = None  # 'no-account' | 'no-cutoff'


@dataclass
class RunReport:
    by_currency: dict[str, CurrencyReport] = field(default_factory=dict)
    ignored_sections: dict[str, int] = field(default_factory=dict)
    invalid_rows: int = 0

    @property
    def total_new(self) -> int:
        return sum(r.new for r in self.by_currency.values())

    @property
    def bank_missing(self) -> bool:
        """No section could be placed: the bank is not connected, or has sent nothing yet."""
        return all(r.skip_reason for r in self.by_currency.values())

    @property
    def has_non_eur_written(self) -> bool:
        return any(r.written > 0 and r.currency != "EUR"
                   for r in self.by_currency.values())


def run_backfill(conn, dialect: str, parsed: ParsedStatement, *,
                 dry_run: bool = False) -> RunReport:
    """Applica il backfill al DB (o lo simula con dry_run=True: NESSUNA scrittura).

    Per ogni valuta: risolve il conto Revolut (EUR: quello con più transazioni EB),
    calcola il cutoff, scrive SOLO le righe pre-cutoff. Commit unico a fine run;
    in dry-run non si esegue alcun INSERT (e si fa comunque rollback per igiene).
    """
    report = RunReport(
        ignored_sections=dict(parsed.ignored_sections),
        invalid_rows=parsed.invalid_rows,
    )
    for ccy in sorted(parsed.rows_by_currency):
        rows = parsed.rows_by_currency[ccy]
        rep = CurrencyReport(currency=ccy, rows_in_file=len(rows))
        report.by_currency[ccy] = rep

        rep.account_id = resolve_account_id(conn, dialect, ccy)
        if rep.account_id is None:
            rep.skip_reason = "no-account"
            logger.warning(
                "Sezione %s SALTATA: nessun conto Revolut con currency=%s in DB "
                "(%d righe non importate).", ccy, ccy, len(rows))
            continue

        rep.cutoff = compute_cutoff(conn, dialect, ccy)
        if rep.cutoff is None:
            rep.skip_reason = "no-cutoff"
            logger.warning(
                "Sezione %s SALTATA: nessuna transazione EB sui conti Revolut, "
                "cutoff non calcolabile (%d righe non importate).", ccy, len(rows))
            continue

        importable = [r for r in rows if r.date < rep.cutoff]
        rep.importable = len(importable)
        rep.skipped_post_cutoff = len(rows) - len(importable)

        if dry_run or not importable:
            continue
        before = count_transactions(conn)
        rep.written = upsert_rows(conn, dialect, rep.account_id, importable)
        rep.new = count_transactions(conn) - before

    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return report


def _log_report(report: RunReport, *, dry_run: bool) -> None:
    mode = "DRY-RUN (nessuna scrittura)" if dry_run else "run"
    logger.info("Esito %s per valuta:", mode)
    for ccy, r in sorted(report.by_currency.items()):
        if r.skip_reason:
            logger.info(
                "  %s: %d righe nel file -> SALTATA (%s)",
                ccy, r.rows_in_file, r.skip_reason)
        else:
            logger.info(
                "  %s: %d righe nel file | %d importabili (pre-cutoff %s) | "
                "%d scritte (%d nuove) | %d saltate post-cutoff [conto id=%s]",
                ccy, r.rows_in_file, r.importable, r.cutoff.isoformat(),
                r.written, r.new, r.skipped_post_cutoff, r.account_id)
    for name, n in sorted(report.ignored_sections.items()):
        logger.info("  Sezione pocket/savings ignorata: %s (%d righe)", name, n)
    if report.invalid_rows:
        logger.warning("  Righe non parsabili (contate, non scritte): %d",
                       report.invalid_rows)
    if report.has_non_eur_written:
        logger.info(
            "Scritte righe NON-EUR con amount_base NULL: per la conversione EUR "
            "eseguire ora `python -m connectors.ecb.run` (backfill tassi BCE).")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        description=("Backfill una-tantum storico Revolut da statement consolidato "
                     "CSV (pre-finestra EB, pattern)."),
    )
    parser.add_argument("csv_file", help="Path dello statement consolidato Revolut (.csv)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Calcola e stampa i conteggi SENZA scrivere sul DB.")
    args = parser.parse_args(argv)

    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        logger.debug("python-dotenv non installato: si usano le env già presenti.")

    path = Path(args.csv_file)
    if not path.is_file():
        logger.error("File non trovato: %s", path)
        return 2

    try:
        parsed = parse_statement_file(path)
    except Exception as exc:  # file malformato: fail pulito, non silenzioso
        logger.error("Parsing fallito per %s: %s", path, exc)
        return 3
    if not parsed.rows_by_currency:
        logger.error("Nessuna sezione 'Personal Account (CCY)' con transazioni in %s",
                     path)
        return 2
    logger.info("Parsate %d valute da %s: %s", len(parsed.rows_by_currency), path.name,
                {c: len(r) for c, r in sorted(parsed.rows_by_currency.items())})

    try:
        import psycopg
    except ImportError:
        logger.error("psycopg non installato: impossibile scrivere su Postgres.")
        return 5

    # Config DB: stesso pattern degli altri connettori (env/.env, mai segreti nel codice)
    from connectors.ibkr.config import load_postgres_config

    try:
        pg_cfg = load_postgres_config()
        with psycopg.connect(pg_cfg.dsn()) as conn:
            report = run_backfill(conn, DIALECT_POSTGRES, parsed,
                                  dry_run=args.dry_run)
    except Exception as exc:  # connessione/SQL: fail pulito, non silenzioso
        logger.error("Backfill su Postgres fallito: %s", exc)
        return 4

    _log_report(report, dry_run=args.dry_run)
    if report.bank_missing:
        logger.error("Nothing imported: connect Revolut through Enable Banking and run its "
                     "first update, then import the statement again.")
        return REFUSED_EXIT
    if not args.dry_run:
        report_new_rows(report.total_new)
    logger.info("Backfill %s OK (idempotente): %d righe nuove totali.",
                "simulato" if args.dry_run else "eseguito", report.total_new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
