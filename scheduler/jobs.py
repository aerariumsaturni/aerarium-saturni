"""The scheduled jobs: name, schedule setting and the command each one runs.

The commands run inside the worker image (workdir `/app`, `run_ingestion.py` at `/app`, the
repo's `jobs/` directory at `/app/jobs`; the backup goes through `jobs.run_backup`, which applies
the settings file before it starts the shell script). Every job records its own `job_runs` row, which is
what the monitor reads; the scheduler keeps `scheduler_state` only as its own guard."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

from core import settings


@dataclass(frozen=True)
class Job:
    name: str
    setting: str   # the setting that holds the cron expression
    default: str   # its default, in APP_TIMEZONE
    argv: Callable[[datetime], list[str]]  # the command, given the (aware) start time


def _cash_gate(now: datetime) -> list[str]:
    today = now.astimezone(ZoneInfo(settings.get("APP_TIMEZONE"))).date()
    return ["python", "-m", "analytics.check_gate_cassa",
            "--start", f"{today.year - 1}-12-31", "--end", today.isoformat()]


def _static(*argv: str) -> Callable[[datetime], list[str]]:
    return lambda now: list(argv)


JOBS: dict[str, Job] = {job.name: job for job in (
    Job("ingest", "SCHEDULE_INGEST", "0 7 * * *", _static("python", "-u", "run_ingestion.py")),
    Job("backup", "SCHEDULE_BACKUP", "30 7 * * *", _static("python", "-m", "jobs.run_backup")),
    Job("gate-paypal", "SCHEDULE_GATE_PAYPAL", "45 7 * * *",
        _static("python", "-m", "analytics.check_gate_paypal")),
    Job("gate-cassa", "SCHEDULE_GATE_CASH", "0 9 * * 1", _cash_gate),
    Job("gate-valuta", "SCHEDULE_GATE_FX", "15 9 * * 1",
        _static("python", "-m", "analytics.check_gate_valuta")),
    Job("report", "SCHEDULE_REPORT", "0 8 1 * *", _static("python", "-m", "report.run")),
)}


def schedule_of(job: Job) -> str | None:
    """The job's cron expression: the setting when it is set, the default when it is not set at
    all. A variable that is set but empty disables the job (`None`)."""
    value = os.environ.get(job.setting)
    if value is None:
        return job.default
    return value.strip() or None
