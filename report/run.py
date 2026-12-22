"""Job one-shot del riepilogo mensile via email (cablaggio E2E).

CLI:
    python -m report.run [--mese AAAA-MM] [--dry-run PATH] [--updated]

Pipeline:
    [1] fact-pack deterministico  -> analytics.monthly_report (READ-ONLY sul DB)
    [2] commento AI (opzionale)   -> report.llm, FAIL-SOFT: motore assente o in
                                     errore -> commento assente, si prosegue
    [3] rendering HTML            -> report.render (numeri SOLO dal fact-pack)
    [4] invio                     -> core.notify (tipo `monthly_report`, o
                                     `monthly_report_resend` con --updated), canali scelti
                                     dall'utente. FAIL-LOUD: se NESSUN canale recapita ->
                                     HTML salvato in data/report-fallback/<mese>.html
                                     (git-ignored) ed exit code != 0
    [5] registrazione             -> reports_sent (core.state), FAIL-SOFT: un invio riuscito
                                     non diventa mai un'esecuzione fallita

--dry-run PATH: scrive l'HTML sul path dato SENZA inviare ne' registrare nulla, exit 0.
--updated: versione aggiornata del mese (lo rilancia il monitor quando le fonti manuali
mancanti sono arrivate); esce 0 senza fare nulla se per quel mese e' gia' stata inviata.
Rieseguirlo per lo stesso mese rigenera e rimanda. L'unica scrittura su DB e' la riga di
`reports_sent` dopo un invio riuscito, su una connessione separata (la lettura e' read-only).

Exit code (visibili al Task Scheduler di Windows, come gli altri job):
    0 = email inviata (o dry-run scritto)
    2 = input/configurazione non validi
    3 = errore DB / fact-pack
    4 = nessun canale ha recapitato (HTML salvato nel fallback, mese NON perso)
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from analytics import monthly_report
from analytics.monthly_report import costruisci_fact_pack
from core import overrides, settings
from core.i18n import format_month, t
from core.notify import DeliveryError, Message, get_alert_type, notify
from core.redact import redact
from core.state import record_report_sent, updated_report_exists
from core import clock, jobs
from report.llm import crea_motore
from report.render import renderizza_email

# Fallback d'errore (fail-loud sul recapito): l'HTML non recapitato finisce qui,
# relativo alla working dir (repo sull'host, /app nel container: in Docker la
# cartella e' bind-mountata su ./data cosi' il file sopravvive al container).
# data/ e' git-ignored (verificato a test): il report non entra mai nel repo.
FALLBACK_DIR = Path("data") / "report-fallback"


def _log(messaggio: str) -> None:
    print(f"[report] {messaggio}", flush=True)


def _log_errore(messaggio: str) -> None:
    print(f"[report] ERROR: {messaggio}", file=sys.stderr, flush=True)


def _apri_connessione(sola_lettura: bool = True):
    """Connessione Postgres, read-only salvo `sola_lettura=False` (usato SOLO per la riga
    di `reports_sent` dopo l'invio). Credenziali SOLO da variabili d'ambiente / .env
    git-ignored."""
    import psycopg

    conninfo = monthly_report._pg_conninfo()
    conn = psycopg.connect(**conninfo)
    conn.read_only = sola_lettura  # cintura di sicurezza: la lettura non puo' scrivere
    return conn


def _commento_fail_soft(fact_pack: dict) -> str | None:
    """Stadio 2 con degradazione controllata: QUALUNQUE problema col motore
    LLM (config sconosciuta, provider non implementato, errore a runtime)
    produce commento assente e si prosegue — l'email coi numeri parte comunque
    (fail-soft sul commento, fail-loud solo sul recapito)."""
    try:
        motore = crea_motore()
    except Exception as exc:
        _log(t("report.log.llm_unavailable", error=exc))
        return None

    if motore is None:
        _log(t("report.log.llm_none"))
        return None

    try:
        return motore.commenta(fact_pack)
    except Exception as exc:
        _log(t("report.log.llm_failed", error=exc))
        return None


def _salva_fallback(mese: str, html: str) -> Path:
    """Salva l'HTML non recapitato su disco: il mese non va perso (rieseguibile
    a mano con `python -m report.run --mese <mese>` quando l'SMTP torna su)."""
    FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
    percorso = FALLBACK_DIR / f"{mese}.html"
    percorso.write_text(html, encoding="utf-8")
    return percorso


def _messaggio(fact_pack: dict, mese: str, html: str, aggiornato: bool) -> Message:
    """Il messaggio per il router: oggetto e testo semplice da i18n, HTML per i canali ricchi."""
    meta = fact_pack.get("meta") or {}
    mese_leggibile = format_month(mese)
    righe = [t("report.text", month=mese_leggibile)]
    if meta.get("open_incidents"):
        righe.append(t("report.text_incidents", count=len(meta["open_incidents"])))
    incomplete = _fonti_segnalate(meta)
    if incomplete:
        nomi = ", ".join(f.get("name") or f["provider_id"] for f in incomplete)
        righe.append(t("report.text_provisional", sources=nomi))
    return Message(
        type="monthly_report_resend" if aggiornato else "monthly_report",
        title=t("report.subject_updated" if aggiornato else "report.subject", month=mese_leggibile),
        text="\n".join(righe),
        html=html,
        url=settings.get("APP_BASE_URL"),
    )


def _fonti_segnalate(meta: dict) -> list[dict]:
    """Le fonti manuali segnalate come incomplete nell'email (nessuna se il banner e' spento)."""
    if not settings.get("NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED"):
        return []
    return [f for f in meta.get("manual_sources") or [] if not f.get("complete")]


def _registra_invio(mese: str, aggiornato: bool, meta: dict) -> None:
    """Scrive la riga di `reports_sent`. FAIL-SOFT: l'email e' gia' partita, un errore qui
    si logga (senza segreti) e non cambia l'esito del job."""
    try:
        with _apri_connessione(sola_lettura=False) as conn:
            record_report_sent(
                conn, mese, "updated" if aggiornato else "normal",
                [f["provider_id"] for f in _fonti_segnalate(meta)],
                len(meta.get("open_incidents") or []),
            )
    except Exception as exc:
        _log_errore(redact(t("report.log.not_recorded", error=exc)))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m report.run",
        description=t("report.cli.description"),
    )
    parser.add_argument(
        "--mese",
        help=t("report.cli.month_help"),
    )
    parser.add_argument(
        "--dry-run",
        metavar="PATH",
        help=t("report.cli.dry_run_help"),
    )
    parser.add_argument(
        "--updated",
        action="store_true",
        help=t("report.cli.updated_help"),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Esegue il job; ogni invio reale e' registrato in `job_runs` (job `report`, exit != 0
    = `failed`). Il `--dry-run` non e' un run di produzione: non si registra."""
    args = _parser().parse_args(argv)
    overrides.apply()
    return jobs.recorded("report", lambda: _main(argv), enabled=not args.dry_run)


def _main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    mese = args.mese or monthly_report._mese_precedente(clock.today())
    if not monthly_report._MESE_RE.match(mese):
        _log_errore(t("report.cli.bad_month", month=mese))
        return 2

    monthly_report._load_dotenv()

    # [1] Fact-pack deterministico (READ-ONLY sul DB).
    try:
        with _apri_connessione() as conn:
            if args.updated and updated_report_exists(conn, mese):
                _log(t("report.log.updated_already", month=mese))
                return 0
            fact_pack = costruisci_fact_pack(conn, mese)
    except ValueError as exc:
        _log_errore(t("report.log.bad_input", error=exc))
        return 2
    except RuntimeError as exc:  # configurazione (env POSTGRES_* mancanti)
        _log_errore(t("report.log.bad_config", error=exc))
        return 2
    except Exception as exc:  # DB giu'/irraggiungibile: fallire in modo pulito
        _log_errore(t("report.log.db_error", error=exc))
        return 3
    _log(t("report.log.fact_pack_built", month=mese))

    # [2] Commento AI: fail-soft, mai bloccante.
    commento = _commento_fail_soft(fact_pack)

    # [3] Rendering: ogni numero visibile viene dal fact-pack, mai dall'LLM.
    meta = fact_pack.setdefault("meta", {})
    if args.updated:
        meta["updated_at"] = datetime.now(timezone.utc).isoformat()
    html = renderizza_email(fact_pack, commento)

    # Dry-run: solo file locale, nessun invio e nessuna registrazione.
    if args.dry_run:
        destinazione = Path(args.dry_run)
        destinazione.parent.mkdir(parents=True, exist_ok=True)
        destinazione.write_text(html, encoding="utf-8")
        _log(t("report.log.dry_run", path=destinazione))
        return 0

    # [4] Invio: FAIL-LOUD. Se nessun canale recapita, il mese resta su disco e l'exit
    # code non-zero risale fino a chi ha lanciato il job. Un recapito parziale (almeno
    # un canale) conta come inviato: il guasto e' nel log, il report non va rimandato.
    messaggio = _messaggio(fact_pack, mese, html, args.updated)
    try:
        consegnati = notify(messaggio)
    except DeliveryError as exc:
        if not exc.delivered:
            return _fallback(mese, html, exc)
        _log_errore(redact(t("report.log.partial", error=exc)))
    except Exception as exc:
        return _fallback(mese, html, exc)
    else:
        if not consegnati:
            if not settings.get(get_alert_type(messaggio.type).enabled_setting):
                _log(t("report.log.alert_off", type=messaggio.type))
                return 0
            return _fallback(mese, html, RuntimeError(t("report.log.no_channel")))

    # [5] Registrazione dell'invio (serve al monitor per decidere il rinvio).
    _registra_invio(mese, args.updated, meta)
    _log(t("report.log.sent_updated" if args.updated else "report.log.sent", month=mese))
    return 0


def _fallback(mese: str, html: str, exc: Exception) -> int:
    percorso = _salva_fallback(mese, html)
    _log_errore(redact(t("report.log.send_failed", error=exc, path=percorso, month=mese)))
    return 4


if __name__ == "__main__":
    sys.exit(main())
