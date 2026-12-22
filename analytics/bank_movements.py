"""Classificatore CONDIVISO dei movimenti bancari EB nei bucket saving rate.

UNICA fonte di verita' delle regole di classificazione (prima esistevano due
copie, in api/queries.py e analytics/monthly_report.py, che erano gia' divergenti). Consumatori:
  - api/queries.py            -> get_liquidity, get_savings (alias retro-compat);
  - analytics/monthly_report  -> fact-pack del riepilogo mensile;
  - ai/anomalie.py            -> filtro pre-LLM (interni/investimenti esclusi).
Direzione delle dipendenze: api->analytics e analytics->analytics. MAI il
contrario (questo modulo non importa nulla dal layer API).

Regole (pattern delle descrizioni bancarie):

  INTERNI (giroconti tra conti/tasche propri, esclusi da entrate E uscite):
    - category EXCHANGE                     -> cambio valuta fra tasche proprie
    - descrizione "Balance migration ..."   -> migrazione Revolut fra entità
                                               legali (coppie speculari, netto 0)
    - descrizione "To <CCY> MB:<uuid>"      -> money box / salvadanaio Revolut
    - TOPUP "…Top-Up by *<carta>"           -> ricarica con una PROPRIA carta
    - TOPUP "Payment from <titolare>"       -> auto-ricarica Revolut via bonifico
                                               dal proprio conto di altra banca
                                               (i top-up di TERZI
                                               restano income)
    - CARD_PAYMENT verso "Revolut**…"       -> ricarica del proprio Revolut
                                               pagata con la carta di altra banca
    - descrizione "To pocket …"             -> salvadanaio Revolut, formato
                                               statement CSV. SEMPRE
                                               interno, mai gated: il pocket
                                               vive sullo stesso conto tracciato
    - descrizione "Pocket Withdrawal…"      -> rientro dal salvadanaio (idem)
    - bonifici DA/VERSO SE STESSO (REGOLA DEL PERIMETRO):
        - "DA: <titolare>" in descrizione            (bonifico in ENTRATA)
        - TRANSFER + "A: <titolare>" in descrizione  (bonifico in USCITA)
      internal SOLO se la transazione e' datata >= la data della impostazione COPERTURA_BANCARIA_PIENA_DA
      (vuota = da subito: la gamba di ritorno e' tracciata dal primo movimento). PRIMA di quella data restano
      spending/income: il denaro usciva verso conti NON tracciati
      ed e' un proxy del consumo (meglio un giroconto contato come spesa
      che una spesa nascosta). Con tx_date=None il gate NON scatta (il
      dubbio non si nasconde). ATTENZIONE alla collisione di substring:
      "DA: EXAMPLE JANE" contiene "A: EXAMPLE JANE" -> i matcher esigono
      che il token non sia la coda di un'altra parola, e "DA:" e' controllato
      PRIMA di "A:".
        - TRANSFER con descrizione «<titolare>-…» (formato Alpian, in entrata e in
          uscita; stesso gate di data)

  INVESTED (risparmio investito, NON spesa):
    - controparte "INTERACTIVE BROKERS…" o "IBKR", OPPURE (bonifici
      Buddybank con controparte vuota)
      descrizione contenente "INTERACTIVE BROKERS" o la parola intera IBKR.
      invested = -amount: un eventuale rientro dal broker lo ridurrebbe
      (non e' un'entrata esterna: sono soldi propri che tornano). Mai gated:
      un bonifico al broker e' investimento a qualunque data.

  CASH_DEPOSIT (entrata esterna marcata a parte, onestà):
    - accredito con controparte "Versamento contante" (parser Buddybank) o
      descrizione "VERSAMENTO … ATM", o category ATM con importo positivo.

  Tutto il resto: amount > 0 -> INCOME (accrediti esterni);
                  amount < 0 -> SPENDING (consumo: carta, fee, prelievi ATM,
                  bonifici a terzi). I casi dubbi NON si classificano come
                  interni.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from functools import lru_cache

from core import settings

log = logging.getLogger(__name__)
_bad_coverage_logged: set[str] = set()   # one line, not one per movement

# ---------------------------------------------------------------------------
# Costanti pubbliche
# ---------------------------------------------------------------------------

# Bucket di classificazione (chiavi interne, non esposte dall'API).
B_INTERNAL = "internal"
B_INVESTED = "invested"
B_CASH_DEPOSIT = "cash_deposit"
B_INCOME = "income"
B_SPENDING = "spending"

# Perimetro dei CONTI BANCARI (accounts.source): unica definizione, letta da API,
# report, chat, DSL e anomalie. IBKR e' fuori (i suoi movimenti sono flussi del broker,
# non cash flow bancario). 'alpiancsv' = conto CH Alpian
# importato dagli estratti CSV dell'app.
BANK_SOURCES: tuple[str, ...] = ("enablebanking", "alpiancsv")

# Fonti bancarie MANUALI (sottoinsieme di BANK_SOURCES): alimentate da un estratto che il
# titolare scarica a mano, non da un aggregatore notturno. La freschezza si giudica
# su un'altra soglia (analytics/spese.STALE_GIORNI_MANUALE). Una futura fonte manuale
# (ad esempio un'altra banca con estratti scaricati a mano) si aggiunge qui.
MANUAL_SOURCES: frozenset[str] = frozenset({"alpiancsv"})
assert MANUAL_SOURCES <= set(BANK_SOURCES)


def sql_fonti_bancarie(alias: str | None = "a") -> str:
    """Predicato SQL del perimetro bancario, es. «a.source IN ('enablebanking', ...)».

    Le fonti sono costanti interne (mai input utente): l'interpolazione e' sicura.
    """
    col = f"{alias}.source" if alias else "source"
    return f"{col} IN (" + ", ".join(f"'{s}'" for s in BANK_SOURCES) + ")"


def coverage_start() -> date | None:
    """First day of full bank coverage (setting COPERTURA_BANCARIA_PIENA_DA), or None when the
    setting is empty or malformed: the history then counts as covered from its first movement.

    From this day the return leg of a transfer between own accounts is tracked, so transfers
    to and from oneself can be left out of spending without hiding expenses. Read at call
    time, never cached at import."""
    try:
        value = settings.get("COPERTURA_BANCARIA_PIENA_DA")
    except ValueError as exc:       # the settings page refuses it, `.env` may still hold it
        if str(exc) not in _bad_coverage_logged:
            _bad_coverage_logged.add(str(exc))
            log.warning("%s: read as empty, the bank history counts as covered from its first "
                        "movement", exc)
        return None
    return date.fromisoformat(value) if value else None


def coverage_start_month() -> str:
    """The same day as 'YYYY-MM' (the fact-pack works by month); '' when there is none, which
    sorts before every month."""
    start = coverage_start()
    return start.strftime("%Y-%m") if start else ""


def topup_owner_names() -> tuple[str, ...]:
    """Account-holder names (upper-case) from the TOPUP_OWNER_NAMES setting.

    Empty when unset: no transfer is then recognised as a transfer between the
    holder's own accounts. Read at call time, never cached at import.
    """
    return tuple(name.upper() for name in settings.get("TOPUP_OWNER_NAMES"))


# ---------------------------------------------------------------------------
# Pattern (implementazione)
# ---------------------------------------------------------------------------

# Trasferimento verso il money box Revolut (formato EB): "To EUR MB:<uuid>".
_MB_TRANSFER_RE = re.compile(r"^To [A-Z]{3} MB:", re.IGNORECASE)
# Ricarica Revolut con carta propria: "Apple Pay Top-Up by *0000" e simili.
_TOPUP_OWN_CARD_RE = re.compile(r"Top-Up by \*", re.IGNORECASE)
# Salvadanaio Revolut, formato statement CSV: "To pocket EUR Gadget from EUR"
# (lo spazio finale evita match su parole tipo "pocketful") e il rientro
# "Pocket Withdrawal".
_POCKET_TO_RE = re.compile(r"^To pocket ", re.IGNORECASE)
_POCKET_WITHDRAWAL_RE = re.compile(r"^Pocket Withdrawal", re.IGNORECASE)
# Bonifico al broker riconoscibile dalla sola descrizione: parola intera IBKR
# ("IBKRXYZ" NON matcha) — il check "INTERACTIVE BROKERS" e' una substring.
_IBKR_WORD_RE = re.compile(r"\bIBKR\b")

# Matcher dei bonifici da/verso se stesso, su testo GIA' in maiuscolo.
# (?<![A-Z]) esige che il token non sia la coda di un'altra parola: esclude
# la collisione "DA: <titolare>" quando si cerca "A: <titolare>" (e viceversa
# roba tipo "SDA:"), oltre a falsi match come "NOTA: <titolare>".
@lru_cache(maxsize=None)
def _from_self_res(names: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(rf"(?<![A-Z])DA: {re.escape(nome)}") for nome in names)


@lru_cache(maxsize=None)
def _to_self_res(names: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(rf"(?<![A-Z])A: {re.escape(nome)}") for nome in names)



# Bonifici Alpian da/verso se stesso la Narrative dei
# bonifici e' «<NOME>-<causale>», quindi un bonifico del titolare inizia con
# «<titolare>-». Forma mai vista nelle altre fonti (nessuna riga nei dati esistenti all'epoca): la
# regola non sposta nessun movimento esistente.
@lru_cache(maxsize=None)
def _self_narrative_res(names: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(rf"^{re.escape(nome)}\s*-") for nome in names)


def _match_from_self(desc_up: str) -> bool:
    """True se la descrizione (upper) contiene «DA: <titolare>»."""
    return any(rx.search(desc_up) for rx in _from_self_res(topup_owner_names()))


def _match_to_self(desc_up: str) -> bool:
    """True se la descrizione (upper) contiene «A: <titolare>» come token
    (NON la coda di «DA: <titolare>»: collisione gestita dal lookbehind)."""
    return any(rx.search(desc_up) for rx in _to_self_res(topup_owner_names()))


def _copertura_ok(tx_date: date | str | None) -> bool:
    """True se la transazione e' datata dentro la copertura bancaria piena.

    Accetta date, datetime o stringa ISO 'AAAA-MM-GG'. Con None il gate NON
    scatta (senza data non si presume la copertura)."""
    if tx_date is None:
        return False
    if isinstance(tx_date, datetime):
        tx_date = tx_date.date()
    elif not isinstance(tx_date, date):
        tx_date = date.fromisoformat(str(tx_date))
    start = coverage_start()
    return start is None or tx_date >= start


# ---------------------------------------------------------------------------
# Classificatore
# ---------------------------------------------------------------------------

def classify_bank_movement(
    amount: float,
    category: str | None,
    counterparty: str | None,
    description: str | None,
    tx_date: date | str | None = None,
) -> str:
    """Classifica un movimento bancario EB in uno dei bucket B_*.

    Le regole sono documentate nel blocco in testa al modulo.
    Ordine importante: prima gli interni (per non
    contarli come spesa/entrata), poi gli investimenti, poi il contante,
    infine il segno. `tx_date` serve SOLO alla regola del perimetro sui
    bonifici da/verso se stesso: senza data quel gate resta spento.
    """
    cat = (category or "").strip().upper()
    cp = (counterparty or "").strip()
    desc = (description or "").strip()
    desc_up = desc.upper()

    # --- Giroconti interni ---------------------------------------------------
    if cat == "EXCHANGE":
        return B_INTERNAL
    if desc.startswith("Balance migration"):
        return B_INTERNAL
    if _MB_TRANSFER_RE.match(desc):
        return B_INTERNAL
    if cat == "TOPUP" and _TOPUP_OWN_CARD_RE.search(desc):
        return B_INTERNAL
    if cat == "TOPUP" and any(
        desc_up.startswith(f"PAYMENT FROM {nome}") for nome in topup_owner_names()
    ):
        return B_INTERNAL
    if cat == "CARD_PAYMENT" and cp.upper().startswith("REVOLUT**"):
        return B_INTERNAL

    # Bonifici da/verso se stesso (regola del perimetro):
    # interni SOLO dentro la copertura congiunta. "DA:" PRIMA di "A:" — la
    # collisione di substring e' comunque neutralizzata dai matcher.
    if _match_from_self(desc_up):
        if _copertura_ok(tx_date):
            return B_INTERNAL
    elif cat == "TRANSFER" and _match_to_self(desc_up):
        if _copertura_ok(tx_date):
            return B_INTERNAL
    elif cat == "TRANSFER" and any(rx.match(desc_up) for rx in _self_narrative_res(topup_owner_names())):
        if _copertura_ok(tx_date):
            return B_INTERNAL

    # Salvadanaio Revolut formato statement: sempre interno,
    # nessun gate (il pocket vive sullo stesso conto tracciato).
    if _POCKET_TO_RE.match(desc):
        return B_INTERNAL
    if _POCKET_WITHDRAWAL_RE.match(desc):
        return B_INTERNAL

    # --- Investimenti (bonifici verso il broker, mai gated) -------------------
    cp_up = cp.upper()
    if "INTERACTIVE BROKERS" in cp_up or cp_up == "IBKR":
        return B_INVESTED
    # bonifici Buddybank con controparte VUOTA e broker solo
    # in descrizione ("A: INTERACTIVE BROKERS…", "To IBKR").
    if "INTERACTIVE BROKERS" in desc_up or _IBKR_WORD_RE.search(desc_up):
        return B_INVESTED

    # --- Versamenti contante (entrata esterna marcata a parte) ---------------
    if amount > 0:
        if (
            cp == "Versamento contante"
            or (desc_up.startswith("VERSAMENTO") and "ATM" in desc_up)
            or cat == "ATM"
        ):
            return B_CASH_DEPOSIT

    # --- Entrate esterne / spese di consumo ----------------------------------
    return B_INCOME if amount > 0 else B_SPENDING
