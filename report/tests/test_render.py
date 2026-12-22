# Test del rendering email HTML (stadio 3 del riepilogo mensile).
# Contratto del fact-pack: versione 1
# Regola cardine (anti-allucinazione): ogni numero visibile nell'email deve
# provenire dal fact-pack, mai da altrove.

import json
import re
from pathlib import Path

import pytest

from report.render import _number, renderizza_email

FIXTURE = Path(__file__).parent / "fixtures" / "fact_pack_esempio.json"

COMMENTO_PROVA = "Commento di prova senza cifre, scritto per i test."


@pytest.fixture(autouse=True)
def _italiano(monkeypatch):
    """The body of the email follows APP_LANGUAGE; most tests below read the Italian one.
    The ones that need English ask for `env_en`, which runs after this and wins."""
    monkeypatch.setenv("APP_LANGUAGE", "it")


@pytest.fixture()
def fact_pack() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture()
def html(fact_pack: dict) -> str:
    return renderizza_email(fact_pack, COMMENTO_PROVA)


# --------------------------------------------------------- formattazione it-IT


@pytest.mark.parametrize(
    ("valore", "atteso"),
    [
        (1234.56, "1.234,56"),
        (-1234.5, "-1.234,50"),
        (0, "0,00"),
        (1234567.891, "1.234.567,89"),
        (2.5, "2,50"),
    ],
)
def test_numero_it(valore: float, atteso: str) -> None:
    assert _number(valore, lang="it") == atteso


# ------------------------------------------------------------- documento HTML


def test_documento_html_completo(html: str) -> None:
    assert html.lstrip().startswith("<!DOCTYPE html>")
    assert '<html lang="it"' in html
    assert 'charset="utf-8"' in html.lower()
    assert "AERARIUM SATURNI" in html


def test_css_solo_inline_e_nessuno_script(html: str) -> None:
    # Client email: niente <style>, niente <link>, niente <script>.
    assert "<style" not in html.lower()
    assert "<link" not in html.lower()
    assert "<script" not in html.lower()


def test_layout_tabellare_max_600(html: str) -> None:
    assert "max-width:600px" in html
    assert 'role="presentation"' in html


def test_ordine_sezioni_come_da_spec(html: str) -> None:
    titoli = [
        "PATRIMONIO & PERFORMANCE",
        "SPESE & RISPARMIO",
        "OBIETTIVI",
        "SALUTE DEL SISTEMA",
        "ANOMALIE",
        "COMMENTO AI",
    ]
    posizioni = [html.index(t) for t in titoli]  # index solleva se manca
    assert posizioni == sorted(posizioni)


# --------------------------------------------------------- numeri dal fact-pack


def test_numeri_formattati_it_presenti(html: str) -> None:
    attesi = [
        "42.380,75",  # NAV fine mese
        "880,75",     # delta assoluto
        "48.215,40",  # patrimonio totale
        "5.834,65",   # liquidità
        "+1,87",      # TWR mese, con segno
        "34,40",      # saving rate
        "911,60",     # netto del mese
        "750.000,00", # target FIRE
    ]
    for atteso in attesi:
        assert atteso in html, f"manca il numero formattato {atteso!r}"


def test_nessun_numero_inventato(fact_pack: dict) -> None:
    # Ogni numero it-IT visibile nel testo dell'email deve derivare dal
    # fact-pack: o da una foglia numerica (formattata a 2 decimali) o da una
    # stringa del fact-pack stesso (es. descrizioni delle anomalie).
    pattern = re.compile(r"\d{1,3}(?:\.\d{3})*,\d+")

    ammessi: set[str] = set()

    def raccogli(nodo: object) -> None:
        if isinstance(nodo, bool):
            return
        if isinstance(nodo, (int, float)):
            # Il regex estrae il numero senza segno: ammesso anche l'assoluto.
            ammessi.add(_number(nodo, lang="it"))
            ammessi.add(_number(abs(nodo), lang="it"))
        elif isinstance(nodo, str):
            ammessi.update(pattern.findall(nodo))
        elif isinstance(nodo, dict):
            for v in nodo.values():
                raccogli(v)
        elif isinstance(nodo, list):
            for v in nodo:
                raccogli(v)

    raccogli(fact_pack)

    html = renderizza_email(fact_pack, None)  # commento None: solo numeri nostri
    testo_visibile = re.sub(r"<[^>]+>", " ", html)
    trovati = set(pattern.findall(testo_visibile))
    intrusi = trovati - ammessi
    assert not intrusi, f"numeri non presenti nel fact-pack: {intrusi}"


# ------------------------------------------------------------ campi/sezioni null


def test_benchmark_nullo_mostra_nota_perimetro(html: str) -> None:
    assert "Benchmark non disponibile questo mese" in html


def test_note_perimetro_visibili(fact_pack: dict, html: str) -> None:
    # Onestà: le note di perimetro devono essere leggibili nell'email.
    for nota in fact_pack["meta"]["note_perimetro"]:
        assert nota in html


def test_perimetro_parziale_dichiarato(html: str) -> None:
    assert "PERIMETRO DATI PARZIALE" in html


def test_controparte_nulla_diventa_nd(html: str) -> None:
    # La top spesa del 03/06 ha controparte null → "n/d" in tabella.
    assert "n/d" in html


@pytest.mark.parametrize("chiave", ["patrimonio", "spese", "obiettivi", "salute"])
def test_sezione_nulla_gestita(fact_pack: dict, chiave: str) -> None:
    fact_pack[chiave] = None
    html = renderizza_email(fact_pack, COMMENTO_PROVA)
    assert f"Sezione «{chiave}» non disponibile questo mese" in html


def test_liquidita_nulla_gestita(fact_pack: dict) -> None:
    fact_pack["liquidita"] = None
    html = renderizza_email(fact_pack, COMMENTO_PROVA)
    assert "Liquidità non disponibile questo mese" in html


def test_montecarlo_nullo_diventa_nd(fact_pack: dict) -> None:
    fact_pack["obiettivi"]["montecarlo_posizione"] = None
    html = renderizza_email(fact_pack, COMMENTO_PROVA)
    assert "PATRIMONIO & PERFORMANCE" in html  # il resto sopravvive


def test_anomalie_vuote(fact_pack: dict) -> None:
    fact_pack["anomalie"] = []
    html = renderizza_email(fact_pack, COMMENTO_PROVA)
    assert "Nessuna anomalia rilevata" in html


# -------------------------------------------------------------------- anomalie


def test_anomalie_con_descrizione_e_severita(fact_pack: dict, html: str) -> None:
    for anomalia in fact_pack["anomalie"]:
        assert anomalia["descrizione"] in html
    assert "ATTENZIONE" in html
    assert "INFO" in html


# ----------------------------------------------------------------- commento AI


def test_fallback_commento_assente(fact_pack: dict) -> None:
    html = renderizza_email(fact_pack, None)
    assert "Commento AI non disponibile questo mese" in html


def test_commento_presente(html: str) -> None:
    assert COMMENTO_PROVA in html
    assert "Commento AI non disponibile" not in html


def test_commento_viene_escapato(fact_pack: dict) -> None:
    # Il testo LLM è input non fidato: mai HTML grezzo nell'email.
    html = renderizza_email(fact_pack, "ciao <script>alert(1)</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


# ------------------------------------------------- guardiano: incidenti e fonti manuali

INCIDENTE = {
    "key": "ingest:ibkr",
    "title": "IBKR is failing",
    "detail": "The token expired.",
    "fix_steps": "1. Create a new token\n2. Run docker compose up -d <b>jobs</b>",
    "opened_at": "2026-12-03T08:00:00+00:00",
}
FONTE_INCOMPLETA = {
    "provider_id": "alpiancsv", "name": "Alpian (CSV statement upload)",
    "last_upload": "2026-11-29T10:00:00+01:00", "last_movement": "2026-11-28",
    "complete": False, "banks": ["Buddy Bank"],
}
FONTE_COMPLETA = {
    "provider_id": "otherprov", "name": "Other manual source", "last_upload": None,
    "last_movement": None, "complete": True, "banks": [],
}


@pytest.fixture()
def env_en(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    monkeypatch.delenv("NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED", raising=False)


def _con_meta(fact_pack: dict, **meta) -> dict:
    fact_pack["meta"].update(meta)
    return fact_pack


def test_render_incidents_block_with_fix_steps(fact_pack, env_en):
    html = renderizza_email(_con_meta(fact_pack, open_incidents=[INCIDENTE]), None)
    assert "IBKR is failing" in html and "The token expired." in html
    assert "How to fix:" in html and "1. Create a new token" in html
    assert "Dec 3, 2026" in html
    assert "<b>jobs</b>" not in html and "&lt;b&gt;jobs&lt;/b&gt;" in html   # testo non fidato: escapato
    assert html.index("IBKR is failing") < html.index("NET WORTH & PERFORMANCE")


def test_render_no_blocks_when_all_ok(fact_pack, env_en):
    base = renderizza_email(fact_pack, None)
    html = renderizza_email(_con_meta(fact_pack, open_incidents=[], manual_sources=[FONTE_COMPLETA]), None)
    assert html == base
    assert "Open incidents" not in html and "Manual sources not updated" not in html


def test_render_manual_banner_and_provisional_suffix_it_and_en(fact_pack, env_en):
    fact_pack["liquidita"]["per_banca"][0]["banca"] = "Buddy Bank"
    fp = _con_meta(fact_pack, mese="2026-11", manual_sources=[FONTE_INCOMPLETA, FONTE_COMPLETA])
    html = renderizza_email(fp, None, lang="en")
    assert "Alpian (CSV statement upload): no upload received after the end of November 2026" in html
    assert "Other manual source" not in html            # una sola fonte segnalata
    assert "Last upload: Nov 29, 2026." in html and "Latest movement: Nov 28, 2026." in html
    assert "· Buddy Bank (provisional)" in html
    html_it = renderizza_email(fp, None, lang="it")
    assert "nessun caricamento ricevuto dopo la fine di novembre 2026" in html_it
    assert "Ultimo caricamento: 29/11/2026." in html_it
    assert "· Buddy Bank (provvisorio)" in html_it


def test_banner_never_uploaded(fact_pack, env_en):
    fonte = dict(FONTE_INCOMPLETA, last_upload=None, last_movement=None)
    html = renderizza_email(_con_meta(fact_pack, manual_sources=[fonte]), None)
    assert "No upload received yet." in html


def test_banner_disabled_by_setting(fact_pack, env_en, monkeypatch):
    monkeypatch.setenv("NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED", "false")
    fact_pack["liquidita"]["per_banca"][0]["banca"] = "Buddy Bank"
    html = renderizza_email(_con_meta(fact_pack, manual_sources=[FONTE_INCOMPLETA]), None)
    assert "Manual sources not updated" not in html and "provisional" not in html


def test_render_updated_line(fact_pack, env_en):
    html = renderizza_email(_con_meta(fact_pack, updated_at="2026-12-05T09:00:00+00:00"), None)
    assert "Updated summary, sent on Dec 5, 2026" in html
    assert html.index("Updated summary") < html.index("NET WORTH & PERFORMANCE")
    del fact_pack["meta"]["updated_at"]
    assert "Updated summary" not in renderizza_email(fact_pack, None)


def test_nessun_numero_inventato_con_blocchi_guardiano(fact_pack, env_en):
    # I blocchi nuovi non introducono cifre: quelle in piu' vengono dal fact-pack (qui: un incidente).
    pattern = re.compile(r"\d{1,3}(?:\.\d{3})*,\d+")

    def numeri(html: str) -> set[str]:
        return set(pattern.findall(re.sub(r"<[^>]+>", " ", html)))

    base = numeri(renderizza_email(fact_pack, None))
    inc = dict(INCIDENTE, detail="Missing 1.234,56 rows")
    fp = _con_meta(fact_pack, open_incidents=[inc], manual_sources=[FONTE_INCOMPLETA],
                   updated_at="2026-12-05T09:00:00+00:00")
    assert numeri(renderizza_email(fp, None)) - base == {"1.234,56"} - base


def test_header_titolo_e_footer_usano_app_name(fact_pack, monkeypatch):
    monkeypatch.setenv("APP_NAME", "Casa Mia")
    html = renderizza_email(fact_pack, COMMENTO_PROVA)
    assert "CASA MIA" in html  # intestazione in maiuscolo
    assert "<title>Casa Mia — riepilogo" in html
    assert "Casa Mia — riepilogo generato automaticamente" in html


# ------------------------------------------------------- the body follows the language


def test_english_body_has_no_italian_labels(fact_pack, env_en):
    html = renderizza_email(fact_pack, None)
    assert '<html lang="en"' in html
    for label in ("NET WORTH & PERFORMANCE", "SPENDING & SAVING", "GOALS", "SYSTEM HEALTH",
                  "ANOMALIES", "AI COMMENT", "NAV at end of month", "BY CATEGORY",
                  "AI comment is not available this month."):
        assert label in html, label
    for label in ("PATRIMONIO", "Variazione del mese", "Entrate", "Commento AI", "riepilogo"):
        assert label not in html, label


def test_english_numbers_dates_and_money(fact_pack, env_en):
    html = renderizza_email(fact_pack, None)
    assert "€42,380.75" in html          # NAV at the end of the month
    assert "+€880.75" in html            # signed change
    assert "42.380,75" not in html
    assert _number(-1234.5, lang="en") == "-1,234.50"


def test_english_missing_sections(fact_pack, env_en):
    fact_pack["spese"] = None
    fact_pack["liquidita"] = None
    html = renderizza_email(fact_pack, None)
    assert "Section «spending» is not available this month" in html
    assert "Liquidity is not available this month" in html


def test_unknown_language_falls_back_to_english(fact_pack, monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "xx")
    html = renderizza_email(fact_pack, None, lang="xx")
    assert "NET WORTH & PERFORMANCE" in html


def test_every_report_text_exists_in_both_catalogs():
    import json
    base = Path(__file__).resolve().parents[1] / "locales"
    en, it = (json.loads((base / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "it"))
    assert sorted(en) == sorted(it)


# ------------------------------------------------- names and codes stored in Italian


def _with_stored_names(fact_pack: dict) -> dict:
    fact_pack["spese"]["per_categoria"] = [
        {"categoria": "Spesa alimentare", "eur": 300.0, "media_storica_eur": None, "delta_pct": None},
        {"categoria": "(non categorizzato)", "eur": 20.0, "media_storica_eur": None, "delta_pct": None},
        {"categoria": "CARD_PAYMENT", "eur": 10.0, "media_storica_eur": None, "delta_pct": None}]
    fact_pack["anomalie"] = [
        {"tipo": tipo, "severita": severita, "descrizione": "x"}
        for tipo, severita in (("categoria_outlier", "attenzione"), ("duplicato", "attenzione"),
                               ("fee_nuova", "attenzione"), ("merchant_nuovo", "info"),
                               ("dati_stantii", "attenzione"), ("something_new", "info"))]
    fact_pack["obiettivi"]["montecarlo_posizione"] = "avanti"
    return fact_pack


def test_stored_names_and_codes_are_shown_in_english(fact_pack, env_en):
    html = renderizza_email(_with_stored_names(fact_pack), None)
    for shown in ("Groceries", "Uncategorized", "CARD_PAYMENT", "WARNING", "INFO", "unusual spending",
                  "possible duplicate", "new fee", "new merchant", "stale data", "something_new",
                  "ahead"):
        assert shown in html, shown
    for stored in ("Spesa alimentare", "non categorizzato", "ATTENZIONE", "categoria_outlier",
                   "duplicato", "fee_nuova", "merchant_nuovo", "dati_stantii", "avanti"):
        assert stored not in html, stored


def test_stored_names_and_codes_are_shown_in_italian(fact_pack):
    html = renderizza_email(_with_stored_names(fact_pack), None)
    for shown in ("Spesa alimentare", "Non categorizzato", "ATTENZIONE", "INFO", "spesa insolita",
                  "possibile doppio addebito", "nuova commissione", "nuovo esercente",
                  "dati non aggiornati", "avanti"):
        assert shown in html, shown
    assert "categoria_outlier" not in html


def test_the_ai_reads_the_category_names_it_has_to_write(fact_pack, env_en):
    from report.llm import _fact_json

    text = _fact_json(_with_stored_names(fact_pack))
    assert "Groceries" in text and "Spesa alimentare" not in text
    assert fact_pack["spese"]["per_categoria"][0]["categoria"] == "Spesa alimentare"   # untouched
