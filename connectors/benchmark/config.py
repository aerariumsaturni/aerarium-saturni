"""Config del connettore benchmark — nessun segreto (i file sono pubblici: niente chiavi).

- BENCHMARKS: i fondi da importare vivono IN CODICE (sono parte del prodotto:
  il pannello confronta ESATTAMENTE queste serie), non in .env.
- BENCHMARK_START_DATE (env, opzionale): inizio dello storico al PRIMO run di
  un indice (tabella vuota per quel simbolo). Default 2023-01-01. Dal secondo
  run in poi si scrive solo la coda (ultima data in tabella - OVERLAP_DAYS).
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
    """Un fondo da importare e confrontare.

    symbol:   chiave dello store (benchmark_prices.symbol) — leggibile e stabile.
    ticker:   nome del file dello storico sul sito del gestore (fetch.NAV_URL).
    isin:     deve comparire nel file: protegge da un fondo diverso.
    label:    etichetta leggibile (l'indice seguito e il fondo).
    key:      chiave stabile della serie nell'API (= symbol).
    currency: valuta delle quote; la conversione avviene al layer di lettura (tassi BCE).
    """
    symbol: str
    ticker: str
    isin: str
    label: str
    key: str
    currency: str = "USD"


# Quote (NAV) di ETF ad ACCUMULAZIONE: i dividendi restano nel fondo, quindi la quota si
# muove come l'indice net return, meno i costi del fondo. Gli ETF a distribuzione non vanno
# bene: la quota scende a ogni dividendo.
BENCHMARKS: tuple[BenchmarkSpec, ...] = (
    BenchmarkSpec(
        symbol="SPYY",
        ticker="spyy-gy",
        isin="IE00B44Z5B48",
        label="MSCI ACWI (ETF SPYY)",
        key="SPYY",
    ),
    # storico dal 2023-10-31, data di lancio del fondo
    BenchmarkSpec(
        symbol="SPYL",
        ticker="spyl-gy",
        isin="IE000XZSV718",
        label="S&P 500 (ETF SPYL)",
        key="SPYL",
    ),
)

# Inizio dello storico al primo run (i file partono dal lancio di ogni fondo).
DEFAULT_START_DATE = date(2023, 1, 1)

# Overlap dei run incrementali: si riscrivono gli ultimi N giorni già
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
