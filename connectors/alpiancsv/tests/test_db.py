"""Test di scrittura del connettore Alpian CSV (SQLite stand-in, stessa logica SQL)."""

from __future__ import annotations

from decimal import Decimal

from connectors.alpiancsv import run as alp_run
from connectors.alpiancsv.db import DIALECT_SQLITE
from connectors.alpiancsv.normalize import parse_statement_text
from connectors.alpiancsv.run import import_statement, run_files

from .conftest import STATEMENT_1, STATEMENT_2

D = DIALECT_SQLITE


def _n(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def test_crea_un_conto_per_valuta_senza_dati_personali(conn):
    import_statement(conn, D, parse_statement_text(STATEMENT_1))
    conti = conn.execute(
        "SELECT source, name, type, currency, institution FROM accounts "
        "WHERE source='alpiancsv' ORDER BY currency").fetchall()
    assert conti == [
        ("alpiancsv", "alpian-CHF", "bank", "CHF", "Alpian"),
        ("alpiancsv", "alpian-EUR", "bank", "EUR", "Alpian"),
    ]


def test_import_scrive_righe_a_base_nativa(conn):
    rep = import_statement(conn, D, parse_statement_text(STATEMENT_1))
    assert rep.total_new == 9
    righe = conn.execute(
        "SELECT currency, base_currency, amount, amount_base, fx_rate FROM transactions "
        "WHERE raw_ref LIKE 'alpcsv:%'").fetchall()
    assert len(righe) == 9
    for ccy, base, amt, amt_base, fx in righe:
        assert base == ccy                      # fonte senza base dichiarata
        assert Decimal(str(amt)) == Decimal(str(amt_base))
        assert Decimal(str(fx)) == 1


def test_reimport_stesso_file_zero_nuove(conn):
    import_statement(conn, D, parse_statement_text(STATEMENT_1))
    rep = import_statement(conn, D, parse_statement_text(STATEMENT_1))
    assert rep.total_new == 0
    assert _n(conn, "SELECT COUNT(*) FROM transactions WHERE raw_ref LIKE 'alpcsv:%'") == 9
    assert _n(conn, "SELECT COUNT(*) FROM accounts WHERE source='alpiancsv'") == 2


def test_estratti_sovrapposti_non_duplicano(conn):
    import_statement(conn, D, parse_statement_text(STATEMENT_1))
    rep = import_statement(conn, D, parse_statement_text(STATEMENT_2))
    assert rep.by_currency["CHF"].new == 3
    assert _n(conn, "SELECT COUNT(*) FROM transactions WHERE currency='CHF'") == 11
    # anche nell'ordine inverso il risultato e' lo stesso
    assert _n(conn, "SELECT COUNT(DISTINCT raw_ref) FROM transactions") == 12


def test_saldo_dal_csv_con_la_sua_data(conn):
    import_statement(conn, D, parse_statement_text(STATEMENT_1))
    import_statement(conn, D, parse_statement_text(STATEMENT_2))
    saldi = conn.execute(
        "SELECT b.currency, b.as_of_date, b.balance, b.balance_base, b.base_currency "
        "FROM balances b JOIN accounts a ON a.id=b.account_id "
        "WHERE a.source='alpiancsv' ORDER BY b.currency, b.as_of_date").fetchall()
    assert [(c, d, Decimal(str(b)), base) for c, d, b, _bb, base in saldi] == [
        ("CHF", "2026-10-16", Decimal("3202.2"), "CHF"),
        ("CHF", "2026-10-22", Decimal("2286.5"), "CHF"),
        ("EUR", "2026-10-05", Decimal("2"), "EUR"),
    ]
    # reimport: nessun saldo in piu'
    import_statement(conn, D, parse_statement_text(STATEMENT_2))
    assert _n(conn, "SELECT COUNT(*) FROM balances") == 3


def test_somma_movimenti_coerente_col_saldo(conn):
    import_statement(conn, D, parse_statement_text(STATEMENT_1))
    import_statement(conn, D, parse_statement_text(STATEMENT_2))
    tot = conn.execute("SELECT SUM(amount) FROM transactions WHERE currency='CHF'").fetchone()[0]
    assert Decimal(str(tot)).quantize(Decimal("0.01")) == Decimal("2286.50")


def test_reimport_non_tocca_la_categoria_manuale(conn):
    import_statement(conn, D, parse_statement_text(STATEMENT_1))
    conn.execute("UPDATE transactions SET category_manual='Svago' WHERE description='Alpian Credit'")
    conn.commit()
    import_statement(conn, D, parse_statement_text(STATEMENT_1))
    assert _n(conn, "SELECT category_manual FROM transactions WHERE description='Alpian Credit'") == "Svago"


def test_dry_run_non_scrive(conn):
    rep = import_statement(conn, D, parse_statement_text(STATEMENT_1), dry_run=True)
    assert rep.total_rows == 9 and rep.total_new == 0
    assert _n(conn, "SELECT COUNT(*) FROM transactions") == 0
    assert _n(conn, "SELECT COUNT(*) FROM accounts WHERE source='alpiancsv'") == 0


# --- modo inbox ------------------------------------------------------------------

def test_inbox_importa_e_sposta(conn, tmp_path, write_csv):
    inbox, fatti = tmp_path / "inbox", tmp_path / "importati"
    inbox.mkdir()
    (inbox / "a.csv").write_bytes(STATEMENT_1.encode("utf-8"))
    (inbox / "b.csv").write_bytes(STATEMENT_2.encode("utf-8"))
    rc = run_files(conn, D, alp_run._inbox_files(inbox), dry_run=False, move_to=fatti)
    assert rc == 0
    assert list(inbox.iterdir()) == []
    assert sorted(p.name.split("-", 1)[1] for p in fatti.iterdir()) == ["a.csv", "b.csv"]
    assert _n(conn, "SELECT COUNT(*) FROM transactions WHERE raw_ref LIKE 'alpcsv:%'") == 12


def test_inbox_file_rotto_resta_e_exit_4(conn, tmp_path):
    inbox, fatti = tmp_path / "inbox", tmp_path / "importati"
    inbox.mkdir()
    (inbox / "a.csv").write_bytes(STATEMENT_1.encode("utf-8"))
    (inbox / "rotto.csv").write_bytes(
        STATEMENT_2.replace(",2296", ",2297").encode("utf-8"))
    rc = run_files(conn, D, alp_run._inbox_files(inbox), dry_run=False, move_to=fatti)
    assert rc == alp_run.EXIT_DATA
    assert [p.name for p in inbox.iterdir()] == ["rotto.csv"]   # resta li', visibile
    assert _n(conn, "SELECT COUNT(*) FROM transactions WHERE raw_ref LIKE 'alpcsv:%'") == 9


def test_inbox_dry_run_non_sposta(conn, tmp_path):
    inbox, fatti = tmp_path / "inbox", tmp_path / "importati"
    inbox.mkdir()
    (inbox / "a.csv").write_bytes(STATEMENT_1.encode("utf-8"))
    run_files(conn, D, alp_run._inbox_files(inbox), dry_run=True, move_to=fatti)
    assert [p.name for p in inbox.iterdir()] == ["a.csv"]
    assert not fatti.exists()


def test_main_inbox_assente_exit_0(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPIAN_INBOX_DIR", str(tmp_path / "non-esiste"))
    assert alp_run.main([]) == 0


def test_main_inbox_vuota_exit_0(tmp_path, monkeypatch):
    (tmp_path / "inbox").mkdir()
    (tmp_path / "inbox" / "nota.txt").write_text("non un csv")
    monkeypatch.setenv("ALPIAN_INBOX_DIR", str(tmp_path / "inbox"))
    assert alp_run.main([]) == 0


def test_main_file_mancante_exit_2(tmp_path):
    assert alp_run.main(["--from-file", str(tmp_path / "manca.csv")]) == alp_run.EXIT_CONFIG
