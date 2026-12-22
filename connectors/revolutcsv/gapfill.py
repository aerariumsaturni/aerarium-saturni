"""Riempimento dei BUCHI Revolut dall'estratto conto per periodo.

Problema: al passaggio consolidato CSV -> Enable Banking alcuni
conti hanno un tratto senza movimenti. Il cutoff del backfill originale (run.py)
è PER VALUTA: se la prima data EB in EUR è quella del pocket (altro conto), il
consolidato si ferma prima dell'inizio EB del conto corrente.

Regola di questo import:
- per ogni conto corrente, finestra = [ultima data delle righe NON-EB e NON di questo
  import, prima data EB del conto], ESTREMI INCLUSI. Fuori finestra non si scrive mai:
  prima c'è il consolidato, dopo c'è EB (disgiunzione per costruzione);
- dentro la finestra, confronto riga per riga con ciò che è già in DB (necessario sui
  due giorni di bordo, che entrambe le fonti possono coprire in parte): una riga
  dell'estratto è «già presente» se sullo stesso conto esiste una riga non ancora
  abbinata con lo stesso |importo| e data = completamento o inizio. Il valore assoluto
  serve perché EB registra i giroconti al pocket col segno del pocket (per esempio
  +0,50 in EB contro −0,50 nell'estratto): meglio perdere una riga che duplicarla, e
  ogni abbinamento a segno opposto è contato e dichiarato;
- il prodotto «Savings» (pocket) non si importa: è un caso a parte (conto EB separato,
  storico mai importato, movimenti tutti interni salvo i bonifici al broker).
Idempotente: raw_ref 'revstm:' + upsert ON CONFLICT; le righe 'revstm:' non spostano
la finestra, quindi il secondo run le riconosce come «già importate».
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from .account_statement import (
    RAW_REF_PREFIX,
    ParsedAccountStatement,
    StatementRow,
    parse_account_statement_file,
)
from .db import (
    DIALECT_POSTGRES,
    EB_RAW_REF_PREFIX,
    _placeholder,
    _to_date,
    count_transactions,
    resolve_account_id,
    upsert_rows,
)

logger = logging.getLogger("connectors.revolutcsv.gapfill")

PRODUCT_CURRENT = "Current"
PRODUCT_SAVINGS = "Savings"


@dataclass
class AccountGapReport:
    product: str
    currency: str
    rows_in_file: int
    account_id: Optional[int] = None
    window_lo: Optional[date] = None
    window_hi: Optional[date] = None
    outside_window: int = 0       # competenza del consolidato (prima) o di EB (dopo)
    already_imported: int = 0     # stesso raw_ref 'revstm:' già in DB (run precedente)
    already_present: int = 0      # abbinata a una riga di un'altra fonte
    sign_mismatch: int = 0        # di cui abbinate a segno opposto (quirk EB pocket)
    new: int = 0
    skip_reason: Optional[str] = None


@dataclass
class GapFillReport:
    by_key: dict[tuple[str, str], AccountGapReport] = field(default_factory=dict)
    skipped_states: dict[str, int] = field(default_factory=dict)
    invalid_rows: int = 0

    @property
    def total_new(self) -> int:
        return sum(r.new for r in self.by_key.values())


def _window(conn, dialect: str, account_id: int) -> tuple[Optional[date], Optional[date]]:
    ph = _placeholder(dialect)
    cur = conn.cursor()
    cur.execute(
        f"SELECT MIN(date) FROM transactions WHERE account_id = {ph} AND raw_ref LIKE {ph}",
        (account_id, EB_RAW_REF_PREFIX + "%"))
    hi = _to_date(cur.fetchone()[0])
    if hi is None:
        return None, None
    cur.execute(
        f"SELECT MAX(date) FROM transactions WHERE account_id = {ph} "
        f"AND raw_ref NOT LIKE {ph} AND raw_ref NOT LIKE {ph} AND date < {ph}",
        (account_id, EB_RAW_REF_PREFIX + "%", RAW_REF_PREFIX + "%", hi.isoformat()))
    lo = _to_date(cur.fetchone()[0])
    return lo, hi


def _existing(conn, dialect: str, account_id: int, lo: date, hi: date) -> list[dict[str, Any]]:
    ph = _placeholder(dialect)
    cur = conn.cursor()
    cur.execute(
        f"SELECT date, amount, raw_ref FROM transactions WHERE account_id = {ph} "
        f"AND date >= {ph} AND date <= {ph}",
        (account_id, (lo - timedelta(days=1)).isoformat(), (hi + timedelta(days=1)).isoformat()))
    return [
        {"date": _to_date(d), "amount": Decimal(str(a)), "raw_ref": r, "claimed": False}
        for d, a, r in cur.fetchall()
    ]


def _match(pool: list[dict[str, Any]], row: StatementRow) -> Optional[dict[str, Any]]:
    """Riga esistente non abbinata con stesso |importo| e data = completamento o inizio.
    Preferisce lo stesso segno e la data di completamento."""
    dates = [row.tx.date, row.started]
    amt = row.tx.amount
    for same_sign in (True, False):
        for d in dates:
            for p in pool:
                if p["claimed"] or p["date"] != d:
                    continue
                if (p["amount"] == amt) if same_sign else (p["amount"] == -amt):
                    return p
    return None


def _fill_account(conn, dialect: str, rep: AccountGapReport, rows: list[StatementRow],
                  *, dry_run: bool) -> None:
    rep.account_id = resolve_account_id(conn, dialect, rep.currency)
    if rep.account_id is None:
        rep.skip_reason = "no-account"
        return
    lo, hi = _window(conn, dialect, rep.account_id)
    rep.window_lo, rep.window_hi = lo, hi
    if hi is None:
        rep.skip_reason = "no-eb"   # senza EB non c'è un confine sicuro
        return
    if lo is None:
        rep.skip_reason = "no-lower-bound"
        return

    in_window = [r for r in rows if lo <= r.tx.date <= hi]
    rep.outside_window = len(rows) - len(in_window)
    pool = _existing(conn, dialect, rep.account_id, lo, hi)
    refs = {p["raw_ref"]: p for p in pool}

    to_write = []
    for r in in_window:
        own = refs.get(r.tx.raw_ref)
        if own is not None and not own["claimed"]:
            own["claimed"] = True
            rep.already_imported += 1
    for r in in_window:
        if r.tx.raw_ref in refs:
            continue
        p = _match([q for q in pool if not q["raw_ref"].startswith(RAW_REF_PREFIX)], r)
        if p is not None:
            p["claimed"] = True
            rep.already_present += 1
            if p["amount"] != r.tx.amount:
                rep.sign_mismatch += 1
        else:
            to_write.append(r.tx)
    rep.new = len(to_write)
    if dry_run or not to_write:
        return
    before = count_transactions(conn)
    upsert_rows(conn, dialect, rep.account_id, to_write)
    written = count_transactions(conn) - before
    if written != len(to_write):   # fail-loud: il conteggio deve tornare esatto
        raise RuntimeError(
            f"Conto {rep.product}/{rep.currency}: attese {len(to_write)} righe nuove, "
            f"scritte {written}")


def run_gapfill(conn, dialect: str, parsed: ParsedAccountStatement, *,
                dry_run: bool = False) -> GapFillReport:
    """Applica (o simula) il riempimento dei buchi. Commit unico; dry-run = rollback."""
    report = GapFillReport(skipped_states=dict(parsed.skipped_states),
                           invalid_rows=parsed.invalid_rows)
    groups: dict[tuple[str, str], list[StatementRow]] = {}
    for r in parsed.rows:
        groups.setdefault((r.product, r.tx.currency), []).append(r)
    for key in sorted(groups):
        product, ccy = key
        rep = AccountGapReport(product=product, currency=ccy, rows_in_file=len(groups[key]))
        report.by_key[key] = rep
        if product == PRODUCT_SAVINGS:
            rep.skip_reason = "savings-non-importato"
            continue
        if product != PRODUCT_CURRENT:
            rep.skip_reason = "prodotto-sconosciuto"
            continue
        _fill_account(conn, dialect, rep, groups[key], dry_run=dry_run)
    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return report


def _log_report(report: GapFillReport, *, dry_run: bool) -> None:
    logger.info("Esito %s per prodotto/valuta:", "DRY-RUN (nessuna scrittura)" if dry_run else "run")
    for (product, ccy), r in sorted(report.by_key.items()):
        if r.skip_reason:
            logger.info("  %s %s: %d righe -> SALTATO (%s)", product, ccy, r.rows_in_file,
                        r.skip_reason)
            continue
        logger.info(
            "  %s %s [conto id=%s] finestra %s..%s: %d righe | fuori finestra %d | "
            "già importate %d | già presenti %d (di cui segno opposto %d) | NUOVE %d",
            product, ccy, r.account_id, r.window_lo, r.window_hi, r.rows_in_file,
            r.outside_window, r.already_imported, r.already_present, r.sign_mismatch, r.new)
    for state, n in sorted(report.skipped_states.items()):
        logger.info("  Righe con State=%s escluse: %d", state, n)
    if report.invalid_rows:
        logger.warning("  Righe non parsabili (contate, non scritte): %d", report.invalid_rows)
    if any(r.new and ccy != "EUR" for (_, ccy), r in report.by_key.items()):
        logger.info("Scritte righe NON-EUR con amount_base NULL: eseguire ora "
                    "`python -m connectors.ecb.run`.")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(
        description="Riempie i buchi Revolut fra consolidato ed Enable Banking "
                    "dall'estratto conto per periodo (CSV).")
    parser.add_argument("csv_file")
    parser.add_argument("--dry-run", action="store_true")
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
        parsed = parse_account_statement_file(path)
    except Exception as exc:  # header inatteso / file illeggibile: fail pulito
        logger.error("Parsing fallito per %s: %s", path.name, exc)
        return 3
    if not parsed.rows:
        logger.error("Nessuna riga COMPLETED in %s", path.name)
        return 2
    try:
        import psycopg
    except ImportError:
        logger.error("psycopg non installato.")
        return 5
    from connectors.ibkr.config import load_postgres_config
    try:
        with psycopg.connect(load_postgres_config().dsn()) as conn:
            report = run_gapfill(conn, DIALECT_POSTGRES, parsed, dry_run=args.dry_run)
    except Exception as exc:
        logger.error("Riempimento su Postgres fallito: %s", exc)
        return 4
    _log_report(report, dry_run=args.dry_run)
    logger.info("Riempimento %s OK: %d righe nuove.",
                "simulato" if args.dry_run else "eseguito", report.total_new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
