"""Test del classificatore CONDIVISO dei movimenti bancari (analytics/bank_movements).

Copre quattro casi difficili e la REGOLA DEL PERIMETRO:
  1. bonifici in USCITA verso se stesso («A: <titolare>» in descrizione,
     category TRANSFER, controparte vuota) -> internal SOLO da 2022-05-01;
  2. bonifici verso IBKR con controparte VUOTA e nome solo in descrizione
     -> invested (sempre, non gated);
  3. salvadanaio Revolut formato statement («To pocket …» / «Pocket
     Withdrawal») -> internal (sempre, non gated: il pocket vive su un conto
     tracciato);
  4. anti-drift: il path api/queries e il path analytics/monthly_report devono
     classificare in modo IDENTICO lo stesso set di movimenti (il test fallisce
     se qualcuno re-duplica il classificatore e le copie driftano).

Date-gate (REGOLA DEL PERIMETRO): i bonifici da/verso se stesso sono internal
solo se datati >= 2022-05-01 (inizio della copertura congiunta dei conti tracciati: da li'
la gamba di ritorno e' tracciata). Prima restano spending/income (il denaro
usciva verso conti non tracciati — proxy del consumo). Con
tx_date=None il gate NON scatta (il dubbio non si nasconde).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from analytics import bank_movements
from analytics.bank_movements import (
    B_CASH_DEPOSIT,
    B_INCOME,
    B_INTERNAL,
    B_INVESTED,
    B_SPENDING,
    coverage_start,
    coverage_start_month,
    topup_owner_names,
    _match_from_self,
    _match_to_self,
    classify_bank_movement,
)

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)

# Descrizioni nel formato delle banche (valori inventati).
DESC_A_SELF = (
    "DISPOSIZIONE DI BONIFICO BONIFICO SEPA A: JANE EXAMPLE PER: GIROCONTO"
)
DESC_DA_SELF = "BONIFICO A VOSTRO FAVORE DA: EXAMPLE JANE PER: GIROCONTO"
DESC_IBKR_BUDDY = "A: INTERACTIVE BROKERS IRELAND LIMITED PER: U1234567"
DESC_IBKR_REV = "To IBKR"
DESC_POCKET = "To pocket EUR Gadget from EUR"
DESC_POCKET_WD = "Pocket Withdrawal"

GATE = date(2022, 5, 1)          # the date of the conftest fixture
PRE_GATE = date(2022, 4, 30)


# ---------------------------------------------------------------------------
# Costanti condivise
# ---------------------------------------------------------------------------

class TestCostanti:
    def test_copertura_bancaria_piena_da(self):
        assert coverage_start() == date(2022, 5, 1)
        assert coverage_start_month() == "2022-05"

    def test_empty_coverage_counts_from_the_first_movement(self, monkeypatch):
        monkeypatch.setenv("COPERTURA_BANCARIA_PIENA_DA", "")
        assert coverage_start() is None and coverage_start_month() == ""
        # a transfer to oneself is internal at any date once the setting is empty...
        assert classify_bank_movement(-50.0, "TRANSFER", None, "Bonifico A: JANE EXAMPLE",
                                      PRE_GATE) == B_INTERNAL
        assert classify_bank_movement(-50.0, "TRANSFER", None, "Bonifico A: JANE EXAMPLE",
                                      date(2015, 1, 1)) == B_INTERNAL
        # ...but still not without a date: doubt is not hidden
        assert classify_bank_movement(-50.0, "TRANSFER", None, "Bonifico A: JANE EXAMPLE",
                                      None) == B_SPENDING

    def test_another_date_moves_the_gate(self, monkeypatch):
        monkeypatch.setenv("COPERTURA_BANCARIA_PIENA_DA", "2024-01-01")
        assert classify_bank_movement(-50.0, "TRANSFER", None, "Bonifico A: JANE EXAMPLE",
                                      date(2023, 12, 31)) == B_SPENDING
        assert classify_bank_movement(-50.0, "TRANSFER", None, "Bonifico A: JANE EXAMPLE",
                                      date(2024, 1, 1)) == B_INTERNAL

    @pytest.mark.parametrize("bad", ["2024-13-01", "01/02/2024", "soon"])
    def test_a_malformed_date_counts_as_empty_and_is_logged_once(self, monkeypatch, caplog, bad):
        monkeypatch.setattr(bank_movements, "_bad_coverage_logged", set())
        monkeypatch.setenv("COPERTURA_BANCARIA_PIENA_DA", bad)
        assert coverage_start() is None and coverage_start_month() == ""
        assert classify_bank_movement(-50.0, "TRANSFER", None, "Bonifico A: JANE EXAMPLE",
                                      PRE_GATE) == B_INTERNAL
        lines = [r for r in caplog.records if "COPERTURA_BANCARIA_PIENA_DA" in r.getMessage()]
        assert len(lines) == 1

    def test_owner_names_due_varianti(self):
        assert topup_owner_names() == ("JANE EXAMPLE", "EXAMPLE JANE")

    def test_names_are_upper_cased_and_trimmed(self, monkeypatch):
        monkeypatch.setenv("TOPUP_OWNER_NAMES", " jane example , Example Jane ")
        assert topup_owner_names() == ("JANE EXAMPLE", "EXAMPLE JANE")

    def test_topup_names_empty_means_no_topup_match(self, monkeypatch):
        monkeypatch.delenv("TOPUP_OWNER_NAMES", raising=False)
        assert topup_owner_names() == ()
        assert not _match_from_self("BONIFICO A VOSTRO FAVORE DA: JANE EXAMPLE PER: GIROCONTO")
        assert not _match_to_self("BONIFICO SEPA A: JANE EXAMPLE PER: GIROCONTO")


# ---------------------------------------------------------------------------
# Regressione: le regole saving rate preesistenti non cambiano
# ---------------------------------------------------------------------------

class TestRegoleStoriche:
    def test_exchange_interno(self):
        assert classify_bank_movement(-1.0, "EXCHANGE", None, "Cambio", GATE) == B_INTERNAL

    def test_money_box_interno(self):
        assert classify_bank_movement(
            8.0, "TRANSFER", None, "To EUR MB:00000000-0000", GATE
        ) == B_INTERNAL

    def test_topup_carta_propria_interno(self):
        assert classify_bank_movement(
            180.0, "TOPUP", None, "Apple Pay Top-Up by *0000", GATE
        ) == B_INTERNAL

    def test_topup_dal_titolare_interno(self):
        assert classify_bank_movement(
            1300.0, "TOPUP", None, "Payment from EXAMPLE JANE", GATE
        ) == B_INTERNAL

    def test_invested_da_controparte(self):
        assert classify_bank_movement(
            -200.0, "TRANSFER", "INTERACTIVE BROKERS IRELAND LIMITED", "Bonifico", GATE
        ) == B_INVESTED
        assert classify_bank_movement(-100.0, "TRANSFER", "IBKR", "x", GATE) == B_INVESTED

    def test_cash_deposit(self):
        assert classify_bank_movement(
            80.0, None, "Versamento contante",
            "VERSAMENTO SU SPORTELLO AUTOMATICO ATM", GATE,
        ) == B_CASH_DEPOSIT

    def test_default_per_segno(self):
        assert classify_bank_movement(640.0, "TRANSFER", "Datore", "Stipendio", GATE) == B_INCOME
        assert classify_bank_movement(-50.0, "CARD_PAYMENT", "Bar", "Caffe'", GATE) == B_SPENDING


# ---------------------------------------------------------------------------
# Caso 1 — bonifici verso/da se stesso con REGOLA DEL PERIMETRO (date-gate)
# ---------------------------------------------------------------------------

class TestAutoBonificiDateGate:
    def test_uscita_verso_se_stesso_post_gate_interno(self):
        assert classify_bank_movement(
            -420.0, "TRANSFER", None, DESC_A_SELF, GATE
        ) == B_INTERNAL

    def test_uscita_verso_se_stesso_pre_gate_resta_spending(self):
        """2022-03-31 (prima del gate): il denaro usciva verso conti
        non tracciati — resta spesa (proxy del consumo)."""
        assert classify_bank_movement(
            -420.0, "TRANSFER", None, DESC_A_SELF, PRE_GATE
        ) == B_SPENDING

    def test_uscita_case_insensitive(self):
        assert classify_bank_movement(
            -300.0, "TRANSFER", None, "Bonifico A: Jane Example", GATE
        ) == B_INTERNAL

    def test_uscita_tx_date_stringa_iso(self):
        assert classify_bank_movement(
            -420.0, "TRANSFER", None, DESC_A_SELF, "2024-02-28"
        ) == B_INTERNAL
        assert classify_bank_movement(
            -420.0, "TRANSFER", None, DESC_A_SELF, "2022-03-31"
        ) == B_SPENDING

    def test_uscita_tx_date_none_gate_spento(self):
        """Senza data il gate NON scatta: il dubbio non si nasconde."""
        assert classify_bank_movement(
            -420.0, "TRANSFER", None, DESC_A_SELF, None
        ) == B_SPENDING

    def test_uscita_richiede_category_transfer(self):
        """La regola «A: <titolare>» scatta SOLO su category TRANSFER."""
        assert classify_bank_movement(
            -500.0, "CARD_PAYMENT", None, DESC_A_SELF, GATE
        ) == B_SPENDING

    def test_entrata_da_se_stesso_pre_gate_resta_income(self):
        """Un accredito «DA: EXAMPLE JANE» pre-copertura =
        denaro che entra nel perimetro -> resta income."""
        assert classify_bank_movement(
            290.0, "TRANSFER", None, DESC_DA_SELF, date(2021, 2, 11)
        ) == B_INCOME

    def test_entrata_da_se_stesso_post_gate_interna(self):
        assert classify_bank_movement(
            290.0, "TRANSFER", None, DESC_DA_SELF, GATE
        ) == B_INTERNAL

    def test_entrata_tx_date_none_gate_spento(self):
        assert classify_bank_movement(
            290.0, "TRANSFER", None, DESC_DA_SELF, None
        ) == B_INCOME

    def test_bonifico_a_terzi_resta_spending(self):
        """Un bonifico a un TERZO non e' mai un giroconto."""
        assert classify_bank_movement(
            -500.0, "TRANSFER", None, "DISPOSIZIONE DI BONIFICO A: MARIO ROSSI", GATE
        ) == B_SPENDING


class TestCollisioneDaA:
    """«DA: EXAMPLE JANE» contiene la substring «A: EXAMPLE JANE»: il
    matcher A: NON deve scattare su un token DA: (gestione esplicita)."""

    def test_matcher_a_non_scatta_su_da(self):
        assert _match_to_self("BONIFICO DA: EXAMPLE JANE") is False
        assert _match_to_self("BONIFICO DA: JANE EXAMPLE") is False

    def test_matcher_a_scatta_su_a(self):
        assert _match_to_self("BONIFICO A: EXAMPLE JANE") is True
        assert _match_to_self("BONIFICO A: JANE EXAMPLE") is True
        assert _match_to_self("A: JANE EXAMPLE") is True   # a inizio stringa

    def test_matcher_da(self):
        assert _match_from_self("BONIFICO DA: EXAMPLE JANE") is True
        assert _match_from_self("BONIFICO A: EXAMPLE JANE") is False

    def test_matcher_a_non_scatta_dentro_altre_parole(self):
        """Il token «A:» in coda a un'altra parola (NOTA:, DATA:) non e' un
        beneficiario."""
        assert _match_to_self("NOTA: JANE EXAMPLE") is False

    def test_classify_da_pre_gate_non_passa_dalla_regola_a(self):
        """Comportamentale: un «DA:» pre-gate resta income anche se la
        substring «A: …» e' presente nella descrizione."""
        assert classify_bank_movement(
            290.0, "TRANSFER", None, DESC_DA_SELF, PRE_GATE
        ) == B_INCOME


# ---------------------------------------------------------------------------
# Caso 2 — bonifici IBKR con nome SOLO in descrizione (mai gated)
# ---------------------------------------------------------------------------

class TestInvestedDaDescrizione:
    def test_interactive_brokers_in_descrizione(self):
        assert classify_bank_movement(
            -500.0, "TRANSFER", None, DESC_IBKR_BUDDY, GATE
        ) == B_INVESTED

    def test_ibkr_parola_intera_in_descrizione(self):
        assert classify_bank_movement(
            -100.0, "TRANSFER", "", DESC_IBKR_REV, GATE
        ) == B_INVESTED

    def test_ibkr_non_gated(self):
        """Un bonifico al broker e' invested SEMPRE (anche pre-gate o senza data)."""
        assert classify_bank_movement(
            -415.0, "TRANSFER", None, DESC_IBKR_BUDDY, PRE_GATE
        ) == B_INVESTED
        assert classify_bank_movement(
            -415.0, "TRANSFER", None, DESC_IBKR_BUDDY, None
        ) == B_INVESTED

    def test_ibkrxyz_non_matcha(self):
        """\\bIBKR\\b: la parola incollata ad altro NON e' il broker."""
        assert classify_bank_movement(
            -50.0, "CARD_PAYMENT", None, "Pagamento IBKRXYZ store", GATE
        ) == B_SPENDING
        assert classify_bank_movement(
            -50.0, "CARD_PAYMENT", None, "Pagamento MIBKR store", GATE
        ) == B_SPENDING


# ---------------------------------------------------------------------------
# Caso 3 — salvadanaio Revolut formato statement (mai gated)
# ---------------------------------------------------------------------------

class TestPocketStatement:
    def test_to_pocket_interno_sempre(self):
        assert classify_bank_movement(
            -6.35, "TRANSFER", None, DESC_POCKET, GATE
        ) == B_INTERNAL
        # non gated: interno anche pre-copertura o senza data
        assert classify_bank_movement(
            -6.35, None, None, DESC_POCKET, date(2021, 6, 15)
        ) == B_INTERNAL
        assert classify_bank_movement(-6.35, None, None, DESC_POCKET, None) == B_INTERNAL

    def test_pocket_withdrawal_interno_sempre(self):
        assert classify_bank_movement(350.0, None, None, DESC_POCKET_WD, None) == B_INTERNAL
        assert classify_bank_movement(350.0, "", None, DESC_POCKET_WD, PRE_GATE) == B_INTERNAL

    def test_to_pocket_richiede_lo_spazio(self):
        """«To pocketful…» non e' il salvadanaio (prefisso «To pocket »)."""
        assert classify_bank_movement(
            -10.0, "CARD_PAYMENT", None, "To pocketful of sunshine", GATE
        ) == B_SPENDING


# ---------------------------------------------------------------------------
# Caso 4 — anti-drift: path api/queries == path monthly_report
# ---------------------------------------------------------------------------

# Set sintetico che tocca OGNI regola (vecchie e nuove, pre e post gate).
# (date, amount, category, counterparty, description)
MOVIMENTI_SINTETICI = [
    ("2024-01-06", -420.0, "TRANSFER", None, DESC_A_SELF),          # internal (gate ok)
    ("2022-03-31", -420.0, "TRANSFER", None, DESC_A_SELF),          # spending (pre gate)
    ("2024-01-09", 290.0, "TRANSFER", None, DESC_DA_SELF),          # internal (gate ok)
    ("2021-10-12", 290.0, "TRANSFER", None, DESC_DA_SELF),          # income (pre gate)
    ("2024-01-10", -415.0, "TRANSFER", None, DESC_IBKR_BUDDY),      # invested (desc)
    ("2024-01-14", -100.0, "TRANSFER", "IBKR", "x"),                # invested (cp)
    ("2024-01-15", -6.35, "TRANSFER", None, DESC_POCKET),           # internal (pocket)
    ("2024-01-17", 350.0, None, None, DESC_POCKET_WD),              # internal (pocket wd)
    ("2024-01-20", -1.0, "EXCHANGE", None, "Cambio"),               # internal
    ("2024-01-21", 8.0, "TRANSFER", None, "To EUR MB:abc"),         # internal
    ("2024-01-23", 180.0, "TOPUP", None, "Apple Pay Top-Up by *0000"),      # internal
    ("2024-01-24", 1300.0, "TOPUP", None, "Payment from EXAMPLE JANE"),   # internal
    ("2024-01-28", -180.0, "CARD_PAYMENT", "Revolut**0000* Dublin", "x"),   # internal
    ("2024-01-29", 80.0, None, "Versamento contante", "VERSAMENTO ATM"),   # cash_deposit
    ("2024-01-31", 2400.0, "TRANSFER", "Datore SRL", "Stipendio"),  # income
    ("2024-06-03", -45.0, "CARD_PAYMENT", "Bar", "Caffe'"),         # spending
]


def _conn_sintetica() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('enablebanking', 'EB-TEST', 'bank', 'EUR', 'Buddy Bank')"
    )
    acc = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    for i, (giorno, amount, cat, cp, desc) in enumerate(MOVIMENTI_SINTETICI):
        c.execute(
            "INSERT INTO transactions (account_id, date, amount, currency, "
            "amount_base, fx_rate, counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, 'EUR', ?, 1.0, ?, ?, ?, ?)",
            (acc, giorno, amount, amount, cp, desc, cat, f"eb:drift{i}"),
        )
    c.commit()
    return c


class TestParitaAntiDrift:
    """Stesso set sintetico classificato dai DUE percorsi consumatori: se
    qualcuno re-duplica il classificatore e le copie driftano, qui esplode."""

    def test_monthly_report_vs_api_queries(self):
        from analytics.monthly_report import _carica_movimenti_bancari
        from api.queries import _classify_bank_movement

        righe, fx = _carica_movimenti_bancari(_conn_sintetica())
        assert not fx
        assert len(righe) == len(MOVIMENTI_SINTETICI)
        for r in righe:
            atteso = _classify_bank_movement(
                r["eur"], r["categoria"], r["controparte"], r["descrizione"],
                r["data"],
            )
            assert r["bucket"] == atteso, (
                f"drift su {r['data']} {r['descrizione']!r}: "
                f"monthly_report={r['bucket']} api={atteso}"
            )

    def test_bucket_attesi_sul_set_sintetico(self):
        """I bucket del set sintetico sono quelli decisi dalle regole (fissati
        qui perche' il test di parita' da solo passerebbe anche se ENTRAMBI i
        path fossero sbagliati allo stesso modo)."""
        from analytics.monthly_report import _carica_movimenti_bancari

        attesi = [
            B_INTERNAL, B_SPENDING, B_INTERNAL, B_INCOME, B_INVESTED,
            B_INVESTED, B_INTERNAL, B_INTERNAL, B_INTERNAL, B_INTERNAL,
            B_INTERNAL, B_INTERNAL, B_INTERNAL, B_CASH_DEPOSIT, B_INCOME,
            B_SPENDING,
        ]
        righe, _ = _carica_movimenti_bancari(_conn_sintetica())
        righe.sort(key=lambda r: r["data"])
        per_data = {}
        for r in righe:
            per_data.setdefault(r["data"].isoformat(), []).append(r["bucket"])
        ottenuti = []
        for giorno, *_resto in MOVIMENTI_SINTETICI:
            ottenuti.append(per_data[giorno].pop(0))
        assert ottenuti == attesi


class TestBonificiAlpianDaSeStesso:
    """Formato Alpian «<NOME>-<causale>»: bonifico del titolare =
    interno dentro la copertura; nomi di terzi e uscite al broker non cambiano."""

    def test_entrata_dal_titolare_interna(self):
        assert classify_bank_movement(
            1.0, "TRANSFER", "EXAMPLE JANE", "EXAMPLE JANE-Verifica conto",
            "2026-11-04") == B_INTERNAL

    def test_uscita_verso_il_titolare_interna(self):
        assert classify_bank_movement(
            -420.0, "TRANSFER", "Jane Example", "Jane Example - Ricarica Revolut",
            date(2026, 11, 9)) == B_INTERNAL

    def test_pre_gate_o_senza_data_non_interna(self):
        assert classify_bank_movement(
            1.0, "TRANSFER", "EXAMPLE JANE", "EXAMPLE JANE-x", "2021-01-01") == B_INCOME
        assert classify_bank_movement(
            1.0, "TRANSFER", "EXAMPLE JANE", "EXAMPLE JANE-x", None) == B_INCOME

    def test_terzi_e_stipendio_restano_entrate(self):
        assert classify_bank_movement(
            5200.0, "TRANSFER", "Example Employer AG", "Example Employer AG-Salary 11/2026", "2026-11-27") == B_INCOME
        assert classify_bank_movement(
            28.0, "TRANSFER", "Friend Example", "Friend Example-dinner", "2026-11-12") == B_INCOME

    def test_nome_del_titolare_non_in_testa_non_scatta(self):
        assert classify_bank_movement(
            -50.0, "TRANSFER", "Terzo", "Terzo-regalo per EXAMPLE JANE",
            "2026-11-12") == B_SPENDING

    def test_richiede_transfer(self):
        assert classify_bank_movement(
            -5.0, "CARD_PAYMENT", "EXAMPLE JANE", "EXAMPLE JANE-x", "2026-11-12") == B_SPENDING

    def test_bonifico_al_broker_resta_investito(self):
        assert classify_bank_movement(
            -1500.0, "TRANSFER", "Interactive Brokers", "Interactive Brokers-Versamento",
            "2026-11-12") == B_INVESTED
