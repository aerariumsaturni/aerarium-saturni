"""Parser dell'estratto conto Revolut PER PERIODO (formato «account-statement», CSV inglese).

Diverso dal consolidato (normalize.py): una sola tabella piatta, una riga per movimento,
header (estratto «account-statement»):
    Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance

Proprietà del formato:
- `Product` = Current (conto corrente per valuta) | Savings (il pocket/salvadanaio EUR:
  lo stesso che Enable Banking espone come conto a sé). Il chiamante decide cosa importare.
- Il saldo `Balance` segue l'ordine delle righe NEL FILE per (Product, Currency) con
  Balance = precedente + Amount − Fee. Quindi l'importo del
  movimento è il NETTO `Amount − Fee` (stessa convenzione delle righe del consolidato
  e di EB).
- La data contabile è `Completed Date` (è quella usata dal consolidato già importato);
  `Started Date` si conserva per il confronto con EB, che a volte data sull'inizio.
- `State` != COMPLETED (es. REVERTED, senza Completed Date né Balance) -> escluse e contate.
"""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Optional

from .normalize import TransactionRow

RAW_REF_PREFIX = "revstm:"
EXPECTED_HEADER = [
    "Type", "Product", "Started Date", "Completed Date", "Description",
    "Amount", "Fee", "Currency", "State", "Balance",
]
STATE_COMPLETED = "COMPLETED"

# Type Revolut -> categoria canonica (quelle che Enable Banking scrive per Revolut).
_TYPE_TO_CATEGORY = {
    "Card Payment": "CARD_PAYMENT",
    "Card Refund": "CARD_REFUND",
    "Transfer": "TRANSFER",
    "Topup": "TOPUP",
    "Exchange": "EXCHANGE",
    "ATM": "ATM",
    "Charge": "FEE",
}
# tipi per cui la descrizione È il negozio (come «Merchant» nel consolidato)
_MERCHANT_TYPES = {"Card Payment", "Card Refund"}


def map_type(tipo: str) -> Optional[str]:
    """Type Revolut -> categoria canonica, None se sconosciuto (non si inventa)."""
    return _TYPE_TO_CATEGORY.get((tipo or "").strip())


@dataclass(frozen=True)
class StatementRow:
    """Riga dell'estratto: il movimento normalizzato + ciò che serve al confronto."""
    tx: TransactionRow
    product: str
    started: date
    balance: Decimal
    line_no: int       # posizione nel file (l'ordine del registro)


@dataclass
class ParsedAccountStatement:
    rows: list[StatementRow] = field(default_factory=list)
    skipped_states: dict[str, int] = field(default_factory=dict)
    invalid_rows: int = 0


def _parse_dt(text: str) -> date:
    return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M:%S").date()


def _raw_ref(parts: list[str], occurrence: int) -> str:
    payload = "|".join(parts + [str(occurrence)])
    return RAW_REF_PREFIX + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def parse_account_statement(lines: Iterable[str]) -> ParsedAccountStatement:
    """Parsa l'estratto per periodo. Solleva ValueError se l'header non è quello atteso."""
    reader = csv.reader(lines)
    header = next(reader, None)
    if header is None or [h.strip() for h in header] != EXPECTED_HEADER:
        raise ValueError(f"Header inatteso per un estratto Revolut per periodo: {header!r}")

    parsed = ParsedAccountStatement()
    occurrences: dict[tuple, int] = {}
    for line_no, row in enumerate(reader, start=2):
        if not row or all(c.strip() == "" for c in row):
            continue
        if len(row) != len(EXPECTED_HEADER):
            parsed.invalid_rows += 1
            continue
        tipo, product, started, completed, desc, amount, fee, ccy, state, balance = (
            c.strip() for c in row)
        if state != STATE_COMPLETED:
            parsed.skipped_states[state] = parsed.skipped_states.get(state, 0) + 1
            continue
        try:
            d_started = _parse_dt(started)
            d_completed = _parse_dt(completed)
            net = Decimal(amount) - Decimal(fee)
            bal = Decimal(balance)
        except (ValueError, InvalidOperation):
            parsed.invalid_rows += 1
            continue

        # chiave d'idempotenza: tutto ciò che identifica la riga (orari compresi);
        # l'indice di occorrenza distingue righe identiche.
        parts = [product, ccy, started, completed, desc, amount, fee, balance]
        key = tuple(parts)
        idx = occurrences.get(key, 0)
        occurrences[key] = idx + 1

        is_eur = ccy == "EUR"
        tx = TransactionRow(
            date=d_completed,
            amount=net,
            currency=ccy,
            description=desc,
            category=map_type(tipo),
            counterparty=desc if tipo in _MERCHANT_TYPES else None,
            amount_base=net if is_eur else None,
            fx_rate=Decimal("1.0") if is_eur else None,
            raw_ref=_raw_ref(parts, idx),
        )
        parsed.rows.append(StatementRow(tx=tx, product=product, started=d_started,
                                        balance=bal, line_no=line_no))
    return parsed


def parse_account_statement_text(text: str) -> ParsedAccountStatement:
    return parse_account_statement(io.StringIO(text))


def parse_account_statement_file(path: Path) -> ParsedAccountStatement:
    with open(path, newline="", encoding="utf-8-sig") as f:
        return parse_account_statement(f)
