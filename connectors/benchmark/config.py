"""Config del connettore benchmark — nessun segreto (l'endpoint MSCI è anonimo:
niente chiavi).

- BENCHMARKS: gli indici da importare vivono IN CODICE (sono parte del prodotto:
  il pannello confronta ESATTAMENTE queste serie), non in .env.
- BENCHMARK_START_DATE (env, opzionale): inizio dello storico al PRIMO run di
  un indice (tabella vuota per quel simbolo). Default 2023-01-01. Dal secondo
  run in poi si scarica solo la coda (ultima data in tabella - OVERLAP_DAYS).
- PostgresConfig: identica agli altri connettori (stesso DB applicativo).

⚠️ Le etichette e i simboli sono DUPLICATI in api/queries.py (_BENCHMARK_SERIES)
e analytics/monthly_report.py (_BENCHMARK_SYMBOLS): l'immagine dell'API non
contiene il package dei connettori. Tenerli allineati a mano.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import os


@dataclass(frozen=True)
class BenchmarkSpec:
    """Un indice da importare e confrontare.

    symbol:     chiave dello store (benchmark_prices.symbol) — leggibile e stabile.
    index_code: codice MSCI dell'indice (parametro index_codes dell'endpoint).
    label:      etichetta leggibile (dice che è un INDICE, non un ETF:).
    key:        chiave stabile della serie nell'API (= symbol).
    currency:   valuta dei livelli richiesti all'endpoint (currency_symbol).
    """
    symbol: str
    index_code: str
    label: str
    key: str
    currency: str = "EUR"


# Indici MSCI Net Return in EUR.
# - 892400 MSCI ACWI: sostituisce VWCE.DE. NB: VWCE replica il FTSE All-World e
#   paga un TER; l'indice è lordo di costi -> la curva è «il mercato globale».
# - 984000 MSCI USA: sostituisce ^SP500TR. NB: MSCI USA (large+mid) ≠ S&P 500.
BENCHMARKS: tuple[BenchmarkSpec, ...] = (
    BenchmarkSpec(
        symbol="MSCI_ACWI_NR_EUR",
        index_code="892400",
        label="MSCI ACWI Net Return EUR",
        key="MSCI_ACWI_NR_EUR",
    ),
    BenchmarkSpec(
        symbol="MSCI_USA_NR_EUR",
        index_code="984000",
        label="MSCI USA Net Return EUR",
        key="MSCI_USA_NR_EUR",
    ),
)

# Inizio dello storico al primo run (disponibile dal 2023-01-02;
# prima non provato).
DEFAULT_START_DATE = date(2023, 1, 1)

# Overlap dei run incrementali: si richiedono di nuovo gli ultimi N giorni già
# in tabella, così una rettifica della fonte viene riscritta in place (upsert)
# e la finestra non è mai vuota nei giorni senza nuovi dati (weekend).
OVERLAP_DAYS = 7


def benchmark_start_date() -> date:
    """Inizio dello storico al primo run. Override: env BENCHMARK_START_DATE (AAAA-MM-GG).

    Un valore malformato NON passa in silenzio: meglio fallire subito che
    importare una finestra sbagliata senza accorgersene.
    """
    raw = os.environ.get("BENCHMARK_START_DATE", "").strip()
    if not raw:
        return DEFAULT_START_DATE
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise RuntimeError(
            f"BENCHMARK_START_DATE non valida: '{raw}' (atteso AAAA-MM-GG)."
        ) from exc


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
