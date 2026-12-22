"""Connettore IBKR dopo .

* `check_export_coherence`/`ExportIncoerente` (exit 5) rifiuta SOLO gli export
  incoerenti: basi miste negli snapshot, più `accountId`, righe con valori in base
  senza una base dichiarata. Un CAMBIO di base rispetto al DB è un dato, non un errore.
* Snapshot con chiave `(snapshot_date, currency_ref)`: la serie CHF affianca la EUR.
* «La base della prima scrittura resta»: su una riga già presente le
  colonne native/descrittive si aggiornano, `*_base`/`fx_rate`/`base_currency` solo
  se la base dell'export è quella della riga .
* Saldi IBKR: `base_currency = currency`, `balance_base = balance`
  ((a)).

Fixture SINTETICHE (conto finto, importi inventati): mai importi reali nei test.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import sys
import types
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ibkr import run as run_mod
from connectors.ibkr.db import (
    DIALECT_SQLITE,
    ExportIncoerente,
    check_export_coherence,
    write_normalized,
)
from connectors.ibkr.normalize import normalize

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)

_TABELLE = ("accounts", "positions", "balances", "net_worth_snapshots", "transactions",
            "trades", "corporate_actions")

# colonne «in base» per tabella: devono restare intatte su una riga
# nata a base EUR quando arriva un export CHF
_COL_BASE = {
    "transactions": "amount_base, fx_rate, base_currency",
    "trades": "proceeds_base, commission_base, fx_rate, base_currency",
    "positions": "market_value_base, fx_rate, base_currency",
    "corporate_actions": "fx_rate, base_currency",
    "balances": "balance_base, fx_rate, base_currency",
}


def _xml(base: str | None, *, fx: str, descr: str = "Dividendo XYZ",
         snapshots: tuple[tuple[str, str], ...] = (("20260108", "100"), ("20260109", "101")),
         extra_cash: str = "", account_snap: str = "U1234567",
         base_seconda_riga: str | None = None) -> str:
    """Export sintetico: uno snapshot per data, un dividendo USD, un acquisto USD,
    una posizione USD, un'azione societaria USD, un saldo USD.

    `fx` = fxRateToBase USD→base (diverso fra export EUR e CHF, come nella realtà).
    """
    righe_snap = []
    for i, (d, tot) in enumerate(snapshots):
        b = base_seconda_riga if (i == 1 and base_seconda_riga) else base
        acc = account_snap if i == len(snapshots) - 1 else "U1234567"
        righe_snap.append(
            f'<EquitySummaryByReportDateInBase accountId="{acc}" currency="{b}" '
            f'reportDate="{d}" cash="10" stock="{tot}" total="{tot}"/>')
    summary = "" if base is None else (
        "<EquitySummaryInBase>" + "".join(righe_snap) + "</EquitySummaryInBase>")
    return f"""<FlexQueryResponse queryName="q" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20260101" toDate="20260109">{summary}
      <OpenPositions>
        <OpenPosition accountId="U1234567" symbol="XYZ" assetCategory="STK" currency="USD"
          position="2" positionValue="200" fxRateToBase="{fx}" reportDate="20260109"/>
      </OpenPositions>
      <CashReport>
        <CashReportCurrency accountId="U1234567" currency="USD" levelOfDetail="Currency"
          fromDate="20260101" toDate="20260109" endingCash="5"/>
      </CashReport>
      <CashTransactions>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="{fx}"
          amount="10" type="Dividends" symbol="XYZ" dateTime="20260105;120000"
          settleDate="20260105" transactionID="9001" description="{descr}"
          levelOfDetail="DETAIL"/>{extra_cash}
      </CashTransactions>
      <Trades>
        <Trade accountId="U1234567" currency="USD" fxRateToBase="{fx}" assetCategory="STK"
          symbol="XYZ" tradeDate="20260106" tradeID="77" transactionID="9002"
          buySell="BUY" quantity="2" tradePrice="100" proceeds="-200" ibCommission="-1"
          ibCommissionCurrency="USD" levelOfDetail="EXECUTION" transactionType="ExchTrade"/>
      </Trades>
      <CorporateActions>
        <CorporateAction accountId="U1234567" currency="USD" fxRateToBase="{fx}" type="RS"
          symbol="XYZ" conid="1" reportDate="20260107" quantity="1" transactionID="9003"
          levelOfDetail="DETAIL"/>
      </CorporateActions>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


def _xml_eur(**kw) -> str:
    return _xml("EUR", fx="0.9", **kw)


# Export CHF: stesse righe (stessi transactionID), cambio USD→CHF diverso, descrizione
# rettificata da IBKR, uno snapshot e un dividendo NUOVI dopo l'ultimo EUR.
_NUOVO_DIVIDENDO = """
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.8"
          amount="20" type="Dividends" symbol="XYZ" dateTime="20260110;120000"
          settleDate="20260110" transactionID="9101" description="Dividendo nuovo"
          levelOfDetail="DETAIL"/>"""


def _xml_chf(**kw) -> str:
    kw.setdefault("snapshots", (("20260108", "95"), ("20260109", "96"), ("20260110", "97")))
    kw.setdefault("descr", "Dividendo XYZ (rettificato)")
    kw.setdefault("extra_cash", _NUOVO_DIVIDENDO)
    return _xml("CHF", fx="0.8", **kw)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _conta(conn) -> dict[str, int]:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _TABELLE}


def _md5(conn, sql: str) -> str:
    return hashlib.md5(repr(conn.execute(sql).fetchall()).encode()).hexdigest()


def _checksum_db(conn) -> dict[str, str]:
    # imported_at escluso: è l'ora di inserimento, non un dato (non cambia comunque
    # sull'upsert, che non la aggiorna)
    out = {}
    for t in _TABELLE:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")
                if r[1] not in ("imported_at", "created_at")]
        out[t] = _md5(conn, f"SELECT {', '.join(cols)} FROM {t} ORDER BY id")
    return out


# --- 1. cambio di base: si scrive, la serie EUR e le basi EUR restano -------------

def test_export_chf_su_serie_eur_scrive_accanto_senza_toccare_l_eur(conn, caplog):
    write_normalized(conn, normalize(_xml_eur()), dialect=DIALECT_SQLITE)
    snap_eur = _md5(conn, "SELECT * FROM net_worth_snapshots WHERE currency_ref='EUR' ORDER BY id")
    base_prima = {t: _md5(conn, f"SELECT id, {c} FROM {t} ORDER BY id")
                  for t, c in _COL_BASE.items()}
    max_id = {t: conn.execute(f"SELECT MAX(id) FROM {t}").fetchone()[0] for t in _COL_BASE}
    assert all(max_id.values())

    with caplog.at_level(logging.WARNING, logger="connectors.ibkr.db"):
        write_normalized(conn, normalize(_xml_chf()), dialect=DIALECT_SQLITE)

    # serie EUR: md5 invariato; serie CHF accanto, una riga per data
    assert _md5(conn, "SELECT * FROM net_worth_snapshots WHERE currency_ref='EUR' "
                      "ORDER BY id") == snap_eur
    assert conn.execute(
        "SELECT snapshot_date, currency_ref, CAST(net_worth AS REAL) FROM net_worth_snapshots "
        "WHERE currency_ref='CHF' ORDER BY snapshot_date").fetchall() == [
        ("2026-01-08", "CHF", 95.0), ("2026-01-09", "CHF", 96.0), ("2026-01-10", "CHF", 97.0)]

    # righe preesistenti: colonne in base INTATTE
    for t, c in _COL_BASE.items():
        assert _md5(conn, f"SELECT id, {c} FROM {t} WHERE id <= {max_id[t]} "
                          "ORDER BY id") == base_prima[t], t

    # colonne native/descrittive aggiornate (una rettifica IBKR passa)
    assert conn.execute("SELECT description FROM transactions WHERE raw_ref='ibkr:9001'"
                        ).fetchone()[0] == "Dividendo XYZ (rettificato)"

    # riga nuova: nasce con la base dell'export
    assert conn.execute(
        "SELECT base_currency, CAST(amount_base AS REAL) FROM transactions "
        "WHERE raw_ref='ibkr:9101'").fetchone() == ("CHF", 16.0)

    # accounts.currency = base dichiarata dall'ultimo export (descrittivo)
    assert conn.execute("SELECT currency FROM accounts WHERE source='ibkr'").fetchone() == ("CHF",)

    # un WARNING, che nomina le due serie
    avvisi = [r for r in caplog.records if "serie parallele" in r.getMessage()]
    assert len(avvisi) == 1 and "CHF" in avvisi[0].getMessage() \
        and "EUR" in avvisi[0].getMessage()


def test_le_colonne_in_base_eur_restano_valori_eur(conn):
    """Valori espliciti, non solo md5: il dividendo 10 USD a fxRateToBase 0,9 resta
    9 EUR anche dopo l'export CHF (che direbbe 8 CHF)."""
    write_normalized(conn, normalize(_xml_eur()), dialect=DIALECT_SQLITE)
    write_normalized(conn, normalize(_xml_chf()), dialect=DIALECT_SQLITE)
    assert conn.execute(
        "SELECT CAST(amount_base AS REAL), CAST(fx_rate AS REAL), base_currency "
        "FROM transactions WHERE raw_ref='ibkr:9001'").fetchone() == (9.0, 0.9, "EUR")
    assert conn.execute(
        "SELECT CAST(proceeds_base AS REAL), CAST(commission_base AS REAL), base_currency "
        "FROM trades WHERE transaction_id='9002'").fetchone() == (-180.0, -0.9, "EUR")
    assert conn.execute(
        "SELECT CAST(market_value_base AS REAL), base_currency FROM positions"
    ).fetchone() == (180.0, "EUR")
    assert conn.execute(
        "SELECT CAST(fx_rate AS REAL), base_currency FROM corporate_actions"
    ).fetchone() == (0.9, "EUR")


def test_stessa_base_aggiorna_ancora_le_colonne_in_base(conn):
    """A parità di base la rettifica di IBKR passa anche sulle colonne in base (come
    prima di): l'export EUR con un cambio diverso aggiorna amount_base."""
    write_normalized(conn, normalize(_xml_eur()), dialect=DIALECT_SQLITE)
    write_normalized(conn, normalize(_xml("EUR", fx="0.5")), dialect=DIALECT_SQLITE)
    assert conn.execute(
        "SELECT CAST(amount_base AS REAL), CAST(fx_rate AS REAL) FROM transactions "
        "WHERE raw_ref='ibkr:9001'").fetchone() == (5.0, 0.5)
    assert conn.execute("SELECT CAST(proceeds_base AS REAL) FROM trades").fetchone() == (-100.0,)


def test_secondo_run_chf_lascia_il_db_identico(conn):
    write_normalized(conn, normalize(_xml_eur()), dialect=DIALECT_SQLITE)
    write_normalized(conn, normalize(_xml_chf()), dialect=DIALECT_SQLITE)
    prima = _checksum_db(conn)
    conteggi = _conta(conn)
    write_normalized(conn, normalize(_xml_chf()), dialect=DIALECT_SQLITE)
    assert _conta(conn) == conteggi
    assert _checksum_db(conn) == prima


# --- 2. saldi IBKR: base = valuta del saldo ((a)) --------------

def test_saldi_ibkr_hanno_base_nativa(conn):
    data = normalize(_xml_chf())
    (saldo,) = data.balances
    assert (saldo.currency, saldo.base_currency, saldo.balance_base, saldo.fx_rate) == \
        ("USD", "USD", Decimal("5"), Decimal(1))
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    assert conn.execute(
        "SELECT currency, base_currency, CAST(balance_base AS REAL), CAST(fx_rate AS REAL) "
        "FROM balances").fetchone() == ("USD", "USD", 5.0, 1.0)


def test_saldo_nato_a_base_eur_resta_del_backfill(conn):
    """Un saldo USD scritto prima della base per riga (base EUR, balance_base dal backfill BCE)
    non viene riscritto in USD dall'export: si aggiorna solo il saldo nativo."""
    conn.execute("INSERT INTO accounts (source, name, type) VALUES ('ibkr','U1234567','broker')")
    conn.execute(
        "INSERT INTO balances (account_id, balance, currency, as_of_date, balance_base, "
        "fx_rate, base_currency) VALUES (1, 4, 'USD', '2026-01-09', 3.6, 1.11, 'EUR')")
    write_normalized(conn, normalize(_xml_chf()), dialect=DIALECT_SQLITE)
    assert conn.execute(
        "SELECT CAST(balance AS REAL), CAST(balance_base AS REAL), CAST(fx_rate AS REAL), "
        "base_currency FROM balances").fetchone() == (5.0, 3.6, 1.11, "EUR")


# --- 3. export incoerenti: exit 5, 0 righe -----------------------------------------

def _incoerenti():
    return {
        "due_valute_negli_snapshot": _xml("EUR", fx="0.9", base_seconda_riga="CHF"),
        "due_conti_negli_snapshot": _xml("EUR", fx="0.9", account_snap="U7654321"),
        "righe_in_base_senza_base_dichiarata": _xml(None, fx="0.9"),
    }


@pytest.mark.parametrize("caso", sorted(_incoerenti()))
def test_export_incoerente_rifiutato_senza_scrivere(conn, caso):
    write_normalized(conn, normalize(_xml_eur()), dialect=DIALECT_SQLITE)
    prima = _conta(conn)
    checksum = _checksum_db(conn)
    data = normalize(_incoerenti()[caso])
    with pytest.raises(ExportIncoerente, match="incoerente"):
        check_export_coherence(data)
    with pytest.raises(ExportIncoerente):
        write_normalized(conn, data, dialect=DIALECT_SQLITE)
    assert _conta(conn) == prima
    assert _checksum_db(conn) == checksum


def test_snapshot_senza_valuta_rifiutato():
    data = normalize(_xml("EUR", fx="0.9").replace('currency="EUR" reportDate="20260109"',
                                                    'currency="" reportDate="20260109"'))
    assert any(not s.currency_ref for s in data.snapshots)
    with pytest.raises(ExportIncoerente, match="senza valuta"):
        check_export_coherence(data)


def test_solo_azioni_societarie_senza_fx_da_file_senza_base_passa():
    """Un file senza sezione «in base» resta importabile se le sue righe
    non portano valori in base (base = nativa)."""
    xml = _xml(None, fx="0.9")
    xml = xml[:xml.index("<OpenPositions>")] + xml[xml.index("<CorporateActions>"):]
    xml = xml.replace(' fxRateToBase="0.9" type="RS"', ' type="RS"')
    data = normalize(xml)
    assert check_export_coherence(data) is None
    assert [r.base_currency for r in data.corporate_actions] == ["USD"]


def test_coerente_restituisce_la_base():
    assert check_export_coherence(normalize(_xml_chf())) == "CHF"
    assert check_export_coherence(normalize(_xml_eur())) == "EUR"


# --- 4. run.main: exit 5 PRIMA di aprire il DB ---------------------------------------

class _FakePgCfg:
    def dsn(self) -> str:
        return "postgresql://fake"


@pytest.mark.parametrize("caso", sorted(_incoerenti()))
def test_main_export_incoerente_esce_5_senza_connettersi(tmp_path, monkeypatch, caso):
    xml_path = tmp_path / "flex.xml"
    xml_path.write_text(_incoerenti()[caso], encoding="utf-8")
    monkeypatch.setattr(run_mod, "load_postgres_config", lambda: _FakePgCfg())
    fake_psycopg = types.ModuleType("psycopg")

    def _connect(dsn):
        raise AssertionError("export incoerente: il DB non va nemmeno aperto")

    fake_psycopg.connect = _connect
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)
    assert run_mod.main(["--from-file", str(xml_path)]) == 5


def test_main_incoerenza_solo_nel_pre_cutoff_e_comunque_rifiutata(tmp_path, monkeypatch):
    """Il controllo gira sull'export INTERO, prima del filtro : basi miste in una
    riga pre-2026 (che il run non scriverebbe) rendono comunque ambigua l'etichetta."""
    xml = _xml("EUR", fx="0.9", base_seconda_riga="CHF",
               snapshots=(("20251231", "99"), ("20251230", "98"), ("20260109", "101")))
    xml_path = tmp_path / "flex.xml"
    xml_path.write_text(xml, encoding="utf-8")
    monkeypatch.setattr(run_mod, "load_postgres_config", lambda: _FakePgCfg())
    fake_psycopg = types.ModuleType("psycopg")
    fake_psycopg.connect = lambda dsn: (_ for _ in ()).throw(AssertionError("non connettere"))
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)
    assert run_mod.main(["--from-file", str(xml_path)]) == 5


def test_main_write_incoerente_esce_5(tmp_path, monkeypatch):
    """Anche se l'incoerenza emerge in scrittura (difesa in profondità) l'exit è 5."""
    xml_path = tmp_path / "flex.xml"
    xml_path.write_text(_xml_chf(), encoding="utf-8")
    monkeypatch.setattr(run_mod, "load_postgres_config", lambda: _FakePgCfg())

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    fake_psycopg = types.ModuleType("psycopg")
    fake_psycopg.connect = lambda dsn: _FakeConn()
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    def _write(conn, data, *, dialect):
        raise ExportIncoerente("export IBKR incoerente: prova")

    monkeypatch.setattr(run_mod, "write_normalized", _write)
    assert run_mod.main(["--from-file", str(xml_path)]) == 5
