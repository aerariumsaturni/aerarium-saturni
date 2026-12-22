"""Spese del mese: fisse/variabili, medie 6 mesi, curva cumulata, freschezza conti.

Modulo PURO (nessun accesso al DB, nessuna conversione di valuta): riceve movimenti
gia' classificati nei bucket di `analytics/bank_movements.py` e gia' convertiti nella
valuta di visualizzazione da `analytics/valuta.py` (la conversione vive solo
li'). Consumatori: `api/cassa.py` (`GET /api/cassa`, `GET /api/spese`).

CATEGORIA DI SPESA (la dimensione mostrata in CASSA/SPESE)
  = la categoria EFFETTIVA del movimento (manuale > regola > ai, decisa SOLO da
  `analytics/categorie.py`; tassonomia chiusa `analytics/categorie.CATEGORIE`), oppure
  «Non categorizzato» se nessuna fonte l'ha (ancora) categorizzata. La colonna tecnica
  `category` (CARD_PAYMENT, TRANSFER, ...) non dice COSA si e' comprato: resta esposta a
  parte (`categorie_tecniche`) per la parita' con `/api/liquidity`.

FISSE vs VARIABILI (UNICA mappa del progetto)
  fisse = Affitto, Assicurazioni, Casa e utenze, Abbonamenti e digitale (categorie) + gli
  abbonamenti di TRASPORTO riconosciuti dal testo (`_FISSE_TESTO`, finche' non c'e' una
  categoria apposita: la tassonomia li mette in «Trasporti» insieme ai biglietti singoli).
  Tutto il resto, compreso «Non categorizzato», e' VARIABILE.
  Affitto e casse malati non si riconoscono piu' qui dal testo: li categorizzano le regole
  seed (`analytics/regole_categorie.py`) nelle categorie Affitto/Assicurazioni.
  I pattern dei trasporti restano un'ASSUNZIONE DA VERIFICARE.

MEDIA 6 MESI: i 6 mesi PIENI che precedono il mese scelto. Il denominatore e' il numero
  di quei mesi con ALMENO un movimento bancario (niente zeri inventati prima
  dell'inizio della copertura); dentro un mese coperto, una categoria assente vale 0.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Optional, Sequence

from analytics.bank_movements import B_CASH_DEPOSIT, B_INCOME, B_SPENDING

TIPO_FISSA = "fissa"
TIPO_VARIABILE = "variabile"
NON_CATEGORIZZATO = "Non categorizzato"
MESI_MEDIA = 6
# Un conto e' «vecchio» se l'ultimo dato (saldo o movimento) ha piu' di 48 ore:
# con date di calendario = piu' di 2 giorni prima di oggi.
STALE_GIORNI = 2
# Conti di una fonte MANUALE (bank_movements.MANUAL_SOURCES, es. estratto CSV Alpian):
# un estratto al mese + margine. «Vecchio» solo se l'ultimo estratto ha piu' di 35
# giorni.
STALE_GIORNI_MANUALE = 35

# Categorie (tassonomia AI) interamente fisse.
CATEGORIE_FISSE: frozenset[str] = frozenset(
    {"Affitto", "Assicurazioni", "Casa e utenze", "Abbonamenti e digitale"})

# Riconoscimento testuale degli abbonamenti di trasporto (la tassonomia non li separa).
# Parola intera, su controparte + descrizione in maiuscolo. ASSUNZIONE DA VERIFICARE.
# Assicurazioni/casse malati: regole seed -> «Assicurazioni».
_FISSE_TESTO: tuple[re.Pattern[str], ...] = (
    # trasporti in abbonamento
    re.compile(r"\b(?:ABBONAMENTO|ABONNEMENT|GENERALABONNEMENT|HALBTAX|GA TRAVELCARD|"
               r"STRECKENABO|ABO)\b"),
)


def categoria_spesa(categoria_effettiva: Optional[str]) -> str:
    """Categoria mostrata: quella effettiva, o «Non categorizzato» (mai
    indovinata). Riceve il valore gia' risolto da `analytics/categorie.py`."""
    c = (categoria_effettiva or "").strip()
    return c or NON_CATEGORIZZATO


def tipo_spesa(categoria: str, counterparty: Optional[str], description: Optional[str]) -> str:
    """FISSA o VARIABILE secondo la mappa unica (docstring del modulo)."""
    if categoria in CATEGORIE_FISSE:
        return TIPO_FISSA
    testo = f"{counterparty or ''} {description or ''}".upper()
    if any(rx.search(testo) for rx in _FISSE_TESTO):
        return TIPO_FISSA
    return TIPO_VARIABILE


# --- calendario -------------------------------------------------------------------

def valida_mese(ym: str) -> tuple[int, int]:
    """'AAAA-MM' -> (anno, mese). ValueError se il formato non e' valido."""
    if not isinstance(ym, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", ym):
        raise ValueError(f"Mese non valido: '{ym}'. Formato atteso AAAA-MM")
    return int(ym[:4]), int(ym[5:7])


def sposta_mese(ym: str, k: int) -> str:
    y, m = valida_mese(ym)
    i = y * 12 + (m - 1) + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def mesi_precedenti(ym: str, n: int = MESI_MEDIA) -> list[str]:
    """Gli n mesi pieni prima di `ym`, dal piu' vecchio al piu' recente."""
    return [sposta_mese(ym, -k) for k in range(n, 0, -1)]


def giorni_nel_mese(ym: str) -> int:
    y, m = valida_mese(ym)
    return calendar.monthrange(y, m)[1]


def mese_di(d: date) -> str:
    return d.strftime("%Y-%m")


# --- movimenti ----------------------------------------------------------------------

@dataclass(frozen=True)
class Movimento:
    """Un movimento bancario gia' classificato e convertito (importo in `ccy`, con segno)."""

    data: date
    importo: float                  # nella valuta di visualizzazione, segno del registro
    bucket: str                     # B_* di analytics.bank_movements
    categoria: str = NON_CATEGORIZZATO
    categoria_tecnica: str = "(non categorizzato)"
    tipo: Optional[str] = None      # fissa/variabile solo per bucket spending
    extra: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def mese(self) -> str:
        return mese_di(self.data)

    @property
    def spesa(self) -> float:
        """Uscita di consumo (positiva) o 0 se il movimento non e' una spesa."""
        return -self.importo if self.bucket == B_SPENDING and self.importo < 0 else 0.0

    @property
    def entrata(self) -> float:
        return self.importo if self.bucket in (B_INCOME, B_CASH_DEPOSIT) and self.importo > 0 else 0.0


def totali_mese(movs: Iterable[Movimento], ym: str) -> dict[str, float]:
    """fisse, variabili, totale speso ed entrate del mese `ym`."""
    fisse = variabili = entrate = 0.0
    for m in movs:
        if m.mese != ym:
            continue
        entrate += m.entrata
        if m.spesa:
            if m.tipo == TIPO_FISSA:
                fisse += m.spesa
            else:
                variabili += m.spesa
    return {"fisse": fisse, "variabili": variabili, "totale": fisse + variabili,
            "entrate": entrate}


def per_categoria(movs: Iterable[Movimento], ym: str, tecnica: bool = False) -> dict[str, float]:
    """Spesa del mese per categoria (di spesa, o tecnica se `tecnica`)."""
    out: dict[str, float] = {}
    for m in movs:
        if m.mese == ym and m.spesa:
            k = m.categoria_tecnica if tecnica else m.categoria
            out[k] = out.get(k, 0.0) + m.spesa
    return out


def mesi_coperti(movs: Iterable[Movimento], mesi: Sequence[str]) -> list[str]:
    """Mesi di `mesi` con almeno un movimento bancario (qualunque bucket)."""
    presenti = {m.mese for m in movs}
    return [ym for ym in mesi if ym in presenti]


def medie_categorie(
    movs: Sequence[Movimento], ym: str, n: int = MESI_MEDIA
) -> tuple[dict[str, float], list[str]]:
    """Media mensile per categoria sui mesi coperti fra gli n pieni prima di `ym`.

    Ritorna (medie, mesi_usati). Nessun mese coperto -> ({}, [])."""
    usati = mesi_coperti(movs, mesi_precedenti(ym, n))
    if not usati:
        return {}, []
    somme: dict[str, float] = {}
    for mese in usati:
        for cat, v in per_categoria(movs, mese).items():
            somme[cat] = somme.get(cat, 0.0) + v
    return {cat: v / len(usati) for cat, v in somme.items()}, usati


def media_variabili(movs: Sequence[Movimento], mesi: Sequence[str]) -> Optional[float]:
    """Spesa variabile media mensile sui `mesi` (gia' filtrati sui coperti)."""
    if not mesi:
        return None
    return sum(totali_mese(movs, ym)["variabili"] for ym in mesi) / len(mesi)


def delta_pct(valore: float, media: Optional[float]) -> Optional[float]:
    """(valore - media) / media; None se la media manca o e' 0."""
    if not media:
        return None
    return (valore - media) / media


def _cumulata_mese(movs: Iterable[Movimento], ym: str) -> list[float]:
    """Spesa variabile cumulata giorno per giorno (indice 0 = giorno 1) del mese."""
    giornaliera = [0.0] * giorni_nel_mese(ym)
    for m in movs:
        if m.mese == ym and m.spesa and m.tipo != TIPO_FISSA:
            giornaliera[m.data.day - 1] += m.spesa
    out, acc = [], 0.0
    for v in giornaliera:
        acc += v
        out.append(acc)
    return out


def curva_cumulata(
    movs: Iterable[Movimento], ym: str, fino_al_giorno: Optional[int] = None
) -> list[Optional[float]]:
    """Curva cumulata delle variabili di `ym`, lunga quanto il mese; i giorni dopo
    `fino_al_giorno` (mese corrente) valgono None: il futuro non e' zero."""
    curva: list[Optional[float]] = list(_cumulata_mese(movs, ym))
    if fino_al_giorno is not None:
        curva = [v if i < fino_al_giorno else None for i, v in enumerate(curva)]
    return curva


def curva_media(movs: Sequence[Movimento], mesi: Sequence[str], giorni: int) -> Optional[list[float]]:
    """Mese medio: per ogni giorno 1..`giorni`, media delle cumulate dei `mesi`.

    Un mese piu' corto di `giorni` resta fermo al suo totale nei giorni mancanti
    (il 31 di un mese di 30 giorni = tutto il mese). None se `mesi` e' vuoto."""
    if not mesi:
        return None
    curve = []
    for ym in mesi:
        c = _cumulata_mese(movs, ym)
        curve.append([c[min(i, len(c) - 1)] for i in range(giorni)])
    return [sum(c[i] for c in curve) / len(curve) for i in range(giorni)]


# --- conti ----------------------------------------------------------------------------

def freschezza(date_dati: Iterable[Optional[date]]) -> Optional[date]:
    """Ultima data nota di un conto (saldo o movimento)."""
    note = [d for d in date_dati if d is not None]
    return max(note) if note else None


def conto_vecchio(ultima: Optional[date], oggi: date, giorni: int = STALE_GIORNI) -> bool:
    """True se l'ultimo dato ha piu' di `giorni` giorni (default 48 h) o manca del tutto.

    Per le fonti manuali si passa `giorni=STALE_GIORNI_MANUALE`."""
    return ultima is None or (oggi - ultima).days > giorni


def etichette_conti(conti: Sequence[tuple[int, Optional[str], Optional[str]]]) -> dict[int, str]:
    """{id: «Banca VALUTA»} da (id, banca, valuta); i doppioni prendono « #2», « #3»
    in ordine di id. Il `name` tecnico del conto (identificativo dell'aggregatore) non
    si mostra mai."""
    out: dict[int, str] = {}
    visti: dict[str, int] = {}
    for acc_id, banca, valuta in sorted(conti, key=lambda c: c[0]):
        base = f"{banca or 'Conto'} {valuta or ''}".strip()
        visti[base] = visti.get(base, 0) + 1
        out[acc_id] = base if visti[base] == 1 else f"{base} #{visti[base]}"
    return out


def serie_saldi(
    saldo: float, as_of: date, movimenti: Sequence[tuple[date, float]], giorni: Sequence[date]
) -> list[float]:
    """Saldo nativo a fine giorno per ciascun giorno di `giorni` (consecutivi, crescenti),
    con la stessa regola di `saldo_ricostruito` ma in un solo passaggio."""
    if not giorni:
        return []
    per_giorno: dict[date, float] = {}
    for d, importo in movimenti:
        per_giorno[d] = per_giorno.get(d, 0.0) + importo
    ultimo = giorni[-1]
    v = saldo_ricostruito(saldo, as_of, movimenti, ultimo)
    out = [v]
    for d in reversed(giorni[1:]):
        v -= per_giorno.get(d, 0.0)
        out.append(v)
    return list(reversed(out))


def saldo_ricostruito(
    saldo: float, as_of: date, movimenti: Iterable[tuple[date, float]], giorno: date
) -> float:
    """Saldo nativo a fine `giorno` dal saldo noto ad `as_of` e dai movimenti nativi
    del conto: + quelli in (as_of, giorno], - quelli in (giorno, as_of]."""
    v = saldo
    for d, importo in movimenti:
        if as_of < d <= giorno:
            v += importo
        elif giorno < d <= as_of:
            v -= importo
    return v


# --- ricerca --------------------------------------------------------------------------

def _numero(q: str) -> Optional[str]:
    """Se `q` e' un importo ('1'234.50', '12,5', '-48') -> forma '1234.50'-like, senza segno.

    The grouping of both languages is read whatever language is in use ('1,234.50', '1.234,50',
    '1,234'): a search shows its results, so a generous reading does no harm."""
    s = re.sub(r"['’\s]", "", q).lstrip("+-−")
    for group, decimal in ((",", "."), (".", ",")):
        g, d = re.escape(group), re.escape(decimal)
        if re.fullmatch(rf"\d{{1,3}}(?:{g}\d{{3}})+(?:{d}\d{{1,2}})?", s):
            return s.replace(group, "").replace(decimal, ".")
    if re.fullmatch(r"\d+(?:[.,]\d{1,2})?", s):
        return s.replace(",", ".")
    return None


def corrisponde(q: Optional[str], testi: Sequence[Optional[str]], importi: Sequence[Optional[float]]) -> bool:
    """Ricerca dei movimenti: sottostringa (senza maiuscole) su descrizione/controparte;
    se `q` e' un numero, anche sugli importi (valore assoluto con 2 decimali)."""
    if not q or not q.strip():
        return True
    ago = q.strip().casefold()
    if any(ago in (t or "").casefold() for t in testi):
        return True
    num = _numero(q)
    if num is None:
        return False
    return any(num in f"{abs(x):.2f}" for x in importi if x is not None)
