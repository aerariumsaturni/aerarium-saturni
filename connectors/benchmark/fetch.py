"""fetch() — scarica i livelli giornalieri di UN indice dall'endpoint MSCI.

Endpoint (NON documentato, dietro il tool «End of day index data search» di
msci.com; stato a settembre 2026):

    GET https://app2.msci.com/products/service/index/indexmaster/getLevelDataForGraph
        ?currency_symbol=EUR&index_variant=NETR&data_frequency=DAILY
        &start_date=AAAAMMGG&end_date=AAAAMMGG&index_codes=<codice>

UNA richiesta per indice: con più codici la risposta contiene solo il primo.

MSCI's terms of use may forbid automated use: the connector is off by default and the page says so
where it is turned on (`benchmark.terms`). Buone maniere:
- User-Agent ONESTO: name, version and public address of the program, nothing about who runs it;
- timeout; al massimo UN retry, dopo un'attesa (niente martellamento);
- l'I/O HTTP è ISOLATO e INIETTABILE (`transport(url) -> str`, `sleep(s)`):
  i test non toccano mai la rete.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Callable, Optional
from urllib.parse import urlencode

from core.version import VERSION

MSCI_ENDPOINT = (
    "https://app2.msci.com/products/service/index/indexmaster/"
    "getLevelDataForGraph"
)

# True for whoever runs it: the program and its version, no claim about the user or the use.
HEADERS: dict[str, str] = {
    "User-Agent": f"aerarium-saturni/{VERSION} (+https://github.com/aerariumsaturni/aerarium-saturni)",
    "Accept": "application/json",
}

TIMEOUT_S = 30.0
RETRY_WAIT_S = 20.0   # una sola attesa, poi un solo nuovo tentativo
MAX_ATTEMPTS = 2

# Transport: esegue una GET e ritorna il corpo testuale (JSON).
Transport = Callable[[str], str]


class BenchmarkFetchError(RuntimeError):
    """Errore di rete/HTTP verso MSCI (fail pulito, non silenzioso)."""


def build_msci_url(index_code: str, start: date, end: date,
                   *, currency: str = "EUR") -> str:
    """URL per UN indice su [start, end] (date AAAAMMGG, inclusive)."""
    if not index_code.isdigit():
        # anche "892400,984000": la multi-richiesta restituisce solo il primo
        raise ValueError(f"index_code non valido (un solo codice numerico): {index_code!r}")
    params = {
        "currency_symbol": currency,
        "index_variant": "NETR",
        "data_frequency": "DAILY",
        "start_date": start.strftime("%Y%m%d"),
        "end_date": end.strftime("%Y%m%d"),
        "index_codes": index_code,
    }
    return f"{MSCI_ENDPOINT}?{urlencode(params)}"


def _default_transport(url: str) -> str:
    """Transport via httpx. Importato lazy: i test non richiedono httpx."""
    import httpx  # dipendenza necessaria solo al run

    response = httpx.get(url, headers=HEADERS, timeout=TIMEOUT_S,
                         follow_redirects=True)
    response.raise_for_status()
    return response.text


def fetch(
    index_code: str,
    start: date,
    end: date,
    transport: Optional[Transport] = None,
    *,
    currency: str = "EUR",
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Scarica il JSON grezzo per un indice, da passare a normalize().

    Al massimo MAX_ATTEMPTS (=2) tentativi, con RETRY_WAIT_S di attesa tra i due.

    Raises:
        BenchmarkFetchError: errore HTTP/rete anche dopo il retry.
    """
    if transport is None:
        transport = _default_transport
    url = build_msci_url(index_code, start, end, currency=currency)
    last_exc: Optional[Exception] = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return transport(url)
        except Exception as exc:  # rete/HTTP
            last_exc = exc
            if attempt < MAX_ATTEMPTS:
                sleep(RETRY_WAIT_S)
    raise BenchmarkFetchError(
        f"download MSCI fallito per l'indice {index_code} dopo "
        f"{MAX_ATTEMPTS} tentativi: {last_exc}"
    ) from last_exc
