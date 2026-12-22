"""CANCELLO DELLA VISTA IN VALUTA.

I cancelli esistenti (check_gate, check_gate_storico/PortfolioAnalyst,
check_gate_cassa) validano il REGISTRO in EUR contro cio' che IBKR dichiara.
La vista in CHF e' una trasformazione deterministica di quel registro e NON ha
un riscontro esterno (PortfolioAnalyst e' in EUR, il report dichiara la valuta del conto). Questo
cancello la valida in tre modi:

  (a) proprieta' algebriche: NAV_ccy = NAV_EUR x R(t1); allocazione = ricalcolo
      indipendente in ogni vista e quote che sommano a 100 (esatto), quote fra le
      viste entro TOL_PCT_FRA_VISTE;
      Sum per banca = totale liquidita';
  (b) RICALCOLO INDIPENDENTE di versato, TWR e XIRR in ccy: codice scritto qui,
      che NON importa analytics.twr / analytics.xirr / analytics.valuta;
  (c) sanita' dei fixing, l'unico input nuovo: coerenti col registro (i movimenti
      bancari in ccy sono convertiti dal backfill BCE: amount/amount_base deve
      ridare il fixing del giorno), senza salti anomali, e freschi.

(c) e' cio' che fa fallire la CONTROPROVA: un fixing manomesso passerebbe (a) e
(b), perche' API e ricalcolo leggerebbero lo stesso numero sbagliato.

Registro nativo-prima (possono esistere piu' serie NAV per data):
  (a) diventa «il NAV servito in ccy e' la riga NATIVA in ccy quando esiste,
      altrimenti l'altra x fixing» — la scelta e' RICALCOLATA qui, senza importare
      analytics/valuta.py;
  (b) il ricalcolo indipendente applica la stessa scelta e legge la base DI RIGA;
  (d) COERENZA FRA SERIE: sulle date con entrambe le righe (ccy e EUR),
      |NAV_ccy(d) − NAV_EUR(d) x R(ccy,d)| / NAV_EUR(d) sotto SOGLIA_CUCITURA:
      due dichiarazioni indipendenti di IBKR contro i fixing BCE. Soglia 1,5%.

Uso (stack su; schedulato accanto al cancello della cassa):
    python -m analytics.check_gate_valuta --ccy CHF
Exit 0 = PASS, 1 = FAIL, 2 = impossibile eseguire.
"""

from __future__ import annotations

import argparse
import bisect
import math
from datetime import date, timedelta
from typing import Any, Optional

from api import queries as q
from core import clock, jobs, settings

RANGES = ("1M", "6M", "YTD", "1A", "MAX")
TOL_MONETA = 0.01
TOL_RENDIMENTO = 1e-9
TOL_PCT = 1e-9
# Quote dell'allocazione FRA viste (EUR vs ccy): con posizioni a base ≠ EUR la regola
# del registro nativo-prima usa in una vista il valore IBKR (scorciatoia di base o nativa) e
# nell'altra il fixing BCE, quindi le quote si spostano dello scarto IBKR-BCE pesato.
# Tolleranza scelta: 0,25 punti.
TOL_PCT_FRA_VISTE = 0.25
# fixing implicito nel registro vs fixing BCE: amount_base e' arrotondato a 4
# decimali, quindi su importi >= 10 lo scarto relativo resta sotto 1e-5; 5e-4
# lascia margine e prende qualunque manomissione > 0,05%.
TOL_FIXING_REGISTRO = 5e-4
MIN_IMPORTO_RISCONTRO = 10.0
# salto massimo tra due fixing consecutivi nel periodo coperto dal NAV. Il CHF
# si muove raramente oltre l'1% al giorno (eccezione storica: 15/01/2015).
SALTO_MAX = 0.03
STALE_GIORNI = 5
# (d) scarto relativo massimo fra le due serie NAV nella stessa data. Lo scarto
# piu' grande atteso cade in un giorno in cui il fixing BCE delle 14:15 e la
# chiusura IBKR cadono a cavallo di un forte movimento EUR/CHF (scarto identico su cassa e titoli = solo cambio).
# 1,5% lascia passare quei giorni, e una serie manomessa del 2% resta rossa
# (2% x R(CHF) ~ 1,87%). Una soglia piu' stretta, come 0,3%, darebbe FAIL falsi.
SOGLIA_CUCITURA = 0.015
EUR = "EUR"


def _d(x: Any) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def _codice(ccy: str) -> str:
    c = (ccy or "").strip().upper()
    if len(c) != 3 or not c.isalpha():
        raise ValueError(f"codice valuta non valido: {ccy!r}")
    return c


# --- lettura indipendente ---------------------------------------------------------

class _Fixing:
    """Fixing BCE di ccy con fallback <= data (implementazione indipendente)."""

    def __init__(self, conn: Any, ccy: str):
        cur = conn.cursor()
        cur.execute(
            f"SELECT date, rate_to_eur FROM fx_rates WHERE currency = '{ccy}' ORDER BY date"
        )
        righe = [(_d(r[0]), float(r[1])) for r in cur.fetchall()]
        self.date = [d for d, _ in righe]
        self.val = [v for _, v in righe]

    def __call__(self, d: date) -> Optional[float]:
        i = bisect.bisect_right(self.date, d) - 1
        return self.val[i] if i >= 0 else None

    def data_di(self, d: date) -> Optional[date]:
        i = bisect.bisect_right(self.date, d) - 1
        return self.date[i] if i >= 0 else None


class _Cambi:
    """Fixing di piu' valute, caricati alla prima richiesta (indipendente)."""

    def __init__(self, conn: Any):
        self._conn = conn
        self._f: dict[str, _Fixing] = {}

    def __call__(self, valuta: str, d: date) -> Optional[float]:
        v = _codice(valuta)
        if v == EUR:
            return 1.0
        if v not in self._f:
            self._f[v] = _Fixing(self._conn, v)
        return self._f[v](d)

    def in_ccy(self, importo: float, da: str, ccy: str, d: date) -> Optional[float]:
        """importo in `da` -> ccy via EUR (pivot BCE); None se manca un fixing."""
        if da == ccy:
            return importo
        r_da, r_ccy = self(da, d), self(ccy, d)
        if r_da is None or r_ccy is None:
            return None
        return importo / r_da * r_ccy


def _allocazione_indipendente(conn: Any, vista: str,
                              cambi: "_Cambi") -> dict[str, tuple[float, float]]:
    """{symbol: (valore in vista, quota %)} delle posizioni dell'ultima data, con la
    regola nativo-prima riscritta qui (NON importa analytics/valuta.py): base di riga
    se e' gia' nella vista, nativo se la posizione e' nella vista, altrimenti la base
    convertita al fixing BCE della data; base NULL vale 0 come nell'API."""
    cur = conn.cursor()
    cur.execute(
        "SELECT symbol, currency, market_value, market_value_base, base_currency, "
        "as_of_date FROM positions WHERE as_of_date = (SELECT MAX(as_of_date) FROM positions)"
    )
    valori: dict[str, float] = {}
    for sym, cur_nat, mv, base, base_ccy, as_of in cur.fetchall():
        base_v = float(base) if base is not None else 0.0
        base_ccy = (base_ccy or "").upper()
        if base_ccy == vista:
            v = base_v
        elif (cur_nat or "").upper() == vista and mv is not None:
            v = float(mv)
        else:
            v = cambi.in_ccy(base_v, base_ccy, vista, _d(as_of)) or 0.0
        valori[sym] = v
    tot = sum(valori.values())
    return {s: (v, (v / tot * 100.0) if tot > 0 else 0.0) for s, v in valori.items()}


def _snapshot_per_data(conn: Any) -> dict[date, dict[str, float]]:
    """{data: {valuta: NAV}}: tutte le serie, nessuna scelta (lettura indipendente)."""
    cur = conn.cursor()
    cur.execute("SELECT snapshot_date, currency_ref, net_worth FROM net_worth_snapshots")
    out: dict[date, dict[str, float]] = {}
    for d, v, nav in cur.fetchall():
        out.setdefault(_d(d), {})[(v or "").strip().upper()] = float(nav)
    return out


def _nav_atteso(righe: dict[str, float], ccy: str, cambi: "_Cambi", d: date):
    """Proprieta' (a): nativa in ccy se c'e', altrimenti EUR x fixing,
    altrimenti la prima valuta in ordine alfabetico convertita. (valore, origine)."""
    if ccy in righe:
        return righe[ccy], ccy
    origine = EUR if EUR in righe else sorted(righe)[0]
    return cambi.in_ccy(righe[origine], origine, ccy, d), origine


def _serie_indipendenti(conn: Any, ccy: str, R: _Fixing, cambi: Optional["_Cambi"] = None):
    cambi = cambi or _Cambi(conn)
    per_data = _snapshot_per_data(conn)
    scelte = [(d, _nav_atteso(per_data[d], ccy, cambi, d)) for d in sorted(per_data)]
    # prefisso a NAV 0 sulla riga SCELTA (prima della conversione)
    grezzi = []
    for d, (v, origine) in scelte:
        nativo = per_data[d][origine]
        grezzi.append((d, nativo, v))
    while grezzi and grezzi[0][1] == 0.0:
        grezzi.pop(0)
    navs = [(d, v) for d, _n, v in grezzi if v is not None]
    cur = conn.cursor()
    cur.execute(
        "SELECT t.date, t.amount, t.currency, t.amount_base, t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id WHERE a.source = 'ibkr' "
        "AND t.category IN ('deposit', 'withdrawal') AND t.amount_base IS NOT NULL"
    )
    flussi = []
    for d, amt, cur_nat, base, base_ccy in cur.fetchall():
        d = _d(d)
        base_ccy = (base_ccy or "").upper()
        if base_ccy == ccy:
            flussi.append((d, float(base)))
        elif (cur_nat or "").upper() == ccy:
            flussi.append((d, float(amt)))
        else:
            v = cambi.in_ccy(float(base), base_ccy, ccy, d)
            if v is not None:
                flussi.append((d, v))
    return navs, sorted(flussi)


def _start(range_str: str, t1: date, primo: date) -> date:
    return {
        "1M": t1 - timedelta(days=30), "6M": t1 - timedelta(days=182),
        "YTD": date(t1.year, 1, 1), "1A": t1 - timedelta(days=365), "MAX": primo,
    }[range_str]


def _primo_acquisto(conn: Any) -> Optional[date]:
    """Primo acquisto di titoli, ricavato qui in modo indipendente dall'API."""
    r = conn.cursor()
    r.execute("SELECT trade_date FROM trades WHERE COALESCE(asset_category, '') <> 'CASH' "
              "AND NOT is_fx_conversion ORDER BY trade_date LIMIT 1")
    riga = r.fetchone()
    return _d(riga[0]) if riga else None


def _twr_xirr_versato(navs, flussi, range_str, primo_acquisto: Optional[date] = None):
    t1 = navs[-1][0]
    # le prestazioni di MAX partono dal giorno prima del primo acquisto
    primo = navs[0][0] if primo_acquisto is None else max(navs[0][0], primo_acquisto - timedelta(days=1))
    start = _start(range_str, t1, primo)
    base_d, base_v = navs[0]
    for d, v in navs:
        if d <= start:
            base_d, base_v = d, v
    date_nav = [d for d, _ in navs]
    allineati: dict[date, float] = {}
    for d, a in flussi:
        i = bisect.bisect_left(date_nav, d)
        if i < len(date_nav):
            allineati[date_nav[i]] = allineati.get(date_nav[i], 0.0) + a
    idx, cur = {}, 1.0
    for i, (d, v) in enumerate(navs):
        if i:
            cur *= v / (navs[i - 1][1] + allineati.get(d, 0.0))
        idx[d] = cur
    twr = idx[t1] / idx[base_d] - 1.0
    nel_range = [(d, a) for d, a in flussi if base_d < d <= t1]
    # versato: su MAX tutti i flussi fino a t1 (anche quelli dentro il primo snapshot),
    # altrove quelli dopo la base del range
    if range_str == "MAX":
        versato = sum(a for d, a in flussi if d <= t1)
    else:
        versato = sum(a for d, a in flussi if base_d < d <= t1)
    cfs = [(base_d, -base_v)] + [(d, -a) for d, a in nel_range] + [(t1, navs[-1][1])]

    def npv(r: float) -> float:
        return sum(c / (1.0 + r) ** ((d - cfs[0][0]).days / 365.0) for d, c in cfs)

    lo, hi = -0.99, 10.0
    if npv(lo) * npv(hi) > 0:
        return twr, float("nan"), versato
    for _ in range(400):
        mid = (lo + hi) / 2.0
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return twr, (lo + hi) / 2.0, versato


# --- il cancello --------------------------------------------------------------------

def esegui(conn: Any, ccy: str, *, oggi: Optional[date] = None) -> list[dict[str, Any]]:
    """Esegue tutti i controlli; ritorna [{nome, ok, dettaglio}]."""
    ccy = _codice(ccy)
    oggi = oggi or clock.today()
    R = _Fixing(conn, ccy)
    cambi = _Cambi(conn)
    per_data = _snapshot_per_data(conn)
    out: list[dict[str, Any]] = []

    def esito(nome: str, ok: bool, dettaglio: str) -> None:
        out.append({"nome": nome, "ok": bool(ok), "dettaglio": dettaglio})

    # (a) NAV servito = riga nativa in ccy se c'e', altrimenti l'altra x fixing
    #     (sul registro tutto EUR e' NAV_EUR x R(t1))
    peggio = 0.0
    for rg in RANGES:
        c = q.get_summary(conn, rg, ccy=ccy)
        t1 = _d(q.get_timeseries(conn, rg, ccy=ccy)["points"][-1]["date"])
        atteso, _origine = _nav_atteso(per_data[t1], ccy, cambi, t1)
        peggio = max(peggio, abs(c["nav"] - atteso))
    esito("nav_per_fixing", peggio <= TOL_MONETA,
          f"max |NAV_{ccy} − (nativo {ccy} o NAV_altra×fixing)(t1)| = {peggio:.6f} "
          f"(tol {TOL_MONETA})")

    # (b) ricalcolo indipendente
    navs, flussi = _serie_indipendenti(conn, ccy, R, cambi)
    d_twr = d_xirr = d_ver = 0.0
    for rg in RANGES:
        twr, xirr, versato = _twr_xirr_versato(navs, flussi, rg, _primo_acquisto(conn))
        api = q.get_summary(conn, rg, ccy=ccy)
        d_twr = max(d_twr, abs(api["twr"] - twr))
        if not (math.isnan(xirr) and math.isnan(api["xirr"])):
            d_xirr = max(d_xirr, abs(api["xirr"] - xirr))
        d_ver = max(d_ver, abs(api["versato_netto"] - versato))
    esito("twr_xirr_indipendente", d_twr <= TOL_RENDIMENTO and d_xirr <= TOL_RENDIMENTO,
          f"max |ΔTWR| = {d_twr:.2e}, max |ΔXIRR| = {d_xirr:.2e} (tol {TOL_RENDIMENTO:g})")
    esito("versato_indipendente", d_ver <= TOL_MONETA,
          f"max |Δversato| = {d_ver:.6f} (tol {TOL_MONETA})")

    # (a) allocazione: DENTRO ogni vista resta ESATTA (API = ricalcolo indipendente
    # con la regola nativo-prima, quote che sommano a 100); FRA le viste le quote possono differire
    # (posizioni a base CHF: in vista EUR la scorciatoia nativa usa il valore IBKR in
    # EUR, le altre righe il fixing BCE) entro TOL_PCT_FRA_VISTE, misura stampata.
    viste = [EUR] if ccy == EUR else [EUR, ccy]
    api_alloc = {v: q.get_allocation(conn, ccy=v) for v in viste}
    d_val = d_quota = d_somma = 0.0
    for v in viste:
        atteso = _allocazione_indipendente(conn, v, cambi)
        got = {h["symbol"]: h for h in api_alloc[v]["holdings"]}
        if set(got) != set(atteso):
            d_val = math.inf
            continue
        for sym, (val, pct) in atteso.items():
            d_val = max(d_val, abs(got[sym]["value"] - val))
            d_quota = max(d_quota, abs(got[sym]["pct"] - pct))
        if got:
            d_somma = max(d_somma, abs(sum(h["pct"] for h in got.values()) - 100.0))
    esito("allocazione_ricalcolo", d_val <= TOL_PCT and d_quota <= TOL_PCT,
          f"viste {'/'.join(viste)}: max |Δvalore| = {d_val:.2e}, max |Δquota| = "
          f"{d_quota:.2e} punti vs ricalcolo indipendente (tol {TOL_PCT:g})")
    esito("allocazione_somma_100", d_somma <= TOL_PCT,
          f"max |Σ quote − 100| = {d_somma:.2e} (tol {TOL_PCT:g})")
    pe = {h["symbol"]: h["pct"] for h in api_alloc[EUR]["holdings"]}
    d_pct = max((abs(h["pct"] - pe[h["symbol"]]) for h in api_alloc[viste[-1]]["holdings"]
                 if h["symbol"] in pe), default=0.0)
    esito("allocazione_fra_viste", d_pct <= TOL_PCT_FRA_VISTE,
          f"max |quota_{ccy} − quota_EUR| = {d_pct:.4f} punti (tol {TOL_PCT_FRA_VISTE} "
          "punti: scorciatoia nativa vs fixing BCE)")

    # (a) liquidita': somma per banca = totale
    lc = q.get_liquidity(conn, "MAX", ccy=ccy)
    d_liq = abs(sum(b["balance_value"] for b in lc["by_bank"]) - lc["total"])
    esito("liquidita_somma", d_liq <= TOL_MONETA,
          f"|Σ per banca − totale| = {d_liq:.6f} (tol {TOL_MONETA})")

    # (c1) fixing coerenti col registro (movimenti bancari in ccy, backfill BCE)
    cur = conn.cursor()
    cur.execute(
        "SELECT t.date, t.amount, t.amount_base FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id WHERE a.source = 'enablebanking' "
        f"AND t.currency = '{ccy}' AND t.amount_base IS NOT NULL "
        # amount/amount_base ridà il fixing solo se la base di riga e' l'EUR
        "AND t.base_currency = 'EUR'"
    )
    n = 0
    peggio_rel = 0.0
    for d, amt, base in cur.fetchall():
        amt, base = float(amt), float(base)
        if abs(amt) < MIN_IMPORTO_RISCONTRO or base == 0.0 or R(_d(d)) is None:
            continue
        n += 1
        peggio_rel = max(peggio_rel, abs(amt / base / R(_d(d)) - 1.0))
    if n == 0:
        esito("fixing_vs_registro", True,
              f"nessun movimento bancario in {ccy} >= {MIN_IMPORTO_RISCONTRO:g} da confrontare")
    else:
        esito("fixing_vs_registro", peggio_rel <= TOL_FIXING_REGISTRO,
              f"{n} movimenti in {ccy}: max scarto relativo fixing implicito vs BCE "
              f"= {peggio_rel:.2e} (tol {TOL_FIXING_REGISTRO:g})")

    # (c2) nessun salto anomalo nel periodo coperto dal NAV
    primo = navs[0][0] if navs else oggi
    salto, dove = 0.0, None
    coppie = [(d, v) for d, v in zip(R.date, R.val) if d >= primo - timedelta(days=10)]
    for (d0, v0), (d1, v1) in zip(coppie, coppie[1:]):
        s = abs(v1 / v0 - 1.0)
        if s > salto:
            salto, dove = s, d1
    esito("fixing_senza_salti", salto <= SALTO_MAX,
          f"salto massimo tra fixing consecutivi = {salto * 100:.2f}%"
          + (f" il {dove.isoformat()}" if dove else "") + f" (max {SALTO_MAX * 100:.0f}%)")

    # (c3) fixing fresco rispetto all'ultimo NAV
    t1 = navs[-1][0] if navs else oggi
    fd = R.data_di(t1)
    fresco = fd is not None and (t1 - fd).days <= STALE_GIORNI
    esito("fixing_fresco", fresco,
          f"ultimo NAV {t1.isoformat()}, fixing usato "
          f"{fd.isoformat() if fd else 'nessuno'} (max {STALE_GIORNI} giorni)")

    # (d) coerenza fra serie: stessa data, due dichiarazioni di IBKR vs fixing BCE
    out.append(coerenza_fra_serie(per_data, ccy, cambi))
    return out


def coerenza_fra_serie(per_data: dict[date, dict[str, float]], ccy: str,
                       cambi: "_Cambi", soglia: float = SOGLIA_CUCITURA) -> dict[str, Any]:
    """(d) coerenza fra serie: max |NAV_V(d) − NAV_EUR(d)×R(V,d)| / NAV_EUR(d) sulle date
    con entrambe le righe (V = ccy; con ccy=EUR ogni altra valuta presente)."""
    altre = [ccy] if ccy != EUR else sorted({v for r in per_data.values() for v in r} - {EUR})
    peggio, dove, n = 0.0, None, 0
    for d in sorted(per_data):
        righe = per_data[d]
        if EUR not in righe or righe[EUR] == 0.0:
            continue
        for v in altre:
            if v not in righe:
                continue
            r = cambi(v, d)
            if r is None:
                continue
            n += 1
            scarto = abs(righe[v] - righe[EUR] * r) / abs(righe[EUR])
            if scarto > peggio:
                peggio, dove = scarto, (d, v)
    if n == 0:
        return {"nome": "coerenza_fra_serie", "ok": True,
                "dettaglio": f"nessuna data con due serie ({'/'.join(altre) or '-'} e EUR): "
                             "niente da confrontare"}
    return {"nome": "coerenza_fra_serie", "ok": peggio <= soglia,
            "dettaglio": f"{n} date con due serie: max scarto relativo {peggio * 100:.3f}% "
                         f"il {dove[0].isoformat()} ({dove[1]}) (soglia "
                         f"{soglia * 100:.1f}%)"}


def _connect():
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    import os

    import psycopg

    e = os.environ
    return psycopg.connect(
        f"postgresql://{e['POSTGRES_USER']}:{e['POSTGRES_PASSWORD']}@"
        f"{e.get('POSTGRES_HOST', 'localhost')}:{e.get('POSTGRES_PORT', '5432')}/"
        f"{e['POSTGRES_DB']}"
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Cancello della vista in valuta.")
    p.add_argument("--ccy", default=None,
                   help="valuta della vista da validare (default: ogni valuta selezionabile tranne EUR)")
    p.add_argument("--sqlite", default=None, metavar="PATH",
                   help="esegue su una copia SQLite invece di Postgres (controprove)")
    return p


def _has_returns(conn: Any) -> bool:
    """An install with banks only, or in its first days, has no return to compare."""
    cur = conn.cursor()
    cur.execute("SELECT COUNT(DISTINCT snapshot_date) FROM net_worth_snapshots")
    return cur.fetchone()[0] >= 2


def main(argv: Optional[list[str]] = None, *, conn: Any = None,
         oggi: Optional[date] = None) -> int:
    """Cancello della valuta; su Postgres ogni esecuzione e' registrata in `job_runs` (job
    `gate-valuta`). Connessione iniettata o `--sqlite` (controprove) non si registrano."""
    args = _parser().parse_args(argv)
    return jobs.recorded("gate-valuta", lambda: _main(argv, conn=conn, oggi=oggi),
                         enabled=conn is None and not args.sqlite)


def _main(argv: Optional[list[str]] = None, *, conn: Any = None,
          oggi: Optional[date] = None) -> int:
    args = _parser().parse_args(argv)
    proprio = conn is None
    try:
        if conn is None:
            if args.sqlite:
                import sqlite3

                conn = sqlite3.connect(args.sqlite)
            else:
                conn = _connect()
        # The register is in EUR: only the other currencies are converted views.
        viste = [args.ccy.upper()] if args.ccy else [
            c.upper() for c in settings.get("DISPLAY_CCY_ALLOWED") if c.upper() != "EUR"]
        if not viste or not args.ccy and not _has_returns(conn):
            print("Cancello valuta: niente da controllare (nessuna vista convertita, o meno di "
                  "due giorni di patrimonio).")
            return 0
        esiti = {ccy: esegui(conn, ccy, oggi=oggi) for ccy in viste}
    except Exception as exc:  # noqa: BLE001 - fail pulito e parlante
        print(f"❌ Impossibile eseguire il cancello della valuta: {exc}")
        return 2
    finally:
        if proprio and conn is not None:
            conn.close()
    ok = all(c["ok"] for controlli in esiti.values() for c in controlli)
    for ccy, controlli in esiti.items():
        print(f"=== CANCELLO VALUTA — vista {ccy} vs registro ===")
        for c in controlli:
            print(f"  {'✅' if c['ok'] else '❌'} {c['nome']:<26} {c['dettaglio']}")
    print("ESITO: ✅ PASS" if ok else
          "ESITO: ❌ FAIL — la vista in valuta non e' affidabile: cerca la causa "
          "(fixing BCE? conversione in api/queries?) prima di fidarti dei numeri.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
