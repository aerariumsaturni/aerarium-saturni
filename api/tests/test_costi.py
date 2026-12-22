"""`get_costi`: quanto costa investire, e su quale ROTTA.

Perche' esiste:
le commissioni erano completamente invisibili alla dashboard, pur essendo per un
buy-and-hold la voce di costo piu' facilmente riducibile. Il dato arrivava ogni
notte nell'export Flex e veniva scartato.

Il pannello non deve dire solo QUANTO si paga, ma **su quale rotta**: e' l'unica
informazione azionabile. Su `IBRECINV` (investimento ricorrente) la commissione e'
l'1% PROPORZIONALE, quindi accorpare gli acquisti non serve; su una rotta di borsa
e' un FISSO, quindi accorpare serve molto. Due numeri identici nel totale possono
richiedere due decisioni opposte.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)


@pytest.fixture()
def conn_costi():
    """Forma tipica, valori inventati: rotta ricorrente + borsa."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('ibkr', 'Broker', 'broker', 'EUR', 'IBKR')"
    )
    # 2 acquisti ricorrenti all'1% + 1 ordine in borsa a fisso + 1 cambio valuta
    righe = [
        # trade_id, data, simbolo, rotta, buy_sell, proceeds_base, commission_base, fx
        ("T1", "2026-01-12", "VWCE", "IBRECINV", "BUY", -300.00, -3.00, 0),
        ("T2", "2026-02-12", "VWCE", "IBRECINV", "BUY", -300.00, -3.00, 0),
        ("T3", "2026-03-10", "ACME", "NASDAQ",   "BUY", -200.00, -1.00, 0),
        # la conversione valutaria NON e' un investimento: va esclusa dai costi
        ("T4", "2026-03-11", "EUR.USD", "IDEALFX", "SELL", 50.00, 0.00, 1),
        # anno precedente: serve per verificare il raggruppamento per anno
        ("T0", "2025-12-01", "VWCE", "IBRECINV", "BUY", -100.00, -1.00, 0),
    ]
    for tid, d, sym, exch, bs, pb, cb, fx in righe:
        c.execute(
            "INSERT INTO trades (account_id, trade_id, trade_date, symbol, exchange, "
            "buy_sell, currency, proceeds_base, commission_base, is_fx_conversion) "
            "VALUES (1, ?, ?, ?, ?, ?, 'EUR', ?, ?, ?)",
            (tid, d, sym, exch, bs, pb, cb, fx),
        )
    # una fee del broker fra i movimenti (categoria FEE_BROKER)
    c.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "fx_rate, raw_ref, category) "
        "VALUES (1, '2026-04-08', -0.50, 'EUR', -0.50, 1.0, 'FEE1', 'FEE_BROKER')"
    )
    c.commit()
    yield c
    c.close()


class TestTotali:
    def test_commissioni_totali_dell_anno(self, conn_costi):
        from api.queries import get_costi
        r = get_costi(conn_costi, 2026)
        # 3,00 + 3,00 + 1,00 = 7,00 (il 2025 e la conversione sono fuori)
        assert r["commissioni"] == pytest.approx(-7.00)

    def test_le_fee_del_broker_sono_contate_a_parte(self, conn_costi):
        from api.queries import get_costi
        r = get_costi(conn_costi, 2026)
        assert r["fee"] == pytest.approx(-0.50)
        assert r["totale"] == pytest.approx(-7.50)

    def test_la_conversione_valutaria_e_esclusa(self, conn_costi):
        """Un cambio EUR/USD non e' un investimento: non e' ne' volume ne' costo."""
        from api.queries import get_costi
        r = get_costi(conn_costi, 2026)
        assert r["volume"] == pytest.approx(800.00), "il cambio e' entrato nel volume"
        assert r["operazioni"] == 3

    def test_incidenza_sul_volume(self, conn_costi):
        from api.queries import get_costi
        r = get_costi(conn_costi, 2026)
        # 7,00 su 800,00 = 0,875%
        assert r["incidenza_pct"] == pytest.approx(0.875, abs=1e-4)


class TestPerRotta:
    def test_ogni_rotta_ha_la_sua_incidenza(self, conn_costi):
        """E' il numero che rende il pannello azionabile."""
        from api.queries import get_costi
        per_rotta = {x["rotta"]: x for x in get_costi(conn_costi, 2026)["per_rotta"]}
        assert per_rotta["IBRECINV"]["incidenza_pct"] == pytest.approx(1.000, abs=1e-4)
        assert per_rotta["NASDAQ"]["incidenza_pct"] == pytest.approx(0.500, abs=1e-4)

    def test_le_rotte_sono_ordinate_per_costo_decrescente(self, conn_costi):
        """Chi guarda deve trovare per prima la rotta che gli costa piu'."""
        from api.queries import get_costi
        rotte = get_costi(conn_costi, 2026)["per_rotta"]
        costi = [abs(x["commissioni"]) for x in rotte]
        assert costi == sorted(costi, reverse=True)

    def test_la_rotta_ricorrente_e_riconosciuta_come_proporzionale(self, conn_costi):
        """Il costo proporzionale non si riduce accorpando: va detto, non dedotto.

        Si riconosce dal fatto che l'incidenza e' la STESSA su importi diversi.
        """
        from api.queries import get_costi
        per_rotta = {x["rotta"]: x for x in get_costi(conn_costi, 2026)["per_rotta"]}
        assert per_rotta["IBRECINV"]["tipo"] == "proporzionale"


class TestPerAnno:
    def test_gli_anni_sono_separati(self, conn_costi):
        from api.queries import get_costi
        anni = {x["anno"]: x for x in get_costi(conn_costi, None)["per_anno"]}
        assert anni[2025]["commissioni"] == pytest.approx(-1.00)
        assert anni[2026]["commissioni"] == pytest.approx(-7.00)

    def test_senza_anno_si_ottiene_tutto_lo_storico(self, conn_costi):
        from api.queries import get_costi
        r = get_costi(conn_costi, None)
        assert r["commissioni"] == pytest.approx(-8.00)


class TestRobustezza:
    def test_db_senza_operazioni_non_esplode(self):
        """Un DB vuoto (o un utente nuovo) deve dare zeri, non un errore."""
        from api.queries import get_costi
        sqlite3.register_adapter(Decimal, str)
        c = sqlite3.connect(":memory:")
        c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
        try:
            r = get_costi(c, 2026)
            assert r["commissioni"] == pytest.approx(0.0)
            assert r["incidenza_pct"] is None, "senza volume l'incidenza non e' 0, e' indefinita"
            assert r["per_rotta"] == []
        finally:
            c.close()


class TestCancellazioneERiRegistrazione:
    """IBKR a volte annulla e ri-registra un'esecuzione.

    In `trades` si conservano TUTTE le righe come le dà IBKR (chiave
    `transaction_id`): originale (commissione −2), cancellazione (`TradeCancel`,
    segni opposti, rotta «--», commissione 0), ri-registrazione (stesso
    `trade_id`, commissione 0). Il pannello deve contarla come UNA operazione da
    200 € con 2 € di commissione — non tre righe, non 600 € di volume, non una
    rotta fantasma «--» con +200.
    """

    @pytest.fixture()
    def conn_canc(self):
        sqlite3.register_adapter(Decimal, str)
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES ('ibkr', 'Broker', 'broker', 'EUR', 'IBKR')"
        )
        righe = [
            # transaction_id, tipo, trade_id, rotta, proceeds_base, commission_base
            ("X1", "ExchTrade", "T9", "IBRECINV", -200.00, -2.00),
            ("X2", "TradeCancel", "T9", "--", 200.00, 0.00),
            ("X3", "ExchTrade", "T9", "IBRECINV", -200.00, 0.00),
            ("X4", "ExchTrade", "T8", "IBRECINV", -300.00, -3.00),
        ]
        for tx, tipo, tid, exch, pb, cb in righe:
            c.execute(
                "INSERT INTO trades (account_id, transaction_id, transaction_type, "
                "trade_id, trade_date, symbol, exchange, currency, proceeds_base, "
                "commission_base, is_fx_conversion) "
                "VALUES (1, ?, ?, ?, '2025-03-10', 'VWCE', ?, 'EUR', ?, ?, 0)",
                (tx, tipo, tid, exch, pb, cb),
            )
        c.commit()
        yield c
        c.close()

    def test_e_una_operazione_sola_con_la_sua_commissione(self, conn_canc):
        from api.queries import get_costi
        r = get_costi(conn_canc, None)
        assert r["operazioni"] == 2
        assert r["commissioni"] == pytest.approx(-5.00)
        assert r["volume"] == pytest.approx(500.00), "il volume e' stato contato doppio"

    def test_la_cancellazione_non_crea_una_rotta_fantasma(self, conn_canc):
        from api.queries import get_costi
        per_rotta = {x["rotta"]: x for x in get_costi(conn_canc, None)["per_rotta"]}
        assert set(per_rotta) == {"IBRECINV"}
        assert per_rotta["IBRECINV"]["operazioni"] == 2
        assert per_rotta["IBRECINV"]["volume"] == pytest.approx(500.00)
        assert per_rotta["IBRECINV"]["commissioni"] == pytest.approx(-5.00)

    def test_una_cancellazione_senza_ri_registrazione_annulla_l_operazione(self, conn_canc):
        """Se IBKR annulla e NON ri-registra, l'operazione non e' avvenuta: resta
        solo l'eventuale commissione trattenuta, che e' un costo vero."""
        from api.queries import get_costi
        conn_canc.execute("DELETE FROM trades WHERE transaction_id = 'X3'")
        conn_canc.commit()
        r = get_costi(conn_canc, None)
        assert r["volume"] == pytest.approx(300.00)
        assert r["commissioni"] == pytest.approx(-5.00)
