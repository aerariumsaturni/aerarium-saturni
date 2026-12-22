"""CANCELLO DI RICONCILIAZIONE DELLA CASSA: la cassa osservata spiega i movimenti?

PERCHÉ ESISTE.
Nella dashboard `guadagno = nav - nav_start - versato_netto` è una **sottrazione**:
l'identità «capitale iniziale + versato + guadagno = NAV» quadra al centesimo
**anche con un `versato_netto` completamente sbagliato**, perché l'errore si sposta
dentro `guadagno`. Quella quadratura è una tautologia, non una verifica.

Questo cancello è il controllo incrociato. La cassa è un'entità **osservata**: la dichiara IBKR in
ogni snapshot (`net_worth_snapshots.breakdown_json->>'cash'`, componente `cash`
dell'`EquitySummaryByReportDateInBase`). Confrontarla con la somma dei movimenti
che dovrebbero averla prodotta è una verifica vera:

    Δcassa ≈ versamenti + prelievi + dividendi + tasse + fee
             + acquisti + vendite + commissioni

Tutti i termini con i **segni della fonte** (prelievi/tasse/fee/acquisti/commissioni
sono già negativi), così la somma è diretta e non c'è una convenzione da ricordare.

COSA NON È SPIEGABILE DA QUESTA IDENTITÀ, e perché la tolleranza non è zero:
la cassa in valuta estera si **rivaluta** in euro giorno per giorno senza che
avvenga alcun movimento. IBKR stessa espone quel termine come
`fxTranslationGainLoss` nel proprio CashReport. È il residuo atteso del cancello.

Le CONVERSIONI VALUTARIE sono escluse da acquisti/vendite: cambiare EUR in USD non
cambia la cassa *totale* in euro, solo la sua composizione (IBKR mette `netCash=0`
su quelle righe). Le loro **commissioni** invece sono contate: quelle sono denaro
che esce.

PER VALUTA, SU UNA FINESTRA OMOGENEA. Il registro e' «nativo-prima»:
ogni riga dichiara la valuta delle sue colonne `_base`, e la serie NAV puo' avere
una riga per valuta nella stessa data. Il cancello si esegue per una valuta X:
  * Δcassa dalla `breakdown_json.cash` della SOLA serie `currency_ref = X`;
  * componenti dalle SOLE righe con `base_currency = X`;
  * finestra effettiva = quella richiesta, ristretta in modo che dentro non ci sia
    nessuna riga IBKR a base ≠ X: fine = l'ultimo snapshot X <= --end; base = il
    piu' tardi fra l'ultimo snapshot X <= --start (o il primo della serie) e il
    primo snapshot X >= l'ultima riga a base ≠ X entro la fine. La finestra
    effettiva si stampa SEMPRE; se e' degenere (meno di due snapshot) l'esito e'
    SALTATO, exit 0, col motivo.
NESSUNA conversione dentro il cancello: un cancello che converte valida il cambio,
non la cassa. Senza `--valuta` gira per OGNI valuta presente negli snapshot.

TRADUZIONE AI CAMBI DI IBKR. Quando la cassa contiene valute diverse da X, Δcassa in X include la
loro rivalutazione (fxTranslationGainLoss di IBKR, che l'export da' solo per l'intero
periodo). Il cancello la modella SENZA fixing BCE, con i cambi che IBKR stessa
dichiara nelle date estreme della finestra:
  * cassa NATIVA per valuta ricostruita da tutte le righe IBKR (movimenti, operazioni;
    per le conversioni EUR.USD: +quantita' nella prima valuta, +proceeds nella seconda),
    partendo da cassa zero prima del primo movimento;
  * cambio valuta→X in una data d = `positions.fx_rate` (fxRateToBase) delle posizioni
    del giorno d a base X in quella valuta; per l'EUR, in mancanza, il rapporto fra le
    due serie NAV del giorno (NAV_X / NAV_EUR);
  * V(d) = Σ cassa_nativa × cambio; traduzione = V(fine) − V(base) − Σ movimenti;
    residuo dopo la traduzione = (cassa(fine) − V(fine)) − (cassa(base) − V(base)).
    Un movimento mancante sposta la cassa nativa e quindi il residuo dopo: il
    controllo resta vero. Tolleranza INVARIATA.
Se una data estrema non ha i cambi IBKR a base X per ogni valuta in cassa, la base si
sposta al primo snapshot X che li ha (come per la finestra omogenea); se non ce n'e'
uno utile, l'esito e' NON APPLICABILE (exit 0, mai rosso: lo scheduler e il
watchdog trattano come guasto solo exit ≠ 0) con il motivo, il residuo prima della
traduzione e la prima data da cui si applichera'.
Il N/A SCADE: resta exit 0 solo fino a
«prima data con posizioni a base X» + SCADENZA_NA_GIORNI; dopo e' FAIL (exit 1),
perche' un N/A permanente (es. una valuta in cassa senza posizioni in quella valuta,
quindi senza fxRateToBase) sarebbe un cancello che non verifica piu' nulla in silenzio.
LIMITE: con la traduzione il
residuo dopo = Δcassa − (V_fine − V_base), e gli importi in base dei movimenti si
elidono: si verifica la completezza NATIVA dei movimenti, non piu' i loro `*_base`.
Il residuo PRIMA della traduzione resta stampato. La traduzione ai fixing BCE si
stampa solo come INFORMAZIONE (lo scarto fra i cambi di IBKR e quelli BCE sulla cassa la rende inadatta a
decidere).

Uso (stack Docker su, legge Postgres da .env):
    .venv/bin/python -m analytics.check_gate_cassa --start 2025-12-31 --end 2026-06-30
    .venv/bin/python -m analytics.check_gate_cassa --start 2025-12-31 --end 2026-06-30 --valuta EUR

⚠️ `--start` è la **BASE**, cioè l'ultimo giorno del periodo PRECEDENTE (stessa
trappola documentata per `check_gate_storico`): per riconciliare il 2026 si passa
`--start 2025-12-31`, non `2026-01-01`. Con la data sbagliata il Δcassa del primo
giorno resta fuori e il cancello dà un FAIL falso.

Su uno stand-in SQLite (verifica riproducibile senza toccare il database):
    .venv/bin/python -m analytics.check_gate_cassa --sqlite /tmp/stand-in.db \\
        --start 2025-12-31 --end 2026-06-30
"""
from __future__ import annotations

import argparse
import re
from datetime import date, timedelta
from typing import Any, Optional

from core import clock, jobs

# --- TOLLERANZA -------------------------------------------------------------
# Pavimento in euro: con pochissimi flussi una soglia percentuale collasserebbe a
# zero e il cancello fallirebbe sull'arrotondamento dei NUMERIC.
TOL_EUR_FLOOR = 1.00
# Quota del VOLUME LORDO dei flussi (somma dei valori assoluti delle componenti).
# Perché 0,10% e non un valore fisso: il residuo strutturale è la rivalutazione in
# euro della cassa in valuta estera, che cresce col conto — una soglia in euro
# fissa invecchierebbe subito. La soglia lascia un margine
# sul rumore FX e continua a bocciare qualunque flusso mancante di importo
# comparabile — quindi boccerebbe la perdita di una singola operazione, di un
# versamento, o dell'intero blocco commissioni.
# ⚠️ È una scelta, non una legge: il residuo si stampa SEMPRE, anche quando il cancello passa.
TOL_REL_VOLUME = 0.0010

# La cassa osservata è quella del broker: i flussi si filtrano su questa fonte.
# Un `deposit` scritto da un connettore bancario (Alpian) non ha contropartita in
# quella cassa e aprirebbe un residuo grande quanto il versamento.
_IBKR_SOURCE = "ibkr"

# Categorie dei movimenti che toccano la cassa del broker.
_CAT_VERSAMENTI = "deposit"
_CAT_PRELIEVI = "withdrawal"
_CAT_DIVIDENDI = "DIVIDEND"
_CAT_TASSE = "DIVIDEND_TAX"
_CAT_FEE = "FEE_BROKER"

COMPONENT_LABELS = {
    "versamenti": "versamenti",
    "prelievi": "prelievi",
    "acquisti": "acquisti di titoli",
    "vendite": "vendite di titoli",
    "dividendi": "dividendi",
    "tasse": "ritenute sui dividendi",
    "commissioni": "commissioni sulle operazioni",
    "fee": "fee del broker (Other Fees)",
}


# --- Confronto puro (testabile senza DB) ------------------------------------

def evaluate_cash_gate(
    delta_cash: float,
    componenti: dict[str, float],
    *,
    tol_floor: float = TOL_EUR_FLOOR,
    tol_rel: float = TOL_REL_VOLUME,
) -> dict:
    """Confronto puro fra il Δcassa OSSERVATO e la somma dei movimenti.

    Args:
        delta_cash: cassa(fine) - cassa(base), in EUR.
        componenti: mappa nome -> importo in EUR, con i segni della fonte.
        tol_floor: pavimento della tolleranza in EUR.
        tol_rel: quota del volume lordo dei flussi.

    Returns:
        dict con spiegato, residuo, volume_lordo, tol_eur ed esito `overall`.
    """
    spiegato = sum(componenti.values())
    residuo = delta_cash - spiegato
    volume_lordo = sum(abs(v) for v in componenti.values())
    tol_eur = max(tol_floor, tol_rel * volume_lordo)
    return {
        "delta_cash": delta_cash,
        "spiegato": spiegato,
        "residuo": residuo,
        "volume_lordo": volume_lordo,
        "tol_eur": tol_eur,
        "overall": abs(residuo) <= tol_eur,
    }


# --- Lettura dal DB ---------------------------------------------------------

def _cash_expr(dialect: str) -> str:
    """Estrazione della componente `cash` da breakdown_json, per dialetto.

    Scritta da connectors/ibkr/db._breakdown_json come JSON {"cash":…,"stock":…};
    la colonna è JSONB su Postgres e TEXT sullo stand-in SQLite dei test.
    """
    if dialect == "sqlite":
        return "json_extract(breakdown_json, '$.cash')"
    return "(breakdown_json->>'cash')::numeric"


def _ph(dialect: str) -> str:
    return "?" if dialect == "sqlite" else "%s"


def _d(x: Any) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def _valuta_valida(valuta: str) -> str:
    codice = (valuta or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", codice):
        raise ValueError(f"valuta non valida: {valuta!r}")
    return codice


def valute_presenti(conn) -> list[str]:
    """Valute delle serie NAV presenti (una esecuzione del cancello per ciascuna)."""
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT currency_ref FROM net_worth_snapshots")
    return sorted({(r[0] or "").strip().upper() for r in cur.fetchall()} - {""})


def _cassa_serie(conn, valuta: str, dialect: str) -> list[tuple[date, float]]:
    """Cassa osservata della SOLA serie `currency_ref = valuta`, per data crescente."""
    cur = conn.cursor()
    cur.execute(
        f"SELECT snapshot_date, {_cash_expr(dialect)} FROM net_worth_snapshots "
        f"WHERE currency_ref = '{valuta}' AND breakdown_json IS NOT NULL "
        "ORDER BY snapshot_date"
    )
    return [(_d(d), float(c)) for d, c in cur.fetchall() if c is not None]


def _ultima_riga_altra_base(conn, valuta: str, fino_a: date, dialect: str) -> Optional[date]:
    """Data dell'ultima riga IBKR (movimento o operazione) a base ≠ valuta, <= fino_a."""
    ph = _ph(dialect)
    cur = conn.cursor()
    cur.execute(
        "SELECT MAX(t.date) FROM transactions t JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' AND t.base_currency <> '{valuta}' "
        f"AND t.date <= {ph}",
        (fino_a.isoformat(),),
    )
    mov = cur.fetchone()[0]
    cur.execute(
        "SELECT MAX(tr.trade_date) FROM trades tr JOIN accounts a ON a.id = tr.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' AND tr.base_currency <> '{valuta}' "
        f"AND tr.trade_date <= {ph}",
        (fino_a.isoformat(),),
    )
    op = cur.fetchone()[0]
    date_altre = [_d(x) for x in (mov, op) if x is not None]
    return max(date_altre) if date_altre else None


def finestra_effettiva(conn, start: date, end: date, valuta: str,
                       dialect: str = "postgres") -> dict[str, Any]:
    """Finestra omogenea per `valuta`. Ritorna un dict con
    `saltato` (motivo o None), le date e le casse di base/fine effettive."""
    serie = _cassa_serie(conn, valuta, dialect)
    if len(serie) < 2:
        return {"saltato": f"la serie {valuta} ha meno di due snapshot con cassa", "serie": serie}
    fine = [p for p in serie if p[0] <= end]
    if not fine:
        return {"saltato": f"nessuno snapshot {valuta} <= {end.isoformat()}", "serie": serie}
    fine_d, fine_c = fine[-1]
    prima = [p for p in serie if p[0] <= start]
    base_d, base_c = prima[-1] if prima else serie[0]
    altra = _ultima_riga_altra_base(conn, valuta, fine_d, dialect)
    vincolo = None
    if altra is not None and base_d < altra:
        dopo = [p for p in serie if p[0] >= altra]
        if not dopo:
            return {"saltato": f"l'ultima riga a base ≠ {valuta} ({altra.isoformat()}) "
                               "e' oltre l'ultimo snapshot", "serie": serie}
        base_d, base_c = dopo[0]
        vincolo = altra
    if base_d >= fine_d:
        return {"saltato": f"finestra degenere per {valuta}: base {base_d.isoformat()} "
                           f">= fine {fine_d.isoformat()} (meno di due snapshot utili"
                           + (f"; ultima riga a base ≠ {valuta} il {vincolo.isoformat()}"
                              if vincolo else "") + ")",
                "base": base_d, "fine": fine_d, "serie": serie}
    return {"saltato": None, "base": base_d, "fine": fine_d, "cash_base": base_c,
            "cash_fine": fine_c, "vincolo_altra_base": vincolo}


def cash_components(
    conn,
    start: date,
    end: date,
    *,
    dialect: str = "postgres",
    valuta: str = "EUR",
) -> dict[str, Any]:
    """Legge dal DB il Δcassa osservato e le componenti che dovrebbero spiegarlo.

    Args:
        conn: connessione DB-API 2.0 (psycopg in produzione, sqlite3 nei test).
        start: data di BASE (ultimo giorno del periodo precedente).
        end: fine del periodo.
        dialect: 'postgres' | 'sqlite'.
        valuta: la serie (e la base delle righe) da riconciliare

    Returns:
        dict con cash_start/cash_end (+ le date effettivamente usate), delta_cash,
        `componenti`, i conteggi diagnostici e le righe escluse perché non
        convertite in euro.

        Con finestra degenere: {"saltato": motivo, ...} (nessun componente).

    Raises:
        ValueError: valuta non valida.
    """
    ph = _ph(dialect)
    valuta = _valuta_valida(valuta)
    finestra = finestra_effettiva(conn, start, end, valuta, dialect)
    if finestra["saltato"]:
        return {"valuta": valuta, "richiesta": (start, end), **finestra}
    cash_start_date, cash_start = finestra["base"], finestra["cash_base"]
    cash_end_date, cash_end = finestra["fine"], finestra["cash_fine"]

    # Finestra dei movimenti: (base, fine]. Il Δcassa del giorno di base è già
    # dentro cash_start, quindi includerlo lo conterebbe due volte.
    lo = cash_start_date.isoformat()
    hi = cash_end_date.isoformat()
    cur = conn.cursor()

    # --- movimenti di cassa (transactions) ---
    cur.execute(
        "SELECT t.category, t.amount_base FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' AND t.date > {ph} AND t.date <= {ph} "
        # finestra omogenea: dentro ci sono solo righe a base = valuta (filtro
        # esplicito comunque: nessuna somma di basi miste)
        f"AND t.base_currency = '{valuta}'",
        (lo, hi),
    )
    per_categoria: dict[str, float] = {}
    null_amount_base = 0
    for categoria, amount_base in cur.fetchall():
        if amount_base is None:
            # Un importo senza cambio disponibile NON si assume in euro.
            # Si esclude e si dichiara, altrimenti il cancello direbbe FAIL
            # senza spiegare perché.
            null_amount_base += 1
            continue
        per_categoria[categoria] = per_categoria.get(categoria, 0.0) + float(amount_base)

    # --- operazioni (trades) ---
    cur.execute(
        "SELECT tr.is_fx_conversion, tr.proceeds_base, tr.commission_base, "
        "tr.settle_date, tr.trade_id FROM trades tr "
        "JOIN accounts a ON a.id = tr.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' AND tr.trade_date > {ph} "
        f"AND tr.trade_date <= {ph} AND tr.base_currency = '{valuta}'",
        (lo, hi),
    )
    # PER OPERAZIONE, non per riga (migr. 008): `trades`
    # conserva ogni riga di IBKR, e un'esecuzione annullata e ri-registrata ne ha
    # tre (−200 / +200 / −200). Classificate riga per riga, la
    # cancellazione finirebbe fra le VENDITE e gli acquisti raddoppierebbero: il
    # netto tornerebbe, ma il volume lordo — e quindi la tolleranza — si
    # gonfierebbe senza che sia successo nulla. Si somma il controvalore per
    # trade_id e si classifica il NETTO. Le commissioni si sommano riga per riga
    # (la cancellazione non restituisce la commissione: la cassa di IBKR la conta).
    commissioni = 0.0
    null_proceeds_base = null_commission_base = 0
    non_regolate: set[str] = set()
    netto_per_op: dict[str, float] = {}
    fx_ops: set[str] = set()
    titoli_ops: set[str] = set()
    for is_fx, proceeds_base, commission_base, settle_date, trade_id in cur.fetchall():
        is_fx = bool(is_fx)
        op = str(trade_id)
        (fx_ops if is_fx else titoli_ops).add(op)
        if commission_base is None:
            null_commission_base += 1
        else:
            # la commissione di un cambio valuta È un costo di cassa: si conta
            commissioni += float(commission_base)
        if not is_fx:
            if proceeds_base is None:
                null_proceeds_base += 1
            else:
                netto_per_op[op] = netto_per_op.get(op, 0.0) + float(proceeds_base)
        # un'operazione eseguita entro `end` ma regolata DOPO è la causa più
        # probabile di un residuo grande quanto l'operazione stessa
        if settle_date is not None and str(settle_date) > hi:
            non_regolate.add(op)
    acquisti = sum(v for v in netto_per_op.values() if v < 0)
    vendite = sum(v for v in netto_per_op.values() if v > 0)
    n_operazioni = len(titoli_ops)
    n_conversioni = len(fx_ops)
    n_non_regolate = len(non_regolate)

    componenti = {
        "versamenti": per_categoria.get(_CAT_VERSAMENTI, 0.0),
        "prelievi": per_categoria.get(_CAT_PRELIEVI, 0.0),
        "acquisti": acquisti,
        "vendite": vendite,
        "dividendi": per_categoria.get(_CAT_DIVIDENDI, 0.0),
        "tasse": per_categoria.get(_CAT_TASSE, 0.0),
        "commissioni": commissioni,
        "fee": per_categoria.get(_CAT_FEE, 0.0),
    }
    return {
        "saltato": None,
        "valuta": valuta,
        "richiesta": (start, end),
        "vincolo_altra_base": finestra["vincolo_altra_base"],
        "cash_start": cash_start,
        "cash_end": cash_end,
        "cash_start_date": cash_start_date,
        "cash_end_date": cash_end_date,
        "delta_cash": cash_end - cash_start,
        "componenti": componenti,
        "n_operazioni": n_operazioni,
        "n_conversioni_valutarie": n_conversioni,
        "n_operazioni_non_regolate": n_non_regolate,
        "esclusi_null": {
            "amount_base": null_amount_base,
            "proceeds_base": null_proceeds_base,
            "commission_base": null_commission_base,
        },
    }


# --- Traduzione della cassa in valuta estera ai cambi di IBKR ------------------

# sotto questa soglia (in unita' native) una valuta non e' «in cassa»: arrotondamenti
_SOGLIA_NATIVA = 0.01
# un NON APPLICABILE resta verde solo fino a «prima data con cambi IBKR» + questi giorni
SCADENZA_NA_GIORNI = 14


def _flussi_nativi(conn) -> list[tuple[date, str, float]]:
    """Ogni movimento di cassa IBKR nella sua valuta nativa, per data (trade-date)."""
    cur = conn.cursor()
    out: list[tuple[date, str, float]] = []
    cur.execute(
        "SELECT t.date, t.currency, t.amount FROM transactions t "
        f"JOIN accounts a ON a.id = t.account_id WHERE a.source = '{_IBKR_SOURCE}'"
    )
    for d, ccy, amt in cur.fetchall():
        if amt is not None:
            out.append((_d(d), (ccy or "").upper(), float(amt)))
    cur.execute(
        "SELECT tr.trade_date, tr.symbol, tr.currency, tr.quantity, tr.proceeds, "
        "tr.commission, tr.commission_currency, tr.is_fx_conversion FROM trades tr "
        f"JOIN accounts a ON a.id = tr.account_id WHERE a.source = '{_IBKR_SOURCE}'"
    )
    for d, sym, ccy, qty, proceeds, comm, comm_ccy, is_fx in cur.fetchall():
        d, ccy = _d(d), (ccy or "").upper()
        if bool(is_fx) and sym and "." in sym and qty is not None:
            # conversione «EUR.USD»: si compra/vende la prima valuta, si paga nella seconda
            out.append((d, sym.split(".")[0].upper(), float(qty)))
        if proceeds is not None:
            out.append((d, ccy, float(proceeds)))
        if comm:
            out.append((d, (comm_ccy or ccy).upper(), float(comm)))
    return sorted(out)


def _cassa_nativa(flussi, d: date) -> dict[str, float]:
    n: dict[str, float] = {}
    for fd, ccy, a in flussi:
        if fd <= d:
            n[ccy] = n.get(ccy, 0.0) + a
    return n


def _cambi_ibkr(conn, d: date, valuta: str, dialect: str) -> dict[str, float]:
    """Cambi valuta→X che IBKR dichiara il giorno d: fxRateToBase delle posizioni a base
    X; per l'EUR, in mancanza, il rapporto delle due serie NAV del giorno."""
    ph = _ph(dialect)
    cur = conn.cursor()
    cur.execute(
        "SELECT p.currency, p.fx_rate FROM positions p JOIN accounts a ON a.id = p.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' AND p.as_of_date = {ph} "
        f"AND p.base_currency = '{valuta}' AND p.fx_rate IS NOT NULL",
        (d.isoformat(),),
    )
    cambi: dict[str, float] = {valuta: 1.0}
    for ccy, fx in cur.fetchall():
        cambi.setdefault((ccy or "").upper(), float(fx))
    if "EUR" not in cambi:
        cur.execute(
            f"SELECT currency_ref, net_worth FROM net_worth_snapshots WHERE snapshot_date = {ph} "
            f"AND currency_ref IN ('EUR', '{valuta}')",
            (d.isoformat(),),
        )
        nav = {(v or "").upper(): float(x) for v, x in cur.fetchall() if x is not None}
        if nav.get("EUR") and valuta in nav:
            cambi["EUR"] = nav[valuta] / nav["EUR"]
    return cambi


def _mancanti(nativa: dict[str, float], cambi: dict[str, float]) -> list[str]:
    return sorted(k for k, v in nativa.items() if abs(v) > _SOGLIA_NATIVA and k not in cambi)


def _traduzione_bce(conn, flussi, valuta: str, base: date, fine: date) -> Optional[float]:
    """SOLO INFORMATIVA: la stessa traduzione ai fixing BCE (fx_rates, fixing <= d)."""
    cur = conn.cursor()
    fix: dict[str, list[tuple[date, float]]] = {}

    def R(ccy: str, d: date) -> Optional[float]:
        if ccy == "EUR":
            return 1.0
        if not re.fullmatch(r"[A-Z]{3}", ccy):
            return None
        if ccy not in fix:
            cur.execute(f"SELECT date, rate_to_eur FROM fx_rates WHERE currency = '{ccy}' "
                        "ORDER BY date")
            fix[ccy] = [(_d(x), float(y)) for x, y in cur.fetchall()]
        prima = [v for x, v in fix[ccy] if x <= d]
        return prima[-1] if prima else None

    def r(ccy: str, d: date) -> Optional[float]:
        a, b = R(ccy, d), R(valuta, d)
        return None if a is None or b is None else b / a

    na, nf = _cassa_nativa(flussi, base), _cassa_nativa(flussi, fine)
    t = 0.0
    for k in set(na) | set(nf):
        if k == valuta:
            continue
        ra, rf = r(k, base), r(k, fine)
        if ra is None or rf is None:
            return None
        t += nf.get(k, 0.0) * rf - na.get(k, 0.0) * ra
        for fd, kk, a in flussi:
            if kk == k and base < fd <= fine:
                rt = r(k, fd)
                if rt is None:
                    return None
                t -= a * rt
    return t


def _bce_o_none(conn, flussi, valuta: str, base: date, fine: date) -> Optional[float]:
    """La riga BCE e' solo informativa: senza fixing (o senza tabella) non si stampa."""
    try:
        return _traduzione_bce(conn, flussi, valuta, base, fine)
    except Exception:  # tabella fx_rates assente (stand-in): nessuna informazione
        try:
            conn.rollback()
        except Exception:
            pass
        return None


def traduzione_ibkr(conn, start: date, end: date, valuta: str,
                    dialect: str = "postgres") -> dict[str, Any]:
    """Esegue il cancello con la traduzione ai cambi IBKR (vedi docstring del modulo).

    Ritorna {"stato": "NON_SERVE" | "APPLICATA" | "NON_APPLICABILE", ...}:
      * NON_SERVE: nessuna valuta ≠ X in cassa alle due date estreme (r = cancello puro);
      * APPLICATA: r = cancello sulla finestra (eventualmente con base spostata),
        `traduzione`, `residuo_dopo`, `base_spostata_da`;
      * NON_APPLICABILE: `motivo`, `prima_data` (o None), r = cancello sulla finestra
        effettiva (per stampare il residuo prima della traduzione).
    """
    r = cash_components(conn, start, end, dialect=dialect, valuta=valuta)
    if r["saltato"]:
        return {"stato": "SALTATO", "r": r}
    flussi = _flussi_nativi(conn)
    base, fine = r["cash_start_date"], r["cash_end_date"]
    na, nf = _cassa_nativa(flussi, base), _cassa_nativa(flussi, fine)
    estere = sorted({k for n in (na, nf) for k, v in n.items()
                     if k != valuta and abs(v) > _SOGLIA_NATIVA})
    info = {"r": r, "estere": estere, "cassa_nativa_fine": nf,
            "traduzione_bce": _bce_o_none(conn, flussi, valuta, base, fine)}
    if not estere:
        return {"stato": "NON_SERVE", **info}
    cambi_fine = _cambi_ibkr(conn, fine, valuta, dialect)
    if _mancanti(nf, cambi_fine):
        return {"stato": "NON_APPLICABILE", **info,
                "prima_data": _prima_data_con_cambi(conn, valuta, date.min, dialect),
                "motivo": f"alla fine {fine.isoformat()} mancano i cambi IBKR a base "
                          f"{valuta} per {', '.join(_mancanti(nf, cambi_fine))}"}
    # base: la prima data X >= base effettiva con i cambi IBKR per la sua cassa
    serie = [d for d, _c in _cassa_serie(conn, valuta, dialect) if base <= d < fine]
    nuova_base, cambi_base = None, None
    for d in serie:
        cb = _cambi_ibkr(conn, d, valuta, dialect)
        if not _mancanti(_cassa_nativa(flussi, d), cb):
            nuova_base, cambi_base = d, cb
            break
    if nuova_base is None:
        prima = _prima_data_con_cambi(conn, valuta, base, dialect)
        return {"stato": "NON_APPLICABILE", **info, "prima_data": prima,
                "motivo": f"nessuno snapshot {valuta} fra {base.isoformat()} e "
                          f"{fine.isoformat()} (escluso) ha i cambi IBKR a base {valuta} "
                          f"per tutta la cassa ({', '.join(estere)}): le posizioni a base "
                          f"{valuta} ci sono "
                          + (f"dal {prima.isoformat()}" if prima else "in nessuna data")}
    spostata_da = None
    if nuova_base != base:
        spostata_da = base
        r = cash_components(conn, nuova_base, fine, dialect=dialect, valuta=valuta)
        r["richiesta"] = (start, end)   # la riga «Finestra richiesta» mostra la richiesta vera
        info["r"] = r
        info["traduzione_bce"] = _bce_o_none(conn, flussi, valuta, nuova_base, fine)
        na = _cassa_nativa(flussi, nuova_base)
    v_base = sum(v * cambi_base[k] for k, v in na.items() if abs(v) > _SOGLIA_NATIVA)
    v_fine = sum(v * cambi_fine[k] for k, v in nf.items() if abs(v) > _SOGLIA_NATIVA)
    spiegato = sum(r["componenti"].values())
    return {
        "stato": "APPLICATA", **info, "base_spostata_da": spostata_da,
        "cambi_base": {k: cambi_base[k] for k in sorted(na) if abs(na[k]) > _SOGLIA_NATIVA},
        "cambi_fine": {k: cambi_fine[k] for k in sorted(nf) if abs(nf[k]) > _SOGLIA_NATIVA},
        "traduzione": v_fine - v_base - spiegato,
        "residuo_dopo": (r["cash_end"] - v_fine) - (r["cash_start"] - v_base),
    }


def _prima_data_con_cambi(conn, valuta: str, dopo: date, dialect: str) -> Optional[date]:
    ph = _ph(dialect)
    cur = conn.cursor()
    cur.execute(
        f"SELECT MIN(as_of_date) FROM positions WHERE base_currency = '{valuta}' "
        f"AND as_of_date >= {ph}",
        (dopo.isoformat(),),
    )
    x = cur.fetchone()[0]
    return _d(x) if x is not None else None


# --- CLI --------------------------------------------------------------------

def _connect_postgres():
    """Connessione a Postgres dalle env (.env). Nessun segreto nel codice."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    import os

    import psycopg

    user = os.environ["POSTGRES_USER"]
    password = os.environ["POSTGRES_PASSWORD"]
    dbname = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return psycopg.connect(f"postgresql://{user}:{password}@{host}:{port}/{dbname}")


def format_report(r: dict, esito: dict) -> str:
    """Rapporto leggibile: ogni componente, il residuo, la tolleranza, l'esito."""
    v = r.get("valuta", "EUR")
    righe = [
        f"=== CANCELLO CASSA — riconciliazione dei movimenti del broker — serie {v} ===",
        _riga_finestra(r),
        f"Cassa osservata: {r['cash_start']:>14,.2f} → {r['cash_end']:>14,.2f} {v} "
        f"(Δ {r['delta_cash']:+,.2f})",
        "",
        "Movimenti che dovrebbero spiegare il Δ (segni della fonte):",
    ]
    for key, valore in r["componenti"].items():
        righe.append(f"  {COMPONENT_LABELS[key]:<34} {valore:>14,.2f}")
    righe += [
        f"  {'—' * 34} {'—' * 14}",
        f"  {'somma spiegata':<34} {esito['spiegato']:>14,.2f}",
        "",
        f"RESIDUO NON SPIEGATO: {esito['residuo']:+,.4f} {v}   "
        f"tolleranza ±{esito['tol_eur']:,.2f} {v} "
        f"(max {TOL_EUR_FLOOR:.2f} / {TOL_REL_VOLUME * 100:.2f}% di "
        f"{esito['volume_lordo']:,.2f} di volume lordo)",
        f"Residuo atteso ≠ 0: è la rivalutazione in {v} della cassa in valuta estera "
        "(fxTranslationGainLoss di IBKR), che non è un movimento.",
        "",
        f"Operazioni su titoli: {r['n_operazioni']}   "
        f"conversioni valutarie escluse da acquisti/vendite: "
        f"{r['n_conversioni_valutarie']}",
    ]
    if r["n_operazioni_non_regolate"]:
        righe.append(
            f"⚠️  {r['n_operazioni_non_regolate']} operazioni eseguite entro la fine "
            "ma regolate DOPO: possono spostare il residuo di tutto il loro importo."
        )
    esclusi = {k: v for k, v in r["esclusi_null"].items() if v}
    if esclusi:
        righe.append(
            f"⚠️  righe ESCLUSE perché senza importo in {v} (cambio assente): "
            + ", ".join(f"{k}={v}" for k, v in esclusi.items())
        )
    righe.append("")
    righe.append("✅ PASS" if esito["overall"] else "❌ FAIL — NON allargare la "
                 "tolleranza: un cancello che passa sempre è inutile. Cerca la causa.")
    return "\n".join(righe)


def _riga_finestra(r: dict) -> str:
    """La finestra EFFETTIVA (sempre stampata) e perché è diversa da quella chiesta."""
    s, e = r["richiesta"]
    testo = (f"Finestra richiesta: {s.isoformat()} → {e.isoformat()}\n"
             f"Finestra effettiva: base "
             f"{r['cash_start_date'].isoformat()} → fine {r['cash_end_date'].isoformat()}")
    if r.get("vincolo_altra_base"):
        testo += (f" (base spostata dopo l'ultima riga a base ≠ {r['valuta']} del "
                  f"{r['vincolo_altra_base'].isoformat()})")
    return testo


def _righe_traduzione(t: dict, esito: dict) -> list[str]:
    r, v = t["r"], t["r"]["valuta"]
    righe = ["", f"TRADUZIONE della cassa in valuta estera ({', '.join(t['estere'])}) "
                 f"ai cambi di IBKR:"]
    if t["stato"] == "APPLICATA":
        if t["base_spostata_da"]:
            righe.append(f"  base spostata dal {t['base_spostata_da'].isoformat()} al "
                         f"{r['cash_start_date'].isoformat()}: primo snapshot {v} con i cambi "
                         f"IBKR a base {v} per tutta la cassa")
        fmt = lambda c: ", ".join(f"{k} {x:.6f}" for k, x in c.items())
        righe += [
            f"  cambi IBKR alla base: {fmt(t['cambi_base'])}; alla fine: {fmt(t['cambi_fine'])}",
            f"  residuo PRIMA della traduzione: {esito['residuo']:+,.4f} {v}",
            f"  traduzione (cambi IBKR):        {t['traduzione']:+,.4f} {v}",
            f"  residuo DOPO la traduzione:     {t['residuo_dopo']:+,.4f} {v}   "
            f"(tolleranza ±{esito['tol_eur']:,.2f} {v}, invariata) ← decide l'esito",
        ]
    else:
        righe += [f"  ⚪ NON APPLICABILE — {t['motivo']}.",
                  "  Si applichera' alle finestre con base "
                  + (f">= {t['prima_data'].isoformat()}" if t["prima_data"]
                     else "nel primo giorno con posizioni a base " + v)
                  + f". Residuo PRIMA della traduzione: {esito['residuo']:+,.4f} {v} "
                  "(NON verificato: non e' un PASS)."]
    bce = t.get("traduzione_bce")
    if bce is not None:
        righe.append(f"  (informativo) traduzione ai fixing BCE: {bce:+,.4f} {v} → residuo "
                     f"{esito['residuo'] - bce:+,.4f} {v}: non decide (scarto IBKR-BCE sulla cassa)")
    return righe


def esegui_valuta(conn, start: date, end: date, valuta: str, dialect: str,
                  oggi: Optional[date] = None) -> int:
    """Una esecuzione del cancello per una valuta: 0 PASS/SALTATO/NON APPLICABILE (non
    scaduto), 1 FAIL o NON APPLICABILE scaduto."""
    oggi = oggi or clock.today()
    t = traduzione_ibkr(conn, start, end, _valuta_valida(valuta), dialect)
    r = t["r"]
    if r["saltato"]:
        print(f"=== CANCELLO CASSA — serie {r['valuta']} ===\n"
              f"Finestra richiesta {start.isoformat()} → {end.isoformat()}: SALTATO — "
              f"{r['saltato']}. Nessuna conversione tentata.\n")
        return 0
    esito = evaluate_cash_gate(r["delta_cash"], r["componenti"])
    testo = format_report(r, esito)
    if t["stato"] == "NON_SERVE":
        print(testo + "\n")
        return 0 if esito["overall"] else 1
    # l'esito del cancello puro (ultima riga del rapporto) e' sostituito da quello
    # dopo la traduzione, o da NON APPLICABILE
    corpo = testo.rsplit("\n", 1)[0]
    righe = _righe_traduzione(t, esito)
    if t["stato"] == "NON_APPLICABILE":
        # scadenza: dalla prima data con posizioni a base X (o, se non ce n'e' nessuna,
        # dalla base della finestra) + SCADENZA_NA_GIORNI
        rif = t["prima_data"] or r["cash_start_date"]
        scade = rif + timedelta(days=SCADENZA_NA_GIORNI)
        if oggi > scade:
            print("\n".join([corpo, *righe, "",
                             f"❌ FAIL — N/A scaduto: i tassi IBKR a base {r['valuta']} dovevano "
                             f"esserci dal {rif.isoformat()} (tolleranza {SCADENZA_NA_GIORNI} "
                             f"giorni, scaduta il {scade.isoformat()}). Cerca la valuta in cassa "
                             "senza posizioni / senza fxRateToBase."]) + "\n")
            return 1
        print("\n".join([corpo, *righe, "",
                         f"⚪ NON APPLICABILE (exit 0 fino al {scade.isoformat()}, poi FAIL) — "
                         f"la cassa {r['valuta']} non e' verificata in questa finestra; vedi "
                         "motivo sopra."]) + "\n")
        return 0
    ok = abs(t["residuo_dopo"]) <= esito["tol_eur"]
    print("\n".join([corpo, *righe, "",
                     "✅ PASS (dopo la traduzione ai cambi IBKR)" if ok else
                     "❌ FAIL — residuo oltre la tolleranza anche dopo la traduzione: NON "
                     "allargarla, cerca il movimento mancante."]) + "\n")
    return 0 if ok else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cancello cassa: Δcassa osservata vs somma dei movimenti (PASS/FAIL).",
    )
    parser.add_argument(
        "--start", required=True,
        help="Data di BASE YYYY-MM-DD = ultimo giorno del periodo PRECEDENTE "
             "(per il 2026: 2025-12-31).",
    )
    parser.add_argument("--end", required=True, help="Fine del periodo YYYY-MM-DD.")
    parser.add_argument(
        "--valuta", action="append", default=None, metavar="XXX",
        help="Serie da riconciliare (ripetibile). Senza: ogni valuta presente negli "
             "snapshot, una esecuzione ciascuna.",
    )
    parser.add_argument(
        "--sqlite", default=None, metavar="PATH",
        help="Esegue su uno stand-in SQLite invece di Postgres (verifica "
             "riproducibile senza toccare il database).",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """Cancello cassa; su Postgres ogni esecuzione e' registrata in `job_runs` (job
    `gate-cassa`). Le controprove su uno stand-in SQLite (`--sqlite`) non si registrano."""
    args = _parser().parse_args(argv)
    return jobs.recorded("gate-cassa", lambda: _main(argv), enabled=not args.sqlite)


def _main(argv: Optional[list[str]] = None) -> int:
    args = _parser().parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)

    if args.sqlite:
        import sqlite3

        conn = sqlite3.connect(args.sqlite)
        dialect = "sqlite"
    else:
        conn = _connect_postgres()
        dialect = "postgres"

    try:
        valute = ([_valuta_valida(v) for v in args.valuta] if args.valuta
                  else valute_presenti(conn))
        if not valute:
            print("Cancello cassa: nessuna serie NAV in DB (nessun broker): niente da controllare.")
            return 0
        esiti = [esegui_valuta(conn, start, end, v, dialect) for v in valute]
    except ValueError as exc:
        # fail pulito e parlante, non un traceback
        print(f"❌ Impossibile eseguire il cancello: {exc}")
        return 2
    finally:
        conn.close()
    return max(esiti)


if __name__ == "__main__":
    raise SystemExit(main())
