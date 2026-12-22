"""Test dell'opzione --from-file di connectors.ibkr.run.

--from-file processa un XML Flex LOCALE attraverso il path LIVE (normalize_for_live,
guard pre-cutoff ATTIVA) invece di scaricare dal Flex Web Service: serve a colmare
i buchi post-cutoff (es. dividendi già in un XML locale) senza aprire
eccezioni al confine .
"""

from __future__ import annotations

import sys
import types
from datetime import date

import pytest

from connectors.ibkr import run as run_mod
from connectors.ibkr.tests.test_dividends import DIVIDENDS_XML


# --- Risoluzione del path (CLI > env > None) -----------------------------------

def test_resolve_from_file_cli_wins():
    assert run_mod._resolve_from_file("a.xml", {"IBKR_FLEX_XML_FILE": "b.xml"}) == "a.xml"


def test_resolve_from_file_env_fallback():
    assert run_mod._resolve_from_file(None, {"IBKR_FLEX_XML_FILE": "b.xml"}) == "b.xml"


def test_resolve_from_file_none_means_fetch():
    assert run_mod._resolve_from_file(None, {}) is None


# --- main() in modalità from-file ----------------------------------------------

class _FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakePgCfg:
    def dsn(self) -> str:
        return "postgresql://fake"


def test_main_from_file_uses_live_guard_and_skips_fetch(tmp_path, monkeypatch):
    """In modalità from-file: fetch MAI chiamato, guard pre-cutoff attiva
    (le righe 2025 dell'XML NON arrivano alla scrittura), exit code 0."""
    xml_path = tmp_path / "flex.xml"
    xml_path.write_text(DIVIDENDS_XML, encoding="utf-8")

    # fetch non deve MAI essere invocato in questa modalità
    def _no_fetch(**kwargs):
        raise AssertionError("fetch() non deve essere chiamato con --from-file")

    monkeypatch.setattr(run_mod, "fetch", _no_fetch)
    # config IBKR (token) NON richiesta in from-file: se la chiedesse, fallirebbe
    monkeypatch.setattr(
        run_mod, "load_ibkr_config",
        lambda: (_ for _ in ()).throw(AssertionError("config IBKR non necessaria")),
    )
    monkeypatch.setattr(run_mod, "load_postgres_config", lambda: _FakePgCfg())

    # psycopg finto: main fa `import psycopg` al suo interno
    fake_psycopg = types.ModuleType("psycopg")
    fake_psycopg.connect = lambda dsn: _FakeConn()
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    written = {}

    def _fake_write(conn, data, *, dialect):
        written["dates"] = sorted(t.date for t in data.transactions)
        return {"positions": 0, "balances": 0, "snapshots": 0,
                "transactions": len(data.transactions)}

    monkeypatch.setattr(run_mod, "write_normalized", _fake_write)

    rc = run_mod.main(["--from-file", str(xml_path)])
    assert rc == 0
    # guard : solo righe >= 2026-01-01 (le 2 del 2025 sono scartate)
    assert written["dates"], "nessuna riga scritta"
    assert all(d >= date(2026, 1, 1) for d in written["dates"])
    assert len(written["dates"]) == 3  # dividendo+ritenuta FOOBAR 2026 + deposito 2026


def test_main_from_file_missing_file_fails_cleanly(monkeypatch):
    monkeypatch.setattr(run_mod, "load_postgres_config", lambda: _FakePgCfg())
    rc = run_mod.main(["--from-file", "/percorso/inesistente.xml"])
    assert rc == 3  # fail pulito, exit code != 0 (come un fetch fallito)


# --- --solo: scrivere UNA tabella da un XML locale -----------

def test_main_from_file_solo_scrive_solo_le_tabelle_richieste(tmp_path, monkeypatch):
    """Con --solo corporate_actions l'XML (che contiene anche posizioni, NAV e
    operazioni) scrive SOLO le azioni societarie: le altre tabelle 2026 restano
    quelle dell'ingest notturno (niente riscrittura dei movimenti non-EUR con la
    convenzione IBKR)."""
    from connectors.ibkr.tests.test_corporate_actions import (
        CA_NUOVO, CA_VECCHIO, POSIZIONE_ACME, TRADES_ACME, _xml,
    )
    xml_path = tmp_path / "flex.xml"
    xml_path.write_text(_xml(CA_NUOVO + CA_VECCHIO, trades=TRADES_ACME,
                             posizioni=POSIZIONE_ACME), encoding="utf-8")
    monkeypatch.setattr(run_mod, "load_postgres_config", lambda: _FakePgCfg())
    fake_psycopg = types.ModuleType("psycopg")
    fake_psycopg.connect = lambda dsn: _FakeConn()
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)
    scritto = {}

    def _fake_write(conn, data, *, dialect):
        scritto["data"] = data
        return {"positions": 0, "balances": 0, "snapshots": 0, "transactions": 0,
                "trades": 0, "corporate_actions": len(data.corporate_actions)}

    monkeypatch.setattr(run_mod, "write_normalized", _fake_write)
    rc = run_mod.main(["--from-file", str(xml_path), "--solo", "corporate_actions"])
    assert rc == 0
    d = scritto["data"]
    assert len(d.corporate_actions) == 2
    assert (d.positions, d.snapshots, d.trades, d.transactions, d.balances) == ([], [], [], [], [])


def test_main_solo_tabella_sconosciuta_rifiutata():
    with pytest.raises(SystemExit):
        run_mod.main(["--from-file", "x.xml", "--solo", "trade"])
