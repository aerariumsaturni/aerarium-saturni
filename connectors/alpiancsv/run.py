"""Import degli estratti conto Alpian (CSV dall'app) — da file o dalla cartella inbox.


Due modi:
- `--from-file PATH` (ripetibile): importa quei file, non li sposta;
- senza argomenti = modo INBOX (quello del job notturno, `jobs/run_ingestion.py`):
  importa ogni `*.csv` in `ALPIAN_INBOX_DIR` (default `data/alpian/inbox`) e, solo
  dopo il commit, lo sposta in `ALPIAN_IMPORTED_DIR` (default `data/alpian/importati`)
  con un prefisso di data e ora. Cartella assente o vuota = niente da fare, exit 0.
  Un file che non passa i controlli resta nell'inbox e il passo esce 4 (job rosso,
  mai in silenzio); gli altri file vengono comunque importati.

Idempotente e sicuro sulle sovrapposizioni: reimportare lo stesso file, o due estratti
con periodi sovrapposti, non duplica (raw_ref, vedi normalize._raw_ref).

Uso:
    .venv/bin/python -m connectors.alpiancsv.run --from-file "data/Account statement - ....csv" --dry-run
    .venv/bin/python -m connectors.alpiancsv.run                       # modo inbox
Exit code: 0 ok · 2 configurazione (file/env/dipendenze) · 3 DB · 4 dati (file rifiutato).
"""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from core import jobs

from .db import (
    DIALECT_POSTGRES,
    count_account_transactions,
    ensure_account,
    upsert_balance,
    upsert_transactions,
)
from .normalize import ParsedStatement, StatementParseError, parse_statement_file

logger = logging.getLogger("connectors.alpiancsv.run")

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_DB = 3
EXIT_DATA = 4

DEFAULT_INBOX = "data/alpian/inbox"
DEFAULT_IMPORTED = "data/alpian/importati"


@dataclass
class CurrencyReport:
    currency: str
    rows_in_file: int
    account_id: Optional[int] = None
    new: int = 0
    balance: Optional[str] = None
    balance_date: Optional[str] = None


@dataclass
class ImportReport:
    by_currency: dict[str, CurrencyReport] = field(default_factory=dict)
    unknown_types: dict[str, int] = field(default_factory=dict)

    @property
    def total_rows(self) -> int:
        return sum(r.rows_in_file for r in self.by_currency.values())

    @property
    def total_new(self) -> int:
        return sum(r.new for r in self.by_currency.values())


def import_statement(conn, dialect: str, parsed: ParsedStatement, *,
                     dry_run: bool = False) -> ImportReport:
    """Scrive un estratto gia' parsato (o lo simula). Commit unico; dry-run = rollback."""
    report = ImportReport(unknown_types=dict(parsed.unknown_types))
    for ccy, rows in sorted(parsed.rows_by_currency.items()):
        rep = CurrencyReport(currency=ccy, rows_in_file=len(rows))
        report.by_currency[ccy] = rep
        bal = parsed.balances[ccy]
        rep.balance, rep.balance_date = str(bal.balance), bal.as_of_date.isoformat()
        if dry_run:
            continue
        rep.account_id = ensure_account(conn, dialect, ccy)
        before = count_account_transactions(conn, dialect, rep.account_id)
        upsert_transactions(conn, dialect, rep.account_id, rows)
        rep.new = count_account_transactions(conn, dialect, rep.account_id) - before
        upsert_balance(conn, dialect, rep.account_id, bal)
    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return report


def _log_report(name: str, report: ImportReport, *, dry_run: bool) -> None:
    mode = "DRY-RUN (nessuna scrittura)" if dry_run else "import"
    for ccy, r in sorted(report.by_currency.items()):
        # Il saldo non si logga in chiaro (i log dell'host finiscono nel journal):
        # si dichiara solo la data a cui si riferisce.
        logger.info("%s %s | %s: %d righe, %d nuove | saldo al %s [conto id=%s]",
                    mode, name, ccy, r.rows_in_file, r.new, r.balance_date, r.account_id)
    if report.unknown_types:
        logger.warning("%s: Type Alpian mai visti (categoria tecnica NULL): %s",
                       name, report.unknown_types)


def _connect():
    """Connessione Postgres dalle env (.env). Solleva in caso di problemi."""
    import psycopg

    from connectors.ibkr.config import load_postgres_config

    return psycopg.connect(load_postgres_config().dsn())


def _parse(path: Path) -> tuple[Optional[ParsedStatement], Optional[str]]:
    """`(estratto, None)` se valido, `(None, motivo)` se rifiutato (zero scritture)."""
    try:
        parsed = parse_statement_file(path)
    except (StatementParseError, UnicodeDecodeError) as exc:
        logger.error("File RIFIUTATO %s (zero scritture): %s", path.name, exc)
        return None, str(exc)
    if parsed.reversed_order:
        logger.warning("%s: righe in ordine decrescente, riordinate (saldo chiude).", path.name)
    return parsed, None


def _inbox_files(inbox: Path) -> list[Path]:
    return sorted(p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() == ".csv")


def _move_imported(path: Path, imported: Path) -> Path:
    imported.mkdir(parents=True, exist_ok=True)
    dest = imported / f"{datetime.now().strftime('%Y%m%dT%H%M%S')}-{path.name}"
    shutil.move(str(path), str(dest))
    return dest


def _registra(conn, dialect: str, status: str, message: str, **counts) -> None:
    """Una riga in `manual_uploads` per file dell'inbox (origine `inbox`). Fail-soft."""
    jobs.record_manual_upload(conn, dialect, provider_id="alpiancsv", origin="inbox",
                              status=status, http_status=None, message=message, **counts)


def run_files(conn, dialect: str, paths: list[Path], *, dry_run: bool,
              move_to: Optional[Path] = None) -> int:
    """Importa i file uno per uno (commit per file). Ritorna l'exit code."""
    rc = EXIT_OK
    for path in paths:
        parsed, rifiuto = _parse(path)
        if parsed is None:
            rc = EXIT_DATA
            if not dry_run:
                _registra(conn, dialect, "rejected", f"rejected: {rifiuto}")
            continue
        if parsed.n_rows == 0:
            logger.warning("%s: nessun movimento nel file (solo intestazione).", path.name)
        report = import_statement(conn, dialect, parsed, dry_run=dry_run)
        _log_report(path.name, report, dry_run=dry_run)
        if not dry_run:
            ultimo = max((r.balance_date for r in report.by_currency.values() if r.balance_date),
                         default=None)
            _registra(conn, dialect, "accepted",
                      f"inbox import: {report.total_rows} rows, {report.total_new} new",
                      rows=report.total_rows, new_rows=report.total_new,
                      last_movement=date.fromisoformat(ultimo) if ultimo else None)
        if move_to is not None and not dry_run:
            dest = _move_imported(path, move_to)
            logger.info("%s importato e spostato in %s", path.name, dest.parent)
    return rc


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(
        description="Import estratti conto Alpian (CSV dall'app): da file o da inbox.")
    parser.add_argument("--from-file", action="append", default=[], metavar="PATH",
                        help="File CSV da importare (ripetibile). Senza: modo inbox.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Parsa e controlla SENZA scrivere sul DB (inbox: non sposta).")
    args = parser.parse_args(argv)

    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        logger.debug("python-dotenv non installato: si usano le env gia' presenti.")

    move_to: Optional[Path] = None
    if args.from_file:
        paths = [Path(p) for p in args.from_file]
        mancanti = [p for p in paths if not p.is_file()]
        if mancanti:
            logger.error("File non trovati: %s", [str(p) for p in mancanti])
            return EXIT_CONFIG
    else:
        inbox = Path(os.environ.get("ALPIAN_INBOX_DIR", DEFAULT_INBOX))
        move_to = Path(os.environ.get("ALPIAN_IMPORTED_DIR", DEFAULT_IMPORTED))
        if not inbox.is_dir():
            logger.info("Inbox Alpian assente (%s): niente da importare.", inbox)
            return EXIT_OK
        paths = _inbox_files(inbox)
        if not paths:
            logger.info("Inbox Alpian vuota (%s): niente da importare.", inbox)
            return EXIT_OK
        logger.info("Inbox Alpian: %d file da importare.", len(paths))

    try:
        conn = _connect()
    except ImportError:
        logger.error("psycopg non installato: impossibile scrivere su Postgres.")
        return EXIT_CONFIG
    except Exception as exc:  # env mancanti o DB irraggiungibile: fail pulito
        logger.error("Connessione Postgres fallita: %s", exc)
        return EXIT_DB
    try:
        with conn:
            return run_files(conn, DIALECT_POSTGRES, paths, dry_run=args.dry_run,
                             move_to=move_to)
    except Exception as exc:  # SQL: fail pulito, il file resta nell'inbox
        logger.error("Import Alpian su Postgres fallito: %s", exc)
        return EXIT_DB


if __name__ == "__main__":
    sys.exit(main())
