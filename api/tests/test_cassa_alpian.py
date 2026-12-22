"""Alpian in CASSA: il conto importato dal CSV entra nel perimetro bancario.

Registro sintetico di test_cassa.build_conn() (oggi = 2026-03-20, fixing CHF 0.95) +
un estratto Alpian INVENTATO importato col connettore vero (`connectors.alpiancsv`):
righe a base nativa CHF, quindi in vista CHF il saldo e' esatto e in
vista EUR passa dal fixing BCE della data.
"""

from __future__ import annotations

import pytest

from analytics.bank_movements import B_INCOME, B_INVESTED, B_SPENDING
from api.cassa import get_cassa
from api.queries import get_liquidity
from api.tests.test_cassa import OGGI, R_CHF, build_conn
from connectors.alpiancsv.db import DIALECT_SQLITE
from connectors.alpiancsv.normalize import parse_statement_text
from connectors.alpiancsv.run import import_statement

ESTRATTO = "﻿" + (
    'Currency,"Booking date","Value date",Type,Narrative,Debit,Credit,Balance\n'
    "CHF,2026-03-02,2026-03-02,Domestic Clearing (DD),Datore Esempio SA-Salario 3/2026,0,6000,6000\n"
    "CHF,2026-03-09,2026-03-09,Debit Card Purchase,EXAMPLE GROCER;SAMPLETOWN YY,120,0,5880\n"
    "CHF,2026-03-10,2026-03-10,Outgoing Local Payment,Interactive Brokers-Versamento,2000,0,3880\n"
    "CHF,2026-03-19,2026-03-19,Debit Card Purchase,SBB CFF FFS MOBILE TICKET;EXAMPLEVILLE XX,8,0,3872\n"
)
SALDO = 3872.0


@pytest.fixture()
def conn():
    c = build_conn()
    import_statement(c, DIALECT_SQLITE, parse_statement_text(ESTRATTO))
    yield c
    c.close()


def test_conto_alpian_in_cassa_chf_esatto(conn):
    r = get_cassa(conn, "CHF", oggi=OGGI)
    per_nome = {a["name"]: a for a in r["accounts"]}
    assert "Alpian CHF" in per_nome
    alp = per_nome["Alpian CHF"]
    assert alp["bank"] == "Alpian" and alp["currency"] == "CHF"
    assert alp["balance"] == pytest.approx(SALDO)
    assert alp["balance_value"] == pytest.approx(SALDO)          # nativo, nessun cambio
    assert alp["balance_date"] == "2026-03-19"
    assert alp["updated"] == "2026-03-19" and alp["stale"] is False
    assert r["n_accounts"] == 4
    assert "alpian-CHF" not in str(r)                            # nome tecnico mai esposto


def test_conto_alpian_in_cassa_eur_via_fixing(conn):
    r = get_cassa(conn, "EUR", oggi=OGGI)
    alp = {a["name"]: a for a in r["accounts"]}["Alpian CHF"]
    assert alp["balance_value"] == pytest.approx(SALDO / R_CHF, abs=1e-3)


def test_bucket_dei_movimenti_alpian(conn):
    r = get_cassa(conn, "CHF", oggi=OGGI)
    alp = [m for m in r["movements"] if m["account"] == "Alpian CHF"]
    assert len(alp) == 4
    per_data = {m["date"]: m["bucket"] for m in alp}
    assert per_data["2026-03-02"] == B_INCOME       # stipendio
    assert per_data["2026-03-09"] == B_SPENDING     # carta
    assert per_data["2026-03-10"] == B_INVESTED     # bonifico al broker


def test_entrate_e_spese_del_mese_includono_alpian(conn):
    senza = build_conn()
    try:
        r0 = get_cassa(senza, "CHF", oggi=OGGI)
    finally:
        senza.close()
    r1 = get_cassa(conn, "CHF", oggi=OGGI)
    assert r1["income"] - r0["income"] == pytest.approx(6000.0)
    assert r1["spent"]["totale"] - r0["spent"]["totale"] == pytest.approx(128.0)
    assert r1["total"] - r0["total"] == pytest.approx(SALDO)


def test_liquidity_include_alpian(conn):
    lc = get_liquidity(conn, "MAX", ccy="CHF")
    banche = {b["bank"] for b in lc["by_bank"]}
    assert "Alpian" in banche


def test_data_movimento_alpian_e_booking_date(conn):
    cur = conn.execute("SELECT MIN(date), MAX(date) FROM transactions WHERE raw_ref LIKE 'alpcsv:%'")
    assert cur.fetchone() == ("2026-03-02", "2026-03-19")


# --- freschezza per fonte  -----------------
# Ultimo dato Alpian = 19/03. Fonte manuale: «vecchio» solo oltre 35 giorni (> 23/04).
# Fonti automatiche (Enable Banking): soglia 48 h invariata.

def _conti(conn, oggi):
    return {a["name"]: a for a in get_cassa(conn, "CHF", oggi=oggi)["accounts"]}


def test_alpian_e_manuale_le_altre_no(conn):
    per_nome = _conti(conn, OGGI)
    assert per_nome["Alpian CHF"]["manual"] is True
    for nome in ("Buddy Bank EUR", "Revolut EUR", "Revolut CHF"):
        assert per_nome[nome]["manual"] is False


def test_manuale_entro_35_giorni_non_vecchio(conn):
    from datetime import date
    alp = _conti(conn, date(2026, 4, 23))["Alpian CHF"]      # 35 giorni dopo il 19/03
    assert alp["updated"] == "2026-03-19" and alp["stale"] is False


def test_manuale_oltre_35_giorni_vecchio(conn):
    from datetime import date
    alp = _conti(conn, date(2026, 4, 24))["Alpian CHF"]      # 36 giorni
    assert alp["stale"] is True


def test_automatiche_48h_invariate(conn):
    from datetime import date
    # al 20/03: Revolut CHF (fermo al 15/03, 5 giorni) e' vecchio anche se Alpian (1 giorno) no
    per_nome = _conti(conn, OGGI)
    assert per_nome["Revolut CHF"]["stale"] is True
    assert per_nome["Buddy Bank EUR"]["stale"] is False
    # al 23/03: Buddy (20/03) e' a 3 giorni -> vecchio; Alpian (19/03, 4 giorni) no
    per_nome = _conti(conn, date(2026, 3, 23))
    assert per_nome["Buddy Bank EUR"]["stale"] is True
    assert per_nome["Alpian CHF"]["stale"] is False
