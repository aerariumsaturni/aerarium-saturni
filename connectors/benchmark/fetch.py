"""fetch() — scarica lo storico delle quote (NAV) di UN fondo dal sito del gestore.

È il file Excel che ogni pagina di prodotto SPDR offre da scaricare («NAV history»):

    GET https://www.ssga.com/library-content/products/fund-data/etfs/emea/navhist-emea-en-<ticker>.xlsx

Contiene tutto lo storico dal lancio del fondo (circa 200 KB), quindi non ha parametri di data.

The website's terms allow personal use of its content and forbid passing it on: the connector is
off by default and the page says so where it is turned on (`benchmark.terms`). Buone maniere:
- User-Agent ONESTO: name, version and public address of the program, nothing about who runs it;
- timeout; al massimo UN retry, dopo un'attesa (niente martellamento);
- l'I/O HTTP è ISOLATO e INIETTABILE (`transport(url) -> bytes`, `sleep(s)`):
  i test non toccano mai la rete.
"""

from __future__ import annotations

import re
import time
from typing import Callable, Optional

from core.version import VERSION

NAV_URL = ("https://www.ssga.com/library-content/products/fund-data/etfs/emea/"
           "navhist-emea-en-{ticker}.xlsx")

# True for whoever runs it: the program and its version, no claim about the user or the use.
HEADERS: dict[str, str] = {
    "User-Agent": f"aerarium-saturni/{VERSION} (+https://github.com/aerariumsaturni/aerarium-saturni)",
}

TIMEOUT_S = 30.0
RETRY_WAIT_S = 20.0   # una sola attesa, poi un solo nuovo tentativo
MAX_ATTEMPTS = 2

# Transport: esegue una GET e ritorna il corpo (il file).
Transport = Callable[[str], bytes]


class BenchmarkFetchError(RuntimeError):
    """Errore di rete/HTTP verso il gestore del fondo (fail pulito, non silenzioso)."""


def build_nav_url(ticker: str) -> str:
    """URL del file di UN fondo (ticker come nel nome del file, per esempio `spyy-gy`)."""
    if not re.fullmatch(r"[a-z0-9]+-[a-z]+", ticker):
        raise ValueError(f"ticker non valido: {ticker!r}")
    return NAV_URL.format(ticker=ticker)


def _default_transport(url: str) -> bytes:
    """Transport via httpx. Importato lazy: i test non richiedono httpx."""
    import httpx  # dipendenza necessaria solo al run

    response = httpx.get(url, headers=HEADERS, timeout=TIMEOUT_S,
                         follow_redirects=True)
    response.raise_for_status()
    return response.content


def fetch(
    ticker: str,
    transport: Optional[Transport] = None,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> bytes:
    """Scarica il file di un fondo, da passare a normalize().

    Al massimo MAX_ATTEMPTS (=2) tentativi, con RETRY_WAIT_S di attesa tra i due.

    Raises:
        BenchmarkFetchError: errore HTTP/rete anche dopo il retry.
    """
    if transport is None:
        transport = _default_transport
    url = build_nav_url(ticker)
    last_exc: Optional[Exception] = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return transport(url)
        except Exception as exc:  # rete/HTTP
            last_exc = exc
            if attempt < MAX_ATTEMPTS:
                sleep(RETRY_WAIT_S)
    raise BenchmarkFetchError(
        f"download delle quote fallito per il fondo {ticker} dopo "
        f"{MAX_ATTEMPTS} tentativi: {last_exc}"
    ) from last_exc
