"""Test DB del backfill Buddybank PDF: risoluzione conto, cutoff EB, idempotenza.

Stand-in: SQLite in-memory (stessa logica SQL del run Postgres, dialetto 'sqlite').
La verifica su Postgres reale si prova su un Postgres reale.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from connectors.buddybankpdf import run
from connectors.buddybankpdf.db import (
    DIALECT_SQLITE,
    AccountResolutionError,
    compute_cutoff,
    count_transactions,
    resolve_account_id,
)
from connectors.buddybankpdf.normalize import normalize_records, parse_lines
from connectors.buddybankpdf.run import run_backfill
from core.jobs import REFUSED_EXIT

D = DIALECT_SQLITE


@pytest.fixture()
def tx_rows(statement_lines):
    return normalize_records(parse_lines(statement_lines).records)


# --- risoluzione del conto Buddy Bank (via query, MAI id hardcodato) -----------------

def test_resolve_single_buddybank_account(conn):
    assert resolve_account_id(conn, D) == 1


def test_resolve_fails_if_no_buddybank_account(conn):
    conn.execute("DELETE FROM transactions WHERE account_id = 1")
    conn.execute("DELETE FROM accounts WHERE institution = 'Buddy Bank'")
    conn.commit()
    with pytest.raises(AccountResolutionError):
        resolve_account_id(conn, D)


def test_resolve_fails_if_multiple_buddybank_accounts(conn):
    conn.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('enablebanking', 'hash-buddy-2', 'bank', 'EUR', 'Buddy Bank')")
    conn.commit()
    with pytest.raises(AccountResolutionError):
        resolve_account_id(conn, D)


# --- cutoff: prima data EB del conto (le non-EB NON contano) -------------------------

def test_cutoff_is_min_eb_date_of_account(conn):
    # la tx 'manual:old-1' del 2018 e la Revolut del 2026-02-11 NON devono contare
    assert compute_cutoff(conn, D, account_id=1) == date(2026, 5, 6)


def test_cutoff_none_without_eb_transactions(conn):
    conn.execute("DELETE FROM transactions WHERE raw_ref LIKE 'eb:%'")
    conn.commit()
    assert compute_cutoff(conn, D, account_id=1) is None


# --- run_backfill: cutoff stretto, scrittura, idempotenza, dry-run -------------------

def test_backfill_writes_only_pre_cutoff(conn, tx_rows):
    report = run_backfill(conn, D, tx_rows)
    # 4 record nel PDF sintetico: 3 pre-cutoff (2019), 1 post (2026-08-22)
    assert (report.total_rows, report.importable, report.written, report.new) == \
        (4, 3, 3, 3)
    assert report.skipped_post_cutoff == 1
    assert report.cutoff == date(2026, 5, 6)
    assert report.account_id == 1
    rows = conn.execute(
        "SELECT date FROM transactions WHERE raw_ref LIKE 'bbpdf:%'").fetchall()
    assert len(rows) == 3
    assert all(d < "2026-05-06" for (d,) in rows)   # confine STRETTO


def test_backfill_written_fields(conn, tx_rows):
    run_backfill(conn, D, tx_rows)
    row = conn.execute(
        "SELECT account_id, amount, currency, amount_base, fx_rate, counterparty, "
        "category, description FROM transactions "
        "WHERE raw_ref LIKE 'bbpdf:%' AND date = '2019-06-21'").fetchone()
    account_id, amount, currency, amount_base, fx_rate, counterparty, cat, desc = row
    assert account_id == 1
    assert (str(amount), currency) == ("-31.95", "EUR")
    # NB: l'affinità NUMERIC di sqlite normalizza '1.0' -> 1: si confronta il valore
    assert (str(amount_base), float(fx_rate)) == ("-31.95", 1.0)
    assert (counterparty, cat) == ("EXAMPLE GROCER", "CARD_PAYMENT")
    assert desc.startswith("PAGAMENTO Contactless")


def test_backfill_idempotent_second_run_zero_new(conn, tx_rows):
    first = run_backfill(conn, D, tx_rows)
    total_after_first = count_transactions(conn)
    second = run_backfill(conn, D, tx_rows)
    assert first.new == 3
    assert second.new == 0                            # 2° run = 0 nuove
    assert count_transactions(conn) == total_after_first


def test_cutoff_still_eb_based_after_first_backfill(conn, tx_rows):
    # dopo il 1° run il conto ha tx del 2019 (bbpdf:), ma il cutoff DEVE restare
    # ancorato alle EB: un run futuro (2° export PDF) non deve auto-bloccarsi
    run_backfill(conn, D, tx_rows)
    assert compute_cutoff(conn, D, account_id=1) == date(2026, 5, 6)


def test_dry_run_writes_nothing(conn, tx_rows):
    before = count_transactions(conn)
    report = run_backfill(conn, D, tx_rows, dry_run=True)
    assert count_transactions(conn) == before
    assert (report.importable, report.written, report.new) == (3, 0, 0)
    assert report.cutoff == date(2026, 5, 6)


def test_backfill_dichiara_base_currency_eur(conn, tx_rows):
    """migr. 010: base 'EUR' dichiarata su ogni riga (schema senza default)."""
    run_backfill(conn, D, tx_rows)
    basi = conn.execute(
        "SELECT DISTINCT base_currency FROM transactions WHERE raw_ref LIKE 'bbpdf:%'"
    ).fetchall()
    assert basi == [("EUR",)]


# --- the end of a run: exit code, and the number of new rows for the settings page ---------

@pytest.fixture
def run_main(conn, statement_lines, monkeypatch, tmp_path):
    """`main()` on the database of the test; returns (exit code, rows reported)."""
    import psycopg

    from connectors.ibkr import config
    from core import jobs

    monkeypatch.setattr(run, "DIALECT_POSTGRES", D)
    monkeypatch.setattr(psycopg, "connect", lambda *_a, **_k: conn)
    monkeypatch.setattr(config, "load_postgres_config", lambda: SimpleNamespace(dsn=lambda: ""))
    monkeypatch.setattr("connectors.buddybankpdf.extract.extract_pdf_lines",
                        lambda _path: statement_lines)
    statement = tmp_path / "statement.pdf"
    statement.write_bytes(b"%PDF-")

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
