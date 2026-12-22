"""`docker compose run --rm cli doctor`: one command that checks a setup.

Prints one PASS/WARN/FAIL line per check with a fix underneath, and exits 1 if any check fails.
A human or an AI agent following AGENTS.md reads the output and fixes what it names.

No line contains a secret value, nor any part of one: messages name keys, counts and file
names, never values; exception text is never printed, only the exception class name.
"""

from __future__ import annotations

import shutil
import sys
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core import i18n, migrate, overrides, providers, settings, state
from core.i18n import t

Status = Literal["pass", "warn", "fail"]

SCHEDULER_STALE_AFTER = timedelta(minutes=3)
HEARTBEAT_JOB = "__scheduler__"
CONTROL_HEALTH_URL = "http://control:8200/health"
_TRUE = {"1", "true", "yes", "on"}
_LABEL = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}


@dataclass(frozen=True)
class Check:
    id: str
    status: Status
    message: str
    fix: str = ""


class _Ctx:
    """Environment lookups (env mapping first, then the registered default) and translation."""

    def __init__(self, env: Mapping[str, str], now: datetime):
        self.env = env
        self.now = now
        lang = (env.get("APP_LANGUAGE") or "").strip() or "en"
        self.lang = lang if lang in i18n.available_languages() else "en"

    def get(self, key: str) -> str | None:
        value = (self.env.get(key) or "").strip()
        if value:
            return value
        registered = next((s for s in settings.all_settings() if s.key == key), None)
        return registered.default if registered else None

    def flag(self, key: str) -> bool:
        return (self.get(key) or "").lower() in _TRUE

    def t(self, key: str, **params: Any) -> str:
        return t(key, lang=self.lang, **params)


def _error_text(ctx: _Ctx, exc: Exception) -> str:
    """The only way an exception reaches the output: its class name and a fixed hint.
    Driver messages can echo a connection string, a password or an encoded form of it,
    so their text is never printed."""
    return f"{type(exc).__name__} ({ctx.t('doctor.error_hint')})"


def _check(ctx: _Ctx, id_: str, status: Status, **params: Any) -> Check:
    """Check whose texts live under `doctor.<id>.<status>` and `doctor.<id>.fix`."""
    key = f"doctor.{id_}"
    fix = ctx.t(f"{key}.fix", **params) if status != "pass" else ""
    return Check(id_, status, ctx.t(f"{key}.{status}", **params), fix)


# --- configuration -------------------------------------------------------------------------

def _check_required_keys(ctx: _Ctx) -> Check:
    problems = []
    if not ctx.get("POSTGRES_PASSWORD"):
        problems.append("POSTGRES_PASSWORD")
    language = (ctx.env.get("APP_LANGUAGE") or "").strip()
    if language and language not in i18n.available_languages():
        problems.append("APP_LANGUAGE")
    try:
        ZoneInfo(ctx.get("APP_TIMEZONE") or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        problems.append("APP_TIMEZONE")
    if problems:
        return _check(ctx, "config.required", "fail", keys=", ".join(problems),
                      languages=", ".join(i18n.available_languages()))
    return _check(ctx, "config.required", "pass")


def _check_config_file(ctx: _Ctx) -> Check:
    try:
        overrides.load()
    except overrides.OverridesError:
        return _check(ctx, "config.file", "fail")
    return _check(ctx, "config.file", "pass")


def _check_values(ctx: _Ctx) -> Check:
    """Every registered setting that has a value passes its own check. Only `.env` can hold a bad
    one: the settings page refuses it. Names only. The language and the time zone are already in
    `config.required`."""
    bad = []
    for setting in settings.all_settings():
        value = (ctx.env.get(setting.key) or "").strip()
        if not value or setting.key in ("APP_LANGUAGE", "APP_TIMEZONE"):
            continue
        try:
            settings.validate(setting.key, value)
        except Exception:  # noqa: BLE001 - whatever the check raises, the value is not usable
            bad.append(setting)
    if not bad:
        return _check(ctx, "config.values", "pass")
    # The jobs do not check the form of an address, so an unusual one may still work.
    status = "warn" if all(s.type in ("url", "email") for s in bad) else "fail"
    return _check(ctx, "config.values", status, keys=", ".join(s.key for s in bad))


# --- database ------------------------------------------------------------------------------

def _check_database(ctx: _Ctx, conn_factory: Callable[[], Any]) -> tuple[Check, Any]:
    try:
        conn = conn_factory()
        conn.execute("SELECT 1").fetchone()
    except Exception as exc:  # noqa: BLE001 — any failure is the finding
        return _check(ctx, "db.reachable", "fail", error=_error_text(ctx, exc)), None
    return _check(ctx, "db.reachable", "pass"), conn


def _check_migrations(ctx: _Ctx, conn: Any) -> Check:
    try:
        todo = migrate.pending(conn)
    except migrate.MigrationError:
        return _check(ctx, "db.migrations", "fail", count="?", files="schema_migrations")
    except Exception as exc:  # noqa: BLE001
        return _check(ctx, "db.migrations", "fail", count="?", files=_error_text(ctx, exc))
    if todo:
        return _check(ctx, "db.migrations", "fail", count=len(todo), files=", ".join(todo[:5]))
    return _check(ctx, "db.migrations", "pass")


# --- providers and alerts ------------------------------------------------------------------

def _enabled_providers(ctx: _Ctx) -> list[providers.Provider]:
    return sorted((p for p in providers.registry().values() if ctx.flag(p.enabled_setting)),
                  key=lambda p: (p.ingest_order, p.id))


def _check_provider_enabled(ctx: _Ctx) -> Check:
    others = [p.id for p in _enabled_providers(ctx) if p.id != "ecb"]
    if others:
        return _check(ctx, "providers.enabled", "pass", providers=", ".join(others))
    return _check(ctx, "providers.enabled", "warn")


def _check_provider_settings(ctx: _Ctx) -> list[Check]:
    """A provider setting without a default is required once the provider is switched on,
    unless it declares `required=False` (then a gap is a warning)."""
    checks = []
    for provider in _enabled_providers(ctx):
        needed = [s for s in provider.settings if s.default is None]
        if not needed:
            continue
        missing = [s.key for s in needed if s.required and not ctx.get(s.key)]
        optional = [s.key for s in needed if not s.required and not ctx.get(s.key)]
        id_ = f"provider.{provider.id}.settings"
        keys = ", ".join(missing or optional)
        params = {"provider": provider.id, "keys": keys, "enable": provider.enabled_setting}
        if missing:
            checks.append(Check(id_, "fail", ctx.t("doctor.provider_settings.fail", **params),
                                ctx.t("doctor.provider_settings.fix", **params)))
        elif optional:
            checks.append(Check(id_, "warn", ctx.t("doctor.provider_settings.warn", **params),
                                ctx.t("doctor.provider_settings.warn_fix", **params)))
        else:
            checks.append(Check(id_, "pass", ctx.t("doctor.provider_settings.pass", **params)))
    return checks


def _channel_configured(ctx: _Ctx, channel_id: str) -> bool:
    if channel_id == "email":
        from core.notify.channels.email import LEGACY_KEYS
        from core import overrides
        return all(ctx.get(k) or (not overrides.is_removed(k)
                                  and (ctx.env.get(LEGACY_KEYS[k]) or "").strip())
                   for k in ("NOTIFY_EMAIL_SMTP_HOST", "NOTIFY_EMAIL_FROM", "NOTIFY_EMAIL_TO"))
    if channel_id == "webhook":
        return bool(ctx.get("NOTIFY_WEBHOOK_URL"))
    return True  # a channel this check does not know configures itself


def _check_notifications(ctx: _Ctx) -> Check:
    from core import notify

    alert = notify.get_alert_type("source_broken")
    if not ctx.flag(alert.enabled_setting):
        return _check(ctx, "notify.source_broken", "warn", reason=ctx.t("doctor.notify.off"),
                      enable=alert.enabled_setting)
    raw = ctx.get(alert.channels_setting) or ""
    wanted = [c.strip() for c in raw.split(",") if c.strip()]
    known = notify.available_channels()
    ready = [c for c in wanted if c in known and _channel_configured(ctx, c)]
    if ready:
        return _check(ctx, "notify.source_broken", "pass", channels=", ".join(ready))
    reason = ctx.t("doctor.notify.no_channel") if not wanted else ctx.t(
        "doctor.notify.unconfigured", channels=", ".join(wanted))
    return _check(ctx, "notify.source_broken", "warn", reason=reason,
                  enable=alert.channels_setting)


# --- heartbeats ----------------------------------------------------------------------------

def _scheduler_rows(conn: Any) -> list[tuple[str, Any, str | None]]:
    rows = conn.execute("SELECT job, last_started_at, last_status FROM scheduler_state").fetchall()
    return [(r[0], state._aware(r[1]), r[2]) for r in rows]


def _check_scheduler(ctx: _Ctx, conn: Any) -> Check:
    if not state.table_exists(conn, "scheduler_state"):
        return _check(ctx, "scheduler.heartbeat", "fail", detail=ctx.t("doctor.heartbeat.never"))
    rows = _scheduler_rows(conn)
    beat = next((started for job, started, _ in rows if job == HEARTBEAT_JOB), None)
    if beat is not None and ctx.now - beat <= SCHEDULER_STALE_AFTER:
        return _check(ctx, "scheduler.heartbeat", "pass")
    # While a job runs the scheduler does not tick; a job inside its timeout counts as alive.
    minutes = int(ctx.get("SCHEDULER_JOB_TIMEOUT_MINUTES") or 120)
    for job, started, status in rows:
        if job != HEARTBEAT_JOB and status == "running" and started is not None \
                and ctx.now - started <= timedelta(minutes=minutes):
            return _check(ctx, "scheduler.heartbeat", "pass")
    detail = ctx.t("doctor.heartbeat.never") if beat is None else ctx.t(
        "doctor.heartbeat.stale", minutes=int((ctx.now - beat).total_seconds() // 60))
    return _check(ctx, "scheduler.heartbeat", "fail", detail=detail)


def _check_monitor(ctx: _Ctx, conn: Any) -> Check:
    interval = int(ctx.get("MONITOR_INTERVAL_MINUTES") or 15)
    last = state.last_monitor_run(conn)
    if last is not None and ctx.now - last <= timedelta(minutes=3 * interval):
        return _check(ctx, "monitor.heartbeat", "pass")
    detail = ctx.t("doctor.heartbeat.never") if last is None else ctx.t(
        "doctor.heartbeat.stale", minutes=int((ctx.now - last).total_seconds() // 60))
    return _check(ctx, "monitor.heartbeat", "warn", detail=detail)


# --- settings page -------------------------------------------------------------------------

def _control_answers() -> bool:
    """Whether the `control` service answers on the Compose network."""
    # No proxy: the address is a name inside Compose. The host header is the one of a local
    # browser, which the service accepts.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(CONTROL_HEALTH_URL, headers={"X-Forwarded-Host": "localhost"})
    try:
        with opener.open(request, timeout=3) as response:
            return response.status == 200
    except Exception:  # noqa: BLE001 - any failure is the finding
        return False


def _check_control(ctx: _Ctx) -> list[Check]:
    """Never a failure for a service that is off: the jobs do not need it."""
    from control.auth import read_admin

    reachable = _check(ctx, "control.reachable", "pass" if _control_answers() else "warn")
    state = read_admin().state
    if state == "unreadable":
        password = Check("control.password", "fail", ctx.t("doctor.control.password.fail"),
                         ctx.t("doctor.control.password.reset"))
    else:
        password = _check(ctx, "control.password", "pass" if state == "set" else "warn")
    return [reachable, password]


# --- AI ------------------------------------------------------------------------------------

def _check_ai(ctx: _Ctx) -> Check:
    provider = (ctx.env.get("AI_LLM_PROVIDER") or ctx.env.get("REPORT_LLM_PROVIDER")
                or "none").strip().lower() or "none"
    if provider in ("none", "mock"):
        return _check(ctx, "ai.provider", "pass", provider=provider)
    if provider == "claude":
        binary = (ctx.env.get("AI_CLAUDE_BIN") or ctx.env.get("REPORT_CLAUDE_BIN")
                  or "claude").strip()
        if shutil.which(binary):
            return _check(ctx, "ai.provider", "pass", provider=provider)
        return _check(ctx, "ai.provider", "fail", problem=ctx.t("doctor.ai.no_cli"))
    if provider == "anthropic-api":
        if (ctx.env.get("ANTHROPIC_API_KEY") or "").strip():
            return _check(ctx, "ai.provider", "pass", provider=provider)
        return _check(ctx, "ai.provider", "fail", problem=ctx.t("doctor.ai.no_key"))
    if provider == "ollama":
        return _check(ctx, "ai.provider", "fail", problem=ctx.t("doctor.ai.ollama"))
    return _check(ctx, "ai.provider", "fail", problem=ctx.t("doctor.ai.unknown"))


# --- run and render ------------------------------------------------------------------------

def run(conn_factory: Callable[[], Any], env: Mapping[str, str],
        now: datetime | None = None) -> list[Check]:
    """Every check, in the order they are printed. Never raises for a bad setup."""
    import ai.llm  # noqa: F401 — registers ANTHROPIC_API_KEY, so its value counts as a secret
    from core import notify  # noqa: F401 — registers the alert types and channels

    overrides.load_registry()
    ctx = _Ctx(env, now or datetime.now(timezone.utc))
    checks = [_check_required_keys(ctx), _check_config_file(ctx), _check_values(ctx)]
    db_check, conn = _check_database(ctx, conn_factory)
    checks.append(db_check)
    if conn is not None:
        checks.append(_check_migrations(ctx, conn))
    else:
        checks.append(_check_skipped(ctx, "db.migrations"))
    checks.append(_check_provider_enabled(ctx))
    checks.extend(_check_provider_settings(ctx))
    checks.append(_check_notifications(ctx))
    for id_, check in (("scheduler.heartbeat", _check_scheduler),
                       ("monitor.heartbeat", _check_monitor)):
        if conn is None:
            checks.append(_check_skipped(ctx, id_))
            continue
        try:
            checks.append(check(ctx, conn))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check(ctx, id_, "warn" if id_.startswith("monitor") else "fail",
                                 detail=_error_text(ctx, exc)))
    checks.extend(_check_control(ctx))
    checks.append(_check_ai(ctx))
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return checks


def _check_skipped(ctx: _Ctx, id_: str) -> Check:
    return Check(id_, "warn", ctx.t("doctor.skipped"), ctx.t("doctor.skipped.fix"))


def render(checks: Sequence[Check]) -> str:
    lines = []
    for c in checks:
        lines.append(f"[{_LABEL[c.status]}] {c.id}: {c.message}")
        if c.fix:
            lines.append(f"       fix: {c.fix}")
    return "\n".join(lines)


def main(args: list[str] | None = None, *, conn_factory: Callable[[], Any] | None = None,
         env: Mapping[str, str] | None = None, now: datetime | None = None) -> int:
    import os

    if env is None:
        overrides.apply()
    environment = os.environ if env is None else env
    moment = now or datetime.now(timezone.utc)
    checks = run(conn_factory or migrate.connect, environment, now=moment)
    print(render(checks))
    failed = sum(c.status == "fail" for c in checks)
    warned = sum(c.status == "warn" for c in checks)
    lang = _Ctx(environment, moment)
    print(lang.t("doctor.summary", failed=failed, warned=warned, total=len(checks)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
