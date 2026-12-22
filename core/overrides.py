"""The settings file: values changed from the settings page, laid over the environment.

`config/settings.json` holds only the keys changed from the page:

    {"version": 1, "values": {KEY: "value" | null}, "changed_at": {KEY: "ISO time"}}

`null` means "removed": the key reads as empty, so neither the `.env` value nor an older alias of
it (`REPORT_SMTP_PASSWORD`) comes back. Precedence: page, then `.env`, then the code default.
`.env` is never written.

`apply()` puts the file's values into `os.environ`, after remembering what was there, so that
removing a key from the file restores the `.env` value. It is safe to call often: it does
nothing while the file's identity, size and time are unchanged. Because `load_dotenv()` does
not override variables already present, a value applied here (even an empty one) is never
replaced by a later read of `.env`.

A file that cannot be read is logged once and ignored by `apply()` (the processes keep
working from `.env`); `save()` refuses to overwrite it.

The file is looked for in `CONFIG_DIR` (environment, default `config`). A missing folder or file
is normal: an install that never opens the page has none.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator, Literal

from core import filelock, settings

log = logging.getLogger(__name__)

CONFIG_DIR = Path(os.environ.get("CONFIG_DIR") or "config")
FILE = "settings.json"
VERSION = 1
LOCK_FILE = "settings.lock"
LOCK_TIMEOUT_SECONDS = 10.0
# Keys the API reads: the control service writes a second file with only these, so the API
# container mounts that folder and never sees the other values.
API_KEYS = ("DISPLAY_CCY_DEFAULT", "DISPLAY_CCY_ALLOWED", "ALPIAN_UPLOAD_TOKEN", "TOPUP_OWNER_NAMES",
            "COPERTURA_BANCARIA_PIENA_DA", "APP_LANGUAGE", "APP_TIMEZONE", "DASHBOARD_LOGIN_REQUIRED")
API_SUBDIR = "api"
# Modules that register settings when imported, best effort (an image may lack some).
_REGISTRY_MODULES = ("core.notify", "ai.llm")


class OverridesError(ValueError):
    """The file exists but cannot be read, a value is refused, or the file cannot be written.
    The message names keys, never values."""


class UnreadableError(OverridesError):
    """The file exists but the system refused to read it (permissions, I/O). Unlike a corrupt
    file this can be fixed from outside, so `apply()` does not remember it."""


class ApiCopyError(OverridesError):
    """The values were saved, but the smaller copy the API reads was not written."""


# What `apply()` did: the file seen last, the value each touched key had before, and the keys
# currently set from the file (value `None` = removed).
_seen: object = None
_originals: dict[str, str | None] = {}
_applied: dict[str, str | None] = {}
_warned: set[tuple[str, str]] = set()
_warned_unreadable: set[object] = set()
_adopted = False
# One thread at a time in apply(), save() and source(): the control service is concurrent.
_guard = threading.RLock()
# Hand-over to child processes: which keys are overlaid and what each had before.
HANDOVER_VAR = "AERARIUM_OVERLAY"


def _folder(folder: Path | None) -> Path:
    return Path(folder) if folder is not None else CONFIG_DIR


def load_registry() -> None:
    """Make sure every module that registers settings has been imported."""
    for name in _REGISTRY_MODULES:
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - this image does not ship it
            log.debug("settings module %s not loaded: %s", name, type(exc).__name__)
    try:
        from core import providers
        providers.registry()
    except Exception as exc:  # noqa: BLE001
        log.debug("providers not loaded: %s", type(exc).__name__)


def _writable(key: str) -> bool:
    definition = settings.definition(key)
    return definition is not None and not definition.env_only


# --------------------------------------------------------------------------------- reading

def _read(path: Path) -> dict:
    """The parsed file, `{}` structure when absent. Raises `OverridesError` when unreadable."""
    try:
        raw = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return {"values": {}, "changed_at": {}}
    except OSError as exc:
        raise UnreadableError(f"{FILE} cannot be read ({type(exc).__name__})") from None
    try:
        data = json.loads(raw)
    except ValueError:
        raise OverridesError(f"{FILE} is not valid JSON") from None
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise OverridesError(f"{FILE} is not a version {VERSION} settings file")
    values, stamps = data.get("values", {}), data.get("changed_at", {})
    if (not isinstance(values, dict) or not isinstance(stamps, dict)
            or not all(isinstance(k, str) and (v is None or isinstance(v, str))
                       for k, v in values.items())
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in stamps.items())):
        raise OverridesError(f"{FILE} has malformed values")
    return {"values": values, "changed_at": stamps}


def load(folder: Path | None = None) -> dict[str, str | None]:
    """The stored values (`None` = removed); `{}` when the file is absent."""
    return dict(_read(_folder(folder) / FILE)["values"])


def changed_at(key: str, folder: Path | None = None) -> datetime | None:
    """When the page last changed `key`, or None (also when the file cannot be read)."""
    try:
        stamp = _read(_folder(folder) / FILE)["changed_at"].get(key)
        moment = datetime.fromisoformat(stamp) if stamp else None
    except (OverridesError, ValueError):
        return None
    if moment is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


# --------------------------------------------------------------------------------- applying

def _identity(path: Path) -> object:
    try:
        st = path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return "absent"
    except OSError as exc:
        return ("unreadable", type(exc).__name__)
    return (str(path), st.st_ino, st.st_mtime_ns, st.st_size)


def _wanted(values: dict[str, str | None]) -> dict[str, str | None]:
    """The values to apply: registered, not env-only, and valid. Others are skipped, once."""
    load_registry()
    wanted: dict[str, str | None] = {}
    for key, value in values.items():
        if not _writable(key):
            problem = "is not a setting the page can change"
        else:
            problem = None
            if value is not None:
                try:
                    settings.validate(key, value)
                except ValueError as exc:
                    problem = f"has an invalid value ({exc})"
        if problem:
            if (key, problem) not in _warned:
                _warned.add((key, problem))
                log.warning("%s: %s %s, ignored", FILE, key, problem)
            continue
        wanted[key] = value
    return wanted


def _adopt_parent() -> None:
    """First call in a process started by `child_environment()`: take over what the parent had
    overlaid (which keys, and the value each had before), so this process can restore them when
    the file no longer holds them. The hand-over variable is removed from the environment."""
    global _adopted
    if _adopted:
        return
    _adopted = True
    raw = os.environ.pop(HANDOVER_VAR, None)
    if not raw:
        return
    try:
        data = json.loads(raw)
        originals = {k: v for k, v in data["originals"].items()
                     if isinstance(k, str) and (v is None or isinstance(v, str))}
        removed = {k for k in data.get("removed", []) if isinstance(k, str)}
    except (ValueError, KeyError, AttributeError, TypeError):
        return
    for key, original in originals.items():
        if key in os.environ and key not in _originals:
            _originals[key] = original
            _applied[key] = None if key in removed else os.environ[key]


def child_environment() -> dict[str, str]:
    """The environment for a child process: this one, plus (when something is overlaid) which
    keys the page set and what each had before, so that the child's own `apply()` restores them
    correctly after a reset. The originals travel only in the child's environment, never in a
    file. A child that does not call `apply()` simply inherits the overlaid values."""
    with _guard:
        _adopt_parent()
        env = dict(os.environ)
        env.pop(HANDOVER_VAR, None)
        if _applied:
            env[HANDOVER_VAR] = json.dumps({
                "originals": {k: _originals.get(k) for k in _applied},
                "removed": [k for k, v in _applied.items() if v is None]})
        return env


def apply(folder: Path | None = None) -> bool:
    """Lay the file's values over `os.environ`; True if the environment changed.

    Idempotent, and cheap while the file is unchanged. A file that cannot be read is logged
    once and leaves the environment as it is."""
    with _guard:
        return _apply(folder)


def _apply(folder: Path | None) -> bool:
    global _seen
    _adopt_parent()
    path = _folder(folder) / FILE
    identity = _identity(path)
    if identity == _seen:
        return False
    if isinstance(identity, tuple) and identity[0] == "unreadable":
        # Not remembered: once the permissions are fixed the next call reads the file.
        if identity not in _warned_unreadable:
            _warned_unreadable.add(identity)
            log.error("%s cannot be read (%s): settings from the page are not applied, "
                      "the environment is used as is", FILE, identity[1])
        return False
    try:
        wanted = _wanted(_read(path)["values"])
        error = ""
        _warned_unreadable.clear()
    except UnreadableError as exc:
        if str(exc) not in _warned_unreadable:
            _warned_unreadable.add(str(exc))
            log.error("%s: settings from the page are not applied, the environment is used as is",
                      exc)
        return False          # not remembered: a permission fix is picked up by the next call
    except OverridesError as exc:
        wanted, error = None, str(exc)
    except Exception as exc:  # noqa: BLE001 - a settings bug must not stop a process or a request
        wanted, error = None, f"{FILE} could not be applied ({type(exc).__name__})"
    _seen = identity
    if wanted is None:
        log.error("%s: settings from the page are not applied, the environment is used as is", error)
        return False

    changed = False
    for key in [k for k in _applied if k not in wanted]:   # no longer in the file: restore
        original = _originals.pop(key, None)
        before = os.environ.get(key)
        if original is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = original
        changed |= before != original
        del _applied[key]
    for key, value in wanted.items():
        if key not in _originals:
            _originals[key] = os.environ.get(key)
        text = "" if value is None else value
        changed |= os.environ.get(key) != text
        os.environ[key] = text
        _applied[key] = value
    return changed


def reset_state() -> None:
    """Undo `apply()` and forget the file (used by tests and when the folder changes)."""
    global _seen, _adopted
    with _guard:
        for key, original in _originals.items():
            if original is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = original
        _originals.clear()
        _applied.clear()
        _warned.clear()
        _warned_unreadable.clear()
        _seen = None
        _adopted = False


def is_removed(key: str) -> bool:
    """True when the page removed `key`: its empty value is deliberate, not "unset"."""
    with _guard:
        _adopt_parent()
        return key in _applied and _applied[key] is None


def without_page(key: str) -> str | None:
    """What the variable holds, or would hold without the page's value: the `.env` one."""
    with _guard:
        _adopt_parent()
        return _originals.get(key) if key in _applied else os.environ.get(key)


def source(key: str) -> Literal["page", "env", "default"]:
    """Where the value in effect comes from. For a setting where empty is a choice (a schedule),
    an empty variable that is present is `.env`'s doing, not the default."""
    with _guard:
        _adopt_parent()
        if key in _applied:
            return "page"
        value = os.environ.get(key)
        if value is not None:
            definition = settings.definition(key)
            if value.strip() or (definition is not None and definition.allow_empty):
                return "env"
        return "default"


# --------------------------------------------------------------------------------- writing

@contextlib.contextmanager
def _locked(folder: Path) -> Iterator[None]:
    """Exclusive lock against a second writer."""
    lock = filelock.exclusive(folder / LOCK_FILE, LOCK_TIMEOUT_SECONDS)
    try:
        lock.__enter__()
    except TimeoutError:
        raise OverridesError("another save is in progress, try again") from None
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def write_atomic(path: Path, data: dict) -> None:
    """Temporary file in the same folder, then `os.replace`: readers see the old file or the
    new one, never half of it. Mode 600 where the system has modes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(name, 0o600)
        except OSError:
            pass
        os.replace(name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(name)
        raise


def _document(values: dict[str, str | None], stamps: dict[str, str]) -> dict:
    """`stamps` of reset keys stay: the scheduler must know a schedule changed when the page's
    value was dropped (the `.env` value it falls back to may be an hour already past)."""
    return {"version": VERSION, "values": values, "changed_at": dict(stamps)}


def save(changes: dict[str, str | None], reset: Iterable[str] = (),
         folder: Path | None = None, confirm: Callable[[], None] | None = None) -> None:
    """Store `changes` (`None` = remove the key, hiding its `.env` value) and drop the keys in
    `reset` (so `.env` applies again). All or nothing; raises `OverridesError` for an unknown or
    env-only key, a value that fails its type or check, an unreadable file or a failed write.

    `confirm` runs once the lock is held, just before the write: raising there stops the save.
    Also rewrites `<folder>/api/settings.json` with only `API_KEYS`."""
    with _guard:
        _save(changes, reset, folder, confirm)


def _save(changes: dict[str, str | None], reset: Iterable[str], folder: Path | None,
          confirm: Callable[[], None] | None) -> None:
    base = _folder(folder)
    load_registry()
    reset = list(reset)
    for key in [*changes, *reset]:
        if not _writable(key):
            raise OverridesError(f"{key} is not a setting the page can change")
    for key, value in changes.items():
        if value is None:
            continue
        if not isinstance(value, str):
            raise OverridesError(f"{key} must be text")
        try:
            settings.validate(key, value)
        except ValueError as exc:
            raise OverridesError(str(exc)) from None
    try:
        with _locked(base):
            current = _read(base / FILE)
            values, stamps = dict(current["values"]), dict(current["changed_at"])
            now = datetime.now(timezone.utc).isoformat()
            for key, value in changes.items():
                value = value.strip() if isinstance(value, str) else value
                if key not in values or values[key] != value:
                    stamps[key] = now
                values[key] = value
            for key in reset:
                if key in values:         # a reset changes what the key reads: stamp it
                    stamps[key] = now
                values.pop(key, None)
            if confirm is not None:
                confirm()
            write_atomic(base / FILE, _document(values, stamps))
            only_api = {k: v for k, v in values.items() if k in API_KEYS}
            try:
                write_atomic(base / API_SUBDIR / FILE,
                              _document(only_api, {k: v for k, v in stamps.items()
                                                   if k in API_KEYS}))
            except OSError as exc:
                raise ApiCopyError(
                    f"saved, but the copy for the API could not be written "
                    f"({type(exc).__name__}); save again to repair it") from None
    except OSError as exc:
        raise OverridesError(f"{FILE} cannot be written ({type(exc).__name__})") from None
