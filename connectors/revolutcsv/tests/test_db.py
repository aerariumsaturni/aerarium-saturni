"""Test DB del backfill Revolut CSV: mapping conti, cutoff, scrittura, idempotenza.

Stand-in: SQLite in-memory (stessa logica SQL del run Postgres, dialetto 'sqlite').
La verifica su Postgres reale si prova su un Postgres reale.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from connectors.revolutcsv import run
from connectors.revolutcsv.db import (
    DIALECT_SQLITE,
    compute_cutoff,
    count_transactions,
    resolve_account_id,
)
from connectors.revolutcsv.normalize import parse_statement_text
from connectors.revolutcsv.run import run_backfill
from core.jobs import REFUSED_EXIT

D = DIALECT_SQLITE


@pytest.fixture()
def parsed(statement_csv):
    return parse_statement_text(statement_csv)


# --- scelta del conto -------------------------------------------------------------

def test_eur_account_is_the_one_with_most_eb_transactions(conn):
    # id 1 ha 3 tx EB, id 2 ne ha 1: vince id 1 (query, niente id hardcodati)
    assert resolve_account_id(conn, D, "EUR") == 1


def test_non_revolut_account_never_chosen(conn):
    # il conto Buddy Bank (EUR, id 5) ha tx più vecchie ma NON è Revolut
    assert resolve_account_id(conn, D, "EUR") != 5


def test_currency_without_account_returns_none(conn):
    assert resolve_account_id(conn, D, "MXN") is None
    assert resolve_account_id(conn, D, "JPY") is None


def test_usd_and_chf_accounts_resolved(conn):
    assert resolve_account_id(conn, D, "USD") == 3
    assert resolve_account_id(conn, D, "CHF") == 4  # anche senza tx EB


# --- cutoff per-valuta (pattern) --------------------------------------------

def test_cutoff_per_currency_is_min_eb_date(conn):
    assert compute_cutoff(conn, D, "EUR") == date(2026, 5, 7)
    assert compute_cutoff(conn, D, "USD") == date(2026, 5, 9)


def test_cutoff_fallback_to_global_revolut_min(conn):
    # CHF non ha tx EB -> fallback = min globale Revolut (2026-05-07),
    # NON la tx Buddy Bank del 2026-04-28 (istituto diverso)
    assert compute_cutoff(conn, D, "CHF") == date(2026, 5, 7)


def test_cutoff_none_when_no_eb_transactions_at_all(conn):
    conn.execute("DELETE FROM transactions")
    conn.commit()
    assert compute_cutoff(conn, D, "EUR") is None


# --- run_backfill: scrittura, cutoff rispettato, skip -------------------------------

def test_backfill_writes_only_pre_cutoff(conn, parsed):
    report = run_backfill(conn, D, parsed)
    eur = report.by_currency["EUR"]
    # 6 righe nel file, 5 pre-cutoff (la riga del 2026-05-12 è competenza EB)
    assert (eur.rows_in_file, eur.importable, eur.written, eur.new) == (6, 5, 5, 5)
    assert eur.skipped_post_cutoff == 1
    assert eur.account_id == 1
    usd = report.by_currency["USD"]
    assert (usd.rows_in_file, usd.importable, usd.new) == (3, 2, 2)
    chf = report.by_currency["CHF"]
    # 'May 7, 2026' NON è < cutoff 2026-05-07: esclusa (confine stretto)
    assert (chf.rows_in_file, chf.importable, chf.new) == (2, 1, 1)

    # nessuna riga revcsv >= cutoff in tabella (post-cutoff MAI scritte)
    rows = conn.execute(
        "SELECT t.date, a.currency FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id WHERE t.raw_ref LIKE 'revcsv:%'"
    ).fetchall()
    assert len(rows) == 8  # 5 EUR + 2 USD + 1 CHF
    cutoffs = {"EUR": "2026-05-07", "USD": "2026-05-09", "CHF": "2026-05-07"}
    for d, ccy in rows:
        assert d < cutoffs[ccy]


def test_backfill_eur_rows_written_on_most_eb_account(conn, parsed):
    run_backfill(conn, D, parsed)
    n_on_target = conn.execute(
        "SELECT COUNT(*) FROM transactions "
        "WHERE raw_ref LIKE 'revcsv:%' AND account_id = 1").fetchone()[0]
    n_on_other = conn.execute(
        "SELECT COUNT(*) FROM transactions "
        "WHERE raw_ref LIKE 'revcsv:%' AND account_id = 2").fetchone()[0]
    assert (n_on_target, n_on_other) == (5, 0)


def test_backfill_written_fields(conn, parsed):
    run_backfill(conn, D, parsed)
    amount, currency, amount_base, fx_rate, counterparty, category = conn.execute(
        "SELECT amount, currency, amount_base, fx_rate, counterparty, category "
        "FROM transactions WHERE raw_ref LIKE 'revcsv:%' AND currency='USD' "
        "AND description='Demo Airline'").fetchone()
    assert (str(amount), currency) == ("-40", "USD")
    assert amount_base is None and fx_rate is None  # non-EUR: base a NULL (poi ecb.run)
    assert counterparty == "Demo Airline"
    assert category == "CARD_PAYMENT"
    fee = conn.execute(
        "SELECT amount_base, fx_rate, category FROM transactions "
        "WHERE raw_ref LIKE 'revcsv:%' AND description='Card Issuance Fee'").fetchone()
    # NB: l'affinità NUMERIC di sqlite normalizza '1.0' -> 1: si confronta il valore
    assert (str(fee[0]), float(fee[1]), fee[2]) == ("-6.45", 1.0, "FEE")


def test_unknown_currency_section_skipped_with_count(conn, parsed):
    report = run_backfill(conn, D, parsed)
    mxn = report.by_currency["MXN"]
    assert mxn.skip_reason == "no-account"
    assert (mxn.rows_in_file, mxn.written, mxn.new) == (1, 0, 0)
    n = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE currency='MXN'").fetchone()[0]
    assert n == 0
    # la sezione pocket resta fuori e conteggiata
    assert report.ignored_sections == {"Gadget (EUR)": 1}


def test_backfill_skips_all_when_no_cutoff(conn, parsed):
    conn.execute("DELETE FROM transactions")
    conn.commit()
    report = run_backfill(conn, D, parsed)
    assert all(r.skip_reason in ("no-account", "no-cutoff")
               for r in report.by_currency.values())
    assert count_transactions(conn) == 0


# --- idempotenza e dry-run ----------------------------------------------------------

def test_backfill_idempotent_second_run_zero_new(conn, parsed):
    first = run_backfill(conn, D, parsed)
    total_after_first = count_transactions(conn)
    second = run_backfill(conn, D, parsed)
    assert first.total_new == 8
    assert second.total_new == 0                      # 2° run = 0 nuove
    assert count_transactions(conn) == total_after_first  # nessun duplicato


def test_dry_run_writes_nothing(conn, parsed):
    before = count_transactions(conn)
    report = run_backfill(conn, D, parsed, dry_run=True)
    assert count_transactions(conn) == before
    eur = report.by_currency["EUR"]
    # i conteggi informativi ci sono, ma written/new restano a zero
    assert (eur.importable, eur.written, eur.new) == (5, 0, 0)
    assert eur.cutoff == date(2026, 5, 7)


def test_backfill_dichiara_base_currency_eur(conn, parsed):
    """migr. 010: ogni riga scritta dichiara la valuta di amount_base.
    Il connettore scrive amount_base in EUR (anche NULL in attesa del BCE): base 'EUR'
    esplicita, anche sulle righe USD/CHF. Lo schema di test non ha default."""
    run_backfill(conn, D, parsed)
    basi = conn.execute(
        "SELECT DISTINCT base_currency FROM transactions WHERE raw_ref LIKE 'revcsv:%'"
    ).fetchall()
    assert basi == [("EUR",)]


# --- the end of a run: exit code, and the number of new rows for the settings page ---------

@pytest.fixture
def run_main(conn, statement_csv, monkeypatch, tmp_path):
    """`main()` on the database of the test; returns (exit code, rows reported)."""
    import psycopg

    from connectors.ibkr import config
    from core import jobs

    monkeypatch.setattr(run, "DIALECT_POSTGRES", D)
    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: conn)
    monkeypatch.setattr(config, "load_postgres_config", lambda: SimpleNamespace(dsn=lambda: ""))
    statement = tmp_path / "statement.csv"
    statement.write_text(statement_csv, encoding="utf-8")

    def go(*flags):
        out = tmp_path / "rows"
        out.unlink(missing_ok=True)
        monkeypatch.setenv(jobs.NEW_ROWS_VAR, str(out))
        code = run.main([str(statement), *flags])
        return code, out.read_text(encoding="utf-8") if out.exists() else None
    return go


def test_a_run_reports_its_new_rows_then_zero(run_main):
    code, rows = run_main()
    assert code == 0 and int(rows) > 0
    assert run_main() == (0, "0")                      # everything is stored already


@pytest.mark.parametrize("missing", ["account", "movements"])
def test_a_run_without_the_bank_is_not_a_success(run_main, conn, missing):
    conn.execute("DELETE FROM transactions")
    if missing == "account":
        conn.execute("DELETE FROM accounts")
    conn.commit()
    assert run_main() == (REFUSED_EXIT, None)
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
