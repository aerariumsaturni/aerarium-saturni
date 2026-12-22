"""Backfill una-tantum dello storico IBKR da XML scaricati a mano.

Il Flex Web Service è limitato a 365 giorni per richiesta: per importare lo
storico pre-2026 si scaricano a mano dal portale IBKR più XML (uno per anno,
periodo "Select One"), e si caricano con questo comando. Riusa normalize() +
write_normalized() (idempotenti) del connettore live. NON tocca la rete.

Immutabilità: scrive SOLO righe con data < STORICO_CUTOFF
(filter_by_cutoff historical=True). Il blocco pre-2026 è di competenza esclusiva
di questo comando; il job giornaliero possiede invece >= cutoff.

Uso (stack Docker su, .env riempito):
    .venv/bin/python -m connectors.ibkr.backfill data/ibkr-storico/*.xml
    # solo alcune tabelle (es. re-import delle operazioni dopo la migrazione 008,
    # senza riscrivere i movimenti non-EUR che in DB hanno la convenzione BCE):
    .venv/bin/python -m connectors.ibkr.backfill --solo trades data/ibkr-storico/*.xml
"""
from __future__ import annotations

import argparse
import glob
import logging
import sys
from pathlib import Path

from .config import load_postgres_config
from .cutoff import STORICO_CUTOFF, filter_by_cutoff
from .db import DIALECT_POSTGRES, write_normalized
from .normalize import NormalizedData, normalize

logger = logging.getLogger("connectors.ibkr.backfill")


def _expand_paths(patterns: list[str]) -> list[Path]:
    """Espande i glob della CLI in una lista ordinata e deduplicata di Path."""
    seen: set[str] = set()
    files: list[Path] = []
    for pat in patterns:
        matched = sorted(glob.glob(pat))
        if not matched:
            logger.warning("Nessun file per il pattern: %s", pat)
        for m in matched:
            if m not in seen:
                seen.add(m)
                files.append(Path(m))
    return files


def load_and_merge(paths: list[Path]) -> NormalizedData:
    """Legge e normalizza più XML, concatenando le righe in un unico NormalizedData.

    L'idempotenza a valle (write_normalized) gestisce le sovrapposizioni tra
    finestre annuali: stesse chiavi → UPDATE in place, nessun duplicato.
    """
    merged = NormalizedData()
    for p in paths:
        xml = p.read_text(encoding="utf-8")
        data = normalize(xml)
        merged.positions.extend(data.positions)
        merged.balances.extend(data.balances)
        merged.snapshots.extend(data.snapshots)
        merged.transactions.extend(data.transactions)
        merged.trades.extend(data.trades)
        merged.corporate_actions.extend(data.corporate_actions)
        logger.info(
            "Letto %s: %d pos, %d bal, %d snap, %d tx, %d trades, %d azioni societarie",
            p.name, len(data.positions), len(data.balances),
            len(data.snapshots), len(data.transactions), len(data.trades),
            len(data.corporate_actions),
        )
    return merged


TABELLE = ("positions", "balances", "snapshots", "transactions", "trades",
           "corporate_actions")


def select_tables(data: NormalizedData, tables: list[str] | None) -> NormalizedData:
    """Tiene solo le tabelle richieste (`--solo`); None = tutte (comportamento storico).

    Dopo la migrazione 008 le operazioni vecchie vanno reimportate, ma i movimenti
    dello stesso XML no: quelli non-EUR scritti con il cambio BCE verrebbero riscritti
    con quello di IBKR. Una tabella sconosciuta è un errore, non un no-op
    silenzioso: un refuso non deve far credere di aver importato qualcosa.
    """
    if tables is None:
        return data
    ignote = sorted(set(tables) - set(TABELLE))
    if ignote:
        raise ValueError(f"Tabelle sconosciute per --solo: {ignote} (ammesse: {TABELLE})")
    return NormalizedData(**{t: (getattr(data, t) if t in tables else []) for t in TABELLE})


def prepare_backfill(paths: list[Path]) -> NormalizedData:
    """load_and_merge + guard storico (tiene SOLO le righe < STORICO_CUTOFF)."""
    return filter_by_cutoff(load_and_merge(paths), historical=True)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="Backfill storico IBKR da XML Flex scaricati a mano.",
    )
    parser.add_argument("files", nargs="+", help="XML Flex (glob ammesso).")
    parser.add_argument(
        "--solo", action="append", choices=TABELLE, default=None, metavar="TABELLA",
        help=(f"Scrive solo questa tabella (ripetibile: --solo trades --solo positions; "
              f"tra: {', '.join(TABELLE)}). Default: tutte."),
    )
    args = parser.parse_args(argv)

    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    paths = _expand_paths(args.files)
    if not paths:
        logger.error("Nessun file XML da importare.")
        return 2

    data = select_tables(prepare_backfill(paths), args.solo)
    logger.info(
        "Da scrivere (storico < %s): %d pos, %d bal, %d snap, %d tx, %d trades, "
        "%d azioni societarie",
        STORICO_CUTOFF.isoformat(), len(data.positions), len(data.balances),
        len(data.snapshots), len(data.transactions), len(data.trades),
        len(data.corporate_actions),
    )

    try:
        import psycopg
    except ImportError:
        logger.error("psycopg non installato: impossibile scrivere su Postgres.")
        return 5

    try:
        pg_cfg = load_postgres_config()
        with psycopg.connect(pg_cfg.dsn()) as conn:
            counts = write_normalized(conn, data, dialect=DIALECT_POSTGRES)
    except Exception as exc:  # connessione/SQL: fail pulito, non silenzioso
        logger.error("Scrittura su Postgres fallita: %s", exc)
        return 4

    logger.info("Backfill OK (idempotente): %s", counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
