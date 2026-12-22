"""Diagnostica MULTI-PERIODO delle metriche reali dai dati su Postgres.

Stampa una tabella con le metriche per OGNI periodo (1M / 6M / YTD / 1A / MAX),
usando lo **stesso identico motore** dell'API e del cancello (`api.queries.get_summary`):
così non esiste logica divergente e ogni riga è etichettata col suo periodo.

⚠️ Questo è uno strumento di ISPEZIONE. **Per il cancello vs IBKR usa
`python -m analytics.check_gate`**, che confronta SOLO il periodo YTD. NON prendere
la riga MAX di qui e confrontarla con un numero YTD di IBKR: confronteresti periodi
diversi. La riga YTD qui sotto e i numeri di `check_gate` coincidono (stesso motore).

NB: è uno SCRIPT (dipende da psycopg + .env). I moduli `analytics/twr.py`,
`analytics/xirr.py`, `analytics/contributions.py` restano puri e testati a parte.

Uso (Docker up):  .venv/bin/python -m analytics.reconcile_real
"""

from __future__ import annotations

RANGES = ["1M", "6M", "YTD", "1A", "MAX"]


def main() -> int:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    import os

    import psycopg

    from api.queries import get_summary

    user = os.environ["POSTGRES_USER"]
    password = os.environ["POSTGRES_PASSWORD"]
    dbname = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    dsn = f"postgresql://{user}:{password}@{host}:{port}/{dbname}"

    print("[DIAGNOSTICA multi-periodo — stesso motore di check_gate/API]")
    print("Per il cancello vs IBKR usa SOLO la riga YTD via:")
    print("  python -m analytics.check_gate --valuta EUR --ibkr-twr <pp_YTD> --ibkr-pnl <eur_YTD>\n")
    header = f"{'PERIODO':>7} | {'NAV':>12} | {'VERSATO':>11} | {'GUADAGNO':>11} | {'TWR':>8} | {'XIRR(ann)':>9}"
    print(header)
    print("-" * len(header))

    with psycopg.connect(dsn) as conn:
        for rng in RANGES:
            s = get_summary(conn, rng)
            mark = "  <-- usa questa per il cancello IBKR" if rng == "YTD" else ""
            print(
                f"{rng:>7} | {s['nav']:>12,.2f} | {s['versato_netto']:>11,.2f} | "
                f"{s['guadagno']:>11,.2f} | {s['twr'] * 100:>7.2f}% | {s['xirr'] * 100:>8.2f}%{mark}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
