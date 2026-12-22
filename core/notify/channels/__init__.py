"""Built-in notification channels: every module in this package registers one at import.

A new channel is one new module here calling `register_channel(...)`; nothing else changes."""

import importlib
import pkgutil

for _module in pkgutil.iter_modules(__path__):
    importlib.import_module(f"{__name__}.{_module.name}")
