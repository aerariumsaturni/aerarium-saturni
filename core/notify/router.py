"""Routing of a message to the channels the user chose for its alert type."""

from __future__ import annotations

import dataclasses
import logging
from typing import Protocol

from core import settings
from core.i18n import t
from core.notify.types import Message, get_alert_type
from core.redact import redact

log = logging.getLogger(__name__)


class Channel(Protocol):
    id: str
    supports_rich: bool

    def send(self, message: Message) -> None: ...


class ChannelNotConfigured(RuntimeError):
    """A channel lacks a value it needs. The message names keys, never values."""


class DeliveryError(RuntimeError):
    """At least one channel failed; `delivered` lists those that got the message."""

    def __init__(self, delivered: list[str], failed: dict[str, str]):
        self.delivered = delivered
        self.failed = failed
        reasons = "; ".join(f"{cid}: {reason}" for cid, reason in failed.items())
        super().__init__(f"delivery failed on {', '.join(failed)} ({reasons})")


_CHANNELS: dict[str, Channel] = {}


def register_channel(channel: Channel) -> None:
    """Make a channel available by its id and register its settings (if it declares any)."""
    settings.register(*getattr(channel, "settings", ()))
    _CHANNELS[channel.id] = channel


def available_channels() -> dict[str, Channel]:
    """Registered channels by id."""
    return dict(_CHANNELS)


def _with_prefix(title: str) -> str:
    prefix = t("notify.title_prefix", app_name=settings.get("APP_NAME"))
    return title if title.startswith(prefix) else prefix + title


def notify(message: Message) -> list[str]:
    """Send `message` to every channel configured for its type; return the ids delivered.

    A disabled type sends nothing. Every channel is tried; if any fails, `DeliveryError`
    is raised afterwards with the delivered ids and the (redacted) failure reasons."""
    alert_type = get_alert_type(message.type)
    if not settings.get(alert_type.enabled_setting):
        return []
    targets = settings.get(alert_type.channels_setting) if alert_type.default_channels else []
    message = dataclasses.replace(message, title=_with_prefix(message.title))
    plain = dataclasses.replace(message, html=None)
    delivered: list[str] = []
    failed: dict[str, str] = {}
    for channel_id in targets:
        channel = _CHANNELS.get(channel_id)
        if channel is None:
            failed[channel_id] = f"unknown channel (available: {', '.join(sorted(_CHANNELS))})"
            continue
        try:
            channel.send(message if channel.supports_rich else plain)
            delivered.append(channel_id)
        except Exception as exc:  # noqa: BLE001 — one broken channel must not block the others
            failed[channel_id] = redact(f"{type(exc).__name__}: {exc}")
            log.warning("notify: channel %s failed for %s: %s",
                        channel_id, message.type, failed[channel_id])
    if failed:
        raise DeliveryError(delivered, failed)
    return delivered
