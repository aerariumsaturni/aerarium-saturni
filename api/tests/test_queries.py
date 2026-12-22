"""Test del data-layer api/queries.py su SQLite in-memory seedato.

Seed (calcoli verificati a mano):
  Snapshots NAV:
    2026-01-01  12000.00
    2026-02-01  12450.00
    2026-03-01  13250.00
    2026-06-22  15900.00

  Transactions (deposit):
    2026-01-15  +400.00  (raw_ref: TX1)
    2026-03-15  +650.00  (raw_ref: TX2)

  Positions (as_of_date 2026-06-22):
    EXWD  ETF    9600.00
    EXEM  ETF    3300.00
    CASH  CASH   3000.00  (sub_category NULL o 'CASH')

  Quadratura YTD (range YTD, t1=2026-06-22):
    start = 2026-01-01  →  nav_start = 12000.00
    versato_netto = 400 + 650 = 1050.00
    guadagno = 15900 - 12000 - 1050 = 2850.00
    delta_30g = nav_t1 - snapshot più vicino a 2026-05-23
               = 15900 - 13250 = 2650.00 (il più vicino con date<=2026-05-23 è 2026-03-01)
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

# Schema SQLite condiviso col connettore IBKR
SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)


@pytest.fixture()
def conn():
    """Connessione SQLite in-memory con schema + dati di seed."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))

    # --- Account di base ---
    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('ibkr', 'Test Account', 'broker', 'EUR', 'IBKR')"
    )
    acc_id = c.execute("SELECT last_insert_rowid()").fetchone()[0]

    # --- Snapshot NAV ---
    snapshots = [
        ("2026-01-01", 12000.00, 12000.00),
        ("2026-02-01", 12450.00, 12450.00),
        ("2026-03-01", 13250.00, 13250.00),
        ("2026-06-22", 15900.00, 15900.00),
    ]
    for snap_date, total_assets, net_worth in snapshots:
        c.execute(
            "INSERT INTO net_worth_snapshots "
            "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref) "
            "VALUES (?, ?, 0, ?, 'EUR')",
            (snap_date, total_assets, net_worth),
        )

    # --- Transazioni (depositi) ---
    transactions = [
        ("2026-01-15", 400.00, "EUR", 400.00, "TX1", "deposit"),
        ("2026-03-15", 650.00, "EUR", 650.00, "TX2", "deposit"),
    ]
    for tx_date, amount, currency, amount_base, raw_ref, category in transactions:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
            "VALUES (?, ?, ?, ?, ?, 1.0, ?, ?)",
            (acc_id, tx_date, amount, currency, amount_base, raw_ref, category),
        )

    # --- Positions (ultima data) ---
    # (symbol, asset_class, quantity, avg_cost, market_value_base, sub_category)
    # market_value (nativo) = market_value_base (EUR, fx 1.0). EXWD: costo 6600,
    # valore 9600 -> P&L +3000 (+45,45%). CASH: avg_cost NULL -> P&L non calcolabile.
    positions = [
        ("EXWD", "ETF",  120, 55.0, 9600.00, "ETF"),
        ("EXEM", "ETF",   40, 62.5, 3300.00, "ETF"),
        ("CASH", "CASH",   1, None, 3000.00, "CASH"),
    ]
    for symbol, asset_class, quantity, avg_cost, market_value_base, sub_category in positions:
        c.execute(
            "INSERT INTO positions "
            "(account_id, symbol, asset_class, quantity, avg_cost, market_value, "
            " market_value_base, fx_rate, sub_category, currency, as_of_date) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1.0, ?, 'EUR', '2026-06-22')",
            (acc_id, symbol, asset_class, quantity, avg_cost,
             market_value_base, market_value_base, sub_category),
        )

    c.commit()
    yield c
    c.close()


# ---------------------------------------------------------------------------
# Fixture liquidità (conti bancari Enable Banking + saldi convertiti + movimenti)
# ---------------------------------------------------------------------------

@pytest.fixture()
def conn_liquidity():
    """SQLite seedato per get_liquidity: 3 conti bancari EB multi-valuta + 1 IBKR.

    Saldi correnti (snapshot, un solo as_of_date per conto):
      EB conto EUR : balance 260.00  balance_base 260.00
      EB conto USD : balance 140.00  balance_base 128.80  (fx, tasso fittizio)
      EB conto CHF : balance  75.00  balance_base  79.50
      IBKR (broker): balance 1500.00 balance_base 1500.00  → ESCLUSO dalla liquidità
      → total_eur = 260 + 128.80 + 79.50 = 468.30
      → by_currency: EUR 260/260, USD 140/128.80, CHF 75/79.50
      → by_bank: Example Bank 260 (conto EUR), Demo Bank 208.30 (USD 128.80 + CHF 79.50)

    Transactions bancarie (source=enablebanking), date 2026:
      2026-01-14  +1250.00 EUR  (CRDT, inflow)            cat TOPUP
      2026-01-23   -340.00 EUR  (DBIT, outflow)           cat CARD_PAYMENT
      2026-02-07   -130.00 USD  amount_base -119.60       cat CARD_PAYMENT
      2026-02-18    -60.00 EUR                            cat ATM
      2026-03-02    +35.00 EUR  (CRDT, inflow)            cat TRANSFER
    GIROCONTI INTERNI (esclusi da cashflow e categorie, presenti in recent):
      2026-01-15   -240.00 EUR  «Exchanged to USD»        cat EXCHANGE
      2026-01-15   +259.00 USD  amount_base +238.30       cat EXCHANGE
      2026-02-12   +620.00 EUR  «Payment from EXAMPLE JANE» cat TOPUP
    INVESTIMENTO (bucket invested, escluso da cashflow e categorie):
      2026-03-08   -430.00 EUR  «BONIFICO A INTERACTIVE BROKERS» cat TRANSFER
    Transazione IBKR (deposit) 2026-01-05 +6500 → NON deve entrare nel cash flow.

    Quadratura YTD 2026 (oggi nel 2026) — interni E investimenti NON pesano:
      cashflow per mese:
        2026-01: inflow 1250, outflow 340, net +910
        2026-02: inflow 0,    outflow 179.60 (119.60+60), net -179.60
        2026-03: inflow 35,   outflow 0 (il bonifico IBKR è invested), net +35
      categorie uscite:
        CARD_PAYMENT 459.60 (340+119.60), ATM 60 (niente EXCHANGE, niente bonifico IBKR)
      recent: 9 movimenti bancari (interni+investito inclusi, NON l'IBKR deposit)
      fx_incomplete: vuoto (tutti gli amount_base valorizzati)
    """
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))

    # --- Conti bancari EB + 1 broker IBKR ---
    def _acc(source, name, currency, institution, typ):
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES (?, ?, ?, ?, ?)",
            (source, name, typ, currency, institution),
        )
        return c.execute("SELECT last_insert_rowid()").fetchone()[0]

    # Due banche distinte (split per institution): il conto EUR è Example Bank,
    # i conti valutari (USD/CHF) sono Demo Bank. Verifica il raggruppamento by_bank.
    eur_id = _acc("enablebanking", "EB-EUR", "EUR", "Example Bank", "bank")
    usd_id = _acc("enablebanking", "EB-USD", "USD", "Demo Bank", "bank")
    chf_id = _acc("enablebanking", "EB-CHF", "CHF", "Demo Bank", "bank")
    ibkr_id = _acc("ibkr", "U-BROKER", "EUR", "Interactive Brokers", "broker")

    # --- Saldi correnti (snapshot, un solo as_of_date per conto) ---
    # (account_id, balance, currency, balance_base, fx_rate, as_of_date)
    saldi = [
        (eur_id, 260.00, "EUR", 260.00, 1.0, "2026-06-22"),
        (usd_id, 140.00, "USD", 128.80, 1.0870, "2026-06-20"),
        (chf_id, 75.00, "CHF", 79.50, 0.9434, "2026-06-21"),
        (ibkr_id, 1500.00, "EUR", 1500.00, 1.0, "2026-06-22"),  # ESCLUSO
    ]
    for acc_id, balance, currency, balance_base, fx_rate, as_of in saldi:
        c.execute(
            "INSERT INTO balances "
            "(account_id, balance, currency, balance_base, fx_rate, as_of_date) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (acc_id, balance, currency, balance_base, fx_rate, as_of),
        )

    # --- Transazioni bancarie (segno GIÀ nell'importo: DBIT<0 / CRDT>0) ---
    # (account_id, date, amount, currency, amount_base, counterparty, description, category, raw_ref)
    movimenti = [
        (eur_id, "2026-01-14", 1250.00, "EUR", 1250.00, "Example Employer", "Stipendio", "TOPUP", "eb:t1"),
        (eur_id, "2026-01-23", -340.00, "EUR", -340.00, "Example Grocer", "Spesa", "CARD_PAYMENT", "eb:t2"),
        (usd_id, "2026-02-07", -130.00, "USD", -119.60, "Example Shop", "Acquisto", "CARD_PAYMENT", "eb:t3"),
        (eur_id, "2026-02-18", -60.00, "EUR", -60.00, None, "Prelievo", "ATM", "eb:t4"),
        (eur_id, "2026-03-02", 35.00, "EUR", 35.00, "Friend Example", "Rimborso", "TRANSFER", "eb:t5"),
        # --- giroconti interni: mai in cashflow/categorie, restano in recent ---
        (eur_id, "2026-01-15", -240.00, "EUR", -240.00, None, "Exchanged to USD", "EXCHANGE", "eb:x1"),
        (usd_id, "2026-01-15", 259.00, "USD", 238.30, None, "Exchanged to USD", "EXCHANGE", "eb:x2"),
        (eur_id, "2026-02-12", 620.00, "EUR", 620.00, None, "Payment from EXAMPLE JANE", "TOPUP", "eb:x3"),
        # --- investimento: bonifico verso IBKR, escluso dal donut ---
        (eur_id, "2026-03-08", -430.00, "EUR", -430.00, None, "BONIFICO A INTERACTIVE BROKERS", "TRANSFER", "eb:x4"),
    ]
    for acc_id, d, amount, currency, amount_base, cp, desc, cat, raw_ref in movimenti:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, ?, ?, 1.0, ?, ?, ?, ?)",
            (acc_id, d, amount, currency, amount_base, cp, desc, cat, raw_ref),
        )

    # Transazione IBKR (deposit): NON deve comparire nel cash flow bancario.
    c.execute(
        "INSERT INTO transactions "
        "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
        "VALUES (?, '2026-01-05', 6500.00, 'EUR', 6500.00, 1.0, 'ibkr:dep1', 'deposit')",
        (ibkr_id,),
    )

    c.commit()
    yield c
    c.close()


# ---------------------------------------------------------------------------
# Test summary
# ---------------------------------------------------------------------------

class TestSummary:
    def test_nav_ytd(self, conn):
        from api.queries import get_summary
        result = get_summary(conn, "YTD")
        assert result["nav"] == pytest.approx(15900.0)

    def test_versato_netto_ytd(self, conn):
        from api.queries import get_summary
        result = get_summary(conn, "YTD")
        # 400 + 650 = 1050 (entrambi i depositi sono YTD)
        assert result["versato_netto"] == pytest.approx(1050.0)

    def test_guadagno_ytd(self, conn):
        from api.queries import get_summary
        result = get_summary(conn, "YTD")
        # 15900 - 12000 - 1050 = 2850
        assert result["guadagno"] == pytest.approx(2850.0)

    def test_twr_is_number(self, conn):
        from api.queries import get_summary
        result = get_summary(conn, "YTD")
        assert isinstance(result["twr"], float)
        # TWR deve essere positivo per un portafoglio in crescita
        assert result["twr"] > 0

    def test_xirr_is_number(self, conn):
        from api.queries import get_summary
        result = get_summary(conn, "YTD")
        assert isinstance(result["xirr"], float)

    def test_delta_30g_is_number(self, conn):
        from api.queries import get_summary
        result = get_summary(conn, "YTD")
        assert isinstance(result["delta_30g"], float)

    def test_range_in_response(self, conn):
        from api.queries import get_summary
        result = get_summary(conn, "YTD")
        assert result["range"] == "YTD"

    def test_range_1m(self, conn):
        """Range 1M: versato_netto calcolato correttamente con confine data_base.

        Calcolo (t1=2026-06-22):
          start     = 2026-05-23  (t1 - 30gg)
          data_base = 2026-03-01  (snapshot con data <= 2026-05-23, il più recente)
                      nav_base = 13250.00
          versato_netto = depositi con data_base < date <= t1
                        = TX2 (2026-03-15, +650)  ← cade tra 2026-03-01 e 2026-06-22
                        = 650.00  (TX1 è del 2026-01-15, < data_base → escluso)
          guadagno  = 15900 - 13250 - 650 = 2000.00
        """
        from api.queries import get_summary
        result = get_summary(conn, "1M")
        assert result["range"] == "1M"
        # TX2 (2026-03-15) cade dopo data_base (2026-03-01) ed è incluso nel versato
        assert result["versato_netto"] == pytest.approx(650.0)
        assert result["guadagno"] == pytest.approx(2000.0)

    def test_range_max(self, conn):
        """Range MAX: guadagno = nav_t1 - primo_snap - tutto_il_versato."""
        from api.queries import get_summary
        result = get_summary(conn, "MAX")
        # nav_start = 12000 (primo snap), versato = 1050, guadagno = 2850
        assert result["guadagno"] == pytest.approx(2850.0)

    def test_range_invalido_solleva(self, conn):
        from api.queries import get_summary
        with pytest.raises(ValueError):
            get_summary(conn, "INVALIDO")


# ---------------------------------------------------------------------------
# Test timeseries
# ---------------------------------------------------------------------------

class TestTimeseries:
    def test_points_nel_range(self, conn):
        from api.queries import get_timeseries
        result = get_timeseries(conn, "YTD")
        assert result["range"] == "YTD"
        # Gli snapshot nel range YTD (>= 2026-01-01) sono 4 (incluso il punto base)
        # Ma i "points" mostrati sono quelli del range (date >= start)
        assert len(result["points"]) >= 1

    def test_points_struttura(self, conn):
        from api.queries import get_timeseries
        result = get_timeseries(conn, "YTD")
        for p in result["points"]:
            assert "date" in p
            assert "value" in p
            assert "contributions" in p

    def test_twr_serie(self, conn):
        from api.queries import get_timeseries
        result = get_timeseries(conn, "YTD")
        assert "twr" in result
        for p in result["twr"]:
            assert "date" in p
            assert "pct" in p

    def test_contributions_crescenti_ytd(self, conn):
        """Il versato cumulato nella serie deve essere crescente o piatto."""
        from api.queries import get_timeseries
        result = get_timeseries(conn, "YTD")
        vals = [p["contributions"] for p in result["points"]]
        for i in range(1, len(vals)):
            assert vals[i] >= vals[i - 1]

    def test_range_max_twr_base_zero(self, conn):
        """Per range MAX, il primo punto TWR è 0.0% (indice ribasato)."""
        from api.queries import get_timeseries
        result = get_timeseries(conn, "MAX")
        if result["twr"]:
            assert result["twr"][0]["pct"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Test allocation
# ---------------------------------------------------------------------------

class TestAllocation:
    def test_total(self, conn):
        from api.queries import get_allocation
        result = get_allocation(conn)
        # EXWD 9600 + EXEM 3300 + CASH 3000 = 15900
        assert result["total"] == pytest.approx(15900.0)

    def test_holdings_count(self, conn):
        from api.queries import get_allocation
        result = get_allocation(conn)
        assert len(result["holdings"]) == 3

    def test_pct_sommano_100(self, conn):
        from api.queries import get_allocation
        result = get_allocation(conn)
        total_pct = sum(h["pct"] for h in result["holdings"])
        assert total_pct == pytest.approx(100.0, abs=0.01)

    def test_struttura_holding(self, conn):
        from api.queries import get_allocation
        result = get_allocation(conn)
        for h in result["holdings"]:
            assert "symbol" in h
            assert "sub_category" in h
            assert "value_base" in h
            assert "pct" in h

    def test_exwd_pct(self, conn):
        from api.queries import get_allocation
        result = get_allocation(conn)
        exwd = next(h for h in result["holdings"] if h["symbol"] == "EXWD")
        # 9600/15900 * 100 = 60.377...
        assert exwd["pct"] == pytest.approx(9600 / 15900 * 100, abs=0.01)

    def test_holding_pnl(self, conn):
        from api.queries import get_allocation
        result = get_allocation(conn)
        exwd = next(h for h in result["holdings"] if h["symbol"] == "EXWD")
        # qty 120, avg 55 -> costo 6600; valore 9600 -> P&L +3000 (+45,45%), x1,4545
        assert exwd["avg_cost"] == pytest.approx(55.0)
        assert exwd["current_price"] == pytest.approx(80.0)  # 9600/120
        assert exwd["cost_basis"] == pytest.approx(6600.0)   # 120*55
        assert exwd["market_value"] == pytest.approx(9600.0)
        assert exwd["pnl"] == pytest.approx(3000.0)
        assert exwd["pnl_pct"] == pytest.approx(45.4545, abs=0.01)
        assert exwd["multiple"] == pytest.approx(1.4545, abs=0.001)
        assert exwd["currency"] == "EUR"

    def test_holding_senza_costo(self, conn):
        from api.queries import get_allocation
        result = get_allocation(conn)
        cash = next(h for h in result["holdings"] if h["symbol"] == "CASH")
        # avg_cost NULL -> P&L non calcolabile, ma il valore resta
        assert cash["avg_cost"] is None
        assert cash["pnl"] is None
        assert cash["cost_basis"] is None
        assert cash["value_base"] == pytest.approx(3000.0)


# ---------------------------------------------------------------------------
# Test liquidità
# ---------------------------------------------------------------------------

class TestLiquidity:
    def test_range_invalido_solleva(self, conn_liquidity):
        from api.queries import get_liquidity
        with pytest.raises(ValueError):
            get_liquidity(conn_liquidity, "INVALIDO")

    def test_chiavi_presenti(self, conn_liquidity):
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        attese = {"range", "total_eur", "by_currency", "by_bank", "cashflow",
                  "categories", "recent", "fx_incomplete",
                  # totale neutro nella valuta `currency`
                  "total", "currency", "fx_stale", "fx_fixing_date"}
        assert attese == set(r.keys())
        assert r["range"] == "YTD"

    def test_total_eur_snapshot(self, conn_liquidity):
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        # 260 (EUR) + 128.80 (USD) + 79.50 (CHF) = 468.30; il conto IBKR (1500) è ESCLUSO
        assert r["total_eur"] == pytest.approx(468.30)

    def test_total_eur_indipendente_dal_range(self, conn_liquidity):
        """Il saldo è uno snapshot: identico per ogni range."""
        from api.queries import get_liquidity
        tot_ytd = get_liquidity(conn_liquidity, "YTD")["total_eur"]
        tot_max = get_liquidity(conn_liquidity, "MAX")["total_eur"]
        tot_1m = get_liquidity(conn_liquidity, "1M")["total_eur"]
        assert tot_ytd == pytest.approx(468.30)
        assert tot_max == pytest.approx(468.30)
        assert tot_1m == pytest.approx(468.30)

    def test_by_currency(self, conn_liquidity):
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        by = {x["currency"]: x for x in r["by_currency"]}
        # Solo le 3 valute bancarie (no IBKR EUR doppione: l'IBKR è escluso a monte)
        assert set(by.keys()) == {"EUR", "USD", "CHF"}
        assert by["EUR"]["balance"] == pytest.approx(260.0)
        assert by["EUR"]["balance_eur"] == pytest.approx(260.0)
        assert by["USD"]["balance"] == pytest.approx(140.0)
        assert by["USD"]["balance_eur"] == pytest.approx(128.80)
        assert by["CHF"]["balance"] == pytest.approx(75.0)
        assert by["CHF"]["balance_eur"] == pytest.approx(79.50)

    def test_by_bank(self, conn_liquidity):
        """Split per banca: somma del saldo EUR per institution, ordinato desc."""
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        by_bank = r["by_bank"]
        # Due banche: Example Bank (conto EUR, 260) e Demo Bank (USD 128.80 + CHF 79.50 = 208.30).
        assert [b["bank"] for b in by_bank] == ["Example Bank", "Demo Bank"]
        per_banca = {b["bank"]: b["balance_eur"] for b in by_bank}
        assert per_banca["Example Bank"] == pytest.approx(260.0)
        assert per_banca["Demo Bank"] == pytest.approx(208.30)
        # La somma per banca quadra col total_eur (stessa base di calcolo).
        assert sum(per_banca.values()) == pytest.approx(r["total_eur"])

    def test_by_bank_indipendente_dal_range(self, conn_liquidity):
        """by_bank è uno snapshot dei saldi: identico per ogni range."""
        from api.queries import get_liquidity
        for rng in ("YTD", "MAX", "1M"):
            by_bank = get_liquidity(conn_liquidity, rng)["by_bank"]
            per_banca = {b["bank"]: b["balance_eur"] for b in by_bank}
            assert per_banca["Example Bank"] == pytest.approx(260.0)
            assert per_banca["Demo Bank"] == pytest.approx(208.30)

    def test_cashflow_mensile_ytd(self, conn_liquidity):
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        cf = {m["month"]: m for m in r["cashflow"]}
        assert set(cf.keys()) == {"2026-01", "2026-02", "2026-03"}
        # Gennaio: +1250 inflow, 340 outflow, net +910
        assert cf["2026-01"]["inflow_eur"] == pytest.approx(1250.0)
        assert cf["2026-01"]["outflow_eur"] == pytest.approx(340.0)
        assert cf["2026-01"]["net_eur"] == pytest.approx(910.0)
        # Febbraio: 0 inflow, 179.60 outflow (119.60 USD + 60 EUR), net -179.60
        assert cf["2026-02"]["inflow_eur"] == pytest.approx(0.0)
        assert cf["2026-02"]["outflow_eur"] == pytest.approx(179.60)
        assert cf["2026-02"]["net_eur"] == pytest.approx(-179.60)
        # Marzo: +35 inflow, 0 outflow
        assert cf["2026-03"]["inflow_eur"] == pytest.approx(35.0)
        assert cf["2026-03"]["outflow_eur"] == pytest.approx(0.0)

    def test_cashflow_mesi_ordinati(self, conn_liquidity):
        from api.queries import get_liquidity
        mesi = [m["month"] for m in get_liquidity(conn_liquidity, "YTD")["cashflow"]]
        assert mesi == sorted(mesi)

    def test_categorie_solo_uscite_ordinate(self, conn_liquidity):
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        cats = {c["category"]: c["amount_eur"] for c in r["categories"]}
        # Solo uscite: CARD_PAYMENT (340+119.60=459.60) e ATM (60). TOPUP/TRANSFER sono entrate.
        assert set(cats.keys()) == {"CARD_PAYMENT", "ATM"}
        assert cats["CARD_PAYMENT"] == pytest.approx(459.60)
        assert cats["ATM"] == pytest.approx(60.0)
        # Ordinate per importo decrescente
        importi = [c["amount_eur"] for c in r["categories"]]
        assert importi == sorted(importi, reverse=True)

    def test_recent_esclude_ibkr(self, conn_liquidity):
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        # 9 movimenti bancari (interni+investito inclusi); l'IBKR deposit (+6500) NON c'è
        assert len(r["recent"]) == 9
        assert all(m["amount"] != 6500.0 for m in r["recent"])

    def test_cashflow_e_donut_escludono_investimenti(self, conn_liquidity):
        """Il donut «Dove vanno i soldi» e il cash flow
        mostrano SOLO il consumo — i bonifici verso il broker (bucket invested)
        non sono spese e vanno esclusi (coerenza con la card Risparmio)."""
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        cf = {m["month"]: m for m in r["cashflow"]}
        # il bonifico IBKR -430 di marzo NON pesa sulle uscite di marzo
        assert cf["2026-03"]["outflow_eur"] == pytest.approx(0.0)
        # e non compare nel donut (né come TRANSFER né altro)
        assert not any(
            "INTERACTIVE BROKERS" in (c["category"] or "") for c in r["categories"]
        )
        tot_transfer = sum(
            c["amount_eur"] for c in r["categories"] if c["category"] == "TRANSFER"
        )
        assert tot_transfer == pytest.approx(0.0)  # nessuna uscita TRANSFER residua
        # ma resta nel feed dei recenti (è un movimento reale del conto)
        assert any("INTERACTIVE BROKERS" in (m["description"] or "")
                   for m in r["recent"])

    def test_cashflow_esclude_giroconti_interni(self, conn_liquidity):
        """I giroconti interni (cambi valuta, auto-top-up dal proprio nome) NON
        gonfiano entrate/uscite del cash flow, ma restano visibili in recent
        (sono movimenti reali). Stesse regole del saving rate (DRY)."""
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        cf = {m["month"]: m for m in r["cashflow"]}
        # gennaio: la coppia EXCHANGE (−240 EUR / +238.30 EUR-base) non pesa
        assert cf["2026-01"]["inflow_eur"] == pytest.approx(1250.0)
        assert cf["2026-01"]["outflow_eur"] == pytest.approx(340.0)
        # febbraio: il top-up dal proprio nome (+620) non è un'entrata
        assert cf["2026-02"]["inflow_eur"] == pytest.approx(0.0)
        # ma i movimenti interni restano nel feed dei recenti
        descr = [m["description"] for m in r["recent"]]
        assert "Payment from EXAMPLE JANE" in descr
        assert "Exchanged to USD" in descr

    def test_categorie_senza_exchange(self, conn_liquidity):
        """La gamba negativa di un cambio valuta non è una spesa: niente
        fetta EXCHANGE nel donut «Dove vanno i soldi»."""
        from api.queries import get_liquidity
        cats = {c["category"] for c in get_liquidity(conn_liquidity, "YTD")["categories"]}
        assert "EXCHANGE" not in cats

    def test_recent_direction_e_struttura(self, conn_liquidity):
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        for m in r["recent"]:
            assert set(m.keys()) == {"date", "amount", "currency", "amount_eur",
                                     "amount_value",
                                     "counterparty", "description", "category",
                                     "direction"}
            assert m["direction"] == ("in" if m["amount"] >= 0 else "out")
        # Ordinati per data decrescente (il più recente è il bonifico IBKR del
        # 2026-03-08: escluso dal cash flow ma presente nel feed dei recenti)
        assert r["recent"][0]["date"] == "2026-03-08"

    def test_recent_espone_category(self, conn_liquidity):
        """Ogni movimento recente porta la sua category (per l'etichetta leggibile
        lato frontend). Verificato sui movimenti seedati (raw_ref → category nota)."""
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        # Il più recente (2026-03-08) è il bonifico verso il broker → TRANSFER.
        assert r["recent"][0]["category"] == "TRANSFER"
        # Tutte le category seedate compaiono almeno una volta.
        cats = {m["category"] for m in r["recent"]}
        assert {"TOPUP", "CARD_PAYMENT", "ATM", "TRANSFER"} <= cats

    def test_fx_incomplete_vuoto(self, conn_liquidity):
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "YTD")
        # Tutti gli amount_base/balance_base valorizzati → nessuna valuta incompleta
        assert r["fx_incomplete"] == []

    def test_range_1m_filtra_movimenti(self, conn_liquidity):
        """Range 1M (oggi nel 2026): i movimenti di gennaio-marzo sono fuori finestra.

        Il saldo (snapshot) resta invariato; il cash flow si svuota.
        """
        from api.queries import get_liquidity
        r = get_liquidity(conn_liquidity, "1M")
        assert r["total_eur"] == pytest.approx(468.30)  # snapshot invariato
        assert r["cashflow"] == []                      # nessun movimento recente
        assert r["recent"] == []
