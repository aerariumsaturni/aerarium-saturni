"""Data-layer dell'API: funzioni pure che ricevono una connessione DB-API
(psycopg in produzione, sqlite3 nei test) e restituiscono dict Python.

Nessuna dipendenza da FastAPI: le funzioni sono testabili in isolamento con
sqlite in-memory. Tutta la logica di range e le metriche finanziarie vive qui.
SQL usa solo sintassi compatibile Postgres/SQLite (date confrontate come stringhe
ISO AAAA-MM-GG).

Range supportati: 1M, 6M, YTD, 1A, MAX.
"""

from __future__ import annotations

import statistics
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from analytics.bank_movements import (
    B_CASH_DEPOSIT,
    B_INCOME,
    B_INTERNAL,
    B_INVESTED,
    B_SPENDING,
    classify_bank_movement,
    sql_fonti_bancarie,
    topup_owner_names,
)
from analytics.benchmark import rebase_to_100
from analytics.contributions import median_monthly_deposits
from analytics.fire import fi_scenarios, fire_number, fire_progress
from analytics.montecarlo import daily_returns_from_index, run_montecarlo
from analytics.realized import (
    REFUSALS_BEFORE_MONTHLY,
    Position,
    Row,
    decimal,
    group_securities,
    node,
    nothing_held,
    year_complete,
)
from analytics.realized import sales as realized_sales
from analytics.twr import align_flows, drop_leading_zero_navs, twr_index, twr_return
from analytics.valuta import EUR, Convertitore, carica_serie_nav, segmenti_nav
from analytics.xirr import xirr as calc_xirr
from api.language import UserError, portfolio_label, text
from core import clock

# ---------------------------------------------------------------------------
# Costanti
# ---------------------------------------------------------------------------

_RANGE_VALIDI = {"1M", "6M", "YTD", "1A", "MAX"}


# ---------------------------------------------------------------------------
# Utilità interne
# ---------------------------------------------------------------------------

def _cursor(conn: Any):
    """Restituisce un cursore compatibile sia con psycopg sia con sqlite3."""
    return conn.cursor()


def _rows(cur: Any) -> list[tuple]:
    """Recupera tutte le righe come lista di tuple (compatibile DB-API 2.0)."""
    return cur.fetchall()


def _f(x: Any) -> float | None:
    """Converte in float, preservando None (campi DB nullable)."""
    return float(x) if x is not None else None


def _carica_navs(conn: Any, conv: Convertitore | None = None) -> list[tuple[date, float]]:
    """Snapshot NAV nella valuta di `conv` (EUR se None), una riga per data.

    Delega al caricatore UNICO `analytics.valuta.carica_serie_nav`:
    scelta di una serie per data («nativa-prima»), prefisso a NAV 0 scartato
    (conto aperto ma non ancora finanziato: prima del primo
    finanziamento il rendimento non e' definito e un NAV 0 farebbe esplodere
    twr_index), conversione al fixing del giorno. Nessun'altra lettura di
    `net_worth_snapshots` in questo modulo (test di architettura).
    """
    if conv is None:
        conv = Convertitore.da_db(conn, EUR)
    return carica_serie_nav(conn, conv)[0]


def _carica_flussi(conn: Any) -> list[tuple[date, float, str, float, str]]:
    """Flussi di capitale del conto broker (depositi e prelievi), per data, con
    importo e valuta NATIVI accanto a `amount_base` e alla sua `base_currency`.

    Tre filtri, tutti non negoziabili:

    * `a.source = 'ibkr'` — questi flussi vengono sottratti da un NAV che e' **solo
      del broker**. Un `deposit` scritto da un connettore bancario (Alpian) non ha
      contropartita in quel NAV: contarlo gonfierebbe `versato_netto`, eroderebbe
      `guadagno` della stessa cifra e falserebbe TWR/XIRR **senza un solo errore a
      schermo**. Senza questo filtro il difetto e' invisibile finche' l'unico
      connettore che scrive 'deposit' e' IBKR, e diventa silenzioso il giorno dopo.
    * `t.amount_base IS NOT NULL` — la colonna e' NULLABLE (cambio non disponibile
      alla data). Le righe non convertite si **escludono e si dichiarano** (via
      `_valute_flussi_escluse`), mai si assumono in euro; e `float(None)` mandava
      `/api/summary` in 500.
    * la valuta di `amount_base` e' quella DELLA RIGA (`base_currency`):
      si legge sempre insieme all'importo, mai assunta.
    """
    cur = _cursor(conn)
    cur.execute(
        "SELECT t.date, t.amount, t.currency, t.amount_base, t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' "
        "AND t.category IN ('deposit', 'withdrawal') "
        "AND t.amount_base IS NOT NULL "
        "ORDER BY t.date"
    )
    return [
        (_to_date(r[0]), float(r[1]), str(r[2] or ""), float(r[3]), str(r[4] or ""))
        for r in _rows(cur)
    ]


def _flussi_in_valuta(conn: Any, conv: Convertitore) -> list[tuple[date, float]]:
    """I flussi di `_carica_flussi` nella valuta di `conv`, con la regola unica
    (`valore_riga`) alla data REALE del flusso, PRIMA di qualunque allineamento.
    Un flusso non convertibile (nessun fixing) si esclude, mai 1:1."""
    out = []
    for d, amt, valuta, base, valuta_base in _carica_flussi(conn):
        val = conv.valore_riga(amt, valuta, base, valuta_base, d)
        if val is not None:
            out.append((d, val))
    return out


def _carica_transazioni(conn: Any) -> list[tuple[date, float]]:
    """Flussi del broker in EUR (vista EUR della regola unica; stessi filtri
    di `_carica_flussi`). Sul registro a base EUR e' `amount_base` invariato."""
    return _flussi_in_valuta(conn, Convertitore.da_db(conn, EUR))


def _valute_flussi_escluse(conn: Any) -> list[str]:
    """Valute dei flussi broker rimasti senza controvalore in base.

    Escludere in silenzio sarebbe peggio che esplodere: chi guarda un rendimento
    deve sapere che una parte dei flussi non e' entrata nel conto. Funzione
    separata da `_carica_flussi` per non toccarne i chiamanti.
    """
    cur = _cursor(conn)
    cur.execute(
        "SELECT DISTINCT t.currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' "
        "AND t.category IN ('deposit', 'withdrawal') "
        "AND t.amount_base IS NULL"
    )
    return sorted(str(row[0]) for row in _rows(cur) if row[0] is not None)


def _serie_in_valuta(
    conn: Any, ccy: str
) -> tuple[list[tuple[date, float]], list[tuple[date, float]], Convertitore, list[str]]:
    """NAV e flussi del broker nella valuta di visualizzazione.

    * NAV: una riga per data scelta dal caricatore unico (nativa-prima), convertita
      al fixing del giorno dello snapshot;
    * flussi: regola unica alla data REALE del flusso, PRIMA di qualunque
      allineamento: l'ordine obbligatorio e' converti -> allinea -> twr_index
      (l'allineamento lo fanno i chiamanti, invariato).
    Uno snapshot o un flusso senza fixing <= data (prima del 1999) si ESCLUDE: non
    si assume mai 1:1. Sul registro tutto EUR la vista EUR resta bit per bit
    quella di prima del selettore di valuta e la vista CHF e' NAV_EUR x fixing.

    Ritorna (navs, flussi, convertitore, origini) — origini = valuta della riga NAV
    scelta per ciascun punto, per la chiave `nav_segmenti`.
    """
    conv = Convertitore.da_db(conn, ccy)
    navs, origini = carica_serie_nav(conn, conv)
    return navs, _flussi_in_valuta(conn, conv), conv, origini


def _meta_valuta(conv: Convertitore, data_rif: date | None) -> dict[str, Any]:
    """Chiavi di contratto sulla valuta comuni a ogni risposta monetaria.

    `currency`: la valuta di TUTTI gli importi neutri della risposta (il frontend
    prende il simbolo da qui, mai dallo stato del selettore). `fx_stale`: il
    fixing usato per il dato piu' recente ha piu' di 5 giorni (job BCE fermo?);
    `fx_fixing_date`: la data di quel fixing (None in EUR: nessun cambio).
    """
    if data_rif is None:
        return {"currency": conv.ccy, "fx_stale": False, "fx_fixing_date": None}
    # ogni fixing usato conta (vista EUR su righe a base CHF inclusa);
    # sul registro EUR in vista EUR nessuna valuta e' in gioco.
    stale, fd = conv.stato_fixing(data_rif)
    return {
        "currency": conv.ccy,
        "fx_stale": stale,
        "fx_fixing_date": fd.isoformat() if fd else None,
    }


def _unisci_fixing(conv: Convertitore, *altri: Convertitore) -> Convertitore:
    """Riporta su `conv` le valute di cambio usate da altri convertitori della
    stessa richiesta, cosi' `fx_stale` le considera tutte."""
    for altro in altri:
        conv.valute_usate |= altro.valute_usate
    return conv


def _sym(ccy: str) -> str:
    """Simbolo per i testi delle note: "€" in EUR (testi identici a prima)."""
    return "€" if ccy == EUR else ccy


def _allinea_flussi(
    navs: list[tuple[date, float]], tx: list[tuple[date, float]]
) -> dict[date, float]:
    """Aggancia ogni flusso al primo snapshot NAV con data >= alla sua data.

    twr_index cerca i flussi per data ESATTA sugli snapshot NAV: un versamento in
    un giorno senza snapshot (weekend/festivo, o un settlement che il NAV recepisce
    il giorno dopo) verrebbe ignorato e quindi contato come rendimento, gonfiando il
    TWR. Allineandolo al primo giorno-NAV che lo recepisce, il TWR lo neutralizza
    correttamente. I flussi successivi all'ultimo snapshot sono ignorati (non ancora
    riflessi nel NAV). NB: questo riguarda SOLO l'input di twr_index; versato/guadagno
    e XIRR continuano a usare le date reali dei movimenti.

    Delega ad analytics.twr.align_flows (logica condivisa col cancello storico).
    """
    return align_flows(navs, tx)


def inizio_investimenti(conn: Any) -> Optional[date]:
    """Data del primo acquisto di titoli: da qui partono le prestazioni di MAX.

    Un conto aperto e finanziato ma lasciato in contanti non sta «investendo»: misurare
    TWR e benchmark dall'apertura confronta mesi di cassa ferma col mercato. Esclusi i
    cambi valuta (asset CASH / is_fx_conversion). None se non c'e' nessun acquisto:
    MAX resta allora dal primo snapshot.
    """
    # Nessun try/except: una query che fallisce deve fallire in vista, non spegnere la vista MAX.
    # `NOT is_fx_conversion` vale sia su Postgres (BOOLEAN) sia su sqlite (0/1).
    cur = conn.cursor()
    cur.execute(
        "SELECT MIN(trade_date) FROM trades "
        "WHERE COALESCE(asset_category, '') <> 'CASH' AND NOT is_fx_conversion"
    )
    r = cur.fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


def _primo_per_max(conn: Any, primo_snapshot: date) -> date:
    """Inizio di MAX per prestazioni e grafici: il giorno PRIMA del primo acquisto (cosi'
    lo snapshot base e' la cassa appena prima di investire), mai prima del primo snapshot."""
    inizio = inizio_investimenti(conn)
    if inizio is None:
        return primo_snapshot
    return max(primo_snapshot, inizio - timedelta(days=1))


def _calcola_start(range_str: str, t1: date, primo_snapshot: date) -> date:
    """Mappa il range alla data di inizio. Per MAX `primo_snapshot` e' gia' l'inizio
    delle prestazioni (`_primo_per_max`)."""
    if range_str == "1M":
        return t1 - timedelta(days=30)
    if range_str == "6M":
        return t1 - timedelta(days=182)
    if range_str == "YTD":
        return date(t1.year, 1, 1)
    if range_str == "1A":
        return t1 - timedelta(days=365)
    if range_str == "MAX":
        return primo_snapshot
    raise ValueError(f"Range non valido: '{range_str}'. Valori ammessi: {_RANGE_VALIDI}")


def _trova_snapshot_base(
    navs: list[tuple[date, float]], start: date
) -> tuple[date, float]:
    """Restituisce lo snapshot con data <= start più recente.

    Se nessuno snapshot ha data <= start, restituisce il primo snapshot
    (situazione di range più largo dei dati disponibili).
    """
    candidato = navs[0]  # fallback: il primo snapshot
    for snap_date, nav in navs:
        if snap_date <= start:
            candidato = (snap_date, nav)
    return candidato


def _trova_snapshot_vicino(
    navs: list[tuple[date, float]], target: date
) -> tuple[date, float]:
    """Restituisce lo snapshot con data <= target più recente (o il primo se nessuno)."""
    candidato = navs[0]
    for snap_date, nav in navs:
        if snap_date <= target:
            candidato = (snap_date, nav)
    return candidato


# ---------------------------------------------------------------------------
# API pubblica del data-layer
# ---------------------------------------------------------------------------

def get_summary(conn: Any, range_str: str, ccy: str = EUR) -> dict[str, Any]:
    """Calcola le metriche di sintesi per il range richiesto.

    Argomenti:
        conn:      connessione DB-API 2.0 (psycopg o sqlite3).
        range_str: uno tra 1M, 6M, YTD, 1A, MAX.

    Ritorna:
        dict con chiavi: range, nav, versato_netto, guadagno, twr, xirr, delta_30g.

    Solleva:
        ValueError se range_str non è valido o i dati sono insufficienti.
    """
    if range_str not in _RANGE_VALIDI:
        raise ValueError(f"Range non valido: '{range_str}'. Valori ammessi: {_RANGE_VALIDI}")

    # NAV e flussi nella valuta richiesta: con EUR sono le serie di sempre;
    # altrimenti convertiti PRIMA dell'allineamento (converti -> allinea -> twr_index).
    navs, tutte_tx, _conv, origini = _serie_in_valuta(conn, ccy)
    if len(navs) < 2:
        raise UserError(text("error.few_nav"))

    t1, nav_t1 = navs[-1]
    primo_snapshot = _primo_per_max(conn, navs[0][0])

    start = _calcola_start(range_str, t1, primo_snapshot)
    data_base, nav_start = _trova_snapshot_base(navs, start)
    # Soldi (versato, guadagno): su MAX contano TUTTI i flussi, anche quelli gia' dentro il
    # primo snapshot (es. il versamento del giorno di apertura), e la base e' quel NAV meno
    # quei flussi: il guadagno resta NAV_t1 - NAV_0 - flussi successivi, anche con uno
    # storico parziale. Le prestazioni (TWR, XIRR,
    # grafici) partono invece dal primo investimento.
    if range_str == "MAX":
        data_soldi = date.min
        nav_soldi = navs[0][1] - sum(a for d, a in tutte_tx if d <= navs[0][0])
    else:
        data_soldi, nav_soldi = data_base, nav_start

    # Flussi netti per giorno, agganciati agli snapshot NAV (vedi _allinea_flussi):
    # senza allineamento un deposito in un giorno senza NAV verrebbe contato come rendimento.
    flows_totali = _allinea_flussi(navs, tutte_tx)

    # Versato netto nel range (data_base < date <= t1).
    # Si usa data_base (snapshot effettivo) e non start grezzo: quando il range
    # è più largo dei dati (fallback al primo snapshot), start può precedere
    # data_base e includerebbe depositi già incorporati in nav_start, gonfiando
    # artificialmente il guadagno.
    versato_netto = sum(
        amt for tx_date, amt in tutte_tx
        if data_soldi < tx_date <= t1
    )

    guadagno = nav_t1 - nav_soldi - versato_netto

    # TWR: indice su tutta la serie, estratto per il range [data_base, t1]
    indice_twr = twr_index(navs, flows_totali)
    twr_val = twr_return(indice_twr, data_base, t1)

    # XIRR money-weighted del range (stessa coerenza: confine inferiore = data_base)
    cashflows_xirr = (
        [(data_base, -nav_start)]
        + [(d, -a) for d, a in tutte_tx if data_base < d <= t1]
        + [(t1, nav_t1)]
    )
    try:
        xirr_val = calc_xirr(cashflows_xirr)
    except ValueError:
        # Se non c'è nessun flusso nel range, XIRR può non convergere
        xirr_val = float("nan")

    # Delta 30 giorni: differenza rispetto allo snapshot più vicino a t1-30gg
    target_30g = t1 - timedelta(days=30)
    _, nav_30g = _trova_snapshot_vicino(navs, target_30g)
    delta_30g = nav_t1 - nav_30g

    # Onestà: se dei flussi non erano convertibili in euro sono stati esclusi
    # da versato/guadagno/TWR/XIRR, e chi legge il rendimento deve saperlo.
    valute_escluse = _valute_flussi_escluse(conn)
    fx_note = None
    if valute_escluse:
        fx_note = text("fx.summary", currencies=", ".join(valute_escluse))

    return {
        "range": range_str,
        "nav": nav_t1,
        "versato_netto": versato_netto,
        "guadagno": guadagno,
        "twr": twr_val,
        "xirr": xirr_val,
        "delta_30g": delta_30g,
        "fx_incomplete": bool(valute_escluse),
        "fx_note": fx_note,
        # Chiave additiva: da quale serie viene ogni tratto del range
        "nav_segmenti": segmenti_nav(navs, origini, _conv.ccy, data_base, t1),
        **_meta_valuta(_conv, t1),
    }


def get_timeseries(conn: Any, range_str: str, ccy: str = EUR) -> dict[str, Any]:
    """Restituisce la serie temporale NAV e TWR ribasata per il range richiesto.

    Argomenti:
        conn:      connessione DB-API 2.0.
        range_str: uno tra 1M, 6M, YTD, 1A, MAX.

    Ritorna:
        dict con chiavi: range, points (list di {date, value, contributions}),
        twr (list di {date, pct}).
    """
    if range_str not in _RANGE_VALIDI:
        raise ValueError(f"Range non valido: '{range_str}'. Valori ammessi: {_RANGE_VALIDI}")

    navs, tutte_tx, _conv, origini = _serie_in_valuta(conn, ccy)
    if not navs:
        return {"range": range_str, "points": [], "twr": [], "nav_segmenti": [],
                **_meta_valuta(_conv, None)}

    t1 = navs[-1][0]
    primo_snapshot = _primo_per_max(conn, navs[0][0])
    start = _calcola_start(range_str, t1, primo_snapshot)

    flows_totali = _allinea_flussi(navs, tutte_tx)

    # Indice TWR su tutta la serie
    indice_twr = twr_index(navs, flows_totali)
    indice_dict: dict[date, float] = dict(indice_twr)

    # Trova il punto base (snapshot con data <= start più recente)
    data_base, _ = _trova_snapshot_base(navs, start)
    twr_base = indice_dict.get(data_base, 1.0)

    # Seleziona i snapshot nel range (data_base <= snap_date <= t1)
    # Includiamo sempre data_base come primo punto
    punti_range = [
        (snap_date, nav)
        for snap_date, nav in navs
        if snap_date >= data_base
    ]

    # Versato cumulato nel range per ogni punto.
    # Confine inferiore = data_base (non start): coerente con get_summary e con il
    # fatto che nav_base già incorpora eventuali depositi antecedenti a data_base.
    points = []
    for snap_date, nav in punti_range:
        contrib_cumulato = sum(
            amt for tx_date, amt in tutte_tx
            if data_base < tx_date <= snap_date
        )
        points.append({
            "date": snap_date.isoformat(),
            "value": nav,
            "contributions": contrib_cumulato,
        })

    # Serie TWR ribasata: (index_t / index_base - 1) * 100
    twr_series = []
    for snap_date, nav in punti_range:
        idx_val = indice_dict.get(snap_date, twr_base)
        pct = (idx_val / twr_base - 1.0) * 100.0
        twr_series.append({
            "date": snap_date.isoformat(),
            "pct": pct,
        })

    return {
        "range": range_str,
        "points": points,
        "twr": twr_series,
        "nav_segmenti": segmenti_nav(navs, origini, _conv.ccy, data_base, t1),
        **_meta_valuta(_conv, t1),
    }


def get_allocation(conn: Any, ccy: str = EUR) -> dict[str, Any]:
    """Restituisce l'allocazione del portafoglio dall'ultima data di positions.

    Argomenti:
        conn: connessione DB-API 2.0.

    Ritorna:
        dict con chiavi: total, holdings (list di {symbol, sub_category, value_base, pct}).
    """
    conv = Convertitore.da_db(conn, ccy)
    cur = _cursor(conn)

    # Verifica che esistano posizioni
    cur.execute("SELECT MAX(as_of_date) FROM positions")
    row = cur.fetchone()
    if not row or row[0] is None:
        return {"total": 0.0, "holdings": [], **_meta_valuta(conv, None)}
    as_of = _to_date(row[0])

    # Carica tutte le posizioni dell'ultima data tramite subquery.
    # Non si usa un placeholder parametrico (WHERE as_of_date = ?)
    # perché il dialetto differisce tra sqlite3 (?) e psycopg (%s):
    # la subquery è compatibile con entrambi i driver senza alcun parametro.
    # Dettaglio per posizione: oltre al valore attuale, anche i campi per
    # mostrare prezzo di carico, P&L, ecc. (drill-down per singolo titolo).
    # Prezzo di carico (avg_cost) e valore (market_value) sono in valuta NATIVA;
    # value_base e' il valore corrente in EUR. Il P&L per-titolo si calcola in
    # valuta nativa (esatto): il costo in EUR al cambio d'acquisto non e' noto.
    cur.execute(
        "SELECT symbol, sub_category, asset_class, currency, isin, "
        "       quantity, avg_cost, market_value, market_value_base, fx_rate, "
        "       base_currency "
        "FROM positions "
        "WHERE as_of_date = (SELECT MAX(as_of_date) FROM positions) "
        "ORDER BY market_value_base DESC"
    )
    righe = _rows(cur)

    if not righe:
        return {"total": 0.0, "holdings": [], **_meta_valuta(conv, as_of)}

    # Valore di ogni posizione nella valuta richiesta (regola unica, al
    # fixing della data delle posizioni; base di riga se e' gia' in ccy, nativo se
    # la posizione e' in ccy). Base NULL -> 0.0 come sempre. Sul registro a base
    # EUR, in EUR e' market_value_base, cioe' esattamente come prima.
    conv_eur = Convertitore.da_db(conn, EUR)
    valori = [
        (conv.valore_riga(_f(r[7]), r[3], _f(r[8]) or 0.0, r[10], as_of) or 0.0)
        for r in righe
    ]
    # x + 0.0 == x: la somma coincide bit per bit con la vecchia somma dei soli
    # market_value_base non NULL
    totale = sum(valori)

    holdings = []
    for valore, (symbol, sub_category, asset_class, currency, isin,
                 quantity, avg_cost, market_value, value_base, fx_rate,
                 valuta_base) in zip(valori, righe):
        qty = _f(quantity)
        avg = _f(avg_cost)
        mv = _f(market_value)            # valore in valuta nativa
        # valore corrente in EUR (chiave legacy): dalla base di riga
        vb = conv_eur.valore_riga(mv, currency, _f(value_base) or 0.0, valuta_base,
                                  as_of) or 0.0
        fx = _f(fx_rate)

        current_price = (mv / qty) if (mv is not None and qty) else None
        cost_basis = (qty * avg) if (qty is not None and avg is not None) else None
        pnl = (mv - cost_basis) if (mv is not None and cost_basis is not None) else None
        pnl_pct = ((mv / cost_basis - 1.0) * 100.0) if (mv is not None and cost_basis) else None
        multiple = (mv / cost_basis) if (mv is not None and cost_basis) else None
        # quota sul totale NELLA STESSA valuta: col fixing unico del giorno il
        # cambio si semplifica e le percentuali non dipendono dalla valuta
        pct = (valore / totale * 100.0) if totale > 0 else 0.0

        holdings.append({
            "symbol": symbol,
            "sub_category": sub_category,
            "asset_class": asset_class,
            "currency": currency,
            "isin": isin,
            "quantity": qty,
            "avg_cost": avg,             # prezzo medio di carico (nativo)
            "current_price": current_price,  # prezzo attuale (nativo)
            "cost_basis": cost_basis,    # costo totale (nativo)
            "market_value": mv,          # valore attuale (nativo)
            "value_base": vb,            # valore attuale (EUR, registro)
            "value": valore,             # valore attuale nella valuta `currency`
            "fx_rate": fx,
            "pnl": pnl,                  # guadagno/perdita (nativo)
            "pnl_pct": pnl_pct,
            "multiple": multiple,        # moltiplicatore del capitale
            "pct": pct,
        })

    return {
        "total": totale,                 # nella valuta `currency` della risposta
        "holdings": holdings,
        **_meta_valuta(conv, as_of),
    }


# ---------------------------------------------------------------------------
# Liquidità (cash flow bancario EU — conti Enable Banking, NON IBKR)
# ---------------------------------------------------------------------------

# Numero massimo di movimenti recenti restituiti.
_RECENT_LIMIT = 25

# Fonte dei conti bancari da considerare per la liquidità: solo l'aggregatore EU
# (Enable Banking / Revolut). I conti broker IBKR (source='ibkr') sono ESCLUSI:
# le loro "transactions" sono versamenti/prelievi del broker (deposit/withdrawal),
# non cash flow bancario, e finirebbero per gonfiare entrate/uscite (a rule shared with `analytics/bank_movements.py`).
_BANK_SQL_A = sql_fonti_bancarie("a")  # perimetro: analytics.bank_movements.BANK_SOURCES


def _liquidity_start(range_str: str, oggi: date) -> date | None:
    """Mappa il range alla data di inizio della finestra di cash flow.

    A differenza di get_summary, qui non ci sono snapshot NAV: l'ancora è la data
    odierna (i movimenti più recenti). MAX → None (nessun filtro inferiore).
    """
    if range_str == "1M":
        return oggi - timedelta(days=30)
    if range_str == "6M":
        return oggi - timedelta(days=182)
    if range_str == "YTD":
        return date(oggi.year, 1, 1)
    if range_str == "1A":
        return oggi - timedelta(days=365)
    if range_str == "MAX":
        return None
    raise ValueError(f"Range non valido: '{range_str}'. Valori ammessi: {_RANGE_VALIDI}")


def _to_date(value: Any) -> date:
    """Normalizza una data DB (sqlite→str, psycopg→date) in date."""
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def get_liquidity(conn: Any, range_str: str, ccy: str = EUR) -> dict[str, Any]:
    """Liquidità bancaria EU: saldo corrente + cash flow nel range.

    I saldi (total_eur, by_currency) sono uno SNAPSHOT corrente, indipendente dal
    range. Il cash flow, le categorie e i movimenti recenti sono filtrati al range.
    Solo i conti bancari (bank_movements.BANK_SOURCES): i broker IBKR sono esclusi.

    Argomenti:
        conn:      connessione DB-API 2.0 (psycopg o sqlite3).
        range_str: uno tra 1M, 6M, YTD, 1A, MAX.

    Ritorna:
        dict con chiavi: range, total_eur, by_currency, by_bank, cashflow,
        categories, recent, fx_incomplete.

    Solleva:
        ValueError se range_str non è valido.
    """
    if range_str not in _RANGE_VALIDI:
        raise ValueError(f"Range non valido: '{range_str}'. Valori ammessi: {_RANGE_VALIDI}")

    # le chiavi `_eur` restano (sempre in EUR, per compatibilita'); le
    # chiavi neutre (`total`, `balance_value`, `inflow`/`outflow`/`net`,
    # `amount_value`) sono nella valuta `currency`. Stesso perimetro di righe:
    # una riga senza controvalore EUR resta esclusa in ogni vista.
    conv = Convertitore.da_db(conn, ccy)
    # chiavi `_eur`: stessa regola unica in vista EUR (la base di riga
    # puo' non essere EUR); sul registro a base EUR e' la colonna `_base` invariata
    conv_eur = Convertitore.da_db(conn, EUR)
    cur = _cursor(conn)

    # --- Saldi correnti (snapshot, indipendente dal range) -------------------
    # Per ogni conto bancario si prende la riga di balance con as_of_date più
    # recente (in pratica ogni conto EB ha un solo snapshot). Si aggrega per valuta.
    # balance_base è il saldo convertito in EUR (migrazione 003 / connettore ECB).
    # Si seleziona anche a.institution (Revolut / Buddy Bank / ...) per poter
    # ripartire la liquidità bancaria per banca, oltre che per valuta.
    cur.execute(
        "SELECT a.id, a.institution, b.currency, b.balance, b.balance_base, b.as_of_date, "
        "       b.base_currency "
        "FROM balances b "
        "JOIN accounts a ON a.id = b.account_id "
        f"WHERE {_BANK_SQL_A}"
    )
    # Tiene, per conto, solo il saldo con as_of_date massimo (snapshot corrente).
    ultimo_per_conto: dict[Any, tuple[date, str | None, str, float, float | None, str]] = {}
    for acc_id, institution, currency, balance, balance_base, as_of, valuta_base in _rows(cur):
        d = _to_date(as_of)
        prec = ultimo_per_conto.get(acc_id)
        if prec is None or d > prec[0]:
            ultimo_per_conto[acc_id] = (
                d, institution, currency, float(balance), _f(balance_base), valuta_base,
            )

    by_ccy_balance: dict[str, float] = {}
    by_ccy_eur: dict[str, float] = {}
    by_bank_eur: dict[str, float] = {}
    by_ccy_val: dict[str, float] = {}
    by_bank_val: dict[str, float] = {}
    fx_incomplete: set[str] = set()
    data_rif: date | None = None
    for _d, institution, currency, balance, balance_base, valuta_base in ultimo_per_conto.values():
        by_ccy_balance[currency] = by_ccy_balance.get(currency, 0.0) + balance
        val, bal_eur = (
            (conv.valore_riga(balance, currency, balance_base, valuta_base, _d),
             conv_eur.valore_riga(balance, currency, balance_base, valuta_base, _d))
            if balance_base is not None else (None, None)
        )
        if balance_base is None or val is None or bal_eur is None:
            # Saldo non convertito: nessun tasso per quella valuta/data (onestà).
            # Non entra né nel totale EUR né nello split per banca (coerenza).
            fx_incomplete.add(currency)
        else:
            by_ccy_eur[currency] = by_ccy_eur.get(currency, 0.0) + bal_eur
            # Ripartizione per banca: somma il saldo EUR sull'institution del conto.
            banca = institution or "(banca sconosciuta)"
            by_bank_eur[banca] = by_bank_eur.get(banca, 0.0) + bal_eur
            by_ccy_val[currency] = by_ccy_val.get(currency, 0.0) + val
            by_bank_val[banca] = by_bank_val.get(banca, 0.0) + val
            data_rif = _d if data_rif is None else max(data_rif, _d)

    by_currency = sorted(
        (
            {
                "currency": ccy,
                "balance": bal,
                "balance_eur": by_ccy_eur.get(ccy),  # None se non convertibile
                "balance_value": by_ccy_val.get(ccy),  # in `currency`; None come sopra
            }
            for ccy, bal in by_ccy_balance.items()
        ),
        key=lambda r: r["balance_eur"] if r["balance_eur"] is not None else -1.0,
        reverse=True,
    )
    total_eur = sum(by_ccy_eur.values())

    # Split per banca, ordinato per importo EUR decrescente (l'ordine dipende
    # dai dati). Stessa base di total_eur: somma == total_eur.
    by_bank = sorted(
        ({"bank": banca, "balance_eur": eur, "balance_value": by_bank_val[banca]}
         for banca, eur in by_bank_eur.items()),
        key=lambda r: r["balance_eur"],
        reverse=True,
    )

    # --- Movimenti nel range (cash flow, categorie, recenti) -----------------
    oggi = clock.today()
    start = _liquidity_start(range_str, oggi)

    # Tutte le transazioni dei conti bancari, ordinate per data desc.
    # Non si usa un placeholder parametrico per source (compatibilità sqlite/psycopg
    # senza branching sul dialetto): _BANK_SQL_A è una costante interna, non input.
    cur.execute(
        "SELECT t.date, t.amount, t.currency, t.amount_base, "
        "       t.counterparty, t.description, t.category, t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE {_BANK_SQL_A} "
        "ORDER BY t.date DESC, t.id DESC"
    )
    tx_rows = _rows(cur)

    cashflow_mese: dict[str, dict[str, float]] = {}
    categorie: dict[str, float] = {}
    categorie_val: dict[str, float] = {}
    recent: list[dict[str, Any]] = []

    for (tx_date, amount, currency, amount_base, counterparty, description, category,
         valuta_base) in tx_rows:
        d = _to_date(tx_date)
        if start is not None and d < start:
            continue

        amt = float(amount)
        # importo in EUR dalla base DI RIGA: sul registro EUR e' amount_base
        amt_base = (
            conv_eur.valore_riga(amt, currency, _f(amount_base), valuta_base, d)
            if amount_base is not None else None
        )
        direction = "in" if amt >= 0 else "out"

        # Il cash flow e il donut «Dove vanno i soldi» mostrano SOLO il consumo.
        # Fuori restano: i giroconti interni (cambi valuta, money box, auto-top-up,
        # bonifici verso se stesso post-copertura) E gli investimenti (bonifici
        # verso il broker) — questi ultimi non sono spesa ma risparmio investito,
        # coerente con la card Risparmio (stessa regola).
        # Entrambi restano nel feed `recent` perché sono movimenti reali del conto.
        # La data serve alla regola del perimetro (bonifici a se stesso).
        bucket = classify_bank_movement(amt, category, counterparty, description, d)
        fuori_consumo = bucket in (B_INTERNAL, B_INVESTED)

        # Valore nella valuta richiesta (regola unica; None se non convertibile).
        amt_val = (
            conv.valore_riga(amt, currency, _f(amount_base), valuta_base, d)
            if amount_base is not None else None
        )

        # Cash flow mensile: serve amount_base (EUR). Se manca, la riga è esclusa
        # dalle aggregazioni EUR e la valuta finisce in fx_incomplete (onestà).
        if amt_base is None or amt_val is None:
            fx_incomplete.add(currency)
        elif not fuori_consumo:
            data_rif = d if data_rif is None else max(data_rif, d)
            mese = d.strftime("%Y-%m")
            slot = cashflow_mese.setdefault(mese, {
                "inflow_eur": 0.0, "outflow_eur": 0.0, "inflow": 0.0, "outflow": 0.0,
            })
            # il SEGNO si legge sul registro EUR (classificazione invariata)
            if amt_base > 0:
                slot["inflow_eur"] += amt_base
                slot["inflow"] += amt_val
            elif amt_base < 0:
                slot["outflow_eur"] += -amt_base
                slot["outflow"] += -amt_val
                # Categorie: solo le USCITE, raggruppate per category normalizzata.
                cat = category or "(non categorizzato)"
                categorie[cat] = categorie.get(cat, 0.0) + (-amt_base)
                categorie_val[cat] = categorie_val.get(cat, 0.0) + (-amt_val)

        if len(recent) < _RECENT_LIMIT:
            recent.append({
                "date": d.isoformat(),
                "amount": amt,
                "currency": currency,
                "amount_eur": amt_base,  # None se non convertibile
                "amount_value": amt_val,  # in `currency`; None se non convertibile
                "counterparty": counterparty,
                "description": description,
                # category: usata dal frontend per scegliere un'etichetta leggibile
                # quando counterparty/description non bastano (es. TRANSFER interni).
                "category": category,
                "direction": direction,
            })

    cashflow = [
        {
            "month": mese,
            "inflow_eur": v["inflow_eur"],
            "outflow_eur": v["outflow_eur"],
            "net_eur": v["inflow_eur"] - v["outflow_eur"],
            "inflow": v["inflow"],
            "outflow": v["outflow"],
            "net": v["inflow"] - v["outflow"],
        }
        for mese, v in sorted(cashflow_mese.items())
    ]

    categories = sorted(
        ({"category": cat, "amount_eur": amt, "amount_value": categorie_val[cat]}
         for cat, amt in categorie.items()),
        key=lambda r: r["amount_eur"],
        reverse=True,
    )

    return {
        "range": range_str,
        "total_eur": total_eur,
        "total": sum(by_ccy_val.values()),  # nella valuta `currency`
        "by_currency": by_currency,
        "by_bank": by_bank,
        "cashflow": cashflow,
        "categories": categories,
        "recent": recent,
        "fx_incomplete": sorted(fx_incomplete),
        **_meta_valuta(conv, data_rif),
    }


# ---------------------------------------------------------------------------
# Portafoglio vs benchmark
# ---------------------------------------------------------------------------

# Serie benchmark esposte dall'endpoint /api/benchmark, nell'ordine di risposta.
# symbol = chiave dello store (benchmark_prices, com'è scritto dal connettore);
# key    = chiave stabile della serie nell'API.
# NB: presentazione del layer di LETTURA. L'elenco dei simboli da IMPORTARE vive
# in connectors/benchmark/config.py (BENCHMARKS): l'API non può importare il
# package dei connettori (l'immagine Docker api non lo contiene, vedi
# api/Dockerfile), quindi le due liste vanno tenute allineate a mano.
# indici MSCI Net Return con livelli GIA' in EUR (fonte MSCI al posto di
# Yahoo). L'etichetta dice che sono INDICI (lordi di costi), non gli ETF.
_BENCHMARK_SERIES: tuple[dict[str, str], ...] = (
    {"symbol": "MSCI_ACWI_NR_EUR", "key": "MSCI_ACWI_NR_EUR",
     "label": "MSCI ACWI Net Return EUR"},
    {"symbol": "MSCI_USA_NR_EUR", "key": "MSCI_USA_NR_EUR",
     "label": "MSCI USA Net Return EUR"},
)


def _carica_benchmark_eur(
    conn: Any, symbol: str
) -> tuple[list[tuple[date, float]], list[date]]:
    """Carica la serie prezzi di un benchmark CONVERTITA in EUR.

    La conversione avviene qui, al layer di lettura (scelta fissata): in tabella
    il prezzo resta in valuta nativa. Con la fonte MSCI i livelli sono
    già in EUR e la conversione è un no-op; resta come difesa se una serie
    arrivasse in un'altra valuta. Il tasso è quello BCE «più recente <= data»
    (stessa convenzione di connectors/ecb/convert.lookup_rate; la subquery
    correlata la esprime in SQL comune Postgres/SQLite perché l'API non può
    importare il package dei connettori — vedi nota su _BENCHMARK_SERIES).
    EUR non richiede fx_rates (tasso 1.0, come in lookup_rate). Un prezzo non-EUR
    senza alcun tasso <= data NON si converte (non si inventa): la riga è
    esclusa e la sua data è restituita in `missing` per il flag fx_incomplete.

    NB: `symbol` è una costante interna (_BENCHMARK_SERIES), non input utente:
    si inlina nel SQL per compatibilità sqlite/psycopg senza branching sul
    dialetto (stesso pattern di _BANK_SQL_A in get_liquidity).
    """
    cur = _cursor(conn)
    cur.execute(
        "SELECT bp.date, bp.close, bp.currency, "
        "       (SELECT fr.rate_to_eur FROM fx_rates fr "
        "        WHERE fr.currency = bp.currency AND fr.date <= bp.date "
        "        ORDER BY fr.date DESC LIMIT 1) AS rate_to_eur "
        "FROM benchmark_prices bp "
        f"WHERE bp.symbol = '{symbol}' "
        "ORDER BY bp.date"
    )
    series: list[tuple[date, float]] = []
    missing: list[date] = []
    for raw_date, close, currency, rate in _rows(cur):
        d = _to_date(raw_date)
        if (currency or "").strip().upper() == "EUR":
            rate_f = 1.0
        else:
            rate_f = _f(rate)
        if rate_f is None or rate_f == 0.0:
            missing.append(d)
            continue
        series.append((d, float(close) / rate_f))
    return series, missing


def get_benchmark(conn: Any, range_str: str, ccy: str = EUR) -> dict[str, Any]:
    """Curve normalizzate a 100: portafoglio (indice TWR) vs benchmark in EUR.

    Ogni serie è ribasata a 100 sul SUO primo punto disponibile >= inizio range
    (analytics/benchmark.rebase_to_100) e troncata all'ultimo snapshot NAV, così
    le curve si confrontano sulla stessa finestra. La curva portafoglio è
    l'INDICE TWR esistente (stessa fonte di verità del grafico TWR).

    Argomenti:
        conn:      connessione DB-API 2.0 (psycopg o sqlite3).
        range_str: uno tra 1M, 6M, YTD, 1A, MAX.

    Ritorna:
        dict con chiavi: range, series (list di {key, label, points}),
        fx_incomplete (True se un prezzo nel range non era convertibile in EUR).

    Solleva:
        ValueError se range_str non è valido.
    """
    if range_str not in _RANGE_VALIDI:
        raise ValueError(f"Range non valido: '{range_str}'. Valori ammessi: {_RANGE_VALIDI}")

    navs, tutte_tx, conv, origini = _serie_in_valuta(conn, ccy)
    if not navs:
        # Senza NAV non esiste né la curva portafoglio né la finestra di
        # confronto: risposta vuota e onesta (come get_timeseries).
        return {"range": range_str, "series": [], "fx_incomplete": False,
                "nav_segmenti": [], **_meta_valuta(conv, None)}

    t1 = navs[-1][0]
    primo_snapshot = _primo_per_max(conn, navs[0][0])
    start = _calcola_start(range_str, t1, primo_snapshot)

    # Portafoglio = indice TWR (flussi allineati come in get_timeseries), nella
    # valuta richiesta: in CHF include l'effetto cambio, come il benchmark sotto.
    flows_totali = _allinea_flussi(navs, tutte_tx)
    indice_twr = twr_index(navs, flows_totali)

    def _fmt(points: list[tuple[date, float]]) -> list[dict[str, Any]]:
        return [{"date": d.isoformat(), "value": v} for d, v in points]

    series: list[dict[str, Any]] = [{
        "key": "portfolio",
        "label": portfolio_label(),
        "points": _fmt(rebase_to_100(indice_twr, start, end=t1)),
    }]

    fx_incomplete = False
    for spec in _BENCHMARK_SERIES:
        eur_series, missing = _carica_benchmark_eur(conn, spec["symbol"])
        label = spec["label"]
        if not conv.is_eur:
            # Livello EUR x R(ccy, data): lo stesso effetto cambio del portafoglio,
            # cosi' le due curve restano confrontabili. L'etichetta lo dichiara.
            convertita = []
            for d, v in eur_series:
                val = conv.da_eur(v, d)
                if val is None:
                    missing.append(d)
                else:
                    convertita.append((d, val))
            eur_series = convertita
            label = f"{label} in {conv.ccy}"
        # Onestà (come get_liquidity): il flag scatta solo per buchi DENTRO
        # la finestra mostrata, non per date fuori range.
        if any(start <= d <= t1 for d in missing):
            fx_incomplete = True
        series.append({
            "key": spec["key"],
            "label": label,
            "points": _fmt(rebase_to_100(eur_series, start, end=t1)),
        })

    return {"range": range_str, "series": series, "fx_incomplete": fx_incomplete,
            "nav_segmenti": segmenti_nav(navs, origini, conv.ccy, start, t1),
            **_meta_valuta(conv, t1)}


# ---------------------------------------------------------------------------
# Saving rate e cash flow
# ---------------------------------------------------------------------------
#
# Perimetro: SOLO conti bancari (_BANK_SQL_A: Enable Banking + Alpian); IBKR è fuori dal
# perimetro del consumo. La classificazione fine avviene in Python
# (meglio Python che rompere la testabilità del dialetto SQL comune).
#
# Le REGOLE di classificazione vivono nel modulo CONDIVISO
# analytics/bank_movements.py (unificate: prima erano
# duplicate qui e in analytics/monthly_report.py, ed erano già divergenti).
# Qui restano solo gli ALIAS retro-compatibili sui nomi storici.

# Alias retro-compatibili (i test e il codice esistente importano questi nomi
# da api.queries; la fonte di verità è analytics.bank_movements).
_classify_bank_movement = classify_bank_movement
_B_INTERNAL = B_INTERNAL
_B_INVESTED = B_INVESTED
_B_CASH_DEPOSIT = B_CASH_DEPOSIT
_B_INCOME = B_INCOME
_B_SPENDING = B_SPENDING
_topup_owner_names = topup_owner_names


def _fine_mese(ym: str) -> date:
    """Ultimo giorno del mese 'AAAA-MM' (per il filtro di range sui mesi)."""
    y, m = int(ym[:4]), int(ym[5:7])
    if m == 12:
        return date(y, 12, 31)
    return date(y, m + 1, 1) - timedelta(days=1)


def get_savings(conn: Any, range_str: str, ccy: str = EUR) -> dict[str, Any]:
    """Saving rate e burn rate mensili dai movimenti bancari EB.

    Un mese entra nella risposta se interseca la finestra del range (stessa
    ancora di get_liquidity: oggi), ma i suoi aggregati sono calcolati su TUTTO
    il mese (un saving rate su un mese tagliato a metà non significa nulla).
    Il mese corrente è incluso e marcato partial=True. burn_rate è calcolato
    su tutto lo storico (ultimi 3 mesi PIENI), indipendente dal range.

    Argomenti:
        conn:      connessione DB-API 2.0 (psycopg o sqlite3).
        range_str: uno tra 1M, 6M, YTD, 1A, MAX.

    Ritorna:
        dict con chiavi: range, months (list di {month, income, spending,
        invested, cash_deposits, saving_rate, partial}), burn_rate,
        avg_saving_rate, rules_notes.

    Solleva:
        ValueError se range_str non è valido.
    """
    if range_str not in _RANGE_VALIDI:
        raise ValueError(f"Range non valido: '{range_str}'. Valori ammessi: {_RANGE_VALIDI}")

    # la CLASSIFICAZIONE si fa sul registro EUR (invariata); gli importi
    # aggregati sono nella valuta `currency` (regola unica, nativo se gia' in ccy).
    conv = Convertitore.da_db(conn, ccy)
    sym = _sym(conv.ccy)
    cur = _cursor(conn)
    cur.execute(
        "SELECT t.date, t.amount_base, t.currency, "
        "       t.category, t.counterparty, t.description, t.amount, t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE {_BANK_SQL_A} "
        "ORDER BY t.date"
    )

    # Aggregati per mese, su TUTTO lo storico (il filtro di range arriva dopo).
    per_mese: dict[str, dict[str, float]] = {}
    # Conteggi per le rules_notes (trasparenza), per mese: così le note
    # riflettono la finestra effettivamente mostrata.
    conta: dict[str, dict[str, float]] = {}
    fx_mancanti: set[str] = set()
    data_rif: date | None = None

    conv_eur = Convertitore.da_db(conn, EUR)
    for (raw_date, amount_base, currency, category, counterparty, description,
         amount, valuta_base) in _rows(cur):
        d = _to_date(raw_date)
        base = _f(amount_base)
        # EUR dalla base DI RIGA: sul registro EUR e' amount_base invariato
        amt_eur = (conv_eur.valore_riga(_f(amount), currency, base, valuta_base, d)
                   if base is not None else None)
        amt = (conv.valore_riga(_f(amount), currency, base, valuta_base, d)
               if base is not None else None)
        if amt_eur is None or amt is None:
            # Senza equivalente EUR il movimento non è aggregabile: escluso e
            # dichiarato (onestà, stesso criterio di get_liquidity).
            fx_mancanti.add(currency)
            continue
        data_rif = d if data_rif is None else max(data_rif, d)
        ym = d.strftime("%Y-%m")
        # La data attiva la regola del perimetro sui bonifici verso se stesso
        # internal solo dentro la copertura congiunta.
        bucket = classify_bank_movement(amt_eur, category, counterparty, description, d)

        slot = per_mese.setdefault(ym, {
            "income": 0.0, "spending": 0.0, "invested": 0.0, "cash_deposits": 0.0,
        })
        cnt = conta.setdefault(ym, {
            "int_n": 0, "int_in": 0.0, "int_out": 0.0,
            "inv_n": 0, "cash_n": 0,
        })
        if bucket == _B_INTERNAL:
            cnt["int_n"] += 1
            if amt > 0:
                cnt["int_in"] += amt
            else:
                cnt["int_out"] += -amt
        elif bucket == _B_INVESTED:
            # Segno: un bonifico VERSO il broker (amt<0) aumenta l'investito.
            slot["invested"] += -amt
            cnt["inv_n"] += 1
        elif bucket == _B_CASH_DEPOSIT:
            slot["income"] += amt
            slot["cash_deposits"] += amt
            cnt["cash_n"] += 1
        elif bucket == _B_INCOME:
            slot["income"] += amt
        else:  # _B_SPENDING
            slot["spending"] += -amt

    oggi = clock.today()
    start = _liquidity_start(range_str, oggi)
    mese_corrente = oggi.strftime("%Y-%m")

    # --- Mesi nel range (aggregati sempre sull'intero mese) -------------------
    months: list[dict[str, Any]] = []
    for ym in sorted(per_mese):
        if start is not None and _fine_mese(ym) < start:
            continue
        v = per_mese[ym]
        saving_rate = (
            (v["income"] - v["spending"]) / v["income"] if v["income"] > 0 else None
        )
        months.append({
            "month": ym,
            "income": v["income"],
            "spending": v["spending"],
            "invested": v["invested"],
            "cash_deposits": v["cash_deposits"],
            "saving_rate": saving_rate,
            "partial": ym == mese_corrente,
        })

    # --- Burn rate: media spese di consumo degli ultimi 3 mesi PIENI ----------
    # Calendario ancorato a oggi, su tutto lo storico (non sul range). Media
    # solo sui mesi che hanno almeno un movimento bancario: se la copertura
    # dati è più corta, non si diluisce con zeri inventati.
    ultimi_3 = []
    for k in (1, 2, 3):
        mm = oggi.month - k
        yy = oggi.year
        while mm < 1:
            mm += 12
            yy -= 1
        ultimi_3.append(f"{yy:04d}-{mm:02d}")
    con_dati = [ym for ym in ultimi_3 if ym in per_mese]
    burn_rate = (
        sum(per_mese[ym]["spending"] for ym in con_dati) / len(con_dati)
        if con_dati else None
    )

    # --- Saving rate medio del range: aggregato sui mesi PIENI mostrati -------
    # (ΣI - ΣS) / ΣI e non la media dei rate mensili: i mesi pesano per le loro
    # entrate reali, e un mese senza entrate non produce un rate fantasma.
    pieni = [m for m in months if not m["partial"]]
    tot_income = sum(m["income"] for m in pieni)
    tot_spending = sum(m["spending"] for m in pieni)
    avg_saving_rate = (
        (tot_income - tot_spending) / tot_income if tot_income > 0 else None
    )

    # --- Note di trasparenza: esclusioni applicate nella finestra --------
    ym_mostrati = {m["month"] for m in months}
    int_n = sum(int(conta[ym]["int_n"]) for ym in ym_mostrati if ym in conta)
    int_in = sum(conta[ym]["int_in"] for ym in ym_mostrati if ym in conta)
    int_out = sum(conta[ym]["int_out"] for ym in ym_mostrati if ym in conta)
    inv_n = sum(int(conta[ym]["inv_n"]) for ym in ym_mostrati if ym in conta)
    inv_tot = sum(per_mese[ym]["invested"] for ym in ym_mostrati if ym in per_mese)
    cash_n = sum(int(conta[ym]["cash_n"]) for ym in ym_mostrati if ym in conta)
    cash_tot = sum(per_mese[ym]["cash_deposits"] for ym in ym_mostrati if ym in per_mese)

    rules_notes: list[str] = []
    if int_n:
        rules_notes.append(text("savings.rule_internal", count=int_n, inflow=f"{int_in:.2f}",
                                outflow=f"{int_out:.2f}", sym=sym))
    if inv_n:
        rules_notes.append(text("savings.rule_invested", count=inv_n, total=f"{inv_tot:.2f}", sym=sym))
    if cash_n:
        rules_notes.append(text("savings.rule_cash", count=cash_n, total=f"{cash_tot:.2f}", sym=sym))
    if fx_mancanti:
        rules_notes.append(text("savings.rule_fx", currencies=", ".join(sorted(fx_mancanti))))

    return {
        "range": range_str,
        "months": months,
        "burn_rate": burn_rate,
        "avg_saving_rate": avg_saving_rate,
        "rules_notes": rules_notes,
        **_meta_valuta(conv, data_rif),
    }


# ---------------------------------------------------------------------------
# FIRE progress e data di indipendenza finanziaria
# ---------------------------------------------------------------------------
#
# La matematica vive in analytics/fire.py (funzioni pure, testate con casi
# noti). Qui si calcolano SOLO i default dai dati, riusando le funzioni
# esistenti (niente logica duplicata):
#   - spese_annue        = MEDIANA delle spese di consumo degli ultimi 12 mesi
#                          pieni (get_savings) x 12 — robusta alle una-tantum;
#                          distinta dal burn_rate 3-mesi della card Risparmio;
#   - patrimonio         = ultimo NAV IBKR (_carica_navs) + liquidita' bancaria
#                          corrente (get_liquidity, stesso perimetro dell'Hero);
#   - contributo_mensile = MEDIANA dei totali mensili dei DEPOSITI IBKR su
#                          tutta la storia (helper CONDIVISO
#                          con get_montecarlo: _contributo_mensile_default);
#                          fallback al metodo storico FIRE (media invested).
# La card e' una FOTOGRAFIA: nessun parametro range.

# Mesi pieni considerati per la media del contributo investito (SOLO fallback).
_FIRE_MESI_CONTRIBUTO = 6


def _carica_depositi_ibkr(
    conn: Any, conv: Convertitore | None = None
) -> list[tuple[date, float]]:
    """Depositi sul conto IBKR (SOLO category='deposit': i prelievi sono fuori).

    Importi su amount_base (EUR); righe senza controvalore EUR escluse
    (cambio mancante alla data: onestà, stesso criterio di get_dividends).
    Con `conv` non-EUR ogni deposito e' nella valuta richiesta alla sua
    data (nativo se gia' in quella valuta: 5.000 CHF restano 5.000 CHF).
    """
    cur = _cursor(conn)
    # Costante interna nel testo SQL (non input utente): stessa scelta di
    # get_dividends per compatibilità sqlite/psycopg senza branching.
    cur.execute(
        "SELECT t.date, t.amount_base, t.amount, t.currency, t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' "
        "AND t.category = 'deposit' "
        "AND t.amount_base IS NOT NULL "
        "ORDER BY t.date"
    )
    if conv is None:
        conv = Convertitore.da_db(conn, EUR)
    out = []
    for r in _rows(cur):
        d = _to_date(r[0])
        v = conv.valore_riga(_f(r[2]), r[3], float(r[1]), r[4], d)
        if v is not None:
            out.append((d, v))
    return out


def _contributo_mensile_default(
    conn: Any, savings: dict[str, Any], oggi: date,
    conv: Convertitore | None = None,
) -> tuple[float, str]:
    """Default del contributo mensile, CONDIVISO da get_fire e get_montecarlo
    (unifica il default che FIRE e Monte Carlo avevano duplicato).

    Primario: MEDIANA dei totali mensili dei DEPOSITI sul
    conto IBKR su tutta la storia — mesi solari dal mese del primo deposito
    all'ultimo mese concluso, INCLUSI i mesi a zero. Lato broker, non lato
    banca: conta ciò che arriva davvero sul conto titoli; la mediana assorbe
    gli outlier (versamenti una tantum) e i mesi con extra.

    Fallback (nessun deposito in mesi conclusi, o mediana <= 0): media
    dell'`invested` mensile di get_savings sugli ultimi 6 mesi PIENI
    (metodo storico FIRE, lato banca; senza dati -> 0).

    Ritorna (contributo, nota assumption in italiano).
    """
    sym = _sym(conv.ccy) if conv is not None else "€"
    stats = median_monthly_deposits(_carica_depositi_ibkr(conn, conv), oggi)
    if stats is not None and stats.median > 0.0:
        return stats.median, text(
            "contribution.median", amount=f"{stats.median:.2f}", sym=sym, months=stats.months,
            first=stats.first_month, last=stats.last_month)

    # Fallback storico: media dei bonifici riconosciuti lato banca.
    ultimi: list[str] = []
    for k in range(1, _FIRE_MESI_CONTRIBUTO + 1):
        mm = oggi.month - k
        yy = oggi.year
        while mm < 1:
            mm += 12
            yy -= 1
        ultimi.append(f"{yy:04d}-{mm:02d}")
    con_dati = [m for m in savings["months"] if m["month"] in ultimi]
    if not con_dati:
        return 0.0, text("contribution.none", sym=sym)
    contributo = sum(m["invested"] for m in con_dati) / len(con_dati)
    return contributo, text("contribution.average", amount=f"{contributo:.2f}", sym=sym,
                            months=len(con_dati))


def _spese_mesi_pieni(savings: dict[str, Any]) -> list[float]:
    """Spese di consumo degli ultimi 12 mesi PIENI, solo i mesi che ne hanno: la base delle
    spese annue di default (vuota = niente da stimare)."""
    pieni = sorted((m for m in savings["months"] if not m["partial"]), key=lambda m: m["month"])
    return [m["spending"] for m in pieni[-12:] if m["spending"] > 0.0]


def get_ready(conn: Any, ccy: str = EUR) -> dict[str, Any]:
    """What this install has data for, so that a page can say what is missing before it asks
    for a figure that cannot exist yet.

    bank: at least one bank account; spending: a full month with spending (the default of the
    FIRE card); nav_days: days with a net asset value of the broker account (returns and the
    Monte Carlo need two)."""
    cur = _cursor(conn)
    cur.execute(f"SELECT 1 FROM accounts a WHERE {_BANK_SQL_A} LIMIT 1")
    bank = cur.fetchone() is not None
    return {
        "bank": bank,
        "spending": bank and bool(_spese_mesi_pieni(get_savings(conn, "MAX", ccy=ccy))),
        "nav_days": len(_serie_in_valuta(conn, ccy)[0]),
    }


def get_fire(
    conn: Any,
    spese_annue: float | None = None,
    multiplo: float = 25.0,
    contributo_mensile: float | None = None,
    ccy: str = EUR,
) -> dict[str, Any]:
    """FIRE progress e data FI stimata con scenari deterministici.

    Argomenti:
        conn:               connessione DB-API 2.0 (psycopg o sqlite3).
        spese_annue:        override delle spese annue (EUR reali, > 0);
                            None = mediana delle spese di consumo degli ultimi
                            12 mesi pieni x 12 (robusta alle una-tantum).
        multiplo:           multiplo FIRE (> 0), default 25 (SWR 4%).
        contributo_mensile: override del versamento mensile (EUR reali, >= 0);
                            None = mediana dei totali mensili dei depositi
                            IBKR su tutta la storia (fallback: media
                            dell'investito degli ultimi 6 mesi pieni).

    Ritorna:
        dict con chiavi: fire_number, patrimonio, progress, spese_annue,
        contributo_mensile, multiplo, scenarios, assumptions.

    Solleva:
        ValueError su parametri fuori dominio o se le spese annue non sono
        determinabili dai dati (nessun movimento bancario) e manca l'override.
    """
    # --- Validazione input (la route la mappa su HTTP 422) -------------------
    if multiplo <= 0.0:
        raise ValueError(f"multiplo deve essere > 0 (ricevuto: {multiplo})")
    if spese_annue is not None and spese_annue <= 0.0:
        raise ValueError(f"spese_annue deve essere > 0 (ricevuto: {spese_annue})")
    if contributo_mensile is not None and contributo_mensile < 0.0:
        raise ValueError(
            f"contributo_mensile deve essere >= 0 (ricevuto: {contributo_mensile})"
        )

    assumptions: list[str] = []
    # tutto nella valuta `ccy` (spese, patrimonio, contributo; gli
    # override arrivano dall'utente nella valuta che sta guardando).
    conv = Convertitore.da_db(conn, ccy)
    sym = _sym(conv.ccy)

    # --- Aggregati bancari saving rate (burn rate + investito mensile) --------------
    savings = get_savings(conn, "MAX", ccy=ccy)

    # --- Spese annue: override oppure burn_rate x 12 --------------------------
    if spese_annue is None:
        # Spese annue default = MEDIANA delle spese di consumo degli ultimi 12
        # mesi pieni. La mediana, non la media, assorbe
        # le una-tantum (una conferenza, un viaggio) che su una finestra corta
        # gonfierebbero il numero FIRE di decine di migliaia di euro; ~1 anno di
        # storico copre anche la stagionalità. NB: distinto dal burn_rate della
        # card Risparmio (media 3 mesi), che vuole invece il segnale recente.
        spese_mesi = _spese_mesi_pieni(savings)
        if not spese_mesi:
            raise UserError(text("error.no_spending"))
        mediana_mensile = statistics.median(spese_mesi)
        spese_annue = mediana_mensile * 12.0
        assumptions.append(text("fire.spend_median", months=len(spese_mesi),
                                median=f"{mediana_mensile:.2f}", sym=sym))
    else:
        assumptions.append(text("fire.spend_manual", amount=f"{spese_annue:.2f}", sym=sym))

    # --- Patrimonio: ultimo NAV IBKR + liquidita' bancaria corrente ----------
    navs, _tx, conv_nav, origini = _serie_in_valuta(conn, ccy)
    if navs:
        nav_date, nav_eur = navs[-1]
    else:
        nav_date, nav_eur = None, 0.0
    liq = get_liquidity(conn, "1M", ccy=ccy)  # snapshot, il range non conta
    liq_eur = liq["total_eur"] if conv.is_eur else liq["total"]
    patrimonio = nav_eur + liq_eur
    assumptions.append(text(
        "fire.net_worth", nav=f"{nav_eur:.2f}", sym=sym, liquidity=f"{liq_eur:.2f}",
        when=(text("fire.net_worth_at", date=nav_date.isoformat()) if nav_date
              else text("fire.net_worth_no_snapshot"))))

    # --- Contributo mensile: mediana depositi IBKR (helper condiviso) --------
    if contributo_mensile is None:
        contributo_mensile, nota = _contributo_mensile_default(
            conn, savings, clock.today(), conv
        )
        assumptions.append(nota)
    else:
        assumptions.append(text("fire.contribution_manual", amount=f"{contributo_mensile:.2f}",
                                sym=sym))

    # --- Calcolo puro (analytics/fire.py) -------------------------------------
    fire_num = fire_number(spese_annue, multiplo)
    progress = fire_progress(patrimonio, fire_num)
    scenarios = fi_scenarios(patrimonio, fire_num, contributo_mensile, clock.today())

    assumptions.extend([
        text("fire.number", multiple=f"{multiplo:g}", rate=f"{100.0 / multiplo:.1f}"),
        text("fire.real_terms"),
        text("fire.projection"),
        text("fire.scenarios"),
    ])

    return {
        "fire_number": fire_num,
        "patrimonio": patrimonio,
        "progress": progress,
        "spese_annue": spese_annue,
        "contributo_mensile": contributo_mensile,
        "multiplo": multiplo,
        "scenarios": scenarios,
        "assumptions": assumptions,
        # il patrimonio usa solo l'ultimo NAV: il suo tratto
        "nav_segmenti": segmenti_nav(navs, origini, conv.ccy, nav_date, nav_date),
        **_meta_valuta(_unisci_fixing(conv, conv_nav), nav_date),
    }


# ---------------------------------------------------------------------------
# Simulazioni Monte Carlo del patrimonio
# ---------------------------------------------------------------------------
#
# La matematica vive in analytics/montecarlo.py (NumPy, funzioni pure, testate
# con casi degeneri). Qui SOLO il collegamento ai dati:
#   - rendimenti giornalieri = dall'INDICE TWR validato, stessa
#     costruzione di get_summary/get_timeseries (una sola verità) — dallo
#     storico si prende la FORMA (volatilità, code); il drift è DICHIARATO
#     via ri-centraggio in log-spazio, default 5% reale = scenario
#     «base» della card FIRE, override via param;
#   - W(0)                   = ultimo NAV IBKR + liquidità bancaria corrente
#                              (stesso perimetro di FIRE/Hero);
#   - contributo_mensile     = stesso default di FIRE (mediana dei depositi
#                              IBKR, helper condiviso); override via param;
#   - fire_number            = burn_rate × 12 × 25 (stesso default di FIRE);
#                              se il burn rate non esiste il campo è None e
#                              prob_fire resta vuota (degrado onesto, NON 422:
#                              la simulazione del patrimonio resta valida).
# Il calcolo è ON-DEMAND nell'endpoint: elapsed_ms nella risposta è
# l'evidenza misurata che i tempi lo giustificano.

# Cap delle traiettorie accettate dall'endpoint (scelta fissata).
_MC_TRAIETTORIE_MAX = 50_000
_MC_TRAIETTORIE_DEFAULT = 10_000
# Multiplo FIRE del default di fire_number (stesso default di FIRE: SWR 4%).
_MC_MULTIPLO_FIRE = 25.0
# Rendimento atteso REALE annuo (media GEOMETRICA) del ri-centraggio:
# default 5% = scenario «base» della card FIRE (SCENARI_DEFAULT in
# analytics/fire.py, ancora di coerenza FIRE↔MC). Costante DICHIARATA:
# MAI stimata dallo storico interno (Merton 1980: il rendimento atteso
# non si ricava da un campione cosi' corto).
_MC_RENDIMENTO_ATTESO_DEFAULT = 0.05
# Limiti di sanità dell'override (stessi del query param dell'endpoint).
_MC_RENDIMENTO_ATTESO_MIN = -0.5
_MC_RENDIMENTO_ATTESO_MAX = 0.5


def get_montecarlo(
    conn: Any,
    contributo_mensile: float | None = None,
    traiettorie: int = _MC_TRAIETTORIE_DEFAULT,
    rendimento_atteso: float | None = None,
    ccy: str = EUR,
) -> dict[str, Any]:
    """Simulazione Monte Carlo del patrimonio: percentili, orizzonti, prob. FIRE.

    Bootstrap i.i.d. dei rendimenti GIORNALIERI dell'indice TWR,
    ri-centrati in log-spazio sul rendimento atteso DICHIARATO (default 5% reale = scenario «base» FIRE — la dispersione viene dalla
    volatilità empirica, la posizione dal target). Passo mensile = prodotto
    di 21 rendimenti ricampionati, contributo a fine mese, seed FISSO
    (riproducibile tra reload — stabilità UI, non rigore statistico).
    Metodo e limiti in analytics/montecarlo.py.

    Argomenti:
        conn:               connessione DB-API 2.0 (psycopg o sqlite3).
        contributo_mensile: override del versamento mensile (EUR, >= 0);
                            None = stesso default di FIRE (mediana dei
                            depositi IBKR, helper condiviso).
        traiettorie:        numero di traiettorie (1..50.000), default 10.000.
        rendimento_atteso:  override del rendimento atteso REALE annuo
                            (media geometrica, in [-0.5, 0.5]);
                            None = default (0.05).

    Ritorna:
        dict con chiavi: percentili {p10,p50,p90: [{anno, valore}]×20},
        orizzonti [{anni, p10, p50, p90}], prob_fire [{anni, probabilita}],
        fire_number (None se non stimabile), patrimonio, contributo_mensile,
        traiettorie, rendimento_atteso_reale (il target usato),
        assumptions, elapsed_ms.

    Solleva:
        ValueError su parametri fuori dominio o storia NAV insufficiente
        (< 2 snapshot: nessun rendimento da campionare).
    """
    t0 = time.perf_counter()

    # --- Validazione input (la route la mappa su HTTP 422) -------------------
    if traiettorie < 1 or traiettorie > _MC_TRAIETTORIE_MAX:
        raise ValueError(
            f"traiettorie deve essere tra 1 e {_MC_TRAIETTORIE_MAX} "
            f"(ricevuto: {traiettorie})"
        )
    if contributo_mensile is not None and contributo_mensile < 0.0:
        raise ValueError(
            f"contributo_mensile deve essere >= 0 (ricevuto: {contributo_mensile})"
        )
    if rendimento_atteso is not None and not (
        _MC_RENDIMENTO_ATTESO_MIN <= rendimento_atteso <= _MC_RENDIMENTO_ATTESO_MAX
    ):
        raise ValueError(
            f"rendimento_atteso deve essere tra {_MC_RENDIMENTO_ATTESO_MIN} e "
            f"{_MC_RENDIMENTO_ATTESO_MAX} (ricevuto: {rendimento_atteso})"
        )
    if rendimento_atteso is None:
        rendimento_atteso = _MC_RENDIMENTO_ATTESO_DEFAULT

    # --- Rendimenti: dall'indice TWR validato (stessa costruzione di summary) --
    # in vista non-EUR l'indice e' quello nella valuta richiesta (include
    # la volatilita' del cambio); il drift DICHIARATO resta lo stesso.
    conv = Convertitore.da_db(conn, ccy)
    sym = _sym(conv.ccy)
    navs, tutte_tx, _c, origini = _serie_in_valuta(conn, ccy)
    if len(navs) < 2:
        raise UserError(text("error.few_nav"))
    flows_totali = _allinea_flussi(navs, tutte_tx)
    indice_twr = twr_index(navs, flows_totali)
    rendimenti = daily_returns_from_index(indice_twr)
    primo_giorno, ultimo_giorno = navs[0][0], navs[-1][0]

    assumptions: list[str] = [
        # ASSUNZIONE: bootstrap i.i.d. dell'empirico, nessuna normalità.
        text("mc.bootstrap", count=len(rendimenti), first=primo_giorno.isoformat(),
             last=ultimo_giorno.isoformat()),
        # Drift DICHIARATO: posizione dal target, forma dallo storico.
        text("mc.drift", rate=f"{rendimento_atteso * 100.0:.1f}"),
        text("mc.real_values", unit="euro" if sym == "€" else sym),
        text("mc.shape"),
        text("mc.limit", first=primo_giorno.isoformat()),
        text("mc.step"),
        text("mc.seed"),
    ]

    # --- W(0): stesso perimetro di FIRE/Hero (NAV IBKR + liquidità bancaria) --
    nav_date, nav_eur = navs[-1]
    liq = get_liquidity(conn, "1M", ccy=ccy)  # snapshot, il range non conta
    liq_eur = liq["total_eur"] if conv.is_eur else liq["total"]
    patrimonio = nav_eur + liq_eur
    assumptions.append(text("mc.start", nav=f"{nav_eur:.2f}", sym=sym,
                            date=nav_date.isoformat(), liquidity=f"{liq_eur:.2f}"))

    # --- Contributo mensile: override o default condiviso con FIRE ------------
    savings = get_savings(conn, "MAX", ccy=ccy)
    if contributo_mensile is None:
        contributo_mensile, nota = _contributo_mensile_default(
            conn, savings, clock.today(), conv
        )
        assumptions.append(nota)
    else:
        assumptions.append(text("mc.contribution_manual", amount=f"{contributo_mensile:.2f}",
                                sym=sym))

    # --- fire_number: stesso default di FIRE (degrado onesto se non stimabile) -
    burn = savings["burn_rate"]
    if burn is not None and burn > 0.0:
        fire_num: float | None = burn * 12.0 * _MC_MULTIPLO_FIRE
        assumptions.append(text("mc.fire_number", burn=f"{burn:.2f}", sym=sym,
                                multiple=f"{_MC_MULTIPLO_FIRE:g}", number=f"{fire_num:.2f}"))
    else:
        fire_num = None
        assumptions.append(text("mc.fire_unknown"))

    # --- Simulazione (analytics/montecarlo.py, seed fisso, drift) ------
    ris = run_montecarlo(
        w0=patrimonio,
        rendimenti_giornalieri=rendimenti,
        contributo_mensile=contributo_mensile,
        fire_number=fire_num,
        traiettorie=traiettorie,
        rendimento_atteso=rendimento_atteso,
    )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "percentili": ris["percentili"],
        "orizzonti": ris["orizzonti"],
        "prob_fire": ris["prob_fire"],
        "fire_number": fire_num,
        "patrimonio": patrimonio,
        "contributo_mensile": contributo_mensile,
        "traiettorie": traiettorie,
        # Campo ADDITIVO (contratto retro-compatibile): il target usato.
        "rendimento_atteso_reale": rendimento_atteso,
        "assumptions": assumptions,
        "elapsed_ms": round(elapsed_ms, 1),
        # rendimenti dall'intera serie: tutti i suoi tratti
        "nav_segmenti": segmenti_nav(navs, origini, conv.ccy),
        **_meta_valuta(_unisci_fixing(conv, _c), nav_date),
    }


# ---------------------------------------------------------------------------
# Dividendi e reddito passivo
# ---------------------------------------------------------------------------

# Perimetro dei dividendi: SOLO il broker (source='ibkr'), categorie scritte dal
# connettore esteso in dividendi. NB: i dividendi IBKR sono GIÀ dentro il NAV — questa
# vista è INFORMATIVA e non entra in TWR/XIRR né nel versato dell'Hero.
_IBKR_SOURCE = "ibkr"


def get_dividends(conn: Any, range_str: str, ccy: str = EUR) -> dict[str, Any]:
    """Dividendi e ritenute IBKR aggregati per mese + cumulato e split per titolo.

    Stesso pattern di get_liquidity: la finestra è ancorata a oggi
    (_liquidity_start; MAX = tutto). Tutti gli importi sono su amount_base (EUR).
    Convenzione segni (fedele al dato Flex): gross >= 0, tax <= 0 (le
    ritenute arrivano negative), net = gross + tax.

    Argomenti:
        conn:      connessione DB-API 2.0 (psycopg o sqlite3).
        range_str: uno tra 1M, 6M, YTD, 1A, MAX.

    Ritorna:
        dict con chiavi: range, months ([{month, gross, tax, net}] ordinati),
        cumulato_net, by_symbol ([{symbol, net}] per net decrescente), fx_note
        (None se tutte le righe sono convertite in EUR; altrimenti nota).

    Solleva:
        ValueError se range_str non è valido.
    """
    if range_str not in _RANGE_VALIDI:
        raise ValueError(f"Range non valido: '{range_str}'. Valori ammessi: {_RANGE_VALIDI}")

    oggi = clock.today()
    start = _liquidity_start(range_str, oggi)

    conv = Convertitore.da_db(conn, ccy)
    cur = _cursor(conn)
    # Costanti interne nel testo SQL (non input utente): stessa scelta di
    # get_liquidity per compatibilità sqlite/psycopg senza branching sul dialetto.
    cur.execute(
        "SELECT t.date, t.amount_base, t.category, t.counterparty, t.amount, t.currency, "
        "       t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' "
        "AND t.category IN ('DIVIDEND', 'DIVIDEND_TAX') "
        "ORDER BY t.date"
    )

    mesi: dict[str, dict[str, float]] = {}
    per_titolo: dict[str, float] = {}
    righe_senza_eur = 0
    data_rif: date | None = None

    for (tx_date, amount_base, category, counterparty, amount, currency,
         valuta_base) in _rows(cur):
        d = _to_date(tx_date)
        if start is not None and d < start:
            continue
        val = (
            conv.valore_riga(_f(amount), currency, float(amount_base), valuta_base, d)
            if amount_base is not None else None
        )
        if val is None:
            # Nessun controvalore EUR (o nessun fixing): la riga è esclusa e
            # dichiarata (onestà).
            righe_senza_eur += 1
            continue
        amt = val  # nella valuta `currency` (in EUR: amount_base, come sempre)
        data_rif = d if data_rif is None else max(data_rif, d)

        mese = d.strftime("%Y-%m")
        slot = mesi.setdefault(mese, {"gross": 0.0, "tax": 0.0})
        if category == "DIVIDEND":
            slot["gross"] += amt
        else:  # DIVIDEND_TAX (negativa)
            slot["tax"] += amt

        titolo = counterparty or "(titolo sconosciuto)"
        per_titolo[titolo] = per_titolo.get(titolo, 0.0) + amt

    months = [
        {"month": m, "gross": v["gross"], "tax": v["tax"], "net": v["gross"] + v["tax"]}
        for m, v in sorted(mesi.items())
    ]
    by_symbol = sorted(
        ({"symbol": s, "net": n} for s, n in per_titolo.items()),
        key=lambda r: r["net"],
        reverse=True,
    )

    fx_note = None
    if righe_senza_eur:
        fx_note = text("fx.dividends", count=righe_senza_eur)

    return {
        "range": range_str,
        "months": months,
        "cumulato_net": sum(x["net"] for x in months),
        "by_symbol": by_symbol,
        "fx_note": fx_note,
        **_meta_valuta(conv, data_rif),
    }

# ---------------------------------------------------------------------------
# Costi di investire (commissioni + fee del broker)
# ---------------------------------------------------------------------------

# Soglie per riconoscere COME e' fatta una commissione. Non sono estetica: da
# queste dipende un consiglio opposto. Su una rotta PROPORZIONALE accorpare gli
# acquisti non riduce nulla; su una FISSA li dimezza o li terza.
_SOGLIA_INCIDENZA_COSTANTE = 0.0005   # 0,05pp di scarto -> stessa percentuale
_SOGLIA_COMMISSIONE_COSTANTE = 0.01   # 1 centesimo di scarto -> stesso importo


def _is_trade_cancel(transaction_type: Optional[str]) -> bool:
    """True se la riga di `trades` e' una CANCELLAZIONE di IBKR.

    IBKR la marca `transactionType="TradeCancel"` (formato Flex). Le righe
    legacy pre-008 hanno NULL: non sono cancellazioni.
    """
    return (transaction_type or "").strip().lower() == "tradecancel"


def _tipo_commissione(incidenze: list[float], importi: list[float]) -> Optional[str]:
    """'proporzionale' | 'fisso' | None (indeterminabile).

    Si deduce dai dati, non da un listino: se su importi diversi l'**incidenza**
    resta identica la commissione e' una percentuale; se resta identico
    l'**importo** e' un fisso. Con una sola operazione non si puo' dire nulla, e
    dire 'non lo so' e' l'unica risposta onesta.
    """
    if len(incidenze) < 2:
        return None
    if max(incidenze) - min(incidenze) <= _SOGLIA_INCIDENZA_COSTANTE:
        return "proporzionale"
    if max(importi) - min(importi) <= _SOGLIA_COMMISSIONE_COSTANTE:
        return "fisso"
    return None


def get_costi(conn: Any, anno: Optional[int] = None, ccy: str = EUR) -> dict:
    """Quanto costa investire, in totale e **per rotta**.

    `anno=None` = tutto lo storico. Le **conversioni valutarie** sono escluse:
    non sono investimenti, e contarle nel volume diluirebbe l'incidenza facendo
    sembrare i costi piu' bassi di quanto sono.

    Perche' la rotta e' la colonna che conta: due totali identici possono
    richiedere decisioni opposte.

    L'unita' e' l'OPERAZIONE (`trade_id`), non la riga:
    `trades` conserva ogni riga di IBKR, e un'esecuzione annullata e ri-registrata
    ne ha tre (originale −200 / −2 €; cancellazione +200 con rotta «--»;
    ri-registrazione −200 / 0 €). Contate riga per riga darebbero tre
    operazioni, 600 € di volume e una rotta fantasma «--». Sommate per trade_id
    danno quello che e' successo: una operazione da 200 € con 2 € di
    commissione, sulla rotta dell'esecuzione (non della cancellazione).

    Valuta: volumi, commissioni e fee sono nella valuta `currency`
    (proceeds_base/commission_base al fixing BCE della trade_date; nativo se la
    riga e' gia' in ccy). La NATURA della commissione (`tipo`) e l'incidenza si
    calcolano SEMPRE sul registro EUR: convertire importi fissi a cambi di giorni
    diversi li farebbe sembrare variabili e cambierebbe il consiglio.
    """
    conv = Convertitore.da_db(conn, ccy)
    cur = _cursor(conn)
    cur.execute(
        "SELECT t.trade_date, t.exchange, t.symbol, t.proceeds_base, t.commission_base, "
        # trade_id = l'operazione (chiave di aggregazione); transaction_type marca
        # le cancellazioni (migr. 008)
        "t.trade_id, t.transaction_type, "
        # nativi per la regola unica di conversione
        "t.proceeds, t.currency, t.commission, t.commission_currency, "
        # valuta di proceeds_base/commission_base
        "t.base_currency "
        "FROM trades t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' "
        # TRAPPOLA DI PORTABILITA':
        # `IN (0, FALSE)` passa in SQLite (la colonna e' INTEGER) ma in Postgres
        # solleva «operator does not exist: boolean = integer». `NOT <col>` invece
        # vale in entrambi: NOT 0 = 1 in SQLite, NOT FALSE = true in Postgres.
        # I test girano su SQLite, quindi questo errore si vede SOLO su Postgres.
        "AND (t.is_fx_conversion IS NULL OR NOT t.is_fx_conversion) "
        "AND t.proceeds_base IS NOT NULL "
        "ORDER BY t.trade_date"
    )
    # somma per operazione: controvalore NETTO (con i segni della fonte) e
    # commissione; la rotta e' quella delle righe che NON sono cancellazioni
    per_op: dict[str, dict] = {}
    data_rif: date | None = None
    conv_eur = Convertitore.da_db(conn, EUR)
    for row in _rows(cur):
        d = row[0] if isinstance(row[0], date) else date.fromisoformat(str(row[0]))
        op = per_op.setdefault(str(row[5]), {
            "anno": d.year, "rotta": None, "rotta_canc": None,
            "netto": 0.0, "commissione": 0.0, "netto_v": 0.0, "commissione_v": 0.0,
        })
        # registro in EUR dalla base DI RIGA: sul registro EUR e' la
        # colonna _base invariata
        op["netto"] += conv_eur.valore_riga(
            _f(row[7]), row[8], float(row[3]), row[11], d) or 0.0
        if row[4] is not None:
            op["commissione"] += conv_eur.valore_riga(
                _f(row[9]), row[10], float(row[4]), row[11], d) or 0.0
        # stessa riga nella valuta richiesta
        op["netto_v"] += conv.valore_riga(
            _f(row[7]), row[8], float(row[3]), row[11], d) or 0.0
        if row[4] is not None:
            op["commissione_v"] += conv.valore_riga(
                _f(row[9]), row[10], float(row[4]), row[11], d) or 0.0
        data_rif = d if data_rif is None else max(data_rif, d)
        if _is_trade_cancel(row[6]):
            op["rotta_canc"] = op["rotta_canc"] or row[1]
        else:
            # l'anno e' quello dell'esecuzione (la cancellazione porta la stessa data)
            op["anno"] = d.year
            op["rotta"] = op["rotta"] or row[1]
    operazioni = []
    for op in per_op.values():
        volume = abs(op["netto"])
        # annullata e mai ri-registrata, senza commissione trattenuta: non e'
        # avvenuta, non va contata ne' come operazione ne' come volume
        if volume < 0.005 and op["commissione"] == 0.0:
            continue
        operazioni.append({
            "anno": op["anno"],
            "rotta": (op["rotta"] or op["rotta_canc"] or "(ignota)"),
            # registro EUR: incidenza e tipo di commissione (invarianti di valuta)
            "volume_eur": volume,
            "commissione_eur": op["commissione"],
            # nella valuta `currency`: gli importi mostrati
            "volume": abs(op["netto_v"]),
            "commissione": op["commissione_v"],
        })

    # Fee del broker: sono movimenti, non operazioni (categoria FEE_BROKER)
    cur.execute(
        "SELECT t.date, t.amount_base, t.amount, t.currency, t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' "
        "AND t.category = 'FEE_BROKER' "
        "AND t.amount_base IS NOT NULL"
    )
    fee_per_anno: dict[int, float] = {}
    for row in _rows(cur):
        d = row[0] if isinstance(row[0], date) else date.fromisoformat(str(row[0]))
        fee = conv.valore_riga(_f(row[2]), row[3], float(row[1]), row[4], d) or 0.0
        fee_per_anno[d.year] = fee_per_anno.get(d.year, 0.0) + fee
        data_rif = d if data_rif is None else max(data_rif, d)

    def _aggrega(ops: list[dict], fee: float) -> dict:
        volume = sum(o["volume"] for o in ops)
        commissioni = sum(o["commissione"] for o in ops)
        volume_eur = sum(o["volume_eur"] for o in ops)
        commissioni_eur = sum(o["commissione_eur"] for o in ops)
        return {
            "operazioni": len(ops),
            "volume": volume,
            "commissioni": commissioni,
            "fee": fee,
            "totale": commissioni + fee,
            # None e non 0: senza volume l'incidenza e' indefinita, non nulla.
            # Sul registro EUR: una percentuale non deve cambiare con la valuta.
            "incidenza_pct": (
                (abs(commissioni_eur) / volume_eur * 100) if volume_eur else None
            ),
        }

    anni = sorted({o["anno"] for o in operazioni} | set(fee_per_anno))
    per_anno = [
        {"anno": y, **_aggrega([o for o in operazioni if o["anno"] == y],
                               fee_per_anno.get(y, 0.0))}
        for y in anni
    ]

    selezionate = [o for o in operazioni if anno is None or o["anno"] == anno]
    fee_sel = (sum(fee_per_anno.values()) if anno is None
               else fee_per_anno.get(anno, 0.0))

    per_rotta = []
    for rotta in {o["rotta"] for o in selezionate}:
        ops = [o for o in selezionate if o["rotta"] == rotta]
        incidenze = [abs(o["commissione_eur"]) / o["volume_eur"]
                     for o in ops if o["volume_eur"]]
        importi = [abs(o["commissione_eur"]) for o in ops]
        agg = _aggrega(ops, 0.0)
        per_rotta.append({
            "rotta": rotta,
            "operazioni": agg["operazioni"],
            "volume": agg["volume"],
            "commissioni": agg["commissioni"],
            "incidenza_pct": agg["incidenza_pct"],
            "tipo": _tipo_commissione(incidenze, importi),
        })
    per_rotta.sort(key=lambda x: abs(x["commissioni"]), reverse=True)

    return {
        "anno": anno,
        **_aggrega(selezionate, fee_sel),
        "per_rotta": per_rotta,
        "per_anno": per_anno,
        **_meta_valuta(conv, data_rif),
    }


# ---------------------------------------------------------------------------
# Realized gains
# ---------------------------------------------------------------------------

_REALIZED_COLS = ("transaction_id", "kind", "trade_id", "action_id", "transaction_type", "date",
                  "symbol", "conid", "isin", "quantity", "price", "currency", "commission",
                  "commission_currency", "realized", "fx_rate", "base_currency")
_REALIZED_NUMBERS = ("quantity", "price", "commission", "realized", "fx_rate")


def get_realized(conn: Any, anno: int | None = None, ccy: str = EUR) -> dict[str, Any]:
    """Realized gains and losses per security, per sale and per year, as IBKR states them.

    `realized` is IBKR's `fifoPnlRealized`: net of commissions, never recalculated here. It is
    converted on the day of the sale (the rate of the IBKR row when the display currency is the
    row's base currency, the ECB rate otherwise). What cannot be converted stays in its own
    currency (`unconverted`) and out of the totals. `positions` (the gains of what is held today)
    and `per_anno` always speak of every year, `anno` narrows the rest. A year not read from IBKR
    has no total: null, not zero.
    """
    conv = Convertitore.da_db(conn, ccy)
    cur = _cursor(conn)
    cur.execute(f"SELECT {', '.join(_REALIZED_COLS)} FROM realized_pnl")
    rows = []
    for r in _rows(cur):
        v = dict(zip(_REALIZED_COLS, r))
        v["date"] = _to_date(v["date"])
        rows.append(Row(**v | {c: decimal(v[c]) for c in _REALIZED_NUMBERS}))
    cur.execute("SELECT symbol, conid, isin, quantity, as_of_date, asset_class FROM positions "
                "WHERE as_of_date = (SELECT MAX(as_of_date) FROM positions)")
    snapshot = [r for r in _rows(cur) if _f(r[3])]
    held = [Position(symbol, conid, isin, _to_date(d)) for symbol, conid, isin, _, d, _ in snapshot]
    if held and nothing_held(conn, held[0].date, [r[5] for r in snapshot]):
        held = []
    cur.execute("SELECT year, first_day, last_day, status, detail, refusals "
                "FROM realized_coverage")
    coverage = {int(y): ((_to_date(a), _to_date(b)) if a and b else None, status, detail, n)
                for y, a, b, status, detail, n in _rows(cur)}

    security_of = group_securities(rows, held)
    items = []
    for s in realized_sales(rows):
        r, native, value = s.row, _f(s.realized), None
        if s.realized is not None:
            base = _f(s.realized * r.fx_rate) if r.fx_rate is not None and r.base_currency else None
            value = conv.valore_riga(native, r.currency, base, r.base_currency, r.date)
            if value is None:
                value = conv.converti(native, r.currency, r.date)
        items.append((r, security_of[node(r)].id, r.date.year, {
            "date": r.date.isoformat(),
            "kind": ("corporate_action" if r.kind != "trade"
                     else "cover" if s.quantity > 0 else "sale"),
            "quantity": abs(float(s.quantity)),
            "price": _f(r.price),                 # in `currency`
            "currency": r.currency,
            "commission": _f(s.commission),       # already inside `realized`
            "commission_currency": s.commission_currency or r.currency,
            "realized": value,                    # in the display currency, null = not convertible
            "realized_native": native,            # in `currency`, null = not given by IBKR
        }))

    def _sum(sales: list[dict]) -> dict[str, Any]:
        left: dict[str, float] = {}
        for x in sales:
            if x["realized"] is None and x["realized_native"] is not None:
                left[x["currency"]] = left.get(x["currency"], 0.0) + x["realized_native"]
        known = [x["realized"] for x in sales if x["realized"] is not None]
        return {
            "realized": sum(known) if known or not sales else None,
            "sales_count": len(sales),
            "unconverted": [{"currency": c, "realized": v} for c, v in sorted(left.items())],
            "without_pnl": sum(x["realized_native"] is None for x in sales),
        }

    today = clock.today()
    years = []
    for y in sorted(set(coverage) | {y for _, _, y, _ in items}, reverse=True):
        days, status, detail, refusals = coverage.get(y, (None, "pending", None, 0))
        total = _sum([x for _, _, yy, x in items if yy == y])
        sections = detail.split(",") if detail else []
        if days is None and not total["sales_count"]:
            total["realized"] = None
        years.append({
            "anno": y, **total,
            "complete": status not in ("no_field", "no_section") and year_complete(y, days, today),
            "status": status,
            "first_day": days[0].isoformat() if days else None,
            "last_day": days[1].isoformat() if days else None,
            "missing_field": sections if status == "no_field" else [],
            "missing_section": sections if status in ("ok", "no_section") else [],
            # IBKR does not give this year: it may be before the account, or too old
            "unavailable": days is None and (status == "before_account" or refusals >= REFUSALS_BEFORE_MONTHLY),
        })
    complete_from = None
    for y in years:
        if not y["complete"] or (complete_from is not None and y["anno"] != complete_from - 1):
            break
        complete_from = y["anno"]
    something_read = bool(items) or any(y["first_day"] for y in years)

    chosen = [(sid, x) for _, sid, y, x in items if anno is None or y == anno]
    by_id = {s.id: s for s in security_of.values()}
    securities = []
    for sid in dict.fromkeys(sid for sid, _ in chosen):
        s, own = by_id[sid], [x for i, x in chosen if i == sid]
        securities.append({
            "id": sid, "symbol": s.symbol, "former_symbols": s.former_symbols, "isin": s.isin,
            "closed": not s.held_as, **_sum(own), "sales": own,
        })
    securities.sort(key=lambda s: (s["realized"] is None, -(s["realized"] or 0.0), s["symbol"]))

    # Realized, unrealized and total of each position held, over all the years.
    held_by = {p.symbol: p for p in held}
    positions = []
    for h in get_allocation(conn, ccy)["holdings"] if held else []:
        line = held_by.get(h["symbol"])
        sid = security_of[node(line)].id if line else None
        sold = [(r, x) for r, i, _, x in items if i == sid]
        # One security held on two exchanges: each line has its own sales, when they say which.
        others = [p for p in held if p is not line and security_of[node(p)].id == sid]
        if others and line.conid and {r.conid for r, _ in sold} <= {
                p.conid for p in (line, *others)}:
            sold, others = [(r, x) for r, x in sold if r.conid == line.conid], []
        own = _sum([x for _, x in sold])
        realized = (own["realized"] if something_read and not own["unconverted"]
                    and not own["without_pnl"] else None)
        # at the exchange rate of the value the page shows (0 = the value has no rate)
        unrealized = None
        if h["pnl"] is not None and h["market_value"] and h["value"]:
            unrealized = h["pnl"] * h["value"] / h["market_value"]
        elif h["market_value"] == 0:
            unrealized = conv.converti(h["pnl"], h["currency"], held[0].date) if held else None
        positions.append({
            "symbol": h["symbol"], "realized": realized, "unrealized": unrealized,
            "total": (realized + unrealized
                      if realized is not None and unrealized is not None and not others else None),
            # the other lines `realized` covers too: then there is no total of this line alone
            "shared_with": [p.symbol for p in others],
        })

    # The year before the first activity is a guess: refused, it leaves nothing incomplete.
    missing = [y["anno"] for y in years if not y["complete"] and y["status"] != "before_account"]
    sections = sorted({s for y in years for s in y["missing_section"]})
    total = _sum([x for _, x in chosen])
    in_view = [y for y in years if anno is None or y["anno"] == anno]
    if not chosen and not any(y["first_day"] for y in in_view):
        total["realized"] = None
    return {
        "anno": anno,
        **total,
        "securities": securities,
        "per_anno": years,
        "positions": positions,
        "coverage": {
            "complete": bool(years) and not missing and not sections,
            "complete_from": complete_from,
            "missing": missing,
            "missing_section": sections,
        },
        **_meta_valuta(conv, max((date.fromisoformat(x["date"]) for _, x in chosen),
                                 default=None)),
    }
