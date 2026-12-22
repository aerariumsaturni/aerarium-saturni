"""What the Schedule, Backup and Status pages read: the jobs and their next run, the dumps on
disk, the checkup. Nothing here changes anything."""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from control import language
from control.connectors import database, now
from core import overrides, settings
from core.i18n import t
from core.state import _aware, _ph, table_exists
from scheduler.cron import CronError, parse
from scheduler.jobs import JOBS, schedule_of

BACKUP_DIR = "/backups"
LISTED = 200
# `<database>-<UTC date>-<time>.dump`, `.dump.gpg` once encrypted (jobs/backup.sh).
_DUMP = re.compile(r"(?P<db>[A-Za-z0-9_]{1,63})-(?P<day>\d{8})-(?P<time>\d{6})\.dump(?P<gpg>\.gpg)?")


def _zone() -> ZoneInfo:
    try:
        return ZoneInfo(settings.get("APP_TIMEZONE"))
    except ValueError:
        return ZoneInfo("UTC")


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value else None


# ----------------------------------------------------------------------------------- schedule

def _last_runs() -> dict[str, dict[str, Any]] | None:
    """The scheduler's own record, by job. None when the database cannot be read."""
    try:
        with database() as conn:
            if not table_exists(conn, "scheduler_state"):
                return {}
            rows = conn.execute("SELECT job, last_started_at, last_finished_at, last_status "
                                "FROM scheduler_state").fetchall()
    except Exception:  # noqa: BLE001 - the page still shows the schedule
        return None
    return {job: {"started": _aware(started), "finished": _aware(finished), "status": status}
            for job, started, finished, status in rows}


def list_schedule() -> dict[str, Any]:
    overrides.load_registry()
    overrides.apply()
    lang, zone, moment = language(), _zone(), now()
    last = _last_runs()
    jobs = []
    for job in JOBS.values():
        expression = schedule_of(job)
        upcoming, invalid = None, False
        if expression:
            try:
                upcoming = parse(expression).next(moment.astimezone(zone))
            except CronError:
                invalid = True
        ran = (last or {}).get(job.name) or {}
        if not ran.get("status"):       # only the time the scheduler first saw the job: no run
            ran = {}
        jobs.append({
            "id": job.name, "setting": job.setting, "label": t(f"control.job.{job.name}", lang),
            "help": t(f"control.job.{job.name}.help", lang),
            "cron": expression or "", "enabled": bool(expression) and not invalid,
            "invalid": invalid, "default": job.default, "source": overrides.source(job.setting),
            "next_run": _iso(upcoming),
            "last_run": _iso(ran.get("started")), "last_status": ran.get("status"),
            # a run that was never recorded and a database that could not be read differ
            "last_known": last is not None})
    return {"timezone": str(zone), "jobs": jobs}


# ------------------------------------------------------------------------------------ backups

def _dump_dir() -> Path:
    return Path(os.environ.get("BACKUP_DIR") or BACKUP_DIR)


def _last_backup() -> dict[str, Any] | None:
    """The newest run of the backup job. The script fails when its restore test fails, so an
    `ok` run is one whose dump was restored and compared."""
    try:
        with database() as conn:
            row = conn.execute("SELECT started_at, finished_at, status FROM job_runs "
                               f"WHERE job = {_ph(conn)} ORDER BY started_at DESC LIMIT 1",
                               ("backup",)).fetchone()
    except Exception:  # noqa: BLE001
        return None
    if row is None:
        return None
    return {"at": _iso(_aware(row[0])), "status": row[2]}


def list_backups() -> dict[str, Any]:
    overrides.load_registry()
    overrides.apply()
    found = []
    try:
        entries = list(os.scandir(_dump_dir()))
    except OSError:
        entries = []
    for entry in entries:
        match = _DUMP.fullmatch(entry.name)
        if not match or not entry.is_file(follow_symlinks=False):
            continue
        info = entry.stat(follow_symlinks=False)
        made = datetime.strptime(match["day"] + match["time"], "%Y%m%d%H%M%S").replace(
            tzinfo=timezone.utc)
        found.append({"name": entry.name, "database": match["db"], "size": info.st_size,
                      "at": made.isoformat(), "encrypted": bool(match["gpg"])})
    found.sort(key=lambda d: (d["at"], d["name"]), reverse=True)
    newest = [d["encrypted"] for d in found if d["at"] == found[0]["at"]]
    return {"dumps": found[:LISTED], "total": len(found),
            "retention_days": settings.get("BACKUP_RETENTION_DAYS"),
            # what the newest copies are, not what the setting asks for; None: no copy yet
            "encrypted": all(newest) if newest else None,
            "last_run": _last_backup()}
