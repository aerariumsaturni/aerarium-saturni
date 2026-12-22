"""Parsing e normalizzazione dell'estratto conto CSV di Alpian (export dall'app).

Formato:
- UTF-8 con BOM, fine riga LF, separatore virgola, quoting CSV standard (tra virgolette
  solo i campi che lo richiedono, es. le intestazioni con spazi);
- header ESATTO: Currency,"Booking date","Value date",Type,Narrative,Debit,Credit,Balance
- una riga per movimento, TUTTE le valute del conto multi-valuta nello stesso file
  (colonna Currency); righe in ordine cronologico crescente;
- date ISO AAAA-MM-GG; importi col punto decimale, senza separatore delle migliaia,
  senza segno: Debit = uscita, Credit = entrata, l'altro vale "0";
- Balance = saldo progressivo DOPO il movimento, per valuta.

Controllo fail-loud (come il checksum di buddybankpdf): per ogni valuta il saldo deve
chiudere riga per riga (saldo_prec - Debit + Credit = Balance). Se non chiude il file e'
rifiutato per intero: zero scritture.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Optional

SOURCE = "alpiancsv"
RAW_REF_PREFIX = "alpcsv:"
INSTITUTION = "Alpian"

EXPECTED_HEADER = (
    "Currency", "Booking date", "Value date", "Type", "Narrative", "Debit", "Credit", "Balance",
)

# Type Alpian -> categoria tecnica canonica (stesso vocabolario di Enable Banking).
# Tipi non elencati -> None (non si inventa) e contati nel report.
TYPE_TO_CATEGORY: dict[str, str] = {
    "Debit Card Purchase": "CARD_PAYMENT",
    "Incoming Local Payment": "TRANSFER",
    "Outgoing Local Payment": "TRANSFER",
    "Domestic Clearing (DD)": "TRANSFER",
}
# Tipi visti nel campione e lasciati volutamente senza categoria tecnica.
KNOWN_TYPES_WITHOUT_CATEGORY = frozenset({"Alpian Credit"})

# Importo: solo cifre e punto decimale (niente segno, niente separatori delle migliaia).
# Qualunque altra forma (apostrofo svizzero, virgola) fa fallire il file: meglio
# fermarsi che indovinare un ordine di grandezza.
_AMOUNT_RE = re.compile(r"^\d+(?:\.\d+)?$")
_CCY_RE = re.compile(r"^[A-Z]{3}$")


class StatementParseError(ValueError):
    """File non conforme al formato atteso: si rifiuta tutto (zero scritture).

    `key` and `params` name the reason in the catalogs of the API (`alpian.parse.*`), which
    answers in the language in use; the message itself is for the log of the job."""

    def __init__(self, message: str, key: str, **params: object) -> None:
        super().__init__(message)
        self.key = key
        self.params = params


@dataclass(frozen=True)
class TransactionRow:
    """Riga normalizzata pronta per l'upsert su transactions (schema comune)."""
    date: date                 # Booking date
    value_date: date
    amount: Decimal            # NATIVO, con segno: Credit - Debit
    currency: str
    type: str                  # Type Alpian grezzo
    description: str           # Narrative (o il Type se la Narrative e' vuota)
    counterparty: Optional[str]
    category: Optional[str]    # categoria tecnica (TYPE_TO_CATEGORY) o None
    balance_after: Decimal     # Balance della riga (solo per controlli/saldo)
    raw_ref: str


@dataclass(frozen=True)
class BalanceRow:
    """Saldo di chiusura del file per una valuta (Balance dell'ultima riga)."""
    currency: str
    balance: Decimal
    as_of_date: date


@dataclass
class ParsedStatement:
    rows_by_currency: dict[str, list[TransactionRow]] = field(default_factory=dict)
    balances: dict[str, BalanceRow] = field(default_factory=dict)
    unknown_types: Counter = field(default_factory=Counter)
    reversed_order: bool = False   # True se il file era in ordine decrescente

    @property
    def n_rows(self) -> int:
        return sum(len(r) for r in self.rows_by_currency.values())


# --- primitive -------------------------------------------------------------------

def parse_amount(text: str, *, line: int, column: str) -> Decimal:
    s = (text or "").strip()
    if not _AMOUNT_RE.match(s):
        raise StatementParseError(f"riga {line}: {column} non riconosciuto: {text!r}",
                                  "alpian.parse.value", line=line, column=column, value=repr(text))
    try:
        return Decimal(s)
    except InvalidOperation as exc:  # pragma: no cover - la regex lo previene
        raise StatementParseError(f"riga {line}: {column} non parsabile: {text!r}",
                                  "alpian.parse.value", line=line, column=column, value=repr(text)) from exc


def parse_iso_date(text: str, *, line: int, column: str) -> date:
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError as exc:
        raise StatementParseError(f"riga {line}: {column} non ISO: {text!r}",
                                  "alpian.parse.date", line=line, column=column, value=repr(text)) from exc


def counterparty_from(type_: str, narrative: str) -> Optional[str]:
    """Controparte leggibile dalla Narrative.

    - carta: «ESERCENTE;CITTA» -> ESERCENTE;
    - bonifici («... Payment», «Domestic Clearing ...»): «NOME-CAUSALE» -> NOME (primo
      trattino). Limite noto: un nome col trattino viene troncato; la descrizione
      completa resta comunque in `description`.
    """
    n = (narrative or "").strip()
    if not n:
        return None
    if type_ == "Debit Card Purchase":
        return n.split(";", 1)[0].strip() or None
    if "Payment" in type_ or "Clearing" in type_:
        if "-" not in n:
            return n
        return n.split("-", 1)[0].strip() or None
    return None


def _raw_ref(ccy: str, booking: date, value: date, type_: str, narrative: str,
             debit: Decimal, credit: Decimal, occurrence: int) -> str:
    """'alpcsv:' + sha256(valuta|contabile|valuta|tipo|narrative|dare|avere|occorrenza)[:24].

    Il Balance NON entra nella chiave: dipende dall'ordine delle righe nello stesso
    giorno, che un export successivo potrebbe cambiare (si duplicherebbe). Righe
    identiche in tutti i campi si distinguono con l'indice di occorrenza nel file, che
    non dipende dall'ordine (sono indistinguibili fra loro). Importi normalizzati
    (Decimal.normalize) per non distinguere «12» da «12.00».
    """
    payload = "|".join([
        ccy, booking.isoformat(), value.isoformat(), type_, narrative,
        format(debit.normalize(), "f"), format(credit.normalize(), "f"), str(occurrence),
    ])
    return RAW_REF_PREFIX + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


# --- parser ------------------------------------------------------------------------

@dataclass(frozen=True)
class _Grezza:
    line: int
    ccy: str
    booking: date
    value: date
    type_: str
    narrative: str
    debit: Decimal
    credit: Decimal
    balance: Decimal


def _catena_chiude(righe: list[_Grezza]) -> bool:
    return all(
        prev.balance - cur.debit + cur.credit == cur.balance
        for prev, cur in zip(righe, righe[1:])
    )


def parse_statement(lines: Iterable[str]) -> ParsedStatement:
    """Parsa l'estratto (iterabile di righe di testo, BOM gia' rimosso o no)."""
    reader = csv.reader(lines)
    try:
        header = next(reader)
    except StopIteration as exc:
        raise StatementParseError("file vuoto", "alpian.parse.empty") from exc
    if header and header[0].startswith("﻿"):
        header[0] = header[0][1:]
    if tuple(h.strip() for h in header) != EXPECTED_HEADER:
        raise StatementParseError(
            f"header inatteso: {header!r} (atteso {','.join(EXPECTED_HEADER)})",
            "alpian.parse.header", expected=",".join(EXPECTED_HEADER))

    per_valuta: dict[str, list[_Grezza]] = {}
    for line, row in enumerate(reader, start=2):
        if not row or all(c.strip() == "" for c in row):
            continue
        if len(row) != len(EXPECTED_HEADER):
            raise StatementParseError(f"riga {line}: {len(row)} colonne invece di 8",
                                      "alpian.parse.columns", line=line, count=len(row))
        ccy = row[0].strip()
        if not _CCY_RE.match(ccy):
            raise StatementParseError(f"riga {line}: valuta non valida {ccy!r}",
                                      "alpian.parse.currency", line=line, value=repr(ccy))
        debit = parse_amount(row[5], line=line, column="Debit")
        credit = parse_amount(row[6], line=line, column="Credit")
        if debit and credit:
            raise StatementParseError(f"riga {line}: Debit e Credit entrambi diversi da 0",
                                      "alpian.parse.both", line=line)
        balance_txt = row[7].strip()
        neg = balance_txt.startswith("-")  # un saldo puo' andare in rosso
        balance = parse_amount(balance_txt[1:] if neg else balance_txt, line=line, column="Balance")
        per_valuta.setdefault(ccy, []).append(_Grezza(
            line=line, ccy=ccy,
            booking=parse_iso_date(row[1], line=line, column="Booking date"),
            value=parse_iso_date(row[2], line=line, column="Value date"),
            type_=row[3].strip(), narrative=row[4].strip(),
            debit=debit, credit=credit, balance=-balance if neg else balance,
        ))

    parsed = ParsedStatement()
    for ccy, righe in sorted(per_valuta.items()):
        # Controllo di chiusura del saldo. Ordine atteso: crescente. Se non chiude, si
        # prova l'ordine inverso (export decrescente); se non chiude nemmeno cosi', stop.
        if not _catena_chiude(righe):
            rovesciate = list(reversed(righe))
            if _catena_chiude(rovesciate):
                righe = rovesciate
                parsed.reversed_order = True
            else:
                rotta = next(
                    cur.line for prev, cur in zip(righe, righe[1:])
                    if prev.balance - cur.debit + cur.credit != cur.balance)
                raise StatementParseError(
                    f"saldo {ccy} non chiude alla riga {rotta}: "
                    "saldo precedente - Debit + Credit != Balance",
                    "alpian.parse.balance", line=rotta, currency=ccy)
        if any(b.booking < a.booking for a, b in zip(righe, righe[1:])):
            raise StatementParseError(f"date {ccy} non in ordine cronologico",
                                      "alpian.parse.order", currency=ccy)

        occorrenze: Counter = Counter()
        out: list[TransactionRow] = []
        for g in righe:
            key = (g.booking, g.value, g.type_, g.narrative, g.debit, g.credit)
            idx = occorrenze[key]
            occorrenze[key] += 1
            category = TYPE_TO_CATEGORY.get(g.type_)
            if category is None and g.type_ not in KNOWN_TYPES_WITHOUT_CATEGORY:
                parsed.unknown_types[g.type_] += 1
            out.append(TransactionRow(
                date=g.booking, value_date=g.value, amount=g.credit - g.debit,
                currency=ccy, type=g.type_, description=g.narrative or g.type_,
                counterparty=counterparty_from(g.type_, g.narrative),
                category=category, balance_after=g.balance,
                raw_ref=_raw_ref(ccy, g.booking, g.value, g.type_, g.narrative,
                                 g.debit, g.credit, idx),
            ))
        parsed.rows_by_currency[ccy] = out
        ultima = righe[-1]
        parsed.balances[ccy] = BalanceRow(ccy, ultima.balance, ultima.booking)
    return parsed


def parse_statement_text(text: str) -> ParsedStatement:
    """Comodita' per i test: parsa da stringa (BOM incluso o no)."""
    return parse_statement(io.StringIO(text.lstrip("﻿"), newline=""))


def parse_statement_file(path: Path) -> ParsedStatement:
    """Parsa da file; `utf-8-sig` toglie il BOM, newline='' come da doc di csv."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        return parse_statement(f)
