"""`python -m control.worker <task>`: one task of the settings page, in a process of its own.

Reads its input as JSON from stdin and prints one JSON object: `{"ok": …}`, or `{"error": code}`
with a code of `control.errors`. Texts from a bank or from a file never get into it. The heavy
modules are imported inside the tasks: see `control/child.py`."""

from __future__ import annotations

import base64
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_OWN_DETAILS = {"NOT_RECORDED": "not_recorded", "NOT_CONFIGURED": "not_set_up",
                "NO_ANSWER": "no_answer", "SESSION_FILE": "session_file"}


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def now() -> datetime:
    return datetime.now(timezone.utc)


def connect() -> Any:
    from connectors.enablebanking import quota

    return quota.connect()


def close(conn: Any) -> None:
    conn.close()


def _database() -> Any:
    try:
        return connect()
    except Exception:  # noqa: BLE001 - its text names the host and the user
        raise Refused("database_unavailable") from None


# ------------------------------------------------------------------------------- the banks

def list_banks(given: dict) -> dict:
    from connectors.enablebanking import consent

    return {"banks": [b["name"] for b in consent.list_banks(given["country"])]}


def consent_start(given: dict) -> dict:
    """Ask for the address of the approval. `automatic` (or null) is the address of the page's
    own callback, used when Enable Banking has it registered; `paste` the other one."""
    from connectors.enablebanking import consent

    try:
        registered = consent.redirect_urls()
    except consent.ConsentError:        # unknown: the address to paste still works
        registered = None
    automatic, paste = given["automatic"], given["paste"]
    redirect = automatic if registered and automatic in registered else paste
    result = {"url": None, "automatic": redirect == automatic, "redirect_url": redirect,
              "redirect_registered": False,
              "suggested": automatic if (
                  automatic and registered is not None and redirect != automatic) else None}
    if registered and redirect not in registered:
        return result
    try:
        started = consent.start(given["bank"], given["country"], redirect, given["state"])
    except consent.ConsentError as exc:
        if exc.code == "redirect_not_allowed":
            return result
        raise
    if not started.url.lower().startswith("https://"):       # the browser will open it
        raise consent.ConsentError("service", "NO_ANSWER")
    return {**result, "url": started.url, "redirect_registered": True}


def consent_complete(given: dict) -> dict:
    from connectors.enablebanking import consenso, consent
    from connectors.enablebanking.uscita import parse_data

    conn = _database()
    try:
        # the session file every run reads (`run.STATE_FILE`)
        done = consent.complete(given["url"], given["bank"], given["country"],
                                consenso.STATE_FILE, conn, now())
    finally:
        close(conn)
    until = parse_data(done.valid_until)
    return {"bank": done.bank, "accounts": done.accounts,
            "consent_until": until.isoformat() if until else None}


# ------------------------------------------------------------------------------ the uploads

def import_alpian(given: dict) -> dict:
    """As `POST /api/alpian/estratto`: same import, same row in `manual_uploads`."""
    from api import alpian_upload as upload

    conn = _database()
    try:
        try:
            result = upload.importa_estratto(conn, base64.b64decode(given["csv"]))
        except upload.UploadRifiutato as exc:
            upload.registra_upload(conn, exc.status, exc.messaggio)
            raise Refused("file_too_large" if exc.status == 413 else "not_a_statement") from None
        except Exception as exc:  # noqa: BLE001 - its text can quote the statement
            conn.rollback()
            upload.registra_upload(conn, 500, f"❌ Import interrotto ({type(exc).__name__})")
            raise Refused("import_failed") from None
        upload.registra_upload(conn, 200, result["messaggio"], result)
    finally:
        close(conn)
    return {"rows": result["righe"], "new_rows": result["nuovi"],
            "last_movement": result["ultimo_movimento"]}


def store_key(given: dict) -> dict:
    """Put an RSA private key in place of the current one, which is kept as a copy."""
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    from core import settings

    try:
        pem = base64.b64decode(given["pem"], validate=True)
        pem.decode("utf-8")                                   # the connector reads it as text
        key = load_pem_private_key(pem, password=None)
    except Exception:  # noqa: BLE001 - not PEM, not a private key, or locked with a password
        raise Refused("not_a_key") from None
    if not isinstance(key, RSAPrivateKey):
        raise Refused("not_a_key")
    try:
        _replace_private(settings.get("ENABLEBANKING_PRIVATE_KEY_PATH"), pem)
    except OSError:
        raise Refused("key_not_saved") from None
    return {"ok": True}


def _replace_private(path: Path, content: bytes) -> None:
    """Atomic write with mode 600. A different previous file stays as `<name>.<time>.bak.pem`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = path.read_bytes() if path.exists() else None
    if previous is not None and previous != content:
        stamp, n = now().strftime("%Y%m%d-%H%M%S"), 1
        backup = path.with_suffix(f".{stamp}.bak{path.suffix}")
        while backup.exists():
            n += 1
            backup = path.with_suffix(f".{stamp}-{n}.bak{path.suffix}")
        _write_private(backup, previous)
    _write_private(path, content)


def _write_private(path: Path, content: bytes) -> None:
    import contextlib
    import tempfile

    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".key-", suffix=".tmp")      # mode 600
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(name)
        raise


# ----------------------------------------------------------------------- the database update

def migration_connection() -> Any:
    from core import migrate

    return migrate.connect()


def migrate_database(given: dict) -> dict:
    """Apply the pending migrations, under the job lock: no job runs while the schema changes, and
    none starts. This is not a request for the scheduler, because it must work on a database that
    has no `job_requests` yet (that table is what a migration may bring). A job that is running
    refuses it; a migration that fails is undone and stops the rest."""
    from core import joblock, migrate

    try:
        conn = migration_connection()
    except Exception:  # noqa: BLE001 - its text names the host and the user
        raise Refused("database_unavailable") from None
    try:
        if not joblock.try_lock(conn):
            raise Refused("job_running")
        try:
            if not migrate._has_table(conn):
                raise Refused("needs_baseline")
            try:
                done = migrate.apply(conn)
            except migrate.MigrationError:      # its text holds the driver's message
                raise Refused("migration_failed") from None
        finally:
            joblock.unlock(conn)
    finally:
        close(conn)
    return {"applied": done}


# ------------------------------------------------------------------------------ the checkup

def _family(check_id: str) -> str:
    """The name its texts go by: `db.migrations` is `db_migrations`; every provider shares one."""
    return "provider_settings" if check_id.startswith("provider.") else check_id.replace(".", "_")


def status(given: dict) -> dict:
    """What `doctor` finds, in the page's words, the migrations waiting, the version."""
    import os as _os

    from control import language
    from core import doctor, migrate, providers
    from core.i18n import t
    from core.version import VERSION

    lang = language()
    checks = doctor.run(migrate.connect, _os.environ)
    names = {p.id: t(p.name_key, lang) for p in providers.registry().values()}
    items = []
    for check in checks:
        family = _family(check.id)
        provider = check.id.split(".")[1] if check.id.startswith("provider.") else ""
        params = {"name": names.get(provider, provider)}
        fix_key = f"control.status.fix.{family}.{check.status}"
        own = t(fix_key, lang, **params)
        items.append({
            "id": check.id, "status": check.status,
            "title": t(f"control.status.title.{family}", lang, **params),
            "fix": "" if check.status == "pass" else (check.fix if own == fix_key else own),
            "technical": check.message})
    pending: list[str] | None
    try:
        conn = migration_connection()
        try:
            pending = migrate.pending(conn)
        finally:
            close(conn)
    except Exception:  # noqa: BLE001 - not known: the page then does not offer the button
        pending = None
    return {"version": VERSION, "checks": items, "pending": pending}


# --------------------------------------------------------------------------------- running

TASKS: dict[str, Callable[[dict], dict]] = {
    "list-banks": list_banks, "consent-start": consent_start,
    "consent-complete": consent_complete, "import-alpian": import_alpian, "store-key": store_key,
    "migrate": migrate_database, "status": status}


def _where(exc: BaseException) -> str:
    """Class and place only: an exception's text can quote a value."""
    frame = exc.__traceback__
    while frame is not None and frame.tb_next is not None:
        frame = frame.tb_next
    place = f"{Path(frame.tb_frame.f_code.co_filename).name}:{frame.tb_lineno}" if frame else "?"
    return f"{type(exc).__name__} at {place}"


def handle(task: str, given: dict) -> dict:
    if task not in TASKS:
        return {"error": "internal", "where": "unknown task"}
    try:
        return {"ok": TASKS[task](given)}
    except Refused as exc:
        return {"error": exc.code}
    except Exception as exc:  # noqa: BLE001
        from connectors.enablebanking.consent import ConsentError

        if isinstance(exc, ConsentError):
            return {"error": _OWN_DETAILS.get(exc.detail, exc.code)}
        return {"error": "internal", "where": _where(exc)}


def main() -> int:
    from core import overrides

    logging.disable(logging.CRITICAL)
    # Only the result goes to stdout: a stray print of a library must not spoil it.
    with os.fdopen(os.dup(1), "w", encoding="utf-8") as result:
        os.dup2(2, 1)
        given = json.load(sys.stdin)
        overrides.load_registry()
        overrides.apply()
        # `client.load_config` reads the variable, not the setting's default
        os.environ.setdefault("ENABLEBANKING_PRIVATE_KEY_PATH", "secrets/enablebanking_private.pem")
        json.dump(handle(sys.argv[1], given), result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
