"""Notifications: alert types, channels and the router that connects them.

Importing this package registers the alert types and the built-in channels
(every module in `core/notify/channels/`)."""

import importlib

from core.notify.router import (Channel, DeliveryError, available_channels, notify,
                                register_channel)
from core.notify.types import AlertType, Message, alert_types, get_alert_type, register_alert_type

importlib.import_module("core.notify.channels")  # registers email, webhook, ...

__all__ = ["AlertType", "Channel", "DeliveryError", "Message", "alert_types",
           "available_channels", "get_alert_type", "notify", "register_alert_type",
           "register_channel"]
