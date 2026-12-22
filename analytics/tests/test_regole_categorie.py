"""Test del motore regole e della correzione manuale. Dati SINTETICI."""

from __future__ import annotations

import pytest

from analytics.categorie import CATEGORIE, categoria_effettiva
from analytics.regole_categorie import (
    SEED,
    MovimentoSconosciuto,
    RegolaSeed,
    applica_regole,
    correggi_categoria,
    valida_regola,
)
from analytics.tests.categorie_fixture import crea_db, riga, tx


@pytest.fixture()
def c():
    conn = crea_db()
    yield conn
    conn.close()


def test_seed_valide_e_in_tassonomia():
    for s in SEED:
        valida_regola(s.field, s.match, s.pattern, s.category, s.direction)
        assert s.category in CATEGORIE
    assert len({(s.field, s.match, s.pattern, s.direction) for s in SEED}) == len(SEED)


@pytest.mark.parametrize("cp,desc,cat,amount,atteso", [
    ("Migros M Esempio", "Migros M Esempio", "CARD_PAYMENT", -12, "Spesa alimentare"),
    ("Migros Restaurant Esempio", None, "CARD_PAYMENT", -12, "Ristoranti e bar"),
    ("Coop-1234 Zh Esempio", None, "CARD_PAYMENT", -5, "Spesa alimentare"),
    ("Sbb Cff Ffs Mobile Tic", None, "CARD_PAYMENT", -3, "Trasporti"),
    ("Helsana Versicherungen AG", "Praemie", "TRANSFER", -300, "Assicurazioni"),
    ("Immobilien AG", "Miete Oktober", "TRANSFER", -1500, "Affitto"),
    ("Mario R", "Quota affitto To Mario R", "TRANSFER", -500, "Affitto"),
    (None, "Exchanged to CHF", "EXCHANGE", -500, "Trasferimenti e giroconti"),
    (None, "Exchanged from EUR", "EXCHANGE", 480, "Trasferimenti e giroconti"),
    (None, "COMMISSIONI - SPESE", "FEE", -2, "Commissioni bancarie"),
    ("ANTHROPIC* CLAUDE SUB SAN FRANCISCO", None, "CARD_PAYMENT", -20, "Abbonamenti e digitale"),
    ("Cantina Helvetia", None, "CARD_PAYMENT", -40, None),        # ristorante, NON assicurazione
    ("Claude Muster", "To Claude M", "TRANSFER", -40, None),   # persona: nessuna regola
    ("PLAZA BAY SAMPLETOWN", None, "CARD_PAYMENT", -10, None),   # «bar» solo parola intera
    ("ACME AG", "Salary", "TRANSFER", 5000, None),
])
def test_regole_seed_sui_casi_tipici(c, cp, desc, cat, amount, atteso):
    i = tx(c, amount, cp, desc, cat)
    applica_regole(c)
    assert riga(c, i)["rule"] == atteso


def test_idempotente_e_non_tocca_ai_ne_manuale(c):
    a = tx(c, -10, "Migros", cat_ai="Altro")
    m = tx(c, -10, "Migros")
    c.execute("UPDATE transactions SET category_manual = 'Shopping' WHERE id = ?", (m,))
    c.commit()
    e1 = applica_regole(c)
    assert e1["scritte"] == 1 and e1["seed_inserite"] == len(SEED)
    e2 = applica_regole(c)
    assert e2["scritte"] == 0 and e2["seed_inserite"] == 0
    ra, rm = riga(c, a), riga(c, m)
    assert ra["ai"] == "Altro" and ra["rule"] == "Spesa alimentare" and ra["rule_at"]
    assert categoria_effettiva(rm["manual"], rm["rule"], rm["ai"]) == ("Shopping", "manuale")
    assert rm["rule"] is None                      # riga manuale: le regole non la toccano


def test_ibkr_fuori_perimetro(c):
    i = tx(c, -10, "Migros", account_id=2)
    applica_regole(c)
    assert riga(c, i)["rule"] is None


def test_a_seed_that_leaves_the_code_stays_active_and_keeps_its_categories(c):
    i = tx(c, -10, "Negozio Speciale")
    applica_regole(c, seed=(RegolaSeed("testo", r"\bspeciale\b", "Shopping"),))
    prima = riga(c, i)
    assert prima["rule"] == "Shopping"
    e = applica_regole(c, seed=())
    assert e["seed_conservate"] == 1 and e["azzerate"] == 0 and e["scritte"] == 0
    assert riga(c, i) == prima
    nuovo = tx(c, -4, "Negozio Speciale")               # and it still works for new movements
    applica_regole(c, seed=())
    assert riga(c, nuovo)["rule"] == "Shopping"


def test_a_seed_switched_off_in_the_database_stays_off(c):
    i = tx(c, -10, "Negozio Speciale")
    applica_regole(c, seed=(RegolaSeed("testo", r"\bspeciale\b", "Shopping"),))
    c.execute("UPDATE category_rules SET active = FALSE")
    e = applica_regole(c, seed=())
    assert e["seed_conservate"] == 0 and riga(c, i)["rule"] is None


def test_updating_an_install_with_other_seeds_changes_no_category(c):
    """A stored rule keeps the place of its category: the old supermarket rule still wins over
    the travel one, and still loses to the restaurants."""
    vecchie = (
        RegolaSeed("testo", r"\b(?:migros restaurant|uber eats)\b", "Ristoranti e bar", "uscita"),
        RegolaSeed("testo", r"\b(?:trattoria|locanda esempio)\b", "Ristoranti e bar", "uscita"),
        RegolaSeed("testo", r"\b(?:migros|bottega esempio)\b", "Spesa alimentare", "uscita"),
        RegolaSeed("testo", r"\b(?:hotel|rifugio esempio)\b", "Viaggi", "uscita"),
        RegolaSeed("testo", r"\b(?:negozio esempio)\b", "Shopping", "uscita"),
    )
    testi = ["Migros Restaurant", "Locanda Esempio", "Locanda Esempio Migros", "Bottega Esempio",
             "Bottega Esempio Hotel", "Rifugio Esempio", "Negozio Esempio", "Migros"]
    ids = [tx(c, -10, t) for t in testi]
    applica_regole(c, seed=vecchie)
    prima = [riga(c, i)["rule"] for i in ids]
    assert None not in prima
    esito = applica_regole(c)                           # the update: today's rules arrive
    assert esito["seed_inserite"] == len(SEED) and esito["azzerate"] == 0
    assert [riga(c, i)["rule"] for i in ids] == prima
    assert applica_regole(c)["scritte"] == 0


def test_dry_run_non_scrive(c):
    i = tx(c, -10, "Migros")
    e = applica_regole(c, dry_run=True)
    assert e["scritte"] == 0
    assert riga(c, i)["rule"] is None
    assert c.execute("SELECT count(*) FROM category_rules").fetchone()[0] == 0


def test_dry_run_su_db_vergine_dice_il_vero(c):
    """Su un DB mai passato dalle regole il dry-run conta le stesse righe che il run vero
    scriverebbe, anche se le seed non sono ancora sincronizzate."""
    ids = [tx(c, -10, "Migros"), tx(c, -5, "Coop Pronto"), tx(c, -3, "Sbb Mobile"), tx(c, -9, "Negozio X")]
    prova = applica_regole(c, dry_run=True)
    assert c.execute("SELECT count(*) FROM category_rules").fetchone()[0] == 0   # nulla scritto
    assert all(riga(c, i)["rule"] is None for i in ids)
    assert prova["seed_inserite"] == len(SEED) and prova["scritte"] == 0
    vero = applica_regole(c)
    assert prova["cambierebbero"] == vero["scritte"] == 3
    assert prova["coperte"] == vero["coperte"]
    assert applica_regole(c, dry_run=True)["cambierebbero"] == 0                 # dopo: niente da fare


def test_regola_invalida_nel_db_scartata(c, capsys):
    c.execute("INSERT INTO category_rules (field, match, pattern, category, direction, origin) "
              "VALUES ('testo', 'regex', 'x', 'Categoria Inventata', 'tutte', 'manuale')")
    c.commit()
    i = tx(c, -10, "x")
    applica_regole(c, seed=())
    assert riga(c, i)["rule"] is None
    assert "scartata" in capsys.readouterr().err


# --- correzione manuale -------------------------------------------------------------------

def test_correzione_manuale_vince_e_resiste_ai_run_successivi(c):
    i = tx(c, -30, "Migros", cat_ai="Altro")
    applica_regole(c)
    out = correggi_categoria(c, i, "Shopping")
    assert out == {"id": i, "categoria": "Shopping", "regola_id": None}
    applica_regole(c)
    r = riga(c, i)
    assert r["manual"] == "Shopping" and r["manual_at"]
    assert categoria_effettiva(r["manual"], r["rule"], r["ai"]) == ("Shopping", "manuale")


def test_correzione_con_regola_si_applica_agli_altri_movimenti(c):
    a = tx(c, -30, "Esempio Gmbh")
    b = tx(c, -15, "Esempio Gmbh", d="2026-10-09")
    altro = tx(c, 50, "Esempio Gmbh")          # entrata: direzione diversa
    applica_regole(c)
    assert riga(c, b)["rule"] is None
    out = correggi_categoria(c, a, "Ristoranti e bar", crea_regola=True)
    assert out["regola_id"] is not None
    assert riga(c, b)["rule"] == "Ristoranti e bar"
    assert riga(c, altro)["rule"] is None
    # la regola manuale batte le seed ed e' stabile ai run successivi
    nuovo = tx(c, -9, "Esempio Gmbh")
    applica_regole(c)
    assert riga(c, nuovo)["rule"] == "Ristoranti e bar"
    # ricorreggere aggiorna la stessa regola (niente duplicati)
    correggi_categoria(c, a, "Spesa alimentare", crea_regola=True)
    n = c.execute("SELECT count(*) FROM category_rules WHERE origin = 'manuale'").fetchone()[0]
    assert n == 1 and riga(c, b)["rule"] == "Spesa alimentare"


def test_correzione_validazioni(c):
    i = tx(c, -30, None, "senza controparte")
    with pytest.raises(ValueError):
        correggi_categoria(c, i, "Categoria Inventata")
    with pytest.raises(MovimentoSconosciuto):
        correggi_categoria(c, 999, "Altro")
    with pytest.raises(ValueError):
        correggi_categoria(c, i, "Altro", crea_regola=True)
    assert riga(c, i)["manual"] is None             # rollback: nulla scritto


@pytest.mark.parametrize("testo, attesa", [
    ("SWISS INTL AIR LINES;SAMPLETOWN", "Viaggi"),
    ("DENNER ESEMPIO;EXAMPLEVILLE", "Spesa alimentare"),
    ("BRASSERIE ESEMPIO;SAMPLETOWN", "Ristoranti e bar"),
    ("SumUp *Taxi Esempio Sa;Exampleville", "Trasporti"),
    ("PALESTRA ESEMPIO;SAMPLETOWN", "Salute e benessere"),
    ("STADTWERKE EXAMPLEVILLE", "Casa e utenze"),
])
def test_seed_testo_carta_con_localita(testo, attesa):
    """Card text «MERCHANT;TOWN»: la PRIMA regola che corrisponde decide, come in
    applica_regole."""
    import re as _re
    prima = next(s for s in SEED if s.field == "testo"
                 and _re.search(s.pattern, testo, _re.IGNORECASE))
    assert prima.category == attesa
