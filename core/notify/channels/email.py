"""Email channel (SMTP, outgoing only).

Settings `NOTIFY_EMAIL_*`; each falls back to its old `REPORT_SMTP_*` / `REPORT_EMAIL_*`
name when unset (deprecated alias, one warning per key and process).
Login happens only when both user and password are set (local test servers have none).
"""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

from core import overrides
from core.notify.router import ChannelNotConfigured, register_channel
from core.notify.types import Message
from core.settings import Setting

log = logging.getLogger(__name__)

GROUP = "notify:email"
TIMEOUT_SECONDS = 30
DEFAULT_PORT = 587

# new key -> deprecated alias
LEGACY_KEYS: dict[str, str] = {
    "NOTIFY_EMAIL_SMTP_HOST": "REPORT_SMTP_HOST",
    "NOTIFY_EMAIL_SMTP_PORT": "REPORT_SMTP_PORT",
    "NOTIFY_EMAIL_SMTP_USER": "REPORT_SMTP_USER",
    "NOTIFY_EMAIL_SMTP_PASSWORD": "REPORT_SMTP_PASSWORD",
    "NOTIFY_EMAIL_SMTP_STARTTLS": "REPORT_SMTP_STARTTLS",
    "NOTIFY_EMAIL_FROM": "REPORT_EMAIL_FROM",
    "NOTIFY_EMAIL_TO": "REPORT_EMAIL_TO",
}

_TRUE = ("1", "true", "yes", "si", "on")
_FALSE = ("0", "false", "no", "off")
_WARNED: set[str] = set()


class EmailConfigError(ChannelNotConfigured):
    """Missing or invalid email settings (the message names the key, never a value)."""


def _lookup(key: str) -> tuple[str | None, str]:
    """(raw value, key it came from): the new key, else its deprecated alias."""
    value = os.environ.get(key, "")
    if value.strip():
        return value, key
    if overrides.is_removed(key):   # removed on the page: the alias must not bring it back
        return None, key
    legacy = LEGACY_KEYS[key]
    value = os.environ.get(legacy, "")
    if value.strip():
        if legacy not in _WARNED:
            _WARNED.add(legacy)
            log.warning("%s is deprecated: rename it to %s in .env", legacy, key)
        return value, legacy
    return None, key


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    user: str | None
    password: str | None
    starttls: bool
    sender: str
    recipient: str

    @classmethod
    def from_settings(cls) -> "SmtpConfig":
        required = ("NOTIFY_EMAIL_SMTP_HOST", "NOTIFY_EMAIL_FROM", "NOTIFY_EMAIL_TO")
        missing = [f"{k} (or {LEGACY_KEYS[k]})" for k in required if _lookup(k)[0] is None]
        if missing:
            raise EmailConfigError("email channel not configured, missing in .env: "
                                   + ", ".join(missing))
        raw_port, port_key = _lookup("NOTIFY_EMAIL_SMTP_PORT")
        try:
            port = int(raw_port.strip()) if raw_port else DEFAULT_PORT
        except ValueError:
            raise EmailConfigError(f"{port_key} must be a number") from None
        raw_tls, tls_key = _lookup("NOTIFY_EMAIL_SMTP_STARTTLS")
        starttls = True
        if raw_tls is not None:
            lowered = raw_tls.strip().lower()
            if lowered not in _TRUE + _FALSE:
                raise EmailConfigError(f"{tls_key} must be true or false")
            starttls = lowered in _TRUE
        user = _lookup("NOTIFY_EMAIL_SMTP_USER")[0]
        return cls(
            host=_lookup("NOTIFY_EMAIL_SMTP_HOST")[0].strip(),
            port=port,
            user=user.strip() if user else None,
            password=_lookup("NOTIFY_EMAIL_SMTP_PASSWORD")[0],
            starttls=starttls,
            sender=_lookup("NOTIFY_EMAIL_FROM")[0].strip(),
            recipient=_lookup("NOTIFY_EMAIL_TO")[0].strip(),
        )


def deliver(msg: EmailMessage, config: SmtpConfig) -> None:
    """The only place that talks to the SMTP server. Errors propagate."""
    with smtplib.SMTP(config.host, config.port, timeout=TIMEOUT_SECONDS) as smtp:
        if config.starttls:
            smtp.starttls(context=ssl.create_default_context())
        if config.user and config.password:
            smtp.login(config.user, config.password)
        smtp.send_message(msg)


class EmailChannel:
    id = "email"
    supports_rich = True
    settings = (
        Setting("NOTIFY_EMAIL_SMTP_HOST", "str", None, group=GROUP),
        Setting("NOTIFY_EMAIL_SMTP_PORT", "int", str(DEFAULT_PORT), group=GROUP, minimum=1,
                maximum=65535),
        Setting("NOTIFY_EMAIL_SMTP_USER", "str", None, group=GROUP),
        Setting("NOTIFY_EMAIL_SMTP_PASSWORD", "str", None, secret=True, group=GROUP),
        Setting("NOTIFY_EMAIL_SMTP_STARTTLS", "bool", "true", group=GROUP),
        Setting("NOTIFY_EMAIL_FROM", "email", None, group=GROUP),
        Setting("NOTIFY_EMAIL_TO", "email", None, group=GROUP),
        # Deprecated aliases: read as a fallback, never set from the settings page. The password
        # is registered so that redaction knows its value.
        Setting("REPORT_SMTP_HOST", "str", None, group=GROUP, env_only=True),
        Setting("REPORT_SMTP_PORT", "str", None, group=GROUP, env_only=True),
        Setting("REPORT_SMTP_USER", "str", None, group=GROUP, env_only=True),
        Setting("REPORT_SMTP_PASSWORD", "str", None, secret=True, group=GROUP, env_only=True),
        Setting("REPORT_SMTP_STARTTLS", "str", None, group=GROUP, env_only=True),
        Setting("REPORT_EMAIL_FROM", "str", None, group=GROUP, env_only=True),
        Setting("REPORT_EMAIL_TO", "str", None, group=GROUP, env_only=True),
    )

    def send(self, message: Message) -> None:
        config = SmtpConfig.from_settings()
        msg = EmailMessage()
        msg["Subject"] = message.title
        msg["From"] = config.sender
        msg["To"] = config.recipient
        msg.set_content(message.text + (f"\n\n{message.url}\n" if message.url else ""))
        if message.html:
            msg.add_alternative(message.html, subtype="html")
        deliver(msg, config)


register_channel(EmailChannel())
