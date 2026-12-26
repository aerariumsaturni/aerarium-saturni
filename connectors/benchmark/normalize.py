"""normalize() — file Excel delle quote di un fondo SPDR -> righe benchmark_prices.

Forma attesa (dicembre 2026), un solo foglio:

    Fund Name:    | ...
    ISIN:         | IE00...
    Report Date:  | 25-Dec-2026
    NAV Currency: | USD
    Date          | NAV | Shares Outstanding | ...
    24-Dec-2026   | 123.45 | ...
    ...
    (testo legale in fondo)

Il file può cambiare senza preavviso. Quindi qui si è SEVERI: qualunque deviazione (file non
Excel, ISIN o valuta diversi, intestazione mancante, quota non numerica o <= 0) o zero quote
sollevano NavFormatError con un messaggio chiaro. Mai righe inventate, mai silenzio.

Si legge con la sola libreria standard: un .xlsx è uno zip di XML, e qui servono due colonne.
Le quote restano nella valuta del fondo: la conversione è del layer di lettura (tassi BCE).
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

SOURCE_SSGA = "ssga"
SENZA_QUOTA = "-"               # il gestore segna cosi' un giorno di cui non ha la quota
MAX_XML_BYTES = 50_000_000      # un foglio vero sta sotto i 3 MB

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_MESI = {m: i for i, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}
_DATA = re.compile(r"(\d{1,2})-([A-Z][a-z]{2})-(\d{4})")


class NavFormatError(ValueError):
    """Il file delle quote non ha la forma attesa o è vuoto (file cambiato?)."""


@dataclass
class PriceRow:
    """Una quota giornaliera -> riga benchmark_prices."""
    symbol: str
    date: date
    close: Decimal
    currency: str
    source: str = SOURCE_SSGA


@dataclass
class NormalizedPrices:
    rows: list[PriceRow] = field(default_factory=list)
    currency: str = "USD"


def _xml(archivio: zipfile.ZipFile, nome: str) -> ElementTree.Element:
    if archivio.getinfo(nome).file_size > MAX_XML_BYTES:
        raise ValueError(f"{nome} troppo grande")
    return ElementTree.fromstring(archivio.read(nome))


def _righe(contenuto: bytes) -> list[dict[str, str]]:
    """Le righe del foglio come {lettera della colonna: testo}."""
    with zipfile.ZipFile(io.BytesIO(contenuto)) as archivio:
        testi = ["".join(t.text or "" for t in si.iter(f"{_NS}t"))
                 for si in _xml(archivio, "xl/sharedStrings.xml")]
        foglio = _xml(archivio, "xl/worksheets/sheet1.xml")
    righe = []
    for riga in foglio.iter(f"{_NS}row"):
        celle: dict[str, str] = {}
        for c in riga:
            v = c.find(f"{_NS}v")
            if v is None or v.text is None:
                continue
            colonna = c.get("r", "").rstrip("0123456789")
            celle[colonna] = testi[int(v.text)] if c.get("t") == "s" else v.text
        righe.append(celle)
    return righe


def _parse_date(raw: str, symbol: str) -> date | None:
    """La data di una riga di quote; None se la riga non ne ha una (il testo in fondo)."""
    trovata = _DATA.fullmatch(raw.strip())
    if trovata is None:
        return None
    giorno, mese, anno = trovata.groups()
    try:
        return date(int(anno), _MESI[mese], int(giorno))
    except (KeyError, ValueError) as exc:
        raise NavFormatError(f"{symbol}: data non valida {raw!r}") from exc


def _parse_nav(raw: str | None, symbol: str) -> Decimal:
    try:
        d = Decimal(str(raw))
    except InvalidOperation as exc:
        raise NavFormatError(f"{symbol}: quota non numerica ({raw!r})") from exc
    if not d.is_finite() or d <= 0:
        raise NavFormatError(f"{symbol}: quota non valida ({raw!r})")
    return d


def normalize(contenuto: bytes, *, symbol: str, isin: str, currency: str = "USD",
              start: date | None = None) -> NormalizedPrices:
    """Parsa il file in righe PriceRow dal giorno `start`, deduplicate e ordinate per data.

    Raises:
        NavFormatError: forma inattesa, fondo o valuta diversi, nessuna quota da `start`.
    """
    try:
        righe = _righe(contenuto)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, KeyError, IndexError,
            ValueError, ElementTree.ParseError) as exc:
        raise NavFormatError(f"{symbol}: la forma del file non è quella attesa ({exc})") from exc

    intestazione = next((i for i, r in enumerate(righe)
                         if r.get("A") == "Date" and r.get("B") == "NAV"), None)
    if intestazione is None:
        raise NavFormatError(f"{symbol}: forma del file cambiata — manca la riga «Date | NAV»")
    testa = {r.get("A", "").strip(): r.get("B", "").strip() for r in righe[:intestazione]}
    for chiave, atteso in (("ISIN:", isin), ("NAV Currency:", currency)):
        if testa.get(chiave) != atteso:
            raise NavFormatError(f"{symbol}: il file descrive un'altra serie — {chiave} "
                                 f"{testa.get(chiave)!r}, atteso {atteso!r}")

    seen: dict[date, PriceRow] = {}
    for riga in righe[intestazione + 1:]:
        d = _parse_date(riga.get("A", ""), symbol)
        if d is None or (start is not None and d < start):
            continue
        if riga.get("B", "").strip() == SENZA_QUOTA:
            continue
        seen[d] = PriceRow(symbol=symbol, date=d, close=_parse_nav(riga.get("B"), symbol),
                           currency=currency)
    if not seen:
        raise NavFormatError(f"{symbol}: nessuna quota dal {start}: file vuoto o forma cambiata")
    return NormalizedPrices(rows=[seen[d] for d in sorted(seen)], currency=currency)
