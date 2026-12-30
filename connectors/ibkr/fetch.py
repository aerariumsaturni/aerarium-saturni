"""fetch() — scarica lo statement IBKR via Flex Web Service v3.

Flusso a DUE chiamate:
  1. SendRequest(t=token, q=query_id, v=3) -> FlexStatementResponse
       Status=Success -> ReferenceCode + Url ; Status=Fail -> ErrorCode/ErrorMessage
  2. GetStatement usando l'<Url> restituito al passo 1 (NON hardcodare
     l'host) con q=ReferenceCode -> FlexQueryResponse (statement pronto)
     oppure FlexStatementResponse con ErrorCode (es. 1019 = in generazione -> retry).

L'I/O HTTP è ISOLATO e INIETTABILE: si passa un `transport` callable
(url, params) -> str. Default = transport httpx reale. I test passano un transport
finto, quindi NON toccano la rete.

Le credenziali si leggono da env (config.load_ibkr_config). MAI hardcodate.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional
import time
import xml.etree.ElementTree as ET

from .config import IbkrConfig, load_ibkr_config

# Transport: funzione che esegue una GET e ritorna il corpo testuale.
# Firma: (url: str, params: dict[str, str]) -> str
Transport = Callable[[str, dict], str]

# Endpoint di SendRequest (autorevole). L'host di GetStatement NON è hardcodato:
# si usa sempre l'<Url> restituito da SendRequest.
SEND_REQUEST_URL = (
    "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest"
)
FLEX_VERSION = "3"

# Codici errore del Flex Web Service.
# Transitori -> retry. Le attese sono parametriche per non rallentare i test.
TRANSIENT_RETRY_CODES = {"1009", "1019", "1021"}  # server busy / in generazione
THROTTLE_CODE = "1018"                            # too many requests -> attesa lunga
NON_TRANSIENT_CODES = {
    "1012": "Token has expired (rigenerare il token nel portale IBKR)",
    "1015": "Token is invalid (token errato)",
    "1014": "Query is invalid (Query ID errato)",
}


# --- Eccezioni ----------------------------------------------------------------

class FlexError(Exception):
    """Errore generico del Flex Web Service."""


class FlexNonTransientError(FlexError):
    """Errore NON recuperabile (token scaduto/invalido, query invalida): non ritentare."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


class FlexTransientError(FlexError):
    """Errore transitorio esaurito il numero massimo di tentativi."""

    def __init__(self, code: str, message: str, attempts: int):
        self.code = code
        self.message = message
        self.attempts = attempts
        super().__init__(
            f"[{code}] {message} — statement non pronto dopo {attempts} tentativi"
        )


@dataclass
class _SendResult:
    reference_code: str
    url: str


# --- Transport HTTP reale (default) ------------------------------------------

def _default_transport(url: str, params: dict) -> str:
    """Transport reale via httpx. Importato lazy: i test non richiedono httpx."""
    import httpx  # import locale: la dipendenza serve solo al run reale

    response = httpx.get(url, params=params, timeout=30.0)
    response.raise_for_status()
    return response.text


# --- Parsing delle risposte ---------------------------------------------------

def _parse_send_response(xml_text: str) -> _SendResult:
    """Parse della risposta di SendRequest (FlexStatementResponse)."""
    root = ET.fromstring(xml_text)
    if root.tag != "FlexStatementResponse":
        raise FlexError(
            f"Risposta SendRequest inattesa: root '{root.tag}'"
        )
    status = (root.findtext("Status") or "").strip()
    if status != "Success":
        code = (root.findtext("ErrorCode") or "").strip()
        message = (root.findtext("ErrorMessage") or "Errore sconosciuto").strip()
        _raise_for_error_code(code, message)
        # se _raise_for_error_code non solleva (codice ignoto), alziamo generico
        raise FlexError(f"SendRequest fallito [{code}]: {message}")

    reference_code = (root.findtext("ReferenceCode") or "").strip()
    url = (root.findtext("Url") or "").strip()
    if not reference_code or not url:
        raise FlexError(
            "SendRequest Success ma ReferenceCode/Url mancanti nella risposta."
        )
    return _SendResult(reference_code=reference_code, url=url)


def _raise_for_error_code(code: str, message: str) -> None:
    """Solleva l'eccezione giusta per un codice di errore NON transitorio.

    Per i codici transitori NON solleva (il chiamante gestisce il retry).
    """
    if code in NON_TRANSIENT_CODES:
        raise FlexNonTransientError(code, NON_TRANSIENT_CODES[code])


def _classify_get_response(xml_text: str) -> tuple[str, Optional[str], Optional[str]]:
    """Classifica la risposta di GetStatement.

    Returns:
        ("ready", xml_text, None) se è lo statement (FlexQueryResponse);
        ("retry", None, code) se è un errore transitorio (es. 1019);
        sollevando FlexNonTransientError se è un errore non recuperabile.
    """
    root = ET.fromstring(xml_text)
    if root.tag == "FlexQueryResponse":
        return ("ready", xml_text, None)

    if root.tag == "FlexStatementResponse":
        code = (root.findtext("ErrorCode") or "").strip()
        message = (root.findtext("ErrorMessage") or "").strip()
        # non transitori -> solleva subito
        _raise_for_error_code(code, message)
        if code in TRANSIENT_RETRY_CODES or code == THROTTLE_CODE:
            return ("retry", None, code)
        # codice sconosciuto: trattiamo come non recuperabile per fail pulito
        raise FlexError(f"GetStatement errore non gestito [{code}]: {message}")

    raise FlexError(f"GetStatement risposta inattesa: root '{root.tag}'")


# --- fetch() pubblico ---------------------------------------------------------

def fetch(
    config: Optional[IbkrConfig] = None,
    transport: Optional[Transport] = None,
    *,
    max_attempts: int = 6,
    retry_wait_s: float = 5.0,
    throttle_wait_s: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
    period: Optional[tuple[date, date]] = None,
) -> str:
    """Esegue il flusso a due chiamate e ritorna lo statement XML grezzo.

    Args:
        config: credenziali IBKR; se None, lette da env.
        transport: callable (url, params)->str; se None, transport httpx reale.
            I test passano un transport finto (no rete).
        max_attempts: tentativi massimi su GetStatement per "statement non pronto".
        retry_wait_s: attesa per codici transitori (1009/1019/1021).
        throttle_wait_s: attesa per il throttle (1018), più lunga.
        sleep: funzione di attesa, iniettabile (i test la sostituiscono per non
            rallentare).
        period: first and last day to ask for (`fd`/`td`, at most 365 days) in place of the
            period saved in the query; None = the query's own period.

    Returns:
        Il corpo XML dello statement (root FlexQueryResponse), da passare a normalize().

    Raises:
        FlexNonTransientError: token scaduto/invalido o query invalida.
        FlexTransientError: statement non pronto entro max_attempts.
        FlexError: risposte inattese o malformate.
    """
    if config is None:
        config = load_ibkr_config()
    if transport is None:
        transport = _default_transport

    # --- Passo 1: SendRequest ---
    params = {"t": config.flex_token, "q": config.flex_query_id, "v": FLEX_VERSION}
    if period is not None:
        params["fd"], params["td"] = (d.strftime("%Y%m%d") for d in period)
    send_xml = transport(SEND_REQUEST_URL, params)
    send = _parse_send_response(send_xml)

    # --- Passo 2: GetStatement (sull'Url restituito) con retry ---
    last_code: Optional[str] = None
    for attempt in range(1, max_attempts + 1):
        get_xml = transport(
            send.url,
            {"t": config.flex_token, "q": send.reference_code, "v": FLEX_VERSION},
        )
        outcome, statement_xml, code = _classify_get_response(get_xml)
        if outcome == "ready":
            assert statement_xml is not None
            return statement_xml

        # outcome == "retry": attendiamo e ritentiamo (se restano tentativi)
        last_code = code
        if attempt < max_attempts:
            wait = throttle_wait_s if code == THROTTLE_CODE else retry_wait_s
            sleep(wait)

    raise FlexTransientError(
        code=last_code or "?",
        message="Statement generation in progress / server busy",
        attempts=max_attempts,
    )
