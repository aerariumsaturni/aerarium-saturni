"""What the page asks the scheduler to do (backup, test notification, check, statement import),
and the statement files it hands over.

A request is a row of `job_requests`, which the scheduler runs under its job lock. Nothing here
starts a process. A statement is stored under a name chosen here (32 random hex digits and the
type), never one that came from the user, in a folder the scheduler reads and cannot write."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from control.connectors import database, need_requests, now
from control.errors import ApiError
from scheduler import requests

log = logging.getLogger("control")

# The requests the page may ask for by name.
JOBS = ("backup", "notify-test", "doctor", "import-statement")
# provider -> (extension, Content-Type, largest file). A consolidated statement of several years
# is a few MB; the page says the limit before the file is sent.
STATEMENTS: dict[str, tuple[str, str, int]] = {
    "revolutcsv": ("csv", "text/csv", 8 * 1024 * 1024),
    "buddybankpdf": ("pdf", "application/pdf", 8 * 1024 * 1024)}
MAX_UPLOAD = max(limit for _, _, limit in STATEMENTS.values())
KEEP_SECONDS = 14 * 24 * 3600          # a stored statement is not needed after its import
_OURS = re.compile(r"[0-9a-f]{32}\.(csv|pdf)")


def ask(job: str, params: Any) -> int:
    """Queue a request of the page. The same one already waiting or running is returned."""
    if job not in JOBS:
        raise ApiError("unknown_job")
    try:
        clean = requests.validate(job, params)
    except ValueError:
        raise ApiError("bad_job") from None
    with database() as conn:
        need_requests(conn)
        return requests.enqueue(conn, job, clean, now=now())


# ------------------------------------------------------------------------------- statements

def _looks_like(data: bytes, extension: str) -> bool:
    """What can be told without reading it as a statement: a PDF starts with `%PDF-`, a CSV is
    text. The importer decides the rest."""
    if not data:
        return False
    if extension == "pdf":
        return data.startswith(b"%PDF-")
    if b"\0" in data[:65536]:
        return False
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    return True


def _purge(folder: Path, moment: float) -> None:
    """Old statements go: they are the user's bank data, and the scheduler cannot delete them."""
    with contextlib.suppress(OSError):
        for entry in os.scandir(folder):
            if _OURS.fullmatch(entry.name) and entry.is_file(follow_symlinks=False) \
                    and moment - entry.stat(follow_symlinks=False).st_mtime > KEEP_SECONDS:
                with contextlib.suppress(OSError):
                    os.unlink(entry.path)


def purge_statements() -> None:
    _purge(requests.import_dir(), time.time())


def store_statement(provider: str, content_type: str, data: bytes) -> str:
    """Keep the file under a new name and return it. Never replaces a file, never follows a link."""
    if provider not in STATEMENTS:
        raise ApiError("unknown_job")
    extension, wanted, limit = STATEMENTS[provider]
    if content_type.split(";")[0].strip().lower() != wanted:
        raise ApiError("wrong_file_type", {"type": extension.upper()})
    if len(data) > limit:
        raise ApiError("file_too_large", {"limit": limit // 1024})
    if not _looks_like(data, extension):
        raise ApiError("wrong_file_type", {"type": extension.upper()})
    folder = requests.import_dir()
    if not folder.is_dir():
        raise ApiError("no_import_folder")
    _purge(folder, time.time())
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for _ in range(5):
        name = f"{secrets.token_hex(16)}.{extension}"
        try:
            fd = os.open(folder / name, flags, 0o640)
        except FileExistsError:
            continue
        except OSError:
            log.error("a statement could not be stored")
            raise ApiError("no_import_folder") from None
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(folder / name)
            raise ApiError("no_import_folder") from None
        return name
    raise ApiError("internal")


def import_statement(provider: str, content_type: str, data: bytes) -> dict[str, Any]:
    """Store the file, then ask for its import. The request is only made for a file kept here."""
    name = store_statement(provider, content_type, data)
    try:
        request_id = ask("import-statement", {"provider": provider, "file": name})
    except ApiError:
        with contextlib.suppress(OSError):
            os.unlink(requests.import_dir() / name)        # nobody would ever import it
        raise
    return {"request_id": request_id}
