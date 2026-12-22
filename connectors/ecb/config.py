"""Config del connettore FX BCE — nessun segreto (i feed BCE sono pubblici).

- PostgresConfig: identica agli altri connettori (stesso DB applicativo).
- ECB feed URL + valute di interesse: parametrizzabili via env, con default sensati.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Iterable

from core import settings


# Feed storico completo: copre 1999-01-04 -> oggi in una sola richiesta, così si
# copre la data di qualunque movimento o saldo, anche vecchio.
# Override possibile con ECB_FX_URL (es. il 90d per import
# incrementali più leggeri).
ECB_FX_URL_DEFAULT = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml"

# Always imported, besides the currencies in use (`run.stored_currencies`): so that a first account
# in one of them has its rate at once. The whole feed (about 30 currencies since 1999) would write
# hundreds of thousands of rows for nothing. EUR is always there, at 1.0.
# ECB_FX_CURRENCIES (comma separated) replaces both.
DEFAULT_CURRENCIES = ("USD", "CHF", "GBP")


@dataclass(frozen=True)
class PostgresConfig:
    user: str
    password: str
    db: str
    host: str
    port: int

    def dsn(self) -> str:
        # password mai loggata: il DSN si costruisce solo alla connessione
        return (
            f"postgresql://{self.user}:{self.password}"
            f"@{self.host}:{self.port}/{self.db}"
        )


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(
            f"Variabile d'ambiente '{name}' mancante o vuota. "
            "Copia .env.example in .env e riempila (segreti solo in .env)."
        )
    return value


def load_postgres_config() -> PostgresConfig:
    """Carica la config Postgres da env. Solleva se mancano i campi critici."""
    return PostgresConfig(
        user=_require_env("POSTGRES_USER"),
        password=_require_env("POSTGRES_PASSWORD"),
        db=_require_env("POSTGRES_DB"),
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
    )


def ecb_feed_url() -> str:
    """URL del feed BCE (default: storico completo)."""
    return os.environ.get("ECB_FX_URL", ECB_FX_URL_DEFAULT)


def _codes(raw: str) -> tuple[str, ...]:
    return tuple(c.strip().upper() for c in raw.split(",") if c.strip())


def wanted_currencies(stored: Iterable[str] = ()) -> tuple[str, ...]:
    """The currencies to import: `ECB_FX_CURRENCIES`, else the defaults, those the user can choose
    in the dashboard and those `stored` with accounts and movements."""
    chosen = _codes(os.environ.get("ECB_FX_CURRENCIES", ""))
    if chosen:
        return chosen
    return tuple(dict.fromkeys(
        c for c in (*DEFAULT_CURRENCIES, *settings.get("DISPLAY_CCY_ALLOWED"),
                    *(s.strip().upper() for s in stored if s)) if c != "EUR"))
