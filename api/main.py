"""API FastAPI read-only — punto di ingresso dell'applicazione.

Le route sono sottili: delegano tutta la logica a api/queries.py.
La connessione Postgres è iniettata via dependency injection: nei test
si può fare l'override con una connessione SQLite in-memory.

Sicurezza: il binding pubblico (host/porta) è gestito da Docker (Task 2.5).
Qui non si apre nessuna porta; uvicorn viene avviato solo dall'esterno.

Segreti: il DSN Postgres viene letto esclusivamente da variabili d'ambiente
(via connectors.ibkr.config.load_postgres_config). Mai in chiaro nel codice.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from analytics.valuta import ValutaNonAmmessa, risolvi_ccy, valuta_default, valute_ammesse
from api.alpian_upload import (
    MAX_BYTES,
    UploadRifiutato,
    controlla_token,
    importa_estratto,
    registra_upload,
)
from api.cassa import (
    CategoriaSconosciuta,
    MovimentoNonTrovato,
    correggi_movimento,
    get_cassa,
    get_spese,
)
from api.queries import (
    get_costi,
    get_allocation,
    get_benchmark,
    get_dividends,
    get_fire,
    get_liquidity,
    get_montecarlo,
    get_ready,
    get_realized,
    get_savings,
    get_summary,
    get_timeseries,
)
from api.language import UserError, current_language, current_timezone, text
from core import overrides

logger = logging.getLogger("api")

# ---------------------------------------------------------------------------
# Tipi di range validi
# ---------------------------------------------------------------------------

RangeType = Literal["1M", "6M", "YTD", "1A", "MAX"]

# ---------------------------------------------------------------------------
# Dependency: connessione Postgres
# ---------------------------------------------------------------------------


def _get_db_connection():
    """Apre e chiude una connessione psycopg per ogni richiesta.

    Legge il DSN da variabili d'ambiente (nessun segreto nel codice).
    """
    try:
        from dotenv import load_dotenv

        load_dotenv()  # dev: carica .env. In container le env arrivano da compose.
    except ImportError:
        pass  # python-dotenv non installato (es. immagine Docker): env già presenti

    import os

    import psycopg

    # DSN costruito dalle env Postgres (stessi nomi di Docker/.env). Privacy: nessun
    # segreto nel codice. L'API è un layer a sé: non importa il package
    # del connettore (evita anche dipendenze inutili, es. httpx, nell'immagine).
    user = os.environ["POSTGRES_USER"]
    password = os.environ["POSTGRES_PASSWORD"]
    dbname = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    dsn = f"postgresql://{user}:{password}@{host}:{port}/{dbname}"
    conn = psycopg.connect(dsn)
    try:
        yield conn
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Fintech Dashboard API",
    description=("API per metriche finanziarie personali: read-only tranne la correzione "
                 "manuale della categoria di un movimento."),
    version="0.1.0",
)


@app.middleware("http")
async def _apply_settings_file(request: Request, call_next):
    """Values saved from the settings page (config/api/settings.json) reach the next request.
    `apply()` only stats the file unless it changed, and never raises for a bad file."""
    overrides.apply()
    return await call_next(request)


DbConn = Annotated[Any, Depends(_get_db_connection)]


def _refused(status: int, exc: ValueError) -> HTTPException:
    """The HTTP error of a calculation that cannot be done. Its detail follows the language: the
    message of a `UserError`, else a general one, with the cause in the log."""
    if isinstance(exc, UserError):
        return HTTPException(status_code=status, detail=str(exc))
    logger.warning("%s: %s", type(exc).__name__, exc)
    return HTTPException(status_code=status, detail=text("error.not_calculable"))


def _ccy(
    ccy: str | None = Query(
        default=None,
        description="Valuta di visualizzazione. Omessa = DISPLAY_CCY_DEFAULT; "
        "ammesse = DISPLAY_CCY_ALLOWED. Il registro resta in EUR: si converte alla lettura.",
    ),
) -> str:
    """Risolve e valida `?ccy=`: una valuta non ammessa e' HTTP 400, mai un
    fallback silenzioso."""
    try:
        return risolvi_ccy(ccy)
    except ValutaNonAmmessa as exc:
        raise HTTPException(status_code=400, detail=text(
            "error.currency", currency=ccy or valuta_default(),
            allowed=", ".join(valute_ammesse()))) from exc


Ccy = Annotated[str, Depends(_ccy)]

# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness per l'healthcheck Docker: risposta statica, NON tocca il DB."""
    return {"status": "ok"}


@app.get("/api/access")
def access() -> dict[str, bool]:
    """Whether the dashboard asks for the settings password (`DASHBOARD_LOGIN_REQUIRED`).

    The web app asks this when the settings service does not answer, to know whether it may
    open the pages. A value it cannot read counts as "yes": closed is the safe answer."""
    from core import settings

    try:
        return {"login_required": bool(settings.get("DASHBOARD_LOGIN_REQUIRED"))}
    except ValueError:
        return {"login_required": True}


@app.get("/api/valute")
def valute() -> dict[str, Any]:
    """Configurazione del selettore di valuta: default e ammesse, da env.

    Non tocca il DB. Il frontend la usa per disegnare il selettore senza cablare
    la lista nel codice TypeScript (una valuta in piu' = una riga di .env).
    """
    # `language` and `timezone` ride on the answer the layout already reads: the dashboard
    # speaks the language of APP_LANGUAGE without asking the settings service.
    return {
        "default": valuta_default(),
        "allowed": list(valute_ammesse()),
        "language": current_language(),
        "timezone": current_timezone(),
    }


@app.get("/api/ready")
def ready(conn: DbConn, ccy: Ccy) -> dict[str, Any]:
    """What this install has data for: banks, a full month of spending, days of NAV."""
    return get_ready(conn, ccy=ccy)


@app.get("/api/summary")
def summary(
    conn: DbConn,
    ccy: Ccy,
    range: RangeType = Query(default="YTD", description="Finestra temporale"),
) -> dict[str, Any]:
    """Metriche di sintesi: NAV, versato netto, guadagno, TWR, XIRR, delta 30gg."""
    try:
        return get_summary(conn, range, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/timeseries")
def timeseries(
    conn: DbConn,
    ccy: Ccy,
    range: RangeType = Query(default="YTD", description="Finestra temporale"),
) -> dict[str, Any]:
    """Serie temporale NAV e indice TWR ribasato per il range richiesto."""
    try:
        return get_timeseries(conn, range, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/allocation")
def allocation(conn: DbConn, ccy: Ccy) -> dict[str, Any]:
    """Allocazione del portafoglio dall'ultima data di positions disponibile."""
    try:
        return get_allocation(conn, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/liquidity")
def liquidity(
    conn: DbConn,
    ccy: Ccy,
    range: RangeType = Query(default="YTD", description="Finestra temporale"),
) -> dict[str, Any]:
    """Liquidità bancaria EU: saldo corrente (snapshot) + cash flow nel range."""
    try:
        return get_liquidity(conn, range, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/cassa")
def cassa(
    conn: DbConn,
    ccy: Ccy,
    month: str | None = Query(default=None, description="Mese AAAA-MM (omesso = mese corrente)"),
    q: str | None = Query(default=None, description="Ricerca nei movimenti del mese "
                          "(descrizione, controparte, importo)"),
) -> dict[str, Any]:
    """Home CASSA: conti con freschezza, speso fisse/variabili, variabili vs
    media 6 mesi, entrate, categorie, curve cumulate, movimenti del mese.

    Parametri non validi (mese malformato o futuro, ricerca > 100 caratteri) -> 400.
    """
    try:
        return get_cassa(conn, ccy, month=month, q=q)
    except ValueError as exc:
        raise _refused(400, exc) from exc


@app.get("/api/spese")
def spese(
    conn: DbConn,
    ccy: Ccy,
    month: str | None = Query(default=None, description="Mese AAAA-MM (omesso = mese corrente)"),
    categoria: str | None = Query(default=None, description="Categoria di spesa per il dettaglio"),
) -> dict[str, Any]:
    """SPESE: categorie del mese con delta vs media 6 mesi; con `categoria`
    anche le barre degli ultimi 6 mesi e i movimenti. Categoria mai vista -> 404."""
    try:
        return get_spese(conn, ccy, month=month, categoria=categoria)
    except CategoriaSconosciuta as exc:
        raise HTTPException(status_code=404, detail=text("error.category_unknown", category=exc)) from exc
    except ValueError as exc:
        raise _refused(400, exc) from exc


class CorrezioneCategoria(BaseModel):
    """Corpo di POST /api/movimenti/{id}/categoria: SOLO questi due campi (altri -> 422)."""

    model_config = ConfigDict(extra="forbid")

    categoria: str
    crea_regola: StrictBool = False  # niente «yes»/1 convertiti in True


@app.post("/api/movimenti/{tx_id}/categoria")
def correggi_categoria_movimento(
    tx_id: int,
    corpo: CorrezioneCategoria,
    conn: DbConn,
    ccy: Ccy,
) -> dict[str, Any]:
    """Correzione MANUALE della categoria di un movimento bancario: vince su
    regola e AI e nessun run successivo la sovrascrive. `crea_regola` crea/aggiorna anche
    una regola per la controparte del movimento (applicata subito agli altri suoi movimenti).

    Primo endpoint di SCRITTURA dell'API: la porta e' pubblicata solo su loopback e
    scrive solo la categoria. Categoria fuori tassonomia o regola senza controparte -> 400;
    id inesistente o non bancario -> 404. Risposta: il movimento aggiornato (formato CASSA).
    """
    try:
        return correggi_movimento(conn, ccy, tx_id, corpo.categoria, corpo.crea_regola)
    except MovimentoNonTrovato as exc:
        raise HTTPException(status_code=404, detail=text("error.movement_unknown", id=exc)) from exc
    except ValueError as exc:
        raise _refused(400, exc) from exc


@app.post("/api/alpian/estratto")
async def carica_estratto_alpian(request: Request, conn: DbConn) -> JSONResponse:
    """Estratto CSV Alpian dal Comando rapido iOS: import immediato + regole.

    Corpo = il file CSV così com'è (≤ 512 KB), header `X-Vault-Token` (nome mantenuto: i Comandi rapidi gia' installati lo inviano). 503 senza token
    configurato, 401 token sbagliato, 413 troppo grande, 422 non è un estratto
    Alpian valido (nulla scritto). Ogni risposta ha `messaggio` per la notifica.
    """
    try:
        controlla_token(request.headers.get("x-vault-token"))
        dichiarata = request.headers.get("content-length")
        if dichiarata and dichiarata.isdigit() and int(dichiarata) > MAX_BYTES:
            raise UploadRifiutato(413, text("alpian.too_big", max=MAX_BYTES // 1024))
        dati = await request.body()
        esito = await run_in_threadpool(importa_estratto, conn, dati)
    except UploadRifiutato as exc:
        await run_in_threadpool(registra_upload, conn, exc.status, exc.messaggio)
        return JSONResponse({"messaggio": exc.messaggio, "detail": exc.messaggio}, status_code=exc.status)
    except Exception as exc:  # noqa: BLE001 - DB/regole: mai una notifica vuota sul telefono
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        msg = text("alpian.failed", error=type(exc).__name__)
        await run_in_threadpool(registra_upload, conn, 500, msg)
        return JSONResponse({"messaggio": msg, "detail": msg}, status_code=500)
    await run_in_threadpool(registra_upload, conn, 200, esito["messaggio"], esito)
    return JSONResponse(esito)


@app.get("/api/benchmark")
def benchmark(
    conn: DbConn,
    ccy: Ccy,
    range: RangeType = Query(default="YTD", description="Finestra temporale"),
) -> dict[str, Any]:
    """Curve normalizzate a 100: portafoglio (indice TWR) vs benchmark in EUR."""
    try:
        return get_benchmark(conn, range, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/savings")
def savings(
    conn: DbConn,
    ccy: Ccy,
    range: RangeType = Query(default="YTD", description="Finestra temporale"),
) -> dict[str, Any]:
    """Saving rate, burn rate e investito mensili dai movimenti bancari EB."""
    try:
        return get_savings(conn, range, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/fire")
def fire(
    conn: DbConn,
    ccy: Ccy,
    spese_annue: float | None = Query(
        default=None, gt=0,
        description="Override spese annue (reali, nella valuta ccy); default burn rate × 12",
    ),
    multiplo: float = Query(
        default=25.0, gt=0,
        description="Multiplo FIRE delle spese annue (25 ⇔ SWR 4%)",
    ),
    contributo_mensile: float | None = Query(
        default=None, ge=0,
        description="Override contributo mensile (reali, nella valuta ccy); default media "
        "investito ultimi 6 mesi pieni. 0 ammesso (è anche il default senza dati)",
    ),
) -> dict[str, Any]:
    """FIRE progress e data FI stimata (scenari deterministici 2%/5%/8% reali).

    Fotografia: nessun parametro range. Validazione dei tipi/limiti via Query
    (non numerici o fuori dominio → 422); il resto della validazione (es. spese
    non determinabili dai dati) vive in get_fire e arriva qui come ValueError.
    """
    try:
        return get_fire(
            conn,
            spese_annue=spese_annue,
            multiplo=multiplo,
            contributo_mensile=contributo_mensile,
            ccy=ccy,
        )
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/dividends")
def dividends(
    conn: DbConn,
    ccy: Ccy,
    range: RangeType = Query(default="YTD", description="Finestra temporale"),
) -> dict[str, Any]:
    """Dividendi e ritenute IBKR: aggregato mensile, cumulato netto, per titolo.

    Vista INFORMATIVA: i dividendi sono già dentro il NAV, non entrano
    in TWR/XIRR né nel versato dell'Hero.
    """
    try:
        return get_dividends(conn, range, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/costi")
def costi(
    conn: DbConn,
    ccy: Ccy,
    anno: int | None = Query(default=None, description="Anno (omesso = tutto lo storico)"),
) -> dict[str, Any]:
    """Quanto costa investire: commissioni e fee del broker, in totale e PER ROTTA.

    La rotta e' la parte azionabile: su una commissione PROPORZIONALE (investimento
    ricorrente, 1%) accorpare gli acquisti non riduce nulla; su una FISSA (ordine in
    borsa) li dimezza. Due totali identici possono richiedere decisioni opposte.
    Le conversioni valutarie sono escluse: non sono investimenti.
    """
    try:
        return get_costi(conn, anno, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/realized")
def realized(
    conn: DbConn,
    ccy: Ccy,
    anno: int | None = Query(default=None, description="Year of the sales (omitted = all)"),
) -> dict[str, Any]:
    """Realized gains per security and per sale, as IBKR states them, and which years of the
    account were read. The gains are already inside the NAV: a view, not an addition."""
    try:
        return get_realized(conn, anno, ccy=ccy)
    except ValueError as exc:
        raise _refused(422, exc) from exc


@app.get("/api/montecarlo")
def montecarlo(
    conn: DbConn,
    ccy: Ccy,
    contributo_mensile: float | None = Query(
        default=None, ge=0,
        description="Override contributo mensile (nella valuta ccy); default = media "
        "investito ultimi 6 mesi pieni (stesso default di /api/fire)",
    ),
    traiettorie: int = Query(
        default=10_000, ge=1, le=50_000,
        description="Numero di traiettorie simulate (cap 50.000)",
    ),
    rendimento_atteso: float | None = Query(
        default=None, ge=-0.5, le=0.5,
        description="Override del rendimento atteso REALE annuo (media "
        "geometrica); default = 0.05 (scenario «base» FIRE)",
    ),
) -> dict[str, Any]:
    """Monte Carlo del patrimonio: percentili 10/50/90 su 20 anni,
    orizzonti 5/10/20 anni e probabilità FIRE.

    Fotografia come /api/fire: nessun parametro range. Calcolo on-demand in
    NumPy, seed fisso, elapsed_ms misurato nella risposta. Il drift
    è DICHIARATO (ri-centraggio, default 5% reale); i limiti del
    metodo (dispersione da storico corto) sono dichiarati in assumptions.
    Validazione tipi/limiti via Query (non numerici o fuori dominio → 422);
    il resto (es. storia NAV insufficiente) arriva da get_montecarlo come
    ValueError.
    """
    try:
        return get_montecarlo(
            conn,
            contributo_mensile=contributo_mensile,
            traiettorie=traiettorie,
            rendimento_atteso=rendimento_atteso,
            ccy=ccy,
        )
    except ValueError as exc:
        raise _refused(422, exc) from exc
