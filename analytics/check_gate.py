"""CANCELLO delle metriche: confronto fra quelle calcolate da noi e quelle di IBKR.

Questo cancello confronta SEMPRE sul periodo **YTD (Year-to-Date)**: dal 1° gennaio
dell'anno corrente all'ultimo NAV disponibile. Inserisci i numeri **YTD** del tuo
conto IBKR (a mercato fermo) — NON il rendimento "dall'apertura del conto"/lifetime —
e ottieni subito il confronto con la tolleranza e un esito PASS/FAIL esplicito.

Per un'ispezione DIAGNOSTICA su tutti i periodi (1M/6M/YTD/1A/MAX) usa invece
`python -m analytics.reconcile_real`. NON usare i numeri MAX di reconcile_real per
questo cancello: qui si confronta YTD contro YTD.

Uso (con lo stack Docker su):
    .venv/bin/python -m analytics.check_gate --ibkr-twr 13.5 --ibkr-pnl 4000 --valuta EUR

  --ibkr-twr : TWR YTD di IBKR in PUNTI PERCENTUALI (es. 13.5 per +13,5%).
               Report IBKR "Performance" / "Time Weighted Return", periodo YTD.
  --ibkr-pnl : guadagno/P&L YTD di IBKR in EUR (es. 4000).

SERIE NATIVA: `--valuta` (obbligatoria) e' la valuta del report IBKR
con cui si confronta. Il cancello rifiuta di girare (exit 2) se nel periodo la serie
servita in quella valuta NON e' tutta nativa (`nav_segmenti` con un tratto convertito):
confrontare con IBKR un NAV convertito ai fixing BCE validerebbe il cambio, non il
calcolo. In quel caso si usa `check_gate_storico` su un periodo a serie nativa.

Tolleranze:
  - TWR:      ±0,5 punti percentuali (assoluti)
  - Guadagno: ±1% relativo

Esce con codice 0 se PASS, 1 se FAIL: in quel caso si diagnostica prima di fidarsi dei numeri.
"""

from __future__ import annotations

import argparse

# Il cancello confronta SEMPRE su questo periodo: cambiarlo è una decisione, non un dettaglio.
GATE_RANGE = "YTD"

# Tolleranze del cancello.
TOL_TWR_PP = 0.5      # punti percentuali assoluti
TOL_PNL_REL = 0.01    # 1% relativo


def evaluate_gate(
    our_twr_pp: float,
    our_pnl: float,
    ibkr_twr_pp: float,
    ibkr_pnl: float,
) -> dict:
    """Confronto puro (testabile) tra metriche nostre e IBKR.

    Args:
        our_twr_pp:  TWR nostro in punti percentuali (es. 8.4).
        our_pnl:     guadagno nostro in EUR.
        ibkr_twr_pp: TWR IBKR in punti percentuali.
        ibkr_pnl:    guadagno IBKR in EUR.

    Returns:
        dict con i delta, gli esiti per metrica e l'esito complessivo.
    """
    d_twr = abs(our_twr_pp - ibkr_twr_pp)
    twr_ok = d_twr <= TOL_TWR_PP

    rel_pnl = abs(our_pnl - ibkr_pnl) / abs(ibkr_pnl) if ibkr_pnl else float("inf")
    pnl_ok = rel_pnl <= TOL_PNL_REL

    return {
        "our_twr_pp": our_twr_pp,
        "ibkr_twr_pp": ibkr_twr_pp,
        "delta_twr_pp": d_twr,
        "twr_ok": twr_ok,
        "our_pnl": our_pnl,
        "ibkr_pnl": ibkr_pnl,
        "rel_pnl": rel_pnl,
        "pnl_ok": pnl_ok,
        "overall": twr_ok and pnl_ok,
    }


class SerieNonNativa(ValueError):
    """Nel periodo del cancello la serie servita non e' tutta nativa."""


def verifica_serie_nativa(nav_segmenti: list[dict], valuta: str) -> None:
    """Solleva SerieNonNativa se un tratto del periodo e' convertito, non nativo."""
    convertiti = [s for s in nav_segmenti if not s.get("nativa")]
    if convertiti:
        tratti = ", ".join(f"{s['dal']}→{s['al']} da {s['valuta_origine']}" for s in convertiti)
        raise SerieNonNativa(
            f"nel periodo {GATE_RANGE} la serie in {valuta} non e' nativa ({tratti}): "
            "il cancello confronterebbe un NAV convertito ai fixing BCE. Usa "
            "check_gate_storico su un periodo a serie nativa."
        )


def _our_numbers(valuta: str) -> tuple[float, float, str, str]:
    """Legge le metriche del periodo del cancello (GATE_RANGE) dal DB, riusando la
    STESSA logica dell'API (get_summary/get_timeseries) nella valuta del report IBKR,
    dopo aver verificato che la serie del periodo sia tutta nativa.

    Ritorna (twr in punti percentuali, guadagno nella valuta, data_inizio, data_fine).
    """
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    import os

    import psycopg

    from api.queries import get_summary, get_timeseries

    user = os.environ["POSTGRES_USER"]
    password = os.environ["POSTGRES_PASSWORD"]
    dbname = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    dsn = f"postgresql://{user}:{password}@{host}:{port}/{dbname}"
    with psycopg.connect(dsn) as conn:
        s = get_summary(conn, GATE_RANGE, ccy=valuta)
        ts = get_timeseries(conn, GATE_RANGE, ccy=valuta)
    verifica_serie_nativa(ts.get("nav_segmenti", []), valuta)
    points = ts.get("points", [])
    start = str(points[0]["date"]) if points else "?"
    end = str(points[-1]["date"]) if points else "?"
    return s["twr"] * 100.0, float(s["guadagno"]), start, end


def _format(r: dict, start: str, end: str) -> str:
    twr_v = "PASS" if r["twr_ok"] else "FAIL"
    pnl_v = "PASS" if r["pnl_ok"] else "FAIL"
    esito = (
        "✅ PASS — cancello superato: si può procedere alla fase successiva (dashboard)."
        if r["overall"]
        else "❌ FAIL — fermarsi e diagnosticare. NON costruire sopra numeri che non tornano."
    )
    return (
        f"=== CANCELLO — confronto {GATE_RANGE} (nostro vs IBKR) ===\n"
        f"Periodo: {GATE_RANGE} (Year-to-Date)   {start} → {end}\n"
        f"  -> i NOSTRI dati arrivano al {end}. In IBKR (Performance) imposta la DATA FINALE\n"
        f"     = {end} e periodo YTD (non lifetime/MAX), altrimenti confronti periodi diversi.\n\n"
        f"TWR       nostro={r['our_twr_pp']:.2f}%   IBKR={r['ibkr_twr_pp']:.2f}%   "
        f"|Δ|={r['delta_twr_pp']:.2f} pp   tol=±{TOL_TWR_PP} pp   -> {twr_v}\n"
        f"Guadagno  nostro={r['our_pnl']:,.2f} €  IBKR={r['ibkr_pnl']:,.2f} €  "
        f"Δrel={r['rel_pnl'] * 100:.2f}%   tol=±{TOL_PNL_REL * 100:.0f}%   -> {pnl_v}\n\n"
        f"ESITO: {esito}"
    )


def asof_warning(our_end: str, ibkr_asof: str | None) -> str:
    """Avviso se la data 'as-of' di IBKR non coincide con la fine dei NOSTRI dati.

    Confrontare un RoR IBKR di una data diversa è confrontare periodi diversi:
    lo scarto può essere solo il movimento di mercato tra le due date, NON un
    errore di calcolo (caso tipico:
    nostri dati via Flex, che lagga di qualche giorno, vs RoR web IBKR del giorno).
    """
    if ibkr_asof and ibkr_asof != our_end:
        return (
            "\n\n⚠️  ATTENZIONE — PERIODI DISALLINEATI: i nostri dati arrivano al "
            f"{our_end}, ma il RoR IBKR è al {ibkr_asof}.\n"
            "    Lo scarto sul TWR può essere SOLO il movimento di mercato tra queste\n"
            "    due date, non un errore. Confronto NON valido: rileggi il RoR IBKR\n"
            f"    impostando la data finale = {our_end} (la Flex spesso lagga di 1+ giorno)."
        )
    return ""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=f"Cancello: confronto metriche {GATE_RANGE} nostre vs IBKR (PASS/FAIL).",
    )
    p.add_argument("--ibkr-twr", type=float, required=True,
                   help="TWR YTD di IBKR in punti percentuali (es. 13.5). YTD = da inizio anno, NON lifetime.")
    p.add_argument("--ibkr-pnl", type=float, required=True,
                   help="Guadagno/P&L YTD di IBKR in EUR (es. 4000). YTD, NON lifetime.")
    p.add_argument("--valuta", required=True,
                   help="Valuta del report IBKR: si confronta SOLO una serie nativa.")
    p.add_argument("--ibkr-asof", type=str, default=None,
                   help="Data (YYYY-MM-DD) a cui è riferito il RoR IBKR. Se diversa dalla fine "
                        "dei nostri dati, avvisa che i periodi sono disallineati.")
    args = p.parse_args(argv)

    try:
        our_twr_pp, our_pnl, start, end = _our_numbers(args.valuta.strip().upper())
    except SerieNonNativa as exc:
        print(f"❌ Impossibile eseguire il cancello: {exc}")
        return 2
    result = evaluate_gate(our_twr_pp, our_pnl, args.ibkr_twr, args.ibkr_pnl)
    print(_format(result, start, end) + asof_warning(end, args.ibkr_asof))
    return 0 if result["overall"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
