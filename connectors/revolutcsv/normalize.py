"""Parsing e normalizzazione dello statement consolidato Revolut (CSV inglese).

Formato del file (consolidato Revolut in inglese):
- PRIMA parte "Current Accounts Summaries": sezioni "Personal Account (CCY)" SENZA
  tabelle transazioni (solo anagrafica/saldi riassuntivi) -> qui non si raccoglie nulla.
- SECONDA parte "Current Accounts Transaction Statements": stesse sezioni con una o
  PIU' tabelle transazioni, header:
    Date,Description,Category,"Money in/out",Balance,"Tax withheld","Other taxes",Fees
- Le sezioni pocket/savings (es. "Gadget (EUR)") NON sono conti: si ignorano e si
  conteggiano (i "To pocket ..." del conto corrente diventano TRANSFER).
- Importi in formato inglese (virgola migliaia, punto decimali), simbolo variabile:
  `€x`, `$x`, `M$x` (MXN), `¥x` (JPY, senza decimali), `x CHF` (valuta IN CODA),
  spesso con equivalente EUR in coda tra parentesi: `-M$350.00 (-€16.60)` -> si IGNORA
  la parentesi e si tiene il valore NATIVO.
- Date inglesi: "Jan 2, 2024".

Categorie canoniche coerenti con Enable Banking:
  Merchant -> CARD_PAYMENT; "To pocket"/"From pocket" -> TRANSFER; Top up -> TOPUP;
  Exchanged/Exchange -> EXCHANGE; ATM/"Cash withdrawal" -> ATM; Fees -> FEE;
  altrimenti None (non si inventa; ci pensa ai/categorize).
NB precedenza: Category=='Merchant' VINCE sui pattern di descrizione generici
("ATM - Azienda Trasporti Esempio" è un merchant, NON un prelievo).
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Optional

SOURCE = "revolutcsv"
RAW_REF_PREFIX = "revcsv:"
PERSONAL_SECTION_NAME = "Personal Account"

# --- parsing primitivi --------------------------------------------------------

_MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}
_DATE_RE = re.compile(r"^([A-Z][a-z]{2}) (\d{1,2}), (\d{4})$")
# equivalente EUR in coda tra parentesi: " (-€16.60)" -> si scarta
_PAREN_EUR_RE = re.compile(r"\s*\([^)]*\)\s*$")
# primo numero in formato inglese: migliaia con virgola, decimali col punto
_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
# sezione conto: '<nome> (CCY)' con CCY di 3 maiuscole
_SECTION_RE = re.compile(r"^(.+) \(([A-Z]{3})\)$")
# 'Fee' come parola intera (case-sensitive: NON matcha 'Coffee')
_FEE_WORD_RE = re.compile(r"\bFee\b")


def parse_date(text: str) -> date:
    """Data inglese Revolut '"Jan 2, 2024"' -> date. Solleva ValueError se non valida.

    Non usa strptime(%b) per essere indipendente dal locale della macchina.
    """
    m = _DATE_RE.match((text or "").strip())
    if not m:
        raise ValueError(f"Data non riconosciuta: {text!r}")
    mon = _MONTHS.get(m.group(1))
    if mon is None:
        raise ValueError(f"Mese non riconosciuto: {text!r}")
    return date(int(m.group(3)), mon, int(m.group(2)))


def parse_money(text: str) -> Decimal:
    """Importo Revolut -> Decimal NATIVO (l'eventuale equivalente EUR in coda si ignora).

    Formati gestiti:
      '€18.40' | '-€43.15' | '€3,215.60' | '$275.00 (€253.00)' |
      '-M$350.00 (-€16.60)' | '¥15,300 (€93.40)' | '-2.50 CHF (-€2.61)' |
      '350.00 CHF (€365.40)'
    Solleva ValueError se non c'è un numero riconoscibile.
    """
    if text is None:
        raise ValueError("Importo mancante (None)")
    s = _PAREN_EUR_RE.sub("", str(text).strip())
    if not s:
        raise ValueError(f"Importo vuoto: {text!r}")
    negative = "-" in s or "−" in s  # il meno può stare prima del simbolo (-M$350.00)
    m = _NUM_RE.search(s)
    if not m:
        raise ValueError(f"Importo non riconosciuto: {text!r}")
    try:
        value = Decimal(m.group(0).replace(",", ""))
    except InvalidOperation as exc:  # pragma: no cover - _NUM_RE lo previene
        raise ValueError(f"Importo non parsabile: {text!r}") from exc
    return -value if negative else value


# --- mapping categorie -------------------------------------

def map_category(category: str, description: str) -> Optional[str]:
    """(Category Revolut, Description) -> categoria canonica EB oppure None.

    Precedenza: pocket (TRANSFER) > Merchant (CARD_PAYMENT) > Top up > Exchange >
    ATM/Cash > Fee. Nessun default inventato -> None.
    """
    cat = (category or "").strip()
    desc = (description or "").strip()
    if desc.startswith("To pocket") or desc.startswith("From pocket"):
        return "TRANSFER"
    if cat == "Merchant":
        return "CARD_PAYMENT"
    if cat == "Top up" or desc.startswith("Top up"):
        return "TOPUP"
    if cat == "Exchange" or "Exchanged" in desc:
        return "EXCHANGE"
    if cat == "ATM" or desc.startswith("Cash withdrawal"):
        return "ATM"
    if cat == "Fees" or _FEE_WORD_RE.search(desc):
        return "FEE"
    return None


# --- strutture dati ------------------------------------------------------------

@dataclass(frozen=True)
class TransactionRow:
    """Riga normalizzata pronta per l'upsert su transactions (schema comune)."""
    date: date
    amount: Decimal            # NATIVO, col segno del "Money in/out"
    currency: str              # valuta della sezione
    description: str
    category: Optional[str]
    counterparty: Optional[str]  # = description SOLO per le righe Merchant
    amount_base: Optional[Decimal]  # = amount se EUR, altrimenti None (poi ecb.run)
    fx_rate: Optional[Decimal]      # = 1.0 se EUR, altrimenti None
    raw_ref: str


@dataclass
class ParsedStatement:
    """Risultato del parsing dell'intero statement consolidato."""
    rows_by_currency: dict[str, list[TransactionRow]] = field(default_factory=dict)
    # sezioni NON 'Personal Account' con transazioni (pocket/savings): nome -> n righe
    ignored_sections: dict[str, int] = field(default_factory=dict)
    invalid_rows: int = 0  # righe dentro-tabella non parsabili (contate, non zitte)


def _raw_ref(ccy: str, d: date, desc: str, amount: Decimal, balance: Decimal,
             occurrence: int) -> str:
    """raw_ref idempotente: 'revcsv:' + sha256(ccy|data|desc|importo|balance|idx)[:24].

    L'indice di occorrenza distingue righe IDENTICHE nello stesso giorno (viste nel
    consolidato, es. micro-giroconti pocket ripetuti). Deterministico perché
    l'ordine delle righe nel file è stabile.
    """
    payload = "|".join(
        [ccy, d.isoformat(), desc, str(amount), str(balance), str(occurrence)]
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return RAW_REF_PREFIX + digest


# --- parser dello statement -----------------------------------------------------

def parse_statement(lines: Iterable[str]) -> ParsedStatement:
    """Parsa lo statement consolidato (iterabile di righe testo, formato CSV).

    Macchina a stati: si traccia la sezione corrente ('<nome> (CCY)') e si
    raccolgono SOLO le righe delle tabelle transazioni (header Date,Description,...).
    Le sezioni della parte summary non hanno tabelle -> non producono righe.
    """
    parsed = ParsedStatement()
    # (nome, ccy) della sezione corrente; None fuori dalle sezioni
    current: Optional[tuple[str, str]] = None
    in_table = False
    # contatore occorrenze per righe identiche stesso giorno (per valuta)
    occurrences: dict[tuple, int] = {}

    for row in csv.reader(lines):
        if not row or all(c.strip() == "" for c in row):
            continue
        first = row[0].strip()

        if first == "---------":  # separatore: chiude sezione e tabella
            current = None
            in_table = False
            continue

        sec = _SECTION_RE.match(first)
        if sec and all(c.strip() == "" for c in row[1:]):
            current = (sec.group(1), sec.group(2))
            in_table = False
            continue

        if first == "Date" and len(row) >= 5 and row[1].strip() == "Description":
            in_table = True
            continue

        if not in_table:
            continue

        if first == "Total":  # riga di totale: chiude la tabella corrente
            in_table = False
            continue

        if current is None:  # tabella senza sezione nota: non attribuibile
            parsed.invalid_rows += 1
            continue

        name, ccy = current
        if name != PERSONAL_SECTION_NAME:
            # pocket/savings: NON è un conto -> si ignora ma si conteggia
            key = f"{name} ({ccy})"
            parsed.ignored_sections[key] = parsed.ignored_sections.get(key, 0) + 1
            continue

        if len(row) < 5:
            parsed.invalid_rows += 1
            continue
        try:
            d = parse_date(row[0])
            desc = row[1].strip()
            category = map_category(row[2], desc)
            amount = parse_money(row[3])
            balance = parse_money(row[4])
        except ValueError:
            parsed.invalid_rows += 1
            continue

        occ_key = (ccy, d.isoformat(), desc, str(amount), str(balance))
        idx = occurrences.get(occ_key, 0)
        occurrences[occ_key] = idx + 1

        is_eur = ccy == "EUR"
        tx = TransactionRow(
            date=d,
            amount=amount,
            currency=ccy,
            description=desc,
            category=category,
            counterparty=desc if row[2].strip() == "Merchant" else None,
            amount_base=amount if is_eur else None,
            fx_rate=Decimal("1.0") if is_eur else None,
            raw_ref=_raw_ref(ccy, d, desc, amount, balance, idx),
        )
        parsed.rows_by_currency.setdefault(ccy, []).append(tx)

    return parsed


def parse_statement_text(text: str) -> ParsedStatement:
    """Comodità per i test: parsa lo statement da una stringa."""
    return parse_statement(io.StringIO(text))


def parse_statement_file(path: Path) -> ParsedStatement:
    """Parsa lo statement da file (newline='' come da doc del modulo csv)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        return parse_statement(f)
