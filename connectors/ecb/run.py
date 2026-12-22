"""Entrypoint del connettore FX BCE: fetch -> normalize -> write fx_rates -> backfill.

Uso:
    python -m connectors.ecb.run

Flusso:
    1. scarica il feed XML dei reference rates BCE (storico completo per default);
    2. normalizza a righe (currency, date, rate_to_eur) per le valute di interesse
       (config.wanted_currencies) + EUR=1.0;
    3. upsert idempotente su fx_rates;
    4. BACKFILL in EUR base:
         - transactions non-EUR -> amount_base, fx_rate (fallback al tasso <= data);
         - balances (EUR incluso) -> balance_base, fx_rate.

I feed BCE sono pubblici e anonimi: nessun segreto. Errori attesi (rete giù,
feed non raggiungibile): si logga e si fallisce in modo PULITO (exit code != 0).
"""

from __future__ import annotations

import logging
import sys

from . import convert
from .config import ecb_feed_url, load_postgres_config, wanted_currencies
from .db import DIALECT_POSTGRES, write_rates
from .fetch import EcbFetchError, fetch
from .normalize import normalize

logger = logging.getLogger("connectors.ecb")


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        logger.debug("python-dotenv non installato: si usano le env già presenti.")


def stored_currencies(conn) -> list[str]:
    """The currencies of the accounts, movements, balances and positions already stored."""
    union = " UNION ".join(f"SELECT currency FROM {table} WHERE currency IS NOT NULL"
                           for table in ("accounts", "transactions", "balances", "positions"))
    return sorted(row[0] for row in conn.execute(union).fetchall())


def _stored(dsn: str) -> list[str]:
    import psycopg

    try:
        with psycopg.connect(dsn) as conn:
            return stored_currencies(conn)
    except Exception as exc:  # noqa: BLE001 - the write below fails with its own message
        logger.warning("Currencies in use not read (%s): only the default ones.", type(exc).__name__)
        return []


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logga l'URL a INFO: qui non c'è nulla di segreto, ma per coerenza col
    # resto dei connettori si tiene il logging di rete a WARNING.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    _load_dotenv()

    try:
        pg_cfg = load_postgres_config()
    except RuntimeError as exc:
        logger.error("Config Postgres mancante: %s", exc)
        return 2

    # --- fetch + normalize ---
    url = ecb_feed_url()
    currencies = wanted_currencies(_stored(pg_cfg.dsn()))
    logger.info("Scarico i reference rates BCE (valute: %s).", ", ".join(currencies))
    try:
        xml_text = fetch(url=url)
    except EcbFetchError as exc:
        logger.error("Download feed BCE fallito: %s", exc)
        return 3

    try:
        data = normalize(xml_text, currencies=currencies, include_eur=True)
    except Exception as exc:  # XML malformato: fail pulito
        logger.error("Parsing feed BCE fallito: %s", exc)
        return 3

    logger.info(
        "Normalizzati: %d tassi su %d giornate (%d nodi scartati).",
        len(data.rows), data.days, data.skipped_invalid,
    )
    if not data.rows:
        logger.error("Nessun tasso normalizzato: feed vuoto o inatteso.")
        return 3

    # --- scrittura idempotente + backfill su Postgres ---
    try:
        import psycopg

        with psycopg.connect(pg_cfg.dsn()) as conn:
            counts = write_rates(conn, data, dialect=DIALECT_POSTGRES)
            logger.info("fx_rates upsert idempotente OK: %d righe.", counts["rates"])

            tx = convert.backfill_transactions(conn, dialect=DIALECT_POSTGRES)
            logger.info(
                "Backfill transactions non-EUR: %d candidate, %d valorizzate, "
                "%d senza tasso.",
                tx["candidate"], tx["updated"], tx["still_null"],
            )

            bal = convert.backfill_balances(conn, dialect=DIALECT_POSTGRES)
            logger.info(
                "Backfill balances (EUR incluso): %d candidate, %d valorizzate, "
                "%d senza tasso.",
                bal["candidate"], bal["updated"], bal["still_null"],
            )
    except Exception as exc:  # connessione/SQL: fail pulito, non silenzioso
        logger.error("Scrittura/backfill su Postgres fallito: %s", exc)
        return 4

    logger.info("Connettore FX BCE completato.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
