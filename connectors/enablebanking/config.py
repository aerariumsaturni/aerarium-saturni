"""Config Postgres del connettore Enable Banking — segreti SOLO da env/.env.

La config EB (app_id + chiave privata PEM) è già gestita da client.load_config().
Qui si replica solo la PostgresConfig del connettore IBKR (stesso schema, stesso DB).
"""

from __future__ import annotations

from dataclasses import dataclass
import os


@dataclass(frozen=True)
class PostgresConfig:
    user: str
    password: str
    db: str
    host: str
    port: int

    def dsn(self) -> str:
        # password mai loggata: il DSN si costruisce solo al momento della connessione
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
    """Carica la config Postgres da env. Solleva se mancanti i campi critici."""
    return PostgresConfig(
        user=_require_env("POSTGRES_USER"),
        password=_require_env("POSTGRES_PASSWORD"),
        db=_require_env("POSTGRES_DB"),
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
    )
