"""normalize() — parse del feed XML BCE verso righe (currency, date, rate_to_eur).

Riferimenti:
- il feed XML BCE (eurofxref-hist.xml): una riga per giorno, una colonna per valuta.
- db/schema.sql / migrazione 003: tabella fx_rates(currency, date, rate_to_eur),
  UNIQUE(currency, date).

Pattern IMITATO dai connettori IBKR/Enable Banking: funzioni pure XML -> dataclass,
helper di parsing tolleranti, nessun side effect.

Struttura del feed (namespace gesmes + eurofxref):
    <Cube>
      <Cube time="2026-06-26">
        <Cube currency="USD" rate="1.1401"/>
        <Cube currency="CHF" rate="0.9218"/>
        ...

Note:
- rate_to_eur = 1 EUR in unità di valuta (EUR-based). Conversione verso EUR:
  eur = amount_X / rate_to_eur. (vedi convert.py)
- EUR non è nel feed (è la base): lo aggiungiamo a 1.0 per uniformità, così la
  conversione EUR->EUR passa per lo stesso codice.
- ElementTree gestisce sia gli apici singoli (feed daily) sia doppi (storici).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable, Optional
import xml.etree.ElementTree as ET


# Namespace del feed BCE (eurofxref). gesmes è l'envelope esterno.
NS_FXREF = "http://www.ecb.int/vocabulary/2002-08-01/eurofxref"
CUBE = f"{{{NS_FXREF}}}Cube"

# rate_to_eur dell'euro stesso: 1.0 (l'euro non compare nel feed BCE).
EUR = "EUR"
EUR_RATE = Decimal("1.0")


@dataclass
class FxRow:
    """Un tasso di riferimento BCE -> riga fx_rates."""
    currency: str
    date: date
    rate_to_eur: Decimal


@dataclass
class NormalizedFx:
    rows: list[FxRow] = field(default_factory=list)
    # diagnostica non-bloccante (loggata da run.py)
    skipped_invalid: int = 0   # nodi senza currency/rate/data validi
    days: int = 0              # giornate (Cube time) viste nel feed


def _to_decimal(value) -> Optional[Decimal]:
    if value is None:
        return None
    s = str(value).strip()
    if s == "":
        return None
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError):
        return None
    if d <= 0:
        return None  # un tasso <= 0 non ha senso: scarta
    return d


def _to_date(value) -> Optional[date]:
    if value is None:
        return None
    s = str(value).strip()
    if s == "":
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def normalize(
    xml_text: str,
    currencies: Optional[Iterable[str]] = None,
    *,
    include_eur: bool = True,
) -> NormalizedFx:
    """Parsa il feed XML BCE in righe FxRow.

    Args:
        xml_text: corpo XML del feed (da fetch()).
        currencies: valute non-EUR da tenere (case-insensitive). None = tutte
            quelle presenti nel feed.
        include_eur: se True aggiunge EUR=1.0 per ogni giornata vista.

    Returns:
        NormalizedFx con le righe (currency, date, rate_to_eur) deduplicate su
        (currency, date) — l'ultima vista vince (i feed non hanno duplicati,
        ma la dedup protegge l'idempotenza a monte del DB).
    """
    wanted: Optional[set[str]] = None
    if currencies is not None:
        wanted = {c.strip().upper() for c in currencies if c and c.strip()}

    result = NormalizedFx()
    root = ET.fromstring(xml_text)

    # dedup in-memory su (currency, date): l'ultima occorrenza vince
    seen: dict[tuple[str, str], FxRow] = {}

    # Le giornate sono i <Cube> con attributo time=. Iteriamo su tutti i Cube e
    # trattiamo come "giornata" quelli con time; i loro figli portano currency+rate.
    for day_cube in root.iter(CUBE):
        day_str = day_cube.get("time")
        if not day_str:
            continue
        d = _to_date(day_str)
        if d is None:
            result.skipped_invalid += 1
            continue
        result.days += 1

        for rate_cube in list(day_cube):
            ccy = (rate_cube.get("currency") or "").strip().upper()
            if not ccy:
                continue
            if wanted is not None and ccy not in wanted:
                continue
            rate = _to_decimal(rate_cube.get("rate"))
            if rate is None:
                result.skipped_invalid += 1
                continue
            seen[(ccy, d.isoformat())] = FxRow(currency=ccy, date=d, rate_to_eur=rate)

        if include_eur:
            seen[(EUR, d.isoformat())] = FxRow(
                currency=EUR, date=d, rate_to_eur=EUR_RATE
            )

    result.rows = list(seen.values())
    return result
