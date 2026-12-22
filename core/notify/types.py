"""Alert types and the message every channel receives."""

from __future__ import annotations

from dataclasses import dataclass

from core import settings
from core.settings import Setting


@dataclass(frozen=True)
class AlertType:
    """A kind of alert the user can switch on or off and route to channels.

    `rich` means its messages carry HTML; channels without HTML get title, text and url.
    A type without default channels is a report option, not something sent on its own."""
    id: str
    label_key: str
    default_enabled: bool
    default_channels: tuple[str, ...]
    rich: bool = False

    @property
    def enabled_setting(self) -> str:
        return f"NOTIFY_{self.id.upper()}_ENABLED"

    @property
    def channels_setting(self) -> str:
        return f"NOTIFY_{self.id.upper()}_CHANNELS"


@dataclass(frozen=True)
class Message:
    type: str
    title: str
    text: str
    html: str | None = None
    url: str | None = None


_TYPES: dict[str, AlertType] = {}


def register_alert_type(alert_type: AlertType) -> None:
    """Register a type and its `NOTIFY_<ID>_ENABLED` / `NOTIFY_<ID>_CHANNELS` settings."""
    group = f"notify:{alert_type.id}"
    settings.register(Setting(alert_type.enabled_setting, "bool",
                              "true" if alert_type.default_enabled else "false", group=group))
    if alert_type.default_channels:
        settings.register(Setting(alert_type.channels_setting, "list",
                                  ",".join(alert_type.default_channels), group=group))
    _TYPES[alert_type.id] = alert_type


def alert_types() -> list[AlertType]:
    return list(_TYPES.values())


def get_alert_type(type_id: str) -> AlertType:
    try:
        return _TYPES[type_id]
    except KeyError:
        raise KeyError(f"unknown alert type {type_id!r}") from None


for _type in (
    AlertType("source_broken", "notify.type.source_broken", True, ("email",)),
    AlertType("source_recovered", "notify.type.source_recovered", True, ("email",)),
    AlertType("consent_expiring", "notify.type.consent_expiring", True, ("email",)),
    AlertType("manual_upload_rejected", "notify.type.manual_upload_rejected", True, ("email",)),
    AlertType("monthly_report", "notify.type.monthly_report", True, ("email",), rich=True),
    AlertType("monthly_report_manual_banner", "notify.type.monthly_report_manual_banner",
              True, ()),
    AlertType("monthly_report_resend", "notify.type.monthly_report_resend", True, ("email",),
              rich=True),
):
    register_alert_type(_type)
