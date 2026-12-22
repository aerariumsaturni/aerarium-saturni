"""The scheduler.

    python -m scheduler --loop            # the Compose service: wake every minute, run what is due
    python -m scheduler --list            # each job: schedule, next run, last run
    python -m scheduler --run JOB         # run one job now
    python -m scheduler --dry-run         # show what would run now; write nothing

Exit codes: `--run` returns the job's exit code, 2 for an unknown job, 3 when the database is
unreachable, 4 when another job is already running."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable

from core import overrides, settings
from core.i18n import t
from core.redact import install_secret_filter
from scheduler.cron import CronError, parse
from scheduler.jobs import JOBS, schedule_of
from scheduler.loop import Busy, Scheduler, read_state, spawn_subprocess, _timezone

EXIT_UNKNOWN_JOB = 2
EXIT_DB = 3
EXIT_BUSY = 4


def _on_sigterm(signum, frame) -> None:
    raise SystemExit(128 + signal.SIGTERM)


def install_sigterm() -> None:
    """`docker compose stop` sends SIGTERM: turn it into an exception so a running job is
    killed and its state written, exactly as for Ctrl-C."""
    try:
        signal.signal(signal.SIGTERM, _on_sigterm)
    except ValueError:  # not the main thread
        pass


def _connect() -> Any:
    import psycopg

    from core.db import pg_conninfo

    return psycopg.connect(**pg_conninfo())


def _fmt(when: datetime | None, tz) -> str:
    return when.astimezone(tz).strftime("%Y-%m-%d %H:%M") if when else "-"


def _list(sched: Scheduler) -> int:
    tz = _timezone()
    now = sched.clock().astimezone(tz)
    states: dict[str, dict] = {}
    conn = sched._open()
    if conn is not None:
        try:
            states = read_state(conn)
        except Exception:  # noqa: BLE001 — a list without last runs is still useful
            conn = None
        finally:
            if conn is not None:
                sched._close(conn)
    if conn is None:
        print(t("scheduler.list.no_database"))
    print(t("scheduler.list.header"))
    for name, job in JOBS.items():
        expr = schedule_of(job)
        if expr is None:
            print(f"{name:<12} {t('scheduler.list.disabled')}")
            continue
        try:
            nxt = _fmt(parse(expr).next(now), tz)
        except CronError:
            print(f"{name:<12} {expr:<16} {t('scheduler.list.invalid')}")
            continue
        state = states.get(name) or {}
        last = _fmt(state["started"], tz) if state.get("status") else t("scheduler.list.never")
        print(f"{name:<12} {expr:<16} {nxt:<17} {last:<17} {state.get('status') or '-'}")
    print(t("scheduler.list.timezone", tz=settings.get("APP_TIMEZONE")))
    return 0


def _dry_run(sched: Scheduler) -> int:
    conn = sched._open()
    if conn is None:
        return EXIT_DB
    try:
        now = sched.clock()
        owed = sched.due_jobs(conn, now, seed=False)
        for job in owed:
            print(t("scheduler.dry.would_run", job=job.name, command=" ".join(job.argv(now))))
        if not owed:
            print(t("scheduler.dry.nothing"))
    finally:
        sched._close(conn)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scheduler",
                                     description="Run the scheduled jobs.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--loop", action="store_true",
                      help="wake every minute and run the jobs that are due, forever")
    mode.add_argument("--list", action="store_true",
                      help="print each job with its schedule, next run and last run")
    mode.add_argument("--run", metavar="JOB", help="run one job now")
    mode.add_argument("--dry-run", action="store_true",
                      help="print the jobs that would run now; write and run nothing")
    return parser


def main(argv: list[str] | None = None, *, connect: Callable[[], Any] = _connect,
         clock: Callable[[], datetime] | None = None, spawn=spawn_subprocess,
         sleep: Callable[[float], None] = time.sleep, close_connection: bool = True) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    install_secret_filter()
    overrides.apply()       # --list and --dry-run show the page's schedules, not only .env's
    if args.loop or args.run:
        install_sigterm()
    sched = Scheduler(connect, clock, spawn, sleep, close_connection=close_connection)
    if args.loop:
        return sched.loop()
    if args.list:
        return _list(sched)
    if args.dry_run:
        return _dry_run(sched)
    if args.run not in JOBS:
        print(t("scheduler.run.unknown", job=args.run, known=", ".join(JOBS)), file=sys.stderr)
        return EXIT_UNKNOWN_JOB
    try:
        code = sched.run_job(args.run)
    except Busy:
        print(t("scheduler.run.busy", job=args.run), file=sys.stderr)
        return EXIT_BUSY
    if code is None:
        print(t("scheduler.run.no_database"), file=sys.stderr)
        return EXIT_DB
    return code


if __name__ == "__main__":
    sys.exit(main())
