"""Segmentazione record, checksum e normalizzazione del PDF «LISTA MOVIMENTI».

Structure of the statement the app exports:
- riga di apertura `DD.MM.YYYY DD.MM.YYYY CODICE-RIF` (contabile, valuta, rif),
  con l'importo del record sulla STESSA baseline (colonna Importo, vedi extract.py);
- 1-6 righe di descrizione in formato bancario italiano (lo STESSO formato già
  gestito da `_parse_italian_description` in connectors/enablebanking/normalize.py:
  qui lo si RIUSA, non lo si duplica);
- righe `Saldo iniziale` / `Saldo finale` fuori dai record ma OBBLIGATORIE per
  il checksum: saldo iniziale + somma importi = saldo finale, AL CENTESIMO.
  Se non chiude -> ChecksumError (fail loud, zero scritture).

Il boilerplate di pagina (header colonne, footer `Pagina N di M`, disclaimer, ...)
viene filtrato PRIMA della segmentazione: può cadere IN MEZZO a un record a
cavallo di pagina. Il blocco indirizzo del titolare NON è regex-abile
(niente dati personali nel codice): cade prima del primo record e viene scartato
perché fuori da ogni record (contato in `skipped_outside_records`).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Iterable, Optional

# Riuso del parser delle descrizioni bancarie italiane (stesso formato di EB):
# categoria tecnica (CARD_PAYMENT/TRANSFER/FEE) + controparte/esercente.
from connectors.enablebanking.normalize import (  # noqa: F401 (riuso deliberato)
    CRDT,
    DBIT,
    _parse_italian_description,
)

from .extract import Line

RAW_REF_PREFIX = "bbpdf:"
CURRENCY = "EUR"  # `Divisa EUR` nell'intestazione: il tracciato è mono-valuta

_DATE_IT = r"\d{2}\.\d{2}\.\d{4}"
_AMOUNT_IT = r"-?\d{1,3}(?:\.\d{3})*,\d{2}"

# Riga di apertura record: data contabile, data valuta, codice riferimento.
OPENING_RE = re.compile(rf"^({_DATE_IT}) ({_DATE_IT}) (\S+)$")
# Righe saldo (l'importo arriva dalla colonna Importo; tollerato anche in coda).
SALDO_RE = re.compile(
    rf"^({_DATE_IT}) Saldo (iniziale|finale)(?: ({_AMOUNT_IT}))?$")

# Boilerplate di pagina: SOLO pattern non personali. Il blocco indirizzo
# NON è qui: viene scartato perché fuori da ogni record.
_BOILERPLATE_RES = (
    re.compile(r"^Data contabile\s+Data valuta\s+Importo$"),  # 2 varianti spazi
    re.compile(r"^Pagina \d+ di \d+$"),
    re.compile(r"^LISTA MOVIMENTI$"),
    re.compile(r"^Filiale \S+ Numero conto "),
    re.compile(rf"^Data da {_DATE_IT} Data a {_DATE_IT} "),
    re.compile(r"^\d{1,2} [a-z]+ \d{4} \d{2}\.\d{2}\.\d{2}$"),  # timestamp export
    re.compile(r'^"?Il presente documento non costituisce'),    # disclaimer
)


class StatementParseError(Exception):
    """Struttura del PDF diversa dall'attesa: si ferma tutto (fail loud)."""


class ChecksumError(StatementParseError):
    """Il checksum saldo iniziale + somma importi = saldo finale NON chiude."""


def parse_amount_it(text: Optional[str]) -> Decimal:
    """Importo italiano ('1.300,00', '-31,95') -> Decimal. ValueError se invalido."""
    if text is None:
        raise ValueError("Importo mancante (None)")
    s = text.strip()
    if not re.fullmatch(_AMOUNT_IT, s):
        raise ValueError(f"Importo italiano non riconosciuto: {text!r}")
    return Decimal(s.replace(".", "").replace(",", "."))


def parse_date_it(text: Optional[str]) -> date:
    """Data italiana 'DD.MM.YYYY' -> date. ValueError se invalida."""
    if text is None:
        raise ValueError("Data mancante (None)")
    s = text.strip()
    if not re.fullmatch(_DATE_IT, s):
        raise ValueError(f"Data italiana non riconosciuta: {text!r}")
    dd, mm, yyyy = s.split(".")
    return date(int(yyyy), int(mm), int(dd))


def is_boilerplate(text: str) -> bool:
    """True se la riga è boilerplate di pagina (da filtrare PRIMA dei record)."""
    return any(rx.match(text) for rx in _BOILERPLATE_RES)


@dataclass(frozen=True)
class Record:
    """Movimento segmentato dal PDF (non ancora normalizzato)."""
    date: date          # data CONTABILE (la prima della riga di apertura)
    value_date: date    # data valuta
    ref: str            # CODICE-RIF (es. '7100-40021-3312-05')
    description: str    # righe di descrizione unite da spazio singolo
    amount: Decimal


@dataclass
class ParsedStatement:
    """Risultato della segmentazione dell'intero PDF."""
    records: list[Record] = field(default_factory=list)
    saldo_iniziale: Optional[tuple[date, Decimal]] = None
    saldo_finale: Optional[tuple[date, Decimal]] = None
    # righe di testo fuori da ogni record (blocco indirizzo pag. 1): contate
    skipped_outside_records: int = 0


class _OpenRecord:
    """Record in costruzione durante la scansione delle righe."""

    def __init__(self, d: date, value_date: date, ref: str,
                 amount: Optional[str]) -> None:
        self.date = d
        self.value_date = value_date
        self.ref = ref
        self.desc_lines: list[str] = []
        self.amounts: list[str] = [amount] if amount is not None else []

    def close(self) -> Record:
        if len(self.amounts) != 1:
            raise StatementParseError(
                f"Record {self.ref} del {self.date.isoformat()} con "
                f"{len(self.amounts)} importi (atteso esattamente 1): "
                f"{self.amounts!r}")
        return Record(
            date=self.date,
            value_date=self.value_date,
            ref=self.ref,
            description=" ".join(self.desc_lines),
            amount=parse_amount_it(self.amounts[0]),
        )


def parse_lines(lines: Iterable[Line]) -> ParsedStatement:
    """Righe logiche -> record + saldi. Solleva StatementParseError se la
    struttura non è quella attesa (mai importare da un parse ambiguo)."""
    parsed = ParsedStatement()
    current: Optional[_OpenRecord] = None

    def close_current() -> None:
        nonlocal current
        if current is not None:
            parsed.records.append(current.close())
            current = None

    for line in lines:
        text = line.text.strip()

        if text and is_boilerplate(text):
            if line.amount is not None:
                raise StatementParseError(
                    f"Boilerplate con importo in colonna: {text!r} {line.amount!r}")
            continue

        m = SALDO_RE.match(text)
        if m:
            close_current()
            amount_text = m.group(3) or line.amount
            if amount_text is None:
                raise StatementParseError(f"Riga saldo senza importo: {text!r}")
            saldo = (parse_date_it(m.group(1)), parse_amount_it(amount_text))
            attr = "saldo_iniziale" if m.group(2) == "iniziale" else "saldo_finale"
            if getattr(parsed, attr) is not None:
                raise StatementParseError(f"Riga 'Saldo {m.group(2)}' duplicata")
            setattr(parsed, attr, saldo)
            continue

        m = OPENING_RE.match(text)
        if m:
            close_current()
            current = _OpenRecord(
                d=parse_date_it(m.group(1)),
                value_date=parse_date_it(m.group(2)),
                ref=m.group(3),
                amount=line.amount,
            )
            continue

        if current is None:
            # testo/importo fuori da ogni record: l'importo orfano è un errore
            # strutturale; il testo (blocco indirizzo pag. 1) si conta e scarta.
            if line.amount is not None:
                raise StatementParseError(
                    f"Importo fuori da ogni record: {line.amount!r} ({text!r})")
            if text:
                parsed.skipped_outside_records += 1
            continue

        if text:
            current.desc_lines.append(text)
        if line.amount is not None:
            current.amounts.append(line.amount)

    close_current()
    return parsed


def verify_checksum(parsed: ParsedStatement) -> None:
    """Garanzia del parser: saldo iniziale + somma importi = saldo finale, AL CENTESIMO.

    Va verificato su TUTTI i record del PDF (anche quelli poi esclusi dal cutoff).
    Solleva ChecksumError se non chiude o se mancano le righe saldo.
    """
    if parsed.saldo_iniziale is None or parsed.saldo_finale is None:
        raise ChecksumError(
            "Righe 'Saldo iniziale'/'Saldo finale' mancanti: checksum non "
            "verificabile, import rifiutato")
    total = parsed.saldo_iniziale[1] + sum(
        (r.amount for r in parsed.records), Decimal("0"))
    expected = parsed.saldo_finale[1]
    if total != expected:
        raise ChecksumError(
            f"Checksum NON chiuso: saldo iniziale {parsed.saldo_iniziale[1]} + "
            f"somma {len(parsed.records)} importi = {total}, ma il saldo finale "
            f"stampato è {expected} (delta {expected - total})")


@dataclass(frozen=True)
class TransactionRow:
    """Riga normalizzata pronta per l'upsert su transactions (schema comune)."""
    date: date
    amount: Decimal
    currency: str
    description: str
    category: Optional[str]
    counterparty: Optional[str]
    amount_base: Decimal   # = amount (tracciato mono-valuta EUR)
    fx_rate: Decimal       # = 1.0
    raw_ref: str


def _raw_ref(ref: str, d: date, amount: Decimal, occurrence: int) -> str:
    """raw_ref idempotente: 'bbpdf:' + sha256(rif|data|importo|idx)[:24].

    Include il CODICE-RIF del record + data e importo (sicurezza contro
    eventuali codici ripetuti). L'indice di occorrenza distingue PERFINO triple
    identiche (difesa in profondità, pattern revolutcsv): deterministico perché
    l'ordine dei record nel PDF è stabile.
    """
    payload = "|".join([ref, d.isoformat(), str(amount), str(occurrence)])
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return RAW_REF_PREFIX + digest


def normalize_records(records: Iterable[Record]) -> list[TransactionRow]:
    """Record segmentati -> righe per lo schema comune.

    Categoria tecnica + controparte dal parser italiano EB (riusato): l'indicatore
    DBIT/CRDT si deriva dal segno dell'importo (il PDF, a differenza di EB, ha
    già gli importi firmati). Convenzione EUR: amount_base = amount, fx_rate = 1.
    """
    rows: list[TransactionRow] = []
    occurrences: dict[tuple[str, str, str], int] = {}
    for r in records:
        indicator = DBIT if r.amount < 0 else CRDT
        category, party = _parse_italian_description(r.description, indicator)
        occ_key = (r.ref, r.date.isoformat(), str(r.amount))
        idx = occurrences.get(occ_key, 0)
        occurrences[occ_key] = idx + 1
        rows.append(TransactionRow(
            date=r.date,
            amount=r.amount,
            currency=CURRENCY,
            description=r.description,
            category=category,
            counterparty=party,
            amount_base=r.amount,
            fx_rate=Decimal("1.0"),
            raw_ref=_raw_ref(r.ref, r.date, r.amount, idx),
        ))
    return rows
