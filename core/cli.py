"""One entry point for every user-facing provider command.

    docker compose run --rm cli <provider_id> <module> [args…]
    docker compose run --rm cli <built-in> [args…]      (migrate, doctor, reset-password)

runs `connectors.<provider_id>.<module>`, but only for modules the provider lists in
`Provider.cli_modules`. The same command works from PowerShell, zsh and bash, because
nothing runs on the host: the `cli` Compose service (jobs image) does the work.
"""

from __future__ import annotations

import importlib
import inspect
import sys
from typing import Callable, Sequence

from core import overrides, providers

USAGE_ERROR = 2


def _migrate(args: list[str]) -> int:
    from core import migrate

    return migrate.main(args)


def _doctor(args: list[str]) -> int:
    from core import doctor

    return doctor.main(args)


def _reset_password(args: list[str]) -> int:
    """Forget the password of the settings page. The running service follows the file: it ends
    the open sessions and prints a new setup code to its log."""
    from control import auth, language
    from core.i18n import t

    if args:
        print("Usage: docker compose run --rm cli reset-password", file=sys.stderr)
        return USAGE_ERROR
    try:
        removed = auth.remove_admin()
    except OSError as exc:
        print(t("control.reset.failed", language(), error=type(exc).__name__), file=sys.stderr)
        return 1
    print(t("control.reset.done" if removed else "control.reset.none", language()))
    return 0


# Built-in commands, matched before provider ids: a provider can never be named like one.
BUILTINS: dict[str, Callable[[list[str]], int]] = {
    "migrate": _migrate, "doctor": _doctor, "reset-password": _reset_password}
# Names no provider may use.
RESERVED = frozenset({"migrate", "doctor", "reset-password"})


def allowed() -> list[str]:
    """Every `<provider> <module>` pair a provider allows, sorted."""
    return sorted(f"{p.id} {module}" for p in providers.registry().values()
                  for module in p.cli_modules)


def _usage(reason: str) -> int:
    print(reason, file=sys.stderr)
    print("Usage: docker compose run --rm cli <provider> <module> [args…]", file=sys.stderr)
    print("Built-in commands:", ", ".join(BUILTINS), file=sys.stderr)
    print("Available commands:", file=sys.stderr)
    for pair in allowed():
        print(f"  {pair}", file=sys.stderr)
    return USAGE_ERROR


def _exit_code(code: object) -> int:
    if code is None:
        return 0
    return code if isinstance(code, int) else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    overrides.apply()   # the values saved from the settings page, for every command
    if args and args[0] in BUILTINS:
        return _exit_code(BUILTINS[args[0]](args[1:]))
    if len(args) < 2 or args[0] in ("-h", "--help"):
        return _usage("Missing provider or module.")
    provider_id, module_name, rest = args[0], args[1], args[2:]
    try:
        provider = providers.get_provider(provider_id)
    except KeyError:
        return _usage(f"Unknown provider: {provider_id}")
    if module_name not in provider.cli_modules:
        return _usage(f"{provider_id} has no command {module_name!r}.")

    module = importlib.import_module(f"connectors.{provider_id}.{module_name}")
    entry = module.main
    try:
        if inspect.signature(entry).parameters:
            result = entry(rest)
        else:  # older modules read sys.argv themselves
            sys.argv = [f"{provider_id}.{module_name}", *rest]
            result = entry()
    except SystemExit as exit_request:
        return _exit_code(exit_request.code)
    return _exit_code(result)


if __name__ == "__main__":
    sys.exit(main())
