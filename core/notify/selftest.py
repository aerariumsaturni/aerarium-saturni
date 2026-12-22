"""The test notification of the settings page: one message to one channel, and what happened.

It does not go through the alert types: it tests the channel, whether or not an alert is routed
to it. The outcome is told by the kind of failure and nothing else. An exception's text can
quote the server, the user name or an address with its token, so it is never kept: only the
class and, where there is one, a number (the SMTP or HTTP code).
"""

from __future__ import annotations

import smtplib
import socket
import ssl
import urllib.error

from core import settings
from core.i18n import t
from core.notify.router import ChannelNotConfigured, available_channels
from core.notify.types import Message

REASONS = ("not_configured", "auth", "address", "unknown_host", "unreachable", "timeout", "tls",
           "http", "smtp", "other")


def _classify(exc: BaseException) -> tuple[str, int | None]:
    """`(reason, number)`. Order matters: several of these are subclasses of one another."""
    if isinstance(exc, ChannelNotConfigured):
        return "not_configured", None
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "auth", exc.smtp_code
    if isinstance(exc, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused)):
        return "address", getattr(exc, "smtp_code", None)
    if isinstance(exc, urllib.error.HTTPError):
        return "http", exc.code
    if isinstance(exc, ssl.SSLError):
        return "tls", None
    if isinstance(exc, socket.gaierror):
        return "unknown_host", None
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout", None
    if isinstance(exc, (ConnectionError, smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError,
                        urllib.error.URLError)):
        return "unreachable", None
    if isinstance(exc, smtplib.SMTPResponseException):
        return "smtp", exc.smtp_code
    if isinstance(exc, smtplib.SMTPException):
        return "smtp", None
    return "other", None


def explain(reason: str, number: int | None, lang: str | None = None, channel: str = "") -> str:
    """The channel's own words where it has them (`notify.test.<reason>.<channel>`)."""
    params = {"status": number if number is not None else ""}
    own = f"notify.test.{reason}.{channel}"
    text = t(own, lang, **params)
    return t(f"notify.test.{reason}", lang, **params) if text == own else text


def send_test(channel_id: str, lang: str | None = None) -> tuple[str, str, str]:
    """`(status, text, technical)`: `ok`, `failed` or `refused` (no such channel)."""
    channel = available_channels().get(channel_id)
    if channel is None:
        return "refused", t("notify.test.unknown_channel", lang), ""
    message = Message(
        type="test",
        title=t("notify.test.title", lang, app_name=settings.get("APP_NAME")),
        text=t("notify.test.message", lang))
    try:
        channel.send(message)
    except Exception as exc:  # noqa: BLE001 - whatever it is, it is the answer
        reason, number = _classify(exc)
        technical = type(exc).__name__ + (f" {number}" if number is not None else "")
        return "failed", explain(reason, number, lang, channel_id), technical
    return "ok", explain("ok", None, lang, channel_id), ""
