"""normalize() — JSON dell'endpoint MSCI -> righe benchmark_prices.

Forma attesa (settembre 2026):

    {"indexes": {"INDEX_LEVELS": [{"level_eod": 525.08, "calc_date": 20260925}, ...]}}

L'endpoint NON è documentato e può cambiare senza preavviso. Quindi qui si è
SEVERI: qualunque deviazione (JSON non valido, chiavi mancanti, livello non
numerico o <= 0, data non AAAAMMGG) o una lista VUOTA sollevano MsciFormatError
con un messaggio chiaro. Mai righe inventate, mai silenzio.
Chiavi in più accanto a INDEX_LEVELS sono tollerate (non cambiano il dato).

I livelli sono già nella valuta richiesta (EUR): nessuna conversione BCE.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

SOURCE_MSCI = "msci"


class MsciFormatError(ValueError):
    """La risposta MSCI non ha la forma attesa o è vuota (endpoint cambiato?)."""


@dataclass
class PriceRow:
    """Un livello giornaliero -> riga benchmark_prices."""
    symbol: str
    date: date
    close: Decimal
    currency: str
    source: str = SOURCE_MSCI


@dataclass
class NormalizedPrices:
    rows: list[PriceRow] = field(default_factory=list)
    currency: str = "EUR"


def _parse_date(raw, symbol: str) -> date:
    s = str(raw).strip()
    if len(s) != 8 or not s.isdigit():
        raise MsciFormatError(
            f"{symbol}: calc_date inattesa {raw!r} (atteso AAAAMMGG): la forma "
            "della risposta MSCI è cambiata?"
        )
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:]))
    except ValueError as exc:
        raise MsciFormatError(f"{symbol}: calc_date non valida {raw!r}") from exc


def _parse_level(raw, symbol: str) -> Decimal:
    if isinstance(raw, bool) or raw is None:
        raise MsciFormatError(f"{symbol}: level_eod mancante o non numerico ({raw!r})")
    try:
        d = Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise MsciFormatError(f"{symbol}: level_eod non numerico ({raw!r})") from exc
    if not d.is_finite() or d <= 0:
        raise MsciFormatError(f"{symbol}: level_eod non valido ({raw!r})")
    return d


# Metadati in testa alla risposta.
_META_CODE = "msci_index_code"
_META_VARIANT = "index_variant_type"
_META_CURRENCY = "ISO_currency_symbol"


def _check_identity(payload: dict, *, symbol: str, index_code: str,
                    variant: str, currency: str) -> None:
    """La risposta deve descrivere ESATTAMENTE la serie chiesta.

    Protegge da un indice sbagliato (la multi-richiesta restituisce solo il
    primo), da un price return al posto del net return, e soprattutto da una
    valuta diversa: i livelli si scrivono come EUR senza conversione.
    """
    attesi = {_META_CODE: index_code, _META_VARIANT: variant, _META_CURRENCY: currency}
    for chiave, atteso in attesi.items():
        if chiave not in payload:
            raise MsciFormatError(
                f"{symbol}: forma della risposta MSCI cambiata — manca il metadato "
                f"'{chiave}' (chiavi trovate: {sorted(payload)})"
            )
        trovato = str(payload[chiave]).strip()
        if trovato.upper() != atteso.upper():
            raise MsciFormatError(
                f"{symbol}: la risposta MSCI descrive un'altra serie — {chiave}="
                f"{trovato!r}, atteso {atteso!r}"
            )


def normalize(
    json_text: str,
    *,
    symbol: str,
    currency: str = "EUR",
    index_code: str | None = None,
    variant: str = "NETR",
) -> NormalizedPrices:
    """Parsa la risposta MSCI in righe PriceRow (deduplicate e ordinate per data).

    Se `index_code` è dato (sempre, da run.py) si verifica anche che i metadati
    di testa (codice, variante, valuta) corrispondano alla richiesta.

    Raises:
        MsciFormatError: forma inattesa, serie diversa o nessun livello.
    """
    try:
        payload = json.loads(json_text)
    except (json.JSONDecodeError, TypeError) as exc:
        inizio = str(json_text)[:80].replace("\n", " ")
        raise MsciFormatError(
            f"{symbol}: risposta MSCI non è JSON (inizio: {inizio!r})"
        ) from exc

    indexes = payload.get("indexes") if isinstance(payload, dict) else None
    if not isinstance(indexes, dict):
        chiavi = sorted(payload) if isinstance(payload, dict) else type(payload).__name__
        raise MsciFormatError(
            f"{symbol}: forma della risposta MSCI cambiata — manca l'oggetto "
            f"'indexes' (chiavi trovate: {chiavi})"
        )
    if index_code is not None:
        _check_identity(payload, symbol=symbol, index_code=index_code,
                        variant=variant, currency=currency)
    levels = indexes.get("INDEX_LEVELS")
    if not isinstance(levels, list):
        raise MsciFormatError(
            f"{symbol}: forma della risposta MSCI cambiata — 'indexes.INDEX_LEVELS' "
            f"non è una lista (chiavi trovate: {sorted(indexes)})"
        )
    if not levels:
        raise MsciFormatError(
            f"{symbol}: risposta MSCI VUOTA (0 livelli nella finestra richiesta): "
            "endpoint cambiato, indice sparito o finestra sbagliata"
        )

    seen: dict[date, PriceRow] = {}
    for item in levels:
        if not isinstance(item, dict) or "level_eod" not in item or "calc_date" not in item:
            raise MsciFormatError(
                f"{symbol}: forma della risposta MSCI cambiata — elemento inatteso "
                f"in INDEX_LEVELS: {str(item)[:80]!r}"
            )
        d = _parse_date(item["calc_date"], symbol)
        seen[d] = PriceRow(
            symbol=symbol, date=d, close=_parse_level(item["level_eod"], symbol),
            currency=currency, source=SOURCE_MSCI,
        )

    return NormalizedPrices(rows=[seen[d] for d in sorted(seen)], currency=currency)
