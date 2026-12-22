"""Upload dell'estratto Alpian dal Comando rapido iOS.

Secondo endpoint di scrittura del progetto (dopo la correzione categorie): un solo
percorso, solo POST, corpo validato dallo stesso parser del connettore prima di ogni
scrittura. La risposta ha SEMPRE un campo `messaggio` leggibile, che il Comando mostra come
notifica: nessun esito silenzioso.
"""

from __future__ import annotations

import hmac
import logging
import os
import sqlite3
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from analytics.regole_categorie import applica_regole
from api.language import text
from connectors.alpiancsv.db import DIALECT_POSTGRES, DIALECT_SQLITE
from connectors.alpiancsv.normalize import StatementParseError, parse_statement_text
from connectors.alpiancsv.run import import_statement
from core import jobs

logger = logging.getLogger("api.alpian_upload")

MAX_BYTES = 512 * 1024          # un estratto di anni pesa decine di KB
ENV_TOKEN = "ALPIAN_UPLOAD_TOKEN"
PROVIDER_ID = "alpiancsv"
# Risposte che finiscono nel registro `manual_uploads` come `rejected` (401/503 NO: li' non
# e' arrivato nessun estratto, e' un problema di token/configurazione).
STATUS_REGISTRATI = (413, 422, 500)


class UploadRifiutato(Exception):
    """Errore con codice HTTP e messaggio per la notifica sul telefono."""

    def __init__(self, status: int, messaggio: str):
        super().__init__(messaggio)
        self.status = status
        self.messaggio = messaggio


def controlla_token(ricevuto: Optional[str], env: Optional[dict[str, str]] = None) -> None:
    """503 se l'endpoint non è configurato, 401 se il token manca o è sbagliato."""
    atteso = (os.environ if env is None else env).get(ENV_TOKEN, "")
    if not atteso:
        raise UploadRifiutato(503, text("alpian.off"))
    if not ricevuto or not hmac.compare_digest(ricevuto.encode(), atteso.encode()):
        raise UploadRifiutato(401, text("alpian.bad_token"))


def _chf(v: str) -> str:
    """Importo in formato svizzero: 4321.5 -> 4'321.50."""
    return f"{Decimal(v):,.2f}".replace(",", "'")


def _data_ch(iso: str) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[0:4]}"


def _dialetto(conn: Any) -> str:
    return DIALECT_SQLITE if isinstance(conn, sqlite3.Connection) else DIALECT_POSTGRES


def registra_upload(conn: Any, status: int, messaggio: str,
                    esito: Optional[dict[str, Any]] = None) -> None:
    """Scrive l'esito di un upload in `manual_uploads` (provider `alpiancsv`, origine `upload`).

    `esito` = il risultato di `importa_estratto` (200); senza, un rifiuto (`status` 413/422/500).
    Qualunque altro status (401/503) non si registra. FAIL-SOFT: un errore qui non cambia mai
    la risposta data al telefono.
    """
    ok = esito is not None
    if not ok and status not in STATUS_REGISTRATI:
        return
    try:
        ultimo = esito.get("ultimo_movimento") if ok else None
        jobs.record_manual_upload(
            conn, _dialetto(conn), provider_id=PROVIDER_ID, origin="upload",
            status="accepted" if ok else "rejected", http_status=status, message=messaggio,
            rows=esito["righe"] if ok else None, new_rows=esito["nuovi"] if ok else None,
            last_movement=date.fromisoformat(ultimo) if ultimo else None)
    except Exception:  # noqa: BLE001 - il registro non deve mai toccare la risposta
        logger.warning("registro upload non scritto", exc_info=False)


def importa_estratto(conn: Any, dati: bytes) -> dict[str, Any]:
    """Valida e importa un estratto CSV Alpian; applica le regole delle categorie.

    UploadRifiutato(413/422) se il file è troppo grande o non è un estratto Alpian valido:
    in quel caso non si scrive nulla.
    """
    if len(dati) > MAX_BYTES:
        raise UploadRifiutato(413, text("alpian.too_big", max=MAX_BYTES // 1024))
    if not dati.strip():
        raise UploadRifiutato(422, text("alpian.no_file"))
    try:
        testo = dati.decode("utf-8")
        prima = testo.lstrip("\ufeff").strip()
        if "\n" not in prima and "," not in prima and len(prima) < 200:
            # il Comando ha inviato il TITOLO condiviso invece del file
            raise UploadRifiutato(422, text("alpian.only_name", name=prima[:80]))
        parsed = parse_statement_text(testo)
    except UnicodeDecodeError:
        raise UploadRifiutato(422, text("alpian.not_text"))
    except StatementParseError as exc:
        raise UploadRifiutato(422, text("alpian.invalid", reason=text(exc.key, **exc.params)))
    if parsed.n_rows == 0:
        raise UploadRifiutato(422, text("alpian.no_rows"))

    report = import_statement(conn, _dialetto(conn), parsed)
    # le regole subito, come il passo notturno `categorie` (idempotente).
    applica_regole(conn)

    per_valuta = [{
        "currency": r.currency, "righe": r.rows_in_file, "nuovi": r.new,
        "saldo": r.balance, "saldo_al": r.balance_date,
    } for _, r in sorted(report.by_currency.items())]
    saldi = " · ".join(text("alpian.balance", currency=v["currency"], amount=_chf(v["saldo"]),
                            date=_data_ch(v["saldo_al"]))
                       for v in per_valuta if v["saldo"] is not None)
    n = report.total_new
    # data dell'ultimo movimento: la piu' recente tra le date dei saldi delle valute del file
    # (il saldo e' datato all'ultima riga della sua valuta, normalize.py)
    ultimo = max((v["saldo_al"] for v in per_valuta if v["saldo_al"]), default=None)
    testa = text("alpian.new_none" if n == 0 else "alpian.new_one" if n == 1 else "alpian.new",
                 count=n)
    return {
        "nuovi": n,
        "righe": report.total_rows,
        "per_valuta": per_valuta,
        "tipi_sconosciuti": dict(report.unknown_types),
        "ultimo_movimento": ultimo,
        "messaggio": text("alpian.done", new=testa, balances=saldi),
    }
