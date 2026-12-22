"""Valuta di VISUALIZZAZIONE: la regola unica di conversione alla lettura
(nativo-prima).

Ogni importo del registro dichiara la SUA valuta (`base_currency` di riga
accanto a `amount_base`, `balance_base`, `market_value_base`, `proceeds_base`,
`commission_base`; `currency_ref` sugli snapshot NAV). Qui NON si scrive nulla: la
valuta mostrata (`ccy`) e' un parametro di lettura e la conversione vive SOLO in
questo modulo (`Convertitore.converti` / `valore_riga`, `scegli_serie_nav` per la
serie NAV), importabile sia dall'API sia dal job `report` (l'API non puo'
importare `connectors/`). L'EUR resta solo il pivot matematico dei tassi BCE.

Regola EUR di partenza (= `valore_riga` con valuta_base='EUR', vedi la classe):

    valore_ccy(nativo, valuta_nativa, eur, data, ccy) =
        eur                      se ccy == EUR  (identita' sul registro, bit per bit)
        nativo                   se valuta_nativa == ccy   (esatto, nessun cambio)
        eur x R(ccy, data)       altrimenti

    R(ccy, d) = fx_rates.rate_to_eur di `ccy` con data <= d piu' recente
                (quotazione BCE: unita' di ccy per 1 EUR); R(EUR, .) = 1.

Scelte:
  * BCE per tutta la conversione di visualizzazione, nessuna eccezione per fonte;
  * fallback al fixing piu' recente <= data (weekend/festivi), come
    `connectors/ecb/convert.lookup_rate`; prima del primo fixing -> None: la riga
    si esclude e si dichiara, MAI 1:1;
  * la serie dei fixing di ogni valuta incontrata si carica UNA volta per
    richiesta, in modo pigro, e si cerca in memoria con una ricerca binaria
    (niente subquery per riga);
  * fixing piu' vecchio di 5 giorni di calendario rispetto al dato -> `stale`
    (copre Pasqua giovedi'->martedi'): un job BCE rotto non deve produrre in
    silenzio un NAV in CHF al cambio di due settimane prima.

Configurazione (da env, non da codice):
  DISPLAY_CCY_DEFAULT   valuta mostrata senza scelta esplicita (fallback: DEFAULT_CCY_FALLBACK, EUR)
  DISPLAY_CCY_ALLOWED   valute ammesse, separate da virgola (fallback: EUR,CHF)
Una valuta non ammessa e' un ERRORE (`ValutaNonAmmessa` -> HTTP 400), mai un
fallback silenzioso.
"""

from __future__ import annotations

import bisect
import os
import re
from datetime import date, timedelta
from typing import Any, Iterable, Mapping, Optional, Sequence

EUR = "EUR"

# Fallback in code: the real configuration lives in the environment.
# Without any, the dashboard shows the ledger currency first (EUR).
DEFAULT_CCY_FALLBACK = "EUR"
ALLOWED_CCY_FALLBACK = ("EUR", "CHF")

# Oltre questa eta' (giorni di calendario tra il dato e il fixing usato) il cambio
# e' dichiarato vecchio: 5 giorni coprono il ponte di Pasqua (gio -> mar).
STALE_GIORNI = 5

_CODICE = re.compile(r"^[A-Z]{3}$")


class ValutaNonAmmessa(ValueError):
    """Valuta richiesta non valida o non nella lista ammessa (-> HTTP 400)."""


def _env(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def valute_ammesse(env: Optional[Mapping[str, str]] = None) -> tuple[str, ...]:
    """Valute selezionabili, da `DISPLAY_CCY_ALLOWED` (fallback EUR,CHF)."""
    grezzo = (_env(env).get("DISPLAY_CCY_ALLOWED") or "").strip()
    if not grezzo:
        return ALLOWED_CCY_FALLBACK
    codici = tuple(
        c.strip().upper() for c in grezzo.split(",") if c.strip()
    )
    return tuple(c for c in codici if _CODICE.match(c)) or ALLOWED_CCY_FALLBACK


def valuta_default(env: Optional[Mapping[str, str]] = None) -> str:
    """Valuta mostrata senza scelta esplicita, da `DISPLAY_CCY_DEFAULT`."""
    grezzo = (_env(env).get("DISPLAY_CCY_DEFAULT") or "").strip().upper()
    return grezzo or DEFAULT_CCY_FALLBACK


def risolvi_ccy(
    richiesta: Optional[str], env: Optional[Mapping[str, str]] = None
) -> str:
    """Valuta effettiva: quella richiesta (validata) oppure il default da env.

    Solleva ValutaNonAmmessa se il codice non e' di 3 lettere o non e' ammesso.
    Il codice validato e' l'UNICO che puo' finire nel testo SQL (vedi da_db).
    """
    ccy = (richiesta or "").strip().upper() or valuta_default(env)
    ammesse = valute_ammesse(env)
    if not _CODICE.match(ccy) or ccy not in ammesse:
        raise ValutaNonAmmessa(
            f"Valuta non ammessa: '{richiesta}'. Valori ammessi: {', '.join(ammesse)}"
        )
    return ccy


def _to_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


class Convertitore:
    """Converte importi del registro nella valuta di visualizzazione `ccy`.

    Ogni importo porta la SUA valuta (`base_currency` di riga, o la
    valuta nativa), e la conversione va da (importo, valuta) a `ccy` con l'EUR come
    puro pivot dei tassi BCE:

        R(X, d) = fx_rates.rate_to_eur di X, fixing piu' recente <= d; R(EUR, .) = 1;
                  None se X non ha fixing <= d (mai 1:1)

        converti(importo, da, d) =
            importo                           se da == ccy
            importo x R(ccy, d)               se da == EUR
            importo / R(da, d)                se ccy == EUR
            importo / R(da, d) x R(ccy, d)    altrimenti (cambio incrociato via EUR)
            None                              se manca uno dei due fixing

        valore_riga(nativo, valuta, base, valuta_base, d) =   -- l'ordine conta
            base                              se valuta_base == ccy e base non NULL
            nativo                            se valuta == ccy e nativo non NULL
            converti(base, valuta_base, d)    se base non NULL
            None                              (riga esclusa e dichiarata dal chiamante)

    Sulle righe a base EUR la regola coincide BIT PER BIT con la regola EUR di partenza
    (`valore`, mantenuto come involucro): in EUR restituisce la base, in CHF il
    nativo se la riga e' in CHF, altrimenti base x R(CHF).

    I fixing si caricano in modo PIGRO, una query per valuta per richiesta (la
    serie di `ccy` subito, le altre alla prima conversione che le usa), e si
    cercano in memoria con una ricerca binaria. Si costruisce con `da_db` oppure,
    nei test, da serie in memoria [(data, rate_to_eur)].
    """

    def __init__(
        self,
        ccy: str,
        fixings: list[tuple[date, float]],
        *,
        conn: Any = None,
        serie: Optional[Mapping[str, list[tuple[date, float]]]] = None,
    ):
        self.ccy = ccy.strip().upper()
        self._conn = conn
        # valuta -> (date ordinate, tassi): cache per richiesta
        self._serie: dict[str, tuple[list[date], list[float]]] = {}
        for valuta, righe in (serie or {}).items():
            self._imposta_serie(valuta, righe)
        if self.ccy != EUR:
            self._imposta_serie(self.ccy, fixings)
        # valute (non EUR) i cui fixing sono serviti a una conversione: entrano in
        # `fx_stale` («uno qualunque dei fixing usati»)
        self.valute_usate: set[str] = set()

    @property
    def is_eur(self) -> bool:
        return self.ccy == EUR

    @classmethod
    def da_db(cls, conn: Any, ccy: str) -> "Convertitore":
        """Convertitore verso `ccy` con caricamento pigro dei fixing da `conn`.

        `ccy` deve essere un codice di 3 lettere maiuscole (validato qui): e'
        inlineato nel SQL per compatibilita' sqlite/psycopg senza branching sul
        placeholder, lo stesso pattern delle costanti interne di api/queries.py.
        Nessuna query per EUR finche' non serve un'altra valuta.
        """
        codice = _valida(ccy)
        if codice == EUR:
            return cls(EUR, [], conn=conn)
        return cls(codice, _carica_fixing(conn, codice), conn=conn)

    # --- serie dei fixing ---------------------------------------------------------

    def _imposta_serie(self, valuta: str, righe: list[tuple[date, float]]) -> None:
        ordinati = sorted(
            ((d, float(r)) for d, r in righe if r is not None and float(r) != 0.0),
            key=lambda x: x[0],
        )
        self._serie[valuta.strip().upper()] = (
            [d for d, _ in ordinati], [r for _, r in ordinati]
        )

    def _serie_di(self, valuta: str) -> tuple[list[date], list[float]]:
        codice = (valuta or "").strip().upper()
        if codice not in self._serie:
            if self._conn is not None and _CODICE.match(codice):
                self._imposta_serie(codice, _carica_fixing(self._conn, codice))
            else:
                # valuta non caricabile (nessuna connessione o codice non valido):
                # nessun fixing -> nessuna conversione, mai 1:1
                self._serie[codice] = ([], [])
        return self._serie[codice]

    def _indice_di(self, valuta: str, d: date) -> Optional[int]:
        date_v, _ = self._serie_di(valuta)
        i = bisect.bisect_right(date_v, d) - 1
        return i if i >= 0 else None

    def tasso(self, valuta: str, d: date) -> Optional[float]:
        """R(valuta, d): unita' di `valuta` per 1 EUR al fixing piu' recente <= d."""
        codice = (valuta or "").strip().upper()
        if codice == EUR:
            return 1.0
        i = self._indice_di(codice, d)
        return None if i is None else self._serie_di(codice)[1][i]

    def fixing_di(self, valuta: str, d: date) -> Optional[date]:
        """Data del fixing di `valuta` usato per d (d per EUR; None se manca)."""
        codice = (valuta or "").strip().upper()
        if codice == EUR:
            return d
        i = self._indice_di(codice, d)
        return None if i is None else self._serie_di(codice)[0][i]

    # --- API compatibile: tasso e fixing della valuta di vista ----------

    def rate(self, d: date) -> Optional[float]:
        """R(ccy, d): unita' di ccy per 1 EUR al fixing piu' recente <= d."""
        return self.tasso(self.ccy, d)

    def fixing_date(self, d: date) -> Optional[date]:
        """Data del fixing di ccy usato per d (None se nessun fixing <= d; d per EUR)."""
        return self.fixing_di(self.ccy, d)

    def stale(self, d: date) -> bool:
        """True se il fixing di ccy usato per d ha piu' di STALE_GIORNI giorni (o manca)."""
        return self._stale_di(self.ccy, d)

    def _stale_di(self, valuta: str, d: date) -> bool:
        if (valuta or "").strip().upper() == EUR:
            return False
        fd = self.fixing_di(valuta, d)
        return fd is None or (d - fd) > timedelta(days=STALE_GIORNI)

    def stato_fixing(self, d: date) -> tuple[bool, Optional[date]]:
        """(fx_stale, data del fixing) per il dato della data d.

        Considera la valuta di vista (se non EUR) e OGNI valuta non EUR usata da
        una conversione di questa richiesta: `fx_stale` e' vero se uno qualunque
        di quei fixing ha piu' di STALE_GIORNI giorni; la data e' il fixing piu'
        vecchio fra loro. Nessuna valuta in gioco (vista EUR su un registro EUR)
        -> (False, None).
        """
        valute = set(self.valute_usate)
        if not self.is_eur:
            valute.add(self.ccy)
        valute.discard(EUR)
        if not valute:
            return False, None
        stale = any(self._stale_di(v, d) for v in valute)
        date_fix = [self.fixing_di(v, d) for v in sorted(valute)]
        noti = [x for x in date_fix if x is not None]
        return stale, (min(noti) if len(noti) == len(date_fix) else None)

    # --- conversione ----------------------------------------------------------------

    def converti(
        self, importo: Optional[float], da: Optional[str], d: date
    ) -> Optional[float]:
        """`importo` espresso in `da` -> valuta di vista, ai fixing della data d."""
        if importo is None:
            return None
        sorgente = (da or "").strip().upper()
        if sorgente == self.ccy:
            return importo
        if sorgente == EUR:
            r = self.tasso(self.ccy, d)
            if r is None:
                return None
            self.valute_usate.add(self.ccy)
            return importo * r
        r_da = self.tasso(sorgente, d)
        if r_da is None:
            return None
        if self.is_eur:
            self.valute_usate.add(sorgente)
            return importo / r_da
        r_ccy = self.tasso(self.ccy, d)
        if r_ccy is None:
            return None
        self.valute_usate.update((sorgente, self.ccy))
        return importo / r_da * r_ccy

    def valore_riga(
        self,
        importo_nativo: Optional[float],
        valuta_nativa: Optional[str],
        importo_base: Optional[float],
        valuta_base: Optional[str],
        d: date,
    ) -> Optional[float]:
        """La regola unica nativo-prima (vedi docstring della classe)."""
        if (
            importo_base is not None
            and (valuta_base or "").strip().upper() == self.ccy
        ):
            return importo_base
        if (
            importo_nativo is not None
            and (valuta_nativa or "").strip().upper() == self.ccy
        ):
            return importo_nativo
        if importo_base is not None:
            return self.converti(importo_base, valuta_base, d)
        return None

    # --- involucri compatibili: registro a base EUR -----------------------

    def da_eur(self, importo_eur: Optional[float], d: date) -> Optional[float]:
        """Importo in EUR nella valuta ccy al fixing della data d."""
        return self.converti(importo_eur, EUR, d)

    def valore(
        self,
        importo_nativo: Optional[float],
        valuta_nativa: Optional[str],
        importo_eur: Optional[float],
        d: date,
    ) -> Optional[float]:
        """Regola EUR di partenza = `valore_riga` con valuta_base='EUR' (involucro).

        Resta finche' tutti i chiamanti non passano la base di riga.
        """
        return self.valore_riga(importo_nativo, valuta_nativa, importo_eur, EUR, d)


# --- serie NAV: una riga per data --------------------------------------

def scegli_serie_nav(righe: Iterable[Sequence[Any]], ccy: str) -> list[Sequence[Any]]:
    """Sceglie ESATTAMENTE una riga di snapshot per data (regola «nativa-prima»).

    `righe`: sequenze con [0] = snapshot_date e [1] = currency_ref (il resto e'
    libero: NAV, breakdown...). Per ogni data, in ordine di preferenza:
      1. la riga con currency_ref == ccy (nativa, usata cosi' com'e');
      2. altrimenti quella in EUR (una conversione sola: l'EUR e' il pivot BCE);
      3. altrimenti la prima in ordine alfabetico di valuta (deterministico).
    Ritorna le righe scelte ordinate per data. Funzione pura: la deduplicazione
    avviene PRIMA di qualunque somma, in un solo punto (niente doppio conteggio).
    """
    vista = (ccy or "").strip().upper()
    per_data: dict[Any, dict[str, Sequence[Any]]] = {}
    for r in righe:
        valuta = (r[1] or "").strip().upper()
        per_data.setdefault(_to_date(r[0]), {})[valuta] = r
    scelte = []
    for d in sorted(per_data):
        candidate = per_data[d]
        if vista in candidate:
            scelte.append(candidate[vista])
        elif EUR in candidate:
            scelte.append(candidate[EUR])
        else:
            scelte.append(candidate[sorted(candidate)[0]])
    return scelte


def carica_serie_nav(
    conn: Any, conv: "Convertitore"
) -> tuple[list[tuple[date, float]], list[str]]:
    """Il caricatore UNICO degli snapshot NAV: ogni lettore passa da qui.

    1. legge TUTTE le righe di `net_worth_snapshots` (una o piu' serie per data);
    2. ne sceglie UNA per data con `scegli_serie_nav` (nativa -> EUR -> alfabetica),
       PRIMA di qualunque somma: nessuna data puo' contare due volte;
    3. scarta il prefisso a NAV 0 (conto aperto ma non finanziato) con la
       stessa logica condivisa dal cancello storico (`analytics.twr`);
    4. converte ogni riga scelta in `conv.ccy` al fixing della sua `snapshot_date`
       (`converti`); una riga senza fixing si esclude, mai 1:1.

    Ritorna (punti, origini): punti = [(data, NAV in ccy)] ordinati per data;
    origini = valuta della riga scelta per ciascun punto (per `nav_segmenti`).
    Sulla serie di oggi (tutta EUR) la vista EUR e' bit per bit quella di prima,
    la vista CHF e' NAV_EUR x R(CHF, data) come prima.
    """
    from analytics.twr import drop_leading_zero_navs

    cur = conn.cursor()
    cur.execute(
        "SELECT snapshot_date, currency_ref, net_worth "
        "FROM net_worth_snapshots ORDER BY snapshot_date"
    )
    righe = [
        (_to_date(r[0]), (r[1] or "").strip().upper(), float(r[2]))
        for r in cur.fetchall()
    ]
    scelte = scegli_serie_nav(righe, conv.ccy)
    finanziate = drop_leading_zero_navs([(r[0], r[2]) for r in scelte])
    scelte = scelte[len(scelte) - len(finanziate):]
    punti: list[tuple[date, float]] = []
    origini: list[str] = []
    for d, valuta, nav in scelte:
        valore = conv.converti(nav, valuta, d)
        if valore is None:
            continue
        punti.append((d, valore))
        origini.append(valuta)
    return punti, origini


def segmenti_nav(
    punti: Sequence[tuple[date, float]],
    origini: Sequence[str],
    ccy: str,
    dal: Optional[date] = None,
    al: Optional[date] = None,
) -> list[dict[str, Any]]:
    """Tratti consecutivi della serie servita con la stessa valuta di origine.

    Chiave additiva `nav_segmenti` delle risposte: dice da dove
    viene ogni tratto — `nativa` = la riga e' gia' nella valuta mostrata, altrimenti
    e' convertita ai fixing BCE. Le cuciture fra tratti sono i giorni in cui il
    rendimento contiene anche lo scarto fra il cambio IBKR e il fixing BCE.
    """
    vista = (ccy or "").strip().upper()
    out: list[dict[str, Any]] = []
    for (d, _v), valuta in zip(punti, origini):
        if (dal is not None and d < dal) or (al is not None and d > al):
            continue
        if out and out[-1]["valuta_origine"] == valuta:
            out[-1]["al"] = d.isoformat()
        else:
            out.append({"dal": d.isoformat(), "al": d.isoformat(),
                        "valuta_origine": valuta, "nativa": valuta == vista})
    return out


def _valida(ccy: Optional[str]) -> str:
    codice = (ccy or "").strip().upper()
    if not _CODICE.match(codice):
        raise ValutaNonAmmessa(f"Codice valuta non valido: '{ccy}'")
    return codice


def _carica_fixing(conn: Any, codice: str) -> list[tuple[date, float]]:
    """Serie BCE di `codice` (gia' validato `^[A-Z]{3}$`): una query, ordinata."""
    codice = _valida(codice)
    cur = conn.cursor()
    cur.execute(
        "SELECT date, rate_to_eur FROM fx_rates "
        f"WHERE currency = '{codice}' ORDER BY date"
    )
    return [
        (_to_date(d), float(r)) for d, r in cur.fetchall()
        if r is not None and float(r) != 0.0
    ]
