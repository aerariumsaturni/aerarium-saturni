"""Config del connettore IBKR — segreti SOLO da env/.env.

Nessun valore di default per i segreti: se mancano, si solleva un errore esplicito.
Il file .env va copiato da .env.example.
"""

from __future__ import annotations

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class IbkrConfig:
    flex_token: str
    flex_query_id: str


@dataclass(frozen=True)
class PostgresConfig:
    user: str
    password: str
    db: str
    host: str
    port: int

    def dsn(self) -> str:
        # password non loggata: il DSN si costruisce solo al momento della connessione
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


def load_ibkr_config() -> IbkrConfig:
    """Carica token e query id IBKR da env. Solleva se mancanti."""
    return IbkrConfig(
        flex_token=_require_env("IBKR_FLEX_TOKEN"),
        flex_query_id=_require_env("IBKR_FLEX_QUERY_ID"),
    )


def load_postgres_config() -> PostgresConfig:
    """Carica la config Postgres da env. Solleva se mancanti i campi critici."""
    return PostgresConfig(
        user=_require_env("POSTGRES_USER"),
        password=_require_env("POSTGRES_PASSWORD"),
        db=_require_env("POSTGRES_DB"),
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
    )
