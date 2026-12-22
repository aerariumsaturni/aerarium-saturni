"""Modules that register settings at import time.

`test_every_registered_key_is_in_env_example` imports each of them, so every key
they register must be documented in `.env.example`. Each task that adds a module
registering settings appends it here.
"""

MODULES: tuple[str, ...] = (
    "core.settings",
    "core.providers",
    "core.notify",
    "ai.llm",
)
