"""Fixture SQLite condivisa per i test della valuta di visualizzazione.

Un registro piccolo ma completo, costruito per far emergere gli errori di
conversione: NAV giornalieri nei giorni lavorativi, fixing BCE CHF/USD che
cambiano ogni giorno (cosi' un fixing sbagliato di un giorno si vede), versamenti
IBKR in EUR e in CHF nativo (uno di SABATO, per `align_flows`), un prelievo,
una finestra senza flussi (dal 2026-03-02 in poi), conti bancari multi-valuta con
uno stipendio in CHF, posizioni EUR/USD/CHF, dividendi USD, operazioni e fee.

Il `amount_base` dei movimenti CHF e' volutamente al cambio "IBKR" (diverso dal
BCE del giorno): il registro puo' mescolare le due convenzioni, e
la scorciatoia nativa deve renderla irrilevante in vista CHF.

`OGGI` congela `clock.today()` degli endpoint ancorati a oggi (liquidity, savings,
dividends, fire, montecarlo) cosi' i golden sono stabili.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from core import clock

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)

_EXTRA_SCHEMA = """
CREATE TABLE fx_rates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    currency    TEXT NOT NULL,
    date        TEXT NOT NULL,
    rate_to_eur NUMERIC NOT NULL,
    imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (currency, date)
);
CREATE TABLE benchmark_prices (
    symbol      TEXT NOT NULL,
    date        TEXT NOT NULL,
    close       NUMERIC NOT NULL,
    currency    TEXT NOT NULL,
    source      TEXT NOT NULL,
    imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (symbol, date)
);
"""

OGGI = date(2026, 3, 20)
PRIMO = date(2025, 12, 1)
ULTIMO_NAV = date(2026, 3, 13)


def giorni_lavorativi(da: date, a: date) -> list[date]:
    out, d = [], da
    while d <= a:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def chf_rate(d: date) -> float:
    """Fixing BCE CHF fittizio del giorno lavorativo d (unita' CHF per 1 EUR)."""
    i = (d - PRIMO).days
    return round(0.9300 + 0.0004 * (i % 17) - 0.0002 * (i % 5), 4)


def usd_rate(d: date) -> float:
    i = (d - PRIMO).days
    return round(1.0800 + 0.0005 * (i % 11), 4)


# (data, importo nativo, valuta, amount_base, categoria)
FLUSSI_IBKR = [
    (date(2025, 12, 15), 500.0, "EUR", 500.0, "deposit"),
    # sabato: allineato al lunedi' 19/01; amount_base al cambio "IBKR" 0,9290
    (date(2026, 1, 17), 1000.0, "CHF", 1076.4263, "deposit"),
    (date(2026, 2, 10), 300.0, "EUR", 300.0, "deposit"),
    (date(2026, 2, 20), -100.0, "EUR", -100.0, "withdrawal"),
    # domenica: allineato al lunedi' 02/03
    (date(2026, 3, 1), 200.0, "EUR", 200.0, "deposit"),
]


def nav(d: date) -> float:
    """NAV EUR del giorno: crescita deterministica + versamenti allineati."""
    i = (d - PRIMO).days
    base = 10000.0 * (1.0 + 0.0006 * i + 0.004 * ((i % 7) - 3) / 3.0)
    # un versamento di sabato/domenica entra nel NAV del lunedi' (fd <= d)
    versati = sum(amt_base for (fd, _a, _c, amt_base, _k) in FLUSSI_IBKR if fd <= d)
    return round(base + versati, 2)


def build_conn() -> sqlite3.Connection:
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.executescript(_EXTRA_SCHEMA)

    def acc(source: str, name: str, ccy: str, inst: str) -> int:
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES (?, ?, 'x', ?, ?)", (source, name, ccy, inst),
        )
        return c.execute("SELECT last_insert_rowid()").fetchone()[0]

    ibkr = acc("ibkr", "U1", "EUR", "IBKR")
    rev_eur = acc("enablebanking", "rev-eur", "EUR", "Revolut")
    rev_chf = acc("enablebanking", "rev-chf", "CHF", "Revolut")
    rev_usd = acc("enablebanking", "rev-usd", "USD", "Revolut")
    buddy = acc("enablebanking", "buddy", "EUR", "Buddy Bank")

    # --- fixing BCE (solo giorni lavorativi, fino a OGGI) ---------------------
    for d in giorni_lavorativi(PRIMO - timedelta(days=10), OGGI):
        for ccy, r in (("CHF", chf_rate(d)), ("USD", usd_rate(d)), ("EUR", 1.0)):
            c.execute(
                "INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES (?, ?, ?)",
                (ccy, d.isoformat(), r),
            )

    # --- NAV IBKR ----------------------------------------------------------------
    for d in giorni_lavorativi(PRIMO, ULTIMO_NAV):
        v = nav(d)
        c.execute(
            "INSERT INTO net_worth_snapshots "
            "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref) "
            "VALUES (?, ?, 0, ?, 'EUR')", (d.isoformat(), v, v),
        )

    # --- benchmark MSCI (EUR) ------------------------------------------------------
    for d in giorni_lavorativi(PRIMO, ULTIMO_NAV):
        i = (d - PRIMO).days
        c.execute(
            "INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
            "VALUES ('MSCI_ACWI_NR_EUR', ?, ?, 'EUR', 'msci')",
            (d.isoformat(), 300.0 + 0.3 * i + (i % 4)),
        )
        c.execute(
            "INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
            "VALUES ('MSCI_USA_NR_EUR', ?, ?, 'EUR', 'msci')",
            (d.isoformat(), 9000.0 + 5.0 * i - 3.0 * (i % 6)),
        )

    n = 0

    def tx(acc_id, d, amount, ccy, base, cat, cp=None, desc=None):
        nonlocal n
        n += 1
        c.execute(
            "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
            "fx_rate, counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)",
            (acc_id, d.isoformat(), amount, ccy, base, cp, desc, cat, f"R{n}"),
        )

    for d, amt, ccy, base, cat in FLUSSI_IBKR:
        tx(ibkr, d, amt, ccy, base, cat)

    # dividendi IBKR in USD (amount_base al cambio del giorno)
    for d, gross in ((date(2026, 1, 12), 30.0), (date(2026, 2, 16), 25.0),
                     (date(2026, 3, 10), 40.0)):
        tx(ibkr, d, gross, "USD", round(gross / usd_rate(d), 4), "DIVIDEND", "AAPL")
        tx(ibkr, d, -gross * 0.15, "USD", round(-gross * 0.15 / usd_rate(d), 4),
           "DIVIDEND_TAX", "AAPL")
    tx(ibkr, date(2026, 2, 3), -3.0, "EUR", -3.0, "FEE_BROKER")

    # movimenti bancari: stipendio CHF, spese in 3 valute, bonifico a IBKR
    for mese in (12, 1, 2, 3):
        anno = 2025 if mese == 12 else 2026
        d = date(anno, mese, 5)
        tx(rev_chf, d, 5000.0, "CHF", round(5000.0 / 0.9290, 4), "TRANSFER",
           "ACME AG", "Salary")
        tx(rev_chf, d + timedelta(days=2), -1800.0, "CHF", round(-1800.0 / 0.9300, 4),
           "TRANSFER", "Wohnung AG", "Miete")
        tx(rev_eur, d + timedelta(days=3), -120.0, "EUR", -120.0, "CARD_PAYMENT",
           "Coop", None)
        tx(rev_usd, d + timedelta(days=4), -50.0, "USD",
           round(-50.0 / 1.09, 4), "CARD_PAYMENT", "Amazon US", None)
        tx(buddy, d + timedelta(days=1), -300.0, "EUR", -300.0, "TRANSFER",
           "Interactive Brokers", "IBKR deposit")
        tx(buddy, d + timedelta(days=6), 40.0, "EUR", 40.0, "CARD_REFUND",
           "Zalando", None)

    # saldi correnti
    for acc_id, bal, ccy, base, d in (
        (rev_eur, 200.0, "EUR", 200.0, "2026-03-12"),
        (rev_chf, 950.0, "CHF", round(950.0 / 0.9290, 4), "2026-03-12"),
        (rev_usd, 80.0, "USD", round(80.0 / usd_rate(date(2026, 3, 12)), 4), "2026-03-12"),
        (buddy, 1000.0, "EUR", 1000.0, "2026-03-13"),
        (buddy, 900.0, "EUR", 900.0, "2026-02-13"),   # snapshot vecchio: ignorato
    ):
        c.execute(
            "INSERT INTO balances (account_id, balance, currency, balance_base, "
            "fx_rate, as_of_date) VALUES (?, ?, ?, ?, NULL, ?)",
            (acc_id, bal, ccy, base, d),
        )

    # posizioni all'ultima data (market_value_base coerente col fixing del giorno)
    asof = ULTIMO_NAV
    for sym, cls, ccy, qty, cost, mv in (
        ("VWCE", "STK", "EUR", 80.0, 110.0, 9600.0),
        ("AAPL", "STK", "USD", 5.0, 150.0, 1100.0),
        ("NESN", "STK", "CHF", 10.0, 90.0, 850.0),
    ):
        r = {"EUR": 1.0, "USD": usd_rate(asof), "CHF": chf_rate(asof)}[ccy]
        c.execute(
            "INSERT INTO positions (account_id, symbol, asset_class, quantity, avg_cost, "
            "market_value, market_value_base, fx_rate, sub_category, currency, as_of_date) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'COMMON', ?, ?)",
            (ibkr, sym, cls, qty, cost, mv, mv / r, 1.0 / r, ccy, asof.isoformat()),
        )

    # operazioni IBKR
    for tid, d, sym, ccy, proceeds, comm, exch in (
        ("T1", date(2025, 12, 16), "VWCE", "EUR", -500.0, -1.25, "IBIS2"),
        ("T2", date(2026, 1, 20), "VWCE", "EUR", -1000.0, -1.25, "IBIS2"),
        ("T3", date(2026, 2, 11), "VWCE", "EUR", -300.0, -3.0, "VALUE"),
        ("T4", date(2026, 3, 3), "VWCE", "EUR", -200.0, -2.0, "VALUE"),
    ):
        c.execute(
            "INSERT INTO trades (account_id, trade_id, transaction_id, transaction_type, "
            "trade_date, symbol, currency, proceeds, commission, proceeds_base, "
            "commission_base, exchange) VALUES (?, ?, ?, 'ExchTrade', ?, ?, ?, ?, ?, ?, ?, ?)",
            (ibkr, tid, tid + "x", d.isoformat(), sym, ccy, proceeds, comm,
             proceeds, comm, exch),
        )

    c.commit()
    return c


def congela_oggi(monkeypatch) -> None:
    monkeypatch.setattr(clock, "today", lambda now=None: OGGI)
