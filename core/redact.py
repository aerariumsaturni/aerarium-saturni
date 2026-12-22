"""Masking of sensitive values in error texts before they reach DB rows, logs or alerts."""

from __future__ import annotations

import importlib
import logging
import re

from core import settings

log = logging.getLogger(__name__)

MASK = "***"
_MIN_SECRET_LEN = 4  # shorter values would mask ordinary text

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(Authorization\s*:\s*)(?:(?:Bearer|Basic|Token)\s+)?[^\s,;\"']+",
                re.IGNORECASE), r"\1" + MASK),
    (re.compile(r"(\b(?:token|t)=)[^\s&\"',;]+", re.IGNORECASE), r"\1" + MASK),
    (re.compile(r"(\bsession_id\"?\s*[:=]\s*\"?)[^\s&\"',;]+", re.IGNORECASE), r"\1" + MASK),
    (re.compile(r"(https?://[^\s?#\"']+)\?[^\s#\"']*"), r"\1?" + MASK),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
     MASK),
    (re.compile(r"\d{16,}"), MASK),
)


_REGISTRATIONS_LOADED = False


def _load_registrations() -> None:
    """Make sure every module that registers secrets has run (channels, providers), so a
    process that redacts before using them still knows e.g. IBKR_FLEX_TOKEN is secret."""
    global _REGISTRATIONS_LOADED
    if _REGISTRATIONS_LOADED:
        return
    _REGISTRATIONS_LOADED = True
    for module, loader in (("core.notify", None), ("core.providers", "registry")):
        try:
            loaded = importlib.import_module(module)
            if loader:
                getattr(loaded, loader)()
        except Exception as exc:  # noqa: BLE001 — redaction must keep working with what it has
            log.warning("redact: could not load %s settings (%s)", module, type(exc).__name__)


def _mask_secrets(text: str) -> str:
    _load_registrations()
    for value in sorted(settings.secret_values(), key=len, reverse=True):
        if len(value) >= _MIN_SECRET_LEN:
            text = text.replace(value, MASK)
    return text


def redact(text: str | None, max_len: int = 500) -> str | None:
    """`text` with secrets, long IDs, tokens and query strings masked, cut to `max_len`."""
    if text is None:
        return None
    text = _mask_secrets(text)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    if len(text) > max_len:
        text = text[: max_len - 1] + "…"
    return text


class SecretFilter(logging.Filter):
    """Replaces the value of every secret setting in a log record with `***`."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        masked = _mask_secrets(message)
        if masked != message:
            record.msg, record.args = masked, ()
        return True


def install_secret_filter(handler: logging.Handler | None = None) -> SecretFilter:
    """Attach a `SecretFilter` to `handler`, or to every root handler; returns the filter."""
    secret_filter = SecretFilter()
    handlers = [handler] if handler is not None else logging.getLogger().handlers
    for h in handlers:
        h.addFilter(secret_filter)
    return secret_filter
