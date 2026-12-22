"""Core health checks: what is broken right now, as `Incident`s.

Each check reads the state tables (migration 014) and the data tables, never calls an
outside service, and tolerates a database without those tables. `run_checks` runs them all,
then every enabled provider's `extra_checks`. Texts go through `core.i18n.t` in
`CheckContext.lang`; every error text is redacted. Disabled providers are never checked.

Keys (stable ids the state machine tracks): `ingest:not-run`, `ingest:<provider>`,
`stale:<provider>`, `job:<job>`, `backup:stale`, `disk:full`, `upload-rejected:<provider>`.
A provider's `extra_checks` keys are `<prefix>:<provider>:<subject>` (`core.providers.owns_key`):
when its checks crash, the monitor keeps the incidents with such keys open.
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from core import providers, settings
from core.i18n import format_date, t
from core.providers import PIPELINE_STEPS, CheckContext, Fix, Incident, Provider, rerun_command
from core.redact import redact
from core.state import _aware, _date, _ph, table_exists

log = logging.getLogger(__name__)

# A run asked from the settings page (`run_ingestion.py --only`) is recorded as this job. The
# checks on the daily `ingest` never read it, and it opens no incident of its own: its result is
# shown to the person who asked, and a failed one would have no later run to close it.
PARTIAL_INGEST_JOB = "ingest-partial"

INGEST_MAX_HOURS = 26
BACKUP_MAX_HOURS = 26
# Commands that re-run a scheduled job by hand; other jobs get text without a command.
JOB_COMMANDS = {"ingest": "docker compose run --rm ingestion",
                "backup": "docker compose run --rm backup",
                "report": "docker compose run --rm report"}

_RERUN_FIX = Fix("monitor.fix.rerun_provider.title", "monitor.fix.rerun_provider.steps", {})
_PARTIAL_FIX = Fix("monitor.fix.partial.title", "monitor.fix.partial.steps", {})
_STALE_FIX = Fix("monitor.fix.stale.title", "monitor.fix.stale.steps", {})

# Where a provider's data date comes from, beyond the defaults for its `data_sources`
# (`accounts.ultimo_fetch`, `balances.as_of_date`, `transactions.date`): (table, SELECT MAX(...)).
DATA_DATE_QUERIES: dict[str, tuple[tuple[str, str], ...]] = {
    "ibkr": (("net_worth_snapshots", "SELECT MAX(snapshot_date) FROM net_worth_snapshots"),),
    "ecb": (("fx_rates", "SELECT MAX(date) FROM fx_rates"),),
    "benchmark": (("benchmark_prices", "SELECT MAX(date) FROM benchmark_prices"),),
}


# ---------------------------------------------------------------------- helpers

def _local_today(now: datetime):
    return now.astimezone(ZoneInfo(settings.get("APP_TIMEZONE"))).date()


def _fmt(day, lang: str) -> str:
    return format_date(day, lang)


def _hours_since(then: datetime, now: datetime) -> int:
    return int((now - then).total_seconds() // 3600)


def _name(provider_id: str, lang: str) -> str:
    provider = providers.registry().get(provider_id)
    return t(provider.name_key, lang) if provider else provider_id


def _label(prefix: str, ident: str, lang: str) -> str:
    """`t(<prefix>.<ident>)` when the catalog has it, else the identifier itself."""
    text = t(f"{prefix}.{ident}", lang)
    return ident if text == f"{prefix}.{ident}" else text


def render_fix(fix: Fix, lang: str, **params: str) -> str:
    """Title line and steps of a fix. `params` (provider name, `rerun_command`, …) fill the
    texts; the fix's own params win."""
    merged = {**params, **fix.params}
    return f"{t(fix.title_key, lang, **merged)}\n{t(fix.steps_key, lang, **merged)}"


def _diagnosis(provider: Provider | None, error: str, default: Fix) -> Fix:
    fix = provider.diagnose(error) if provider and error else None
    return fix or default


def _scalar(conn: Any, sql: str, params: tuple = ()) -> Any:
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None


def _last_run(conn: Any, job: str, status: str | None = None) -> tuple | None:
    """Most recent `job_runs` row of `job` (optionally only with `status`): id, started_at, status, error."""
    ph = _ph(conn)
    sql = f"SELECT id, started_at, status, error FROM job_runs WHERE job = {ph}"
    params: tuple = (job,)
    if status:
        sql += f" AND status = {ph}"
        params += (status,)
    row = conn.execute(sql + " ORDER BY started_at DESC, id DESC LIMIT 1", params).fetchone()
    return None if row is None else (row[0], _aware(row[1]), row[2], row[3])


def _incident(key: str, title: str, detail: str | None, fix: str, alert_type: str = "source_broken",
              ) -> Incident:
    return Incident(key=key, title=title, detail=redact(detail or "", 500), fix_steps=fix,
                    alert_type=alert_type)


# ------------------------------------------------------------------ the checks

def ingest_not_run(ctx: CheckContext) -> list[Incident]:
    """`ingest:not-run` — no ingest run recorded in the last 26 hours."""
    if not table_exists(ctx.conn, "job_runs"):
        return []
    last = _last_run(ctx.conn, "ingest")
    if last is not None and ctx.now - last[1] <= timedelta(hours=INGEST_MAX_HOURS):
        return []
    if last is None:
        detail = t("monitor.detail.ingest_never", ctx.lang)
    else:
        detail = t("monitor.detail.ingest_last", ctx.lang, hours=_hours_since(last[1], ctx.now),
                   limit=INGEST_MAX_HOURS)
    return [_incident("ingest:not-run", t("monitor.title.ingest_not_run", ctx.lang), detail,
                      render_fix(Fix("monitor.fix.ingest_not_run.title",
                                     "monitor.fix.ingest_not_run.steps", {}), ctx.lang))]


def provider_failures(ctx: CheckContext) -> list[Incident]:
    """`ingest:<provider>` — a step of the last ingest run whose latest real outcome is
    `failed` or `partial`. `skipped` and `disabled` rows say nothing about a provider: a rerun
    of one provider (`INGESTION_SKIP=<every other step>`, the command the fixes give) must not
    close the other providers' incidents."""
    if not (table_exists(ctx.conn, "job_runs") and table_exists(ctx.conn, "provider_runs")):
        return []
    last = _last_run(ctx.conn, "ingest")
    if last is None:
        return []
    rows = ctx.conn.execute(
        "SELECT p.provider_id, p.status, p.error FROM provider_runs p "
        "WHERE p.status IN ('failed', 'partial') "
        "AND p.id = (SELECT MAX(q.id) FROM provider_runs q "
        "JOIN job_runs jq ON jq.id = q.job_run_id AND jq.job = 'ingest' "
        "WHERE q.provider_id = p.provider_id AND q.status NOT IN ('skipped', 'disabled')) "
        f"AND p.provider_id IN (SELECT provider_id FROM provider_runs WHERE job_run_id = {_ph(ctx.conn)}) "
        "ORDER BY p.id", (last[0],)).fetchall()
    found = []
    for provider_id, status, error in rows:
        provider = providers.registry().get(provider_id)
        if provider is not None and not settings.get(provider.enabled_setting):
            continue
        error = redact(error, 500) or ""
        name = _name(provider_id, ctx.lang)
        partial = status == "partial"
        fix = _diagnosis(provider, error, _PARTIAL_FIX if partial else _RERUN_FIX)
        title_key = "monitor.title.ingest_partial" if partial else "monitor.title.ingest_failed"
        found.append(_incident(
            f"ingest:{provider_id}", t(title_key, ctx.lang, provider=name),
            error or t("monitor.detail.no_error", ctx.lang),
            render_fix(fix, ctx.lang, provider=name, rerun_command=rerun_command(provider_id))))
    return found


def data_date(conn: Any, provider: Provider):
    """Latest date of the provider's data over all its sources, or `None`."""
    queries: list[tuple[str, str, tuple]] = []
    if provider.data_sources:
        marks = ", ".join(_ph(conn) for _ in provider.data_sources)
        sources = tuple(provider.data_sources)
        queries += [
            ("accounts", f"SELECT MAX(ultimo_fetch) FROM accounts WHERE source IN ({marks})", sources),
            ("balances", "SELECT MAX(b.as_of_date) FROM balances b JOIN accounts a "
                         f"ON a.id = b.account_id WHERE a.source IN ({marks})", sources),
            ("transactions", "SELECT MAX(x.date) FROM transactions x JOIN accounts a "
                             f"ON a.id = x.account_id WHERE a.source IN ({marks})", sources),
        ]
    queries += [(table, sql, ()) for table, sql in DATA_DATE_QUERIES.get(provider.id, ())]
    dates = [_date(_scalar(conn, sql, params)) for table, sql, params in queries
             if table_exists(conn, table)]
    dates = [d for d in dates if d is not None]
    return max(dates) if dates else None


def _last_provider_error(conn: Any, provider_id: str) -> str:
    if not table_exists(conn, "provider_runs"):
        return ""
    row = conn.execute(
        "SELECT p.status, p.error FROM provider_runs p "
        "JOIN job_runs j ON j.id = p.job_run_id AND j.job = 'ingest' "
        f"WHERE p.provider_id = {_ph(conn)} "
        "AND p.status != 'disabled' AND p.status != 'skipped' ORDER BY p.id DESC LIMIT 1",
        (provider_id,)).fetchone()
    return redact(row[1], 500) or "" if row and row[0] in ("failed", "partial") else ""


def stale_providers(ctx: CheckContext) -> list[Incident]:
    """`stale:<provider>` — an enabled automatic provider with no data newer than its freshness limit."""
    found = []
    today = _local_today(ctx.now)
    for provider in providers.enabled():
        limit = providers.effective_freshness_days(provider)
        if limit is None or provider.kind != "automatic" or provider.idle():
            continue
        latest = data_date(ctx.conn, provider)
        age = None if latest is None else (today - latest).days
        if age is not None and age <= limit:
            continue
        name = t(provider.name_key, ctx.lang)
        if latest is None:
            detail = t("monitor.detail.no_data", ctx.lang)
        else:
            detail = t("monitor.detail.stale", ctx.lang, date=_fmt(latest, ctx.lang), days=age, limit=limit)
        fix = _diagnosis(provider, _last_provider_error(ctx.conn, provider.id), _STALE_FIX)
        found.append(_incident(f"stale:{provider.id}", t("monitor.title.stale", ctx.lang, provider=name),
                               detail, render_fix(fix, ctx.lang, provider=name,
                                                  rerun_command=rerun_command(provider.id))))
    return found


def failed_jobs(ctx: CheckContext) -> list[Incident]:
    """`job:<job>` — the last run of a scheduled job failed. The ingest is covered by
    `provider_failures` unless it failed without any provider row."""
    if not table_exists(ctx.conn, "job_runs"):
        return []
    found = []
    for (job,) in ctx.conn.execute("SELECT DISTINCT job FROM job_runs ORDER BY job").fetchall():
        if job == PARTIAL_INGEST_JOB:
            continue
        last = _last_run(ctx.conn, job)
        if last is None or last[2] != "failed":
            continue
        if job == "ingest" and table_exists(ctx.conn, "provider_runs"):
            blamed = _scalar(ctx.conn, "SELECT COUNT(*) FROM provider_runs WHERE job_run_id = "
                             f"{_ph(ctx.conn)} AND status IN ('failed', 'partial')", (last[0],))
            if blamed:
                continue
        label = _label("monitor.job", job, ctx.lang)
        command = JOB_COMMANDS.get(job)
        steps = "monitor.fix.job_failed.steps" if command else "monitor.fix.job_failed.steps_no_command"
        fix = Fix("monitor.fix.job_failed.title", steps, {"command": command or ""})
        found.append(_incident(f"job:{job}", t("monitor.title.job_failed", ctx.lang, job=label),
                               redact(last[3], 500) or t("monitor.detail.no_error", ctx.lang),
                               render_fix(fix, ctx.lang, job=label)))
    return found


def backup_stale(ctx: CheckContext) -> list[Incident]:
    """`backup:stale` — no successful backup in the last 26 hours."""
    if not table_exists(ctx.conn, "job_runs"):
        return []
    last = _last_run(ctx.conn, "backup", "ok")
    if last is not None and ctx.now - last[1] <= timedelta(hours=BACKUP_MAX_HOURS):
        return []
    detail = (t("monitor.detail.backup_never", ctx.lang) if last is None else
              t("monitor.detail.backup_last", ctx.lang, hours=_hours_since(last[1], ctx.now),
                limit=BACKUP_MAX_HOURS))
    return [_incident("backup:stale", t("monitor.title.backup_stale", ctx.lang), detail,
                      render_fix(Fix("monitor.fix.backup_stale.title", "monitor.fix.backup_stale.steps",
                                     {"command": JOB_COMMANDS["backup"]}), ctx.lang))]


def disk_full(ctx: CheckContext) -> list[Incident]:
    """`disk:full` — `MONITOR_DISK_PATH` is above `MONITOR_DISK_ALERT_PERCENT`. A path that
    doesn't exist (not mounted in this container) skips the check."""
    path = settings.get("MONITOR_DISK_PATH")
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        log.info("disk check skipped: %s is not available in this container", path)
        return []
    percent = int(usage.used * 100 / usage.total) if usage.total else 0
    if percent <= settings.get("MONITOR_DISK_ALERT_PERCENT"):
        return []
    free_gb = usage.free / 1024 ** 3
    return [_incident("disk:full", t("monitor.title.disk_full", ctx.lang),
                      t("monitor.detail.disk_full", ctx.lang, percent=percent,
                        limit=settings.get("MONITOR_DISK_ALERT_PERCENT"), free=f"{free_gb:.1f}"),
                      render_fix(Fix("monitor.fix.disk_full.title", "monitor.fix.disk_full.steps", {}),
                                 ctx.lang))]


def rejected_uploads(ctx: CheckContext) -> list[Incident]:
    """`upload-rejected:<provider>` — a manual provider's latest upload was rejected."""
    if not table_exists(ctx.conn, "manual_uploads"):
        return []
    found = []
    for (provider_id,) in ctx.conn.execute(
            "SELECT DISTINCT provider_id FROM manual_uploads ORDER BY provider_id").fetchall():
        provider = providers.registry().get(provider_id)
        if provider is None or not settings.get(provider.enabled_setting):
            continue
        row = ctx.conn.execute(
            f"SELECT status, message FROM manual_uploads WHERE provider_id = {_ph(ctx.conn)} "
            f"ORDER BY received_at DESC, id DESC LIMIT 1", (provider_id,)).fetchone()
        if row[0] != "rejected":
            continue
        name = t(provider.name_key, ctx.lang)
        found.append(_incident(
            f"upload-rejected:{provider_id}", t("monitor.title.upload_rejected", ctx.lang, provider=name),
            redact(row[1], 500) or t("monitor.detail.no_error", ctx.lang),
            render_fix(Fix("monitor.fix.upload_rejected.title", "monitor.fix.upload_rejected.steps", {}),
                       ctx.lang, provider=name), alert_type="manual_upload_rejected"))
    return found


CORE_CHECKS = (ingest_not_run, provider_failures, stale_providers, failed_jobs, backup_stale,
               disk_full, rejected_uploads)


def _clean(incident: Incident) -> Incident:
    """Last line of defence: nothing a provider's check returns leaves unredacted."""
    return Incident(key=incident.key, title=redact(incident.title, 300) or "",
                    detail=redact(incident.detail, 1000) or "",
                    fix_steps=redact(incident.fix_steps, 4000) or "", alert_type=incident.alert_type)


@dataclass(frozen=True)
class CheckResult:
    """`incidents` present now; `crashed`: ids of the providers whose `extra_checks` failed, so
    their incidents are unknown this cycle (not absent)."""
    incidents: list[Incident]
    crashed: tuple[str, ...] = ()


def collect_checks(ctx: CheckContext) -> CheckResult:
    """Core checks in order, then each enabled provider's `extra_checks`. A provider check
    that crashes is logged and skipped: one buggy provider must not blind the monitor, and it
    is reported in `crashed`. Checks only read, so the rollback after a crash discards nothing;
    it clears the transaction a failed query aborts on Postgres, which would fail the rest of
    the cycle."""
    incidents: list[Incident] = []
    crashed: list[str] = []
    for check in CORE_CHECKS:
        incidents.extend(check(ctx))
    for provider in providers.enabled():
        try:
            found = provider.extra_checks(ctx)
        except Exception:
            log.exception("extra checks of provider %s failed", provider.id)
            ctx.conn.rollback()
            crashed.append(provider.id)
            continue
        for incident in found:
            if not providers.owns_key(provider.id, incident.key):
                log.warning("extra check of provider %s returned the key %r: keys must be "
                            "<prefix>:%s:<subject>, or its incidents close when the check crashes",
                            provider.id, incident.key, provider.id)
        incidents.extend(found)
    return CheckResult([_clean(i) for i in incidents], tuple(crashed))


def run_checks(ctx: CheckContext) -> list[Incident]:
    """The incidents of `collect_checks`, without the crashed providers."""
    return collect_checks(ctx).incidents
