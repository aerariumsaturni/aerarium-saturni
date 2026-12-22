"""CANCELLO STORICO: valida il TWR ricostruito del blocco pre-2026
contro il TWR ufficiale IBKR PortfolioAnalyst.

Mirroring di analytics/check_gate.py: una funzione PURA di confronto
(evaluate_hist_gate) + il calcolo del NOSTRO TWR su [start, end] dal DB
(our_twr_pp), riusando analytics/twr.py. La CLI confronta il nostro numero col
TWR PortfolioAnalyst fornito a mano per lo stesso periodo (es. "Since Inception"
fino al 2025-12-31, oppure un singolo anno solare).

SERIE NATIVA: il cancello gira su UNA sola serie NAV, quella nella
valuta del file PortfolioAnalyst (`--valuta`, dichiarata nel CSV), senza conversioni
e senza mescolare serie. I flussi entrano nella stessa valuta solo se lo sono gia'
(base di riga = valuta, oppure importo nativo in quella valuta); gli altri si
escludono e si DICHIARANO nell'output (un cancello che converte valida il cambio,
non il TWR). Il PortfolioAnalyst in EUR valida la serie EUR; uno in CHF validerebbe
la serie CHF che IBKR dichiara.

Uso (stack Docker su):
    .venv/bin/python -m analytics.check_gate_storico \\
        --start 2024-01-01 --end 2025-12-31 --ibkr-twr 21.4 --valuta EUR
"""
from __future__ import annotations

import argparse
import re
from datetime import date

from analytics.twr import align_flows, drop_leading_zero_navs, twr_index, twr_return

# Tolleranza: arrotondamento benigno, coerente con check_gate.py.
TOL_TWR_PP = 0.5


def evaluate_hist_gate(
    our_twr_pp: float,
    ibkr_twr_pp: float,
    tol_pp: float = TOL_TWR_PP,
) -> dict:
    """Confronto puro (testabile) tra il nostro TWR storico e quello IBKR."""
    delta = abs(our_twr_pp - ibkr_twr_pp)
    return {
        "our_twr_pp": our_twr_pp,
        "ibkr_twr_pp": ibkr_twr_pp,
        "delta_twr_pp": delta,
        "tol_pp": tol_pp,
        "overall": delta <= tol_pp,
    }


def _valuta_valida(valuta: str) -> str:
    codice = (valuta or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", codice):
        raise ValueError(f"valuta non valida: {valuta!r}")
    return codice


def flussi_esclusi(conn, valuta: str = "EUR") -> int:
    """Quanti movimenti IBKR NON sono gia' nella valuta della serie (esclusi)."""
    codice = _valuta_valida(valuta)
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM transactions t JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = 'ibkr' AND t.amount_base IS NOT NULL "
        f"AND t.base_currency <> '{codice}' AND t.currency <> '{codice}'"
    )
    return int(cur.fetchone()[0])


def our_twr_pp(conn, start: date, end: date, *, placeholder: str = "%s",
               valuta: str = "EUR") -> float:
    """Calcola il NOSTRO TWR % su [start, end] dai dati IBKR nel DB.

    Usa ESATTAMENTE lo stesso percorso della dashboard (api/queries.py): carica
    l'INTERA serie NAV, scarta il prefisso a NAV 0 (drop_leading_zero_navs) e
    aggancia i flussi al primo snapshot NAV (align_flows) PRIMA di twr_index, poi
    estrae il rendimento sulla finestra [start, end]. Costruire l'indice sulla
    serie completa (e non solo dentro la finestra) è necessario perché l'indice è
    cumulativo: così la base allo `start` è coerente con la curva mostrata in app.

    Convenzione flussi = start-of-day, come twr_index.

    placeholder: residuo storico (la query non ha più clausole WHERE parametriche).
    valuta: la serie NATIVA da validare: solo gli snapshot con
    `currency_ref = valuta`; flussi presi solo se gia' in quella valuta (base di
    riga, altrimenti importo nativo), mai convertiti. Codice validato prima del SQL.
    """
    codice = _valuta_valida(valuta)
    cur = conn.cursor()
    # NB: net_worth_snapshots oggi è scritto SOLO dal connettore IBKR, quindi il NAV
    # globale coincide col NAV IBKR. I flussi sotto sono filtrati a source='ibkr':
    # se un domani un'altra fonte scrivesse snapshot, qui il NAV andrebbe filtrato in
    # modo coerente (NAV multi-fonte vs flussi solo-IBKR falserebbe il TWR).
    cur.execute(
        "SELECT snapshot_date, total_assets FROM net_worth_snapshots "
        f"WHERE currency_ref = '{codice}' ORDER BY snapshot_date"
    )
    navs = drop_leading_zero_navs(
        [(date.fromisoformat(str(d)), float(v)) for d, v in cur.fetchall()]
    )

    cur.execute(
        "SELECT t.date, t.amount_base, t.base_currency, t.amount, t.currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        "WHERE a.source = 'ibkr' ORDER BY t.date"
    )
    tx = []
    for d, base, valuta_base, nativo, valuta_nativa in cur.fetchall():
        if base is None:
            continue
        if (valuta_base or "").upper() == codice:
            importo = float(base)            # base di riga gia' nella valuta
        elif (valuta_nativa or "").upper() == codice and nativo is not None:
            importo = float(nativo)          # nativo gia' nella valuta
        else:
            continue                         # escluso: si dichiara (flussi_esclusi)
        tx.append((date.fromisoformat(str(d)), importo))

    flows = align_flows(navs, tx)
    index = twr_index(navs, flows)
    return twr_return(index, start, end) * 100.0


def _our_number_from_db(start: date, end: date, valuta: str) -> tuple[float, int]:
    """Connette a Postgres (env): (nostro TWR % del periodo, flussi esclusi)."""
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
    dsn = f"postgresql://{user}:{password}@{host}:{port}/{dbname}"
    with psycopg.connect(dsn) as conn:
        return (our_twr_pp(conn, start, end, placeholder="%s", valuta=valuta),
                flussi_esclusi(conn, valuta))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Cancello storico: TWR ricostruito vs IBKR PortfolioAnalyst (PASS/FAIL).",
    )
    parser.add_argument("--start", required=True, help="Data inizio YYYY-MM-DD.")
    parser.add_argument("--end", required=True, help="Data fine YYYY-MM-DD.")
    parser.add_argument("--ibkr-twr", type=float, required=True,
                        help="TWR PortfolioAnalyst del periodo, in punti percentuali.")
    parser.add_argument("--valuta", required=True,
                        help="Valuta del file PortfolioAnalyst (dichiarata nel CSV): si "
                             "valida SOLO la serie NAV nativa in quella valuta.")
    args = parser.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    valuta = _valuta_valida(args.valuta)
    our, esclusi = _our_number_from_db(start, end, valuta)
    r = evaluate_hist_gate(our, args.ibkr_twr)
    esito = "✅ PASS" if r["overall"] else "❌ FAIL"
    if esclusi:
        print(f"⚠️  {esclusi} movimenti IBKR non in {valuta} esclusi (nessuna conversione).")
    print(
        f"=== CANCELLO STORICO — TWR {args.start} → {args.end} — serie {valuta} ===\n"
        f"TWR nostro={r['our_twr_pp']:.2f}%  IBKR(PA)={r['ibkr_twr_pp']:.2f}%  "
        f"|Δ|={r['delta_twr_pp']:.2f} pp  tol=±{r['tol_pp']} pp  -> {esito}"
    )
    return 0 if r["overall"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
