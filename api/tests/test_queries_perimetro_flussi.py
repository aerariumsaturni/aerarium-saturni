"""Perimetro dei flussi di `get_summary`: SOLO il conto broker, e i NULL non esplodono.

Fonte: il NAV da cui i flussi vengono sottratti e' solo del broker. Un `deposit` scritto da un
connettore bancario non ha contropartita in quel NAV: contarlo farebbe crescere `versato_netto`
e calare `guadagno` della stessa cifra, e falserebbe TWR/XIRR, senza un errore a schermo.

NULL: `amount_base` manca quando non c'e' un cambio alla data. La riga si esclude e si dichiara,
come in savings/dividends/liquidity/FIRE; non deve mai far rispondere 500 a `/api/summary`.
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


def _conn_base() -> sqlite3.Connection:
    """DB minimo: un conto broker, due snapshot, un deposito broker da 1000."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))

    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('ibkr', 'Broker', 'broker', 'EUR', 'IBKR')"
    )
    for snap_date, nav in (("2026-01-01", 10000.00), ("2026-06-22", 12000.00)):
        c.execute(
            "INSERT INTO net_worth_snapshots "
            "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref) "
            "VALUES (?, ?, 0, ?, 'EUR')",
            (snap_date, nav, nav),
        )
    c.execute(
        "INSERT INTO transactions "
        "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
        "VALUES (1, '2026-02-01', 1000.0, 'EUR', 1000.0, 1.0, 'IBKR-DEP', 'deposit')"
    )
    c.commit()
    return c


def _aggiungi_conto_banca(c: sqlite3.Connection) -> int:
    """Un conto bancario (fonte diversa dal broker), come sara' Alpian."""
    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('alpian', 'Conto CH', 'bank', 'CHF', 'Alpian')"
    )
    return c.execute("SELECT last_insert_rowid()").fetchone()[0]


class TestPerimetroFonte:
    """I flussi che alimentano versato/guadagno/TWR/XIRR sono SOLO del broker."""

    def test_riferimento_senza_conti_bancari(self):
        """Riferimento: con il solo conto broker, versato = 1000 e guadagno = 1000."""
        from api.queries import get_summary
        c = _conn_base()
        try:
            r = get_summary(c, "YTD")
            assert r["versato_netto"] == pytest.approx(1000.0)
            # 12000 - 10000 - 1000 = 1000
            assert r["guadagno"] == pytest.approx(1000.0)
        finally:
            c.close()

    def test_deposito_su_conto_bancario_NON_entra_nel_versato(self):
        """Un `deposit` su un conto non-broker non e' un versamento nel broker.

        E' il caso Alpian: il NAV degli snapshot e' solo del broker, quindi un
        deposito altrove non ha alcun corrispettivo da cui sottrarlo.
        """
        from api.queries import get_summary
        c = _conn_base()
        try:
            banca = _aggiungi_conto_banca(c)
            c.execute(
                "INSERT INTO transactions "
                "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
                "VALUES (?, '2026-03-01', 5000.0, 'CHF', 5300.0, 0.9434, 'ALP-1', 'deposit')",
                (banca,),
            )
            c.commit()
            r = get_summary(c, "YTD")
            assert r["versato_netto"] == pytest.approx(1000.0), (
                "il deposito sul conto bancario e' entrato nel versato del broker"
            )
            assert r["guadagno"] == pytest.approx(1000.0), (
                "il guadagno e' stato eroso da un flusso che il NAV non contiene"
            )
        finally:
            c.close()

    def test_prelievo_su_conto_bancario_NON_entra_nel_versato(self):
        """Simmetrico: nemmeno un `withdrawal` fuori dal broker deve contare."""
        from api.queries import get_summary
        c = _conn_base()
        try:
            banca = _aggiungi_conto_banca(c)
            c.execute(
                "INSERT INTO transactions "
                "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
                "VALUES (?, '2026-03-01', -2000.0, 'CHF', -2120.0, 0.9434, 'ALP-2', 'withdrawal')",
                (banca,),
            )
            c.commit()
            r = get_summary(c, "YTD")
            assert r["versato_netto"] == pytest.approx(1000.0)
        finally:
            c.close()

    def test_il_TWR_non_cambia_per_un_movimento_fuori_dal_broker(self):
        """Il TWR e' la metrica piu' esposta: un flusso inesistente lo distorce."""
        from api.queries import get_summary
        c = _conn_base()
        try:
            twr_prima = get_summary(c, "YTD")["twr"]
            banca = _aggiungi_conto_banca(c)
            c.execute(
                "INSERT INTO transactions "
                "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
                "VALUES (?, '2026-03-01', 5000.0, 'CHF', 5300.0, 0.9434, 'ALP-3', 'deposit')",
                (banca,),
            )
            c.commit()
            assert get_summary(c, "YTD")["twr"] == pytest.approx(twr_prima), (
                "un movimento fuori dal broker ha cambiato il TWR"
            )
        finally:
            c.close()


class TestAmountBaseNull:
    """Una riga senza controvalore in euro si esclude e si dichiara, non esplode."""

    def test_amount_base_null_sul_broker_non_solleva(self):
        """Prima del fix: `float(None)` -> TypeError -> /api/summary in 500."""
        from api.queries import get_summary
        c = _conn_base()
        try:
            c.execute(
                "INSERT INTO transactions "
                "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
                "VALUES (1, '2026-03-01', 900.0, 'CHF', NULL, NULL, 'IBKR-NOFX', 'deposit')"
            )
            c.commit()
            r = get_summary(c, "YTD")  # non deve sollevare
            assert r["versato_netto"] == pytest.approx(1000.0), (
                "la riga senza cambio e' stata contata come se fosse in euro"
            )
        finally:
            c.close()

    def test_le_righe_escluse_vengono_DICHIARATE(self):
        """Escludere in silenzio sarebbe peggio che esplodere: va detto."""
        from api.queries import get_summary
        c = _conn_base()
        try:
            c.execute(
                "INSERT INTO transactions "
                "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
                "VALUES (1, '2026-03-01', 900.0, 'CHF', NULL, NULL, 'IBKR-NOFX', 'deposit')"
            )
            c.commit()
            r = get_summary(c, "YTD")
            assert r.get("fx_incomplete") is True, (
                "una riga esclusa non e' stata dichiarata in fx_incomplete"
            )
            assert "CHF" in (r.get("fx_note") or ""), (
                "la nota non dice quale valuta e' rimasta fuori"
            )
        finally:
            c.close()

    def test_senza_righe_escluse_nessun_allarme(self):
        """Il contrario: se tutto e' convertito, non si spaventa l'utente."""
        from api.queries import get_summary
        c = _conn_base()
        try:
            r = get_summary(c, "YTD")
            assert r.get("fx_incomplete") is False
            assert r.get("fx_note") is None
        finally:
            c.close()
