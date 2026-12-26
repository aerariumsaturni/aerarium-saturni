"""Abbinamento PURO dei movimenti PayPal con le gemelle bancarie.

Un acquisto PayPal pagato con carta compare DUE volte: nell'anticamera PayPal e nella banca
della carta, come riga «PAYPAL…». La riga bancaria è la fonte di verità, quindi
il movimento PayPal con una gemella diventa `carta` e resta fuori da `transactions`. Senza
gemella, passata la finestra di maturazione e con le banche aggiornate oltre quella finestra,
il movimento è `saldo` (ha toccato il saldo PayPal) e il chiamante lo promuove.

Nessun I/O: il chiamante (`connectors/enablebanking/paypal.py`) carica le righe dal DB,
passa la conversione in EUR (`analytics/valuta.py`) e scrive gli esiti.

Regole, nell'ordine:
  1. ESATTO: stessa valuta, stesso importo (al centesimo), stesso verso, data bancaria in
     [data PayPal, data PayPal + FINESTRA_GIORNI] (7 giorni). Fra più candidate: la data più vicina,
     poi l'id più basso. Si assegna PRIMA per tutti i movimenti (una gemella esatta non può
     essere rubata da un abbinamento per cambio).
  2. CAMBIO: valuta diversa; i due importi convertiti in EUR al fixing della data PayPal
     differiscono al massimo di TOLLERANZA_CAMBIO (5%, relativa al valore PayPal). Vale SOLO se la
     candidata è unica; con più candidate il movimento resta `in_attesa` e si segnala
     `ambigua` (niente scelte a caso).
  Candidate: righe dei conti delle `fonti` (FONTI_CARTA_PAYPAL), stesso verso, testo con
  «PAYPAL» (ASSUNZIONE, disattivabile solo per misurarla), non già
  gemelle di un altro movimento (1:1).
  3. MISTO: PayPal usa prima tutto il saldo e addebita alla carta solo il resto. Un'uscita senza
     gemella è mista se UNA SOLA candidata nella stessa valuta ha un importo più piccolo e la
     differenza è, al centesimo, il saldo PayPal disponibile (`disponibili`: i saldi si leggono
     una volta al giorno, quindi se ne provano più d'uno). Esito `saldo` con la gemella: dal
     saldo esce solo la differenza (`quota_saldo`), il resto è già in banca. Se le candidate
     sono più d'una, o se l'uscita supera il saldo, questo non è andato sotto zero e c'è una
     riga bancaria più piccola, il movimento resta `in_attesa` e si segnala `ambigua`: maturare
     per intero conterebbe due volte la parte pagata con la carta.
  4. MATURAZIONE: senza gemella, `saldo` se oggi >= data + MATURAZIONE_GIORNI e OGNI fonte
     ha freschezza >= data + MATURAZIONE_GIORNI (guardia: un consenso bancario scaduto non
     deve far maturare acquisti con carta come spese dal saldo). Altrimenti `in_attesa`.
  5. GEMELLA TARDIVA: una riga già `saldo` di cui compare una gemella esatta non si tocca;
     l'esito la segnala (`gemella_tardiva`) e la correzione è manuale (CLI `marca`). Le righe
     decise a mano (`metodo = manuale`) non si segnalano più.

Ordine di valutazione deterministico: (data, raw_ref) dei movimenti, (id) delle righe
bancarie. Lo stesso input in qualunque ordine dà lo stesso esito.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable, Iterable, Mapping, Optional, Sequence

IN_ATTESA = "in_attesa"
CARTA = "carta"
SALDO = "saldo"
STATI = (IN_ATTESA, CARTA, SALDO)

METODO_ESATTO = "esatto"
METODO_CAMBIO = "cambio"
METODO_MANUALE = "manuale"

SEGNALAZIONE_AMBIGUA = "ambigua"
SEGNALAZIONE_TARDIVA = "gemella_tardiva"

# Finestra di date della gemella: [data PayPal, data PayPal + 7]. La banca registra
# l'addebito qualche giorno dopo; con una finestra troppo corta la gemella tardiva sfugge e
# l'acquisto si conta due volte.
FINESTRA_GIORNI = 7
# Giorni dopo cui una riga in attesa matura: >= finestra + margine.
MATURAZIONE_GIORNI = 10
# Scarto relativo massimo fra i valori in EUR del movimento PayPal e della riga bancaria in
# un'altra valuta. PayPal aggiunge un ricarico di conversione di
# qualche punto (ASSUNZIONE), quindi la soglia e' il 5%: il 3% perderebbe quelle coppie.
TOLLERANZA_CAMBIO = 0.05
# Testo che una riga bancaria deve contenere per essere candidata (maiuscole ignorate).
TESTO_GEMELLA = "PAYPAL"

AEur = Callable[[float, str, date], Optional[float]]

# Override dei parametri da env, per calibrarli senza toccare il codice.
_ENV_PARAMETRI = (
    ("PAYPAL_TOLLERANZA_CAMBIO", "tolleranza_cambio", float, lambda v: 0 <= v < 1),
    ("PAYPAL_FINESTRA_GIORNI", "finestra_giorni", int, lambda v: 0 <= v <= 30),
    ("PAYPAL_MATURAZIONE_GIORNI", "maturazione_giorni", int, lambda v: 1 <= v <= 90),
)


def parametri_da_env(env: Optional[Mapping[str, str]] = None) -> dict:
    """Parametri di `abbina` impostati via env; i valori non validi si ignorano (con log)."""
    import logging
    import os

    env = os.environ if env is None else env
    out: dict = {}
    for nome, chiave, tipo, valido in _ENV_PARAMETRI:
        grezzo = (env.get(nome) or "").strip()
        if not grezzo:
            continue
        try:
            v = tipo(grezzo)
        except ValueError:
            v = None
        if v is None or not valido(v):
            logging.getLogger(__name__).warning("%s=%r non valido: si usa il default", nome, grezzo)
            continue
        out[chiave] = v
    return out


@dataclass(frozen=True)
class MovimentoPayPal:
    """Una riga dell'anticamera (`paypal_movimenti`)."""
    id: int
    raw_ref: str
    data: date
    importo: float               # con segno: < 0 uscita, > 0 entrata
    valuta: str
    stato: str = IN_ATTESA
    gemella_tx_id: Optional[int] = None
    metodo: Optional[str] = None  # `manuale` = deciso dall'utente (CLI `marca`): finale


@dataclass(frozen=True)
class RigaBanca:
    """Una riga di `transactions` di un conto bancario (candidata gemella)."""
    id: int
    istituto: str
    data: date
    importo: float
    valuta: str
    testo: str                   # controparte + descrizione


@dataclass(frozen=True)
class Esito:
    """Decisione per un movimento (solo `in_attesa` rivalutati e `saldo` con gemella tardiva)."""
    id: int
    raw_ref: str
    stato: str
    metodo: Optional[str] = None
    gemella_tx_id: Optional[int] = None
    segnalazione: Optional[str] = None
    segnalazione_tx_id: Optional[int] = None
    ritardo_giorni: Optional[int] = None      # data gemella - data PayPal (misura)
    scarto_cambio: Optional[float] = None     # solo metodo cambio (misura)
    n_candidate_cambio: int = 0


def _centesimi(x: float) -> int:
    return int(round(abs(x) * 100))


def _candidata(m: MovimentoPayPal, b: RigaBanca, fonti: frozenset[str],
               filtro_testo: bool, finestra: int) -> bool:
    if b.istituto not in fonti:
        return False
    if (m.importo < 0) != (b.importo < 0):
        return False
    if not (m.data <= b.data <= m.data + timedelta(days=finestra)):
        return False
    if filtro_testo and TESTO_GEMELLA not in (b.testo or "").upper():
        return False
    return True


def _esatte(m: MovimentoPayPal, righe: Iterable[RigaBanca]) -> list[RigaBanca]:
    c = [b for b in righe
         if b.valuta.upper() == m.valuta.upper() and _centesimi(b.importo) == _centesimi(m.importo)]
    return sorted(c, key=lambda b: (abs((b.data - m.data).days), b.id))


def quota_saldo(importo: float, importo_gemella: Optional[float]) -> float:
    """Quanto di una riga `saldo` ha toccato il saldo: tutto, o il resto se è mista."""
    return round(importo - (importo_gemella or 0.0), 2)


def disponibili(importo: float, giorno: date, saldi: Sequence[tuple[date, float]],
                altre_uscite: float = 0.0) -> list[float]:
    """I saldi (> 0) che un'uscita di quel giorno può aver trovato, dal più grande.

    Il saldo si legge una volta al giorno, a un'ora che non si conosce rispetto al movimento:
    valgono l'ultimo di un giorno prima e quello del giorno stesso, anche tolte le
    `altre_uscite` (>= 0) dello stesso giorno. `saldi` è in ordine di data."""
    prima = [s for g, s in saldi if g < giorno][-1:] + [s for g, s in saldi if g == giorno]
    trovati = {round(s - tolte, 2) for s in prima for tolte in (0.0, altre_uscite)}
    return sorted((s for s in trovati if 0 < s < abs(importo)), reverse=True)


def _scarto_cambio(m: MovimentoPayPal, b: RigaBanca, a_eur: AEur) -> Optional[float]:
    v_pp = a_eur(abs(m.importo), m.valuta.upper(), m.data)
    v_b = a_eur(abs(b.importo), b.valuta.upper(), m.data)
    if v_pp is None or v_b is None or v_pp == 0:
        return None
    return abs(v_b - v_pp) / v_pp


def abbina(
    movimenti: Sequence[MovimentoPayPal],
    righe_banca: Sequence[RigaBanca],
    *,
    oggi: date,
    fonti: Sequence[str],
    freschezza: Mapping[str, date],
    a_eur: AEur,
    maturazione_giorni: int = MATURAZIONE_GIORNI,
    tolleranza_cambio: float = TOLLERANZA_CAMBIO,
    finestra_giorni: int = FINESTRA_GIORNI,
    filtro_testo: bool = True,
    saldi: Optional[Mapping[str, Sequence[tuple[date, float]]]] = None,
) -> list[Esito]:
    """Esiti per i movimenti `in_attesa` (tutti) e per i `saldo` con una gemella tardiva.

    `movimenti` contiene TUTTE le righe dell'anticamera (anche definitive): le `carta`
    servono a sapere quali righe bancarie sono già gemelle (1:1). `freschezza` = per ogni
    istituto delle `fonti`, il giorno fino a cui la banca è aggiornata (fonte assente =
    non aggiornata: la guardia blocca). `saldi` = per valuta, i saldi PayPal letti,
    in ordine di data (assenti: nessun pagamento misto si riconosce).
    """
    fonti_set = frozenset(fonti)
    banche = sorted(righe_banca, key=lambda b: b.id)
    usate: set[int] = {m.gemella_tx_id for m in movimenti
                       if m.stato != IN_ATTESA and m.gemella_tx_id is not None}
    ordine = sorted(movimenti, key=lambda m: (m.data, m.raw_ref, m.id))
    in_attesa = [m for m in ordine if m.stato == IN_ATTESA]

    def candidate(m: MovimentoPayPal) -> list[RigaBanca]:
        return [b for b in banche if b.id not in usate
                and _candidata(m, b, fonti_set, filtro_testo, finestra_giorni)]

    esiti: dict[int, Esito] = {}

    # 1. esatto, per tutti i movimenti prima di qualunque cambio
    for m in in_attesa:
        esatte = _esatte(m, candidate(m))
        if esatte:
            b = esatte[0]
            usate.add(b.id)
            esiti[m.id] = Esito(id=m.id, raw_ref=m.raw_ref, stato=CARTA, metodo=METODO_ESATTO,
                                gemella_tx_id=b.id, ritardo_giorni=(b.data - m.data).days)

    # 2. cambio, solo con candidata unica
    for m in in_attesa:
        if m.id in esiti:
            continue
        cambio = []
        for b in candidate(m):
            if b.valuta.upper() == m.valuta.upper():
                continue
            s = _scarto_cambio(m, b, a_eur)
            if s is not None and s <= tolleranza_cambio:
                cambio.append((b, s))
        if len(cambio) == 1:
            b, s = cambio[0]
            usate.add(b.id)
            esiti[m.id] = Esito(id=m.id, raw_ref=m.raw_ref, stato=CARTA, metodo=METODO_CAMBIO,
                                gemella_tx_id=b.id, ritardo_giorni=(b.data - m.data).days,
                                scarto_cambio=s, n_candidate_cambio=1)
        elif len(cambio) > 1:
            esiti[m.id] = Esito(id=m.id, raw_ref=m.raw_ref, stato=IN_ATTESA,
                                segnalazione=SEGNALAZIONE_AMBIGUA,
                                n_candidate_cambio=len(cambio))

    # 3. misto: saldo fino a zero, il resto dalla carta
    for m in in_attesa:
        if m.id in esiti:
            continue
        letti = (saldi or {}).get(m.valuta.upper(), ())
        if m.importo >= 0 or not letti:
            continue
        minori = [b for b in candidate(m) if b.valuta.upper() == m.valuta.upper()
                  and _centesimi(b.importo) < _centesimi(m.importo)]
        altre = sum(-x.importo for x in movimenti if x.id != m.id and x.stato != CARTA
                    and x.data == m.data and x.importo < 0 and x.valuta.upper() == m.valuta.upper()
                    and esiti.get(x.id, x).stato != CARTA)
        resti = {_centesimi(m.importo) - _centesimi(s)
                 for s in disponibili(m.importo, m.data, letti, altre)}
        miste = [b for b in minori if _centesimi(b.importo) in resti]
        if len(miste) != 1:
            entrate = sum(x.importo for x in movimenti if x.stato != CARTA and x.data == m.data
                          and x.importo > 0 and x.valuta.upper() == m.valuta.upper()
                          and esiti.get(x.id, x).stato != CARTA)
            massimo = max([s for g, s in letti if g < m.data][-1:]
                          + [s for g, s in letti if g == m.data], default=None)
            sotto_zero = any(s < 0 for g, s in letti
                             if m.data <= g <= m.data + timedelta(days=maturazione_giorni))
            if miste or (minori and massimo is not None and not sotto_zero
                         and _centesimi(m.importo) > round((massimo + entrate - altre) * 100)):
                esiti[m.id] = Esito(id=m.id, raw_ref=m.raw_ref, stato=IN_ATTESA,
                                    segnalazione=SEGNALAZIONE_AMBIGUA)
        else:
            b = miste[0]
            usate.add(b.id)
            esiti[m.id] = Esito(id=m.id, raw_ref=m.raw_ref, stato=SALDO, metodo=METODO_ESATTO,
                                gemella_tx_id=b.id, ritardo_giorni=(b.data - m.data).days)

    # 4. maturazione con guardia di freschezza delle banche
    for m in in_attesa:
        if m.id in esiti:
            continue
        soglia = m.data + timedelta(days=maturazione_giorni)
        fresche = all((freschezza.get(f) or date.min) >= soglia for f in fonti_set)
        stato = SALDO if (oggi >= soglia and fresche) else IN_ATTESA
        esiti[m.id] = Esito(id=m.id, raw_ref=m.raw_ref, stato=stato)

    # 5. gemella tardiva: la riga `saldo` resta intatta, si segnala soltanto
    for m in ordine:
        # una decisione manuale (CLI `marca`) è finale: non si ri-segnala
        # e una riga mista ha gia' la sua gemella
        if m.stato != SALDO or m.metodo == METODO_MANUALE or m.gemella_tx_id is not None:
            continue
        esatte = _esatte(m, candidate(m))
        if esatte:
            b = esatte[0]
            usate.add(b.id)
            esiti[m.id] = Esito(id=m.id, raw_ref=m.raw_ref, stato=SALDO,
                                segnalazione=SEGNALAZIONE_TARDIVA, segnalazione_tx_id=b.id,
                                ritardo_giorni=(b.data - m.data).days)

    return [esiti[k] for k in sorted(esiti)]
