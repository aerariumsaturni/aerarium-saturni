"""fetch() — scarica il feed XML dei reference rates BCE.

L'I/O HTTP è ISOLATO e INIETTABILE come nel connettore IBKR: si passa un
`transport` callable (url) -> str. Default = httpx reale. I test passano un
transport finto (fixture XML sintetica), quindi NON toccano la rete.

I feed BCE sono pubblici e anonimi: nessuna credenziale, nessun segreto.
"""

from __future__ import annotations

from typing import Callable, Optional

from .config import ecb_feed_url

# Transport: esegue una GET e ritorna il corpo testuale (XML).
Transport = Callable[[str], str]


class EcbFetchError(RuntimeError):
    """Errore di rete/HTTP verso il feed BCE (fail pulito, non silenzioso)."""


def _default_transport(url: str) -> str:
    """Transport reale via httpx. Importato lazy: i test non richiedono httpx."""
    import httpx  # dipendenza necessaria solo al run reale

    response = httpx.get(url, timeout=60.0)
    response.raise_for_status()
    return response.text


def fetch(transport: Optional[Transport] = None, url: Optional[str] = None) -> str:
    """Scarica il feed XML dei reference rates BCE e ne ritorna il corpo grezzo.

    Args:
        transport: callable (url)->str; se None, transport httpx reale.
        url: URL del feed; se None, da config (ECB_FX_URL o storico completo).

    Returns:
        Il corpo XML del feed (gesmes:Envelope), da passare a normalize().

    Raises:
        EcbFetchError: errore HTTP/rete.
    """
    if transport is None:
        transport = _default_transport
    if url is None:
        url = ecb_feed_url()
    try:
        return transport(url)
    except EcbFetchError:
        raise
    except Exception as exc:  # rete/HTTP: fail pulito, non silenzioso
        raise EcbFetchError(f"download feed BCE fallito: {exc}") from exc
