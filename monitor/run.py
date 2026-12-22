"""The monitor: one cycle of checks, incident bookkeeping, alerts and report resend.

    python -m monitor.run [--once | --loop] [--dry-run]

A cycle:
1. `collect_checks` → the incidents present now (read-only);
2. `update_incidents` (hysteresis; the incidents of a provider whose checks crashed stay open),
   committed at the end of this step;
3. what is pending announcement → `build_alerts` → `notify` per alert; an alert is marked
   notified as soon as at least one channel received it (a channel that failed is logged);
   an alert no channel received stays pending and the cycle exits with code 4;
4. resend of the monthly report when the manual sources it flagged have arrived (a failed
   resend is tried again after `RESEND_RETRY_HOURS`, not at every cycle);
5. heartbeat.

`--dry-run` prints the alerts and writes nothing. `--loop` repeats the cycle every
`MONITOR_INTERVAL_MINUTES`; a crashing cycle is logged and the loop goes on.

Exit codes: 0 ok, 1 the cycle crashed, 3 database unreachable, 4 an alert reached no channel
(or the report resend failed).
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from core import overrides, settings
from core.notify import DeliveryError, get_alert_type, notify
from core.providers import CheckContext
from core.redact import install_secret_filter, redact
from core.state import (_aware, _is_sqlite, _ph, last_monitor_run, last_report,
                        manual_sources_status, table_exists, updated_report_exists)
from monitor.checks import collect_checks
from monitor.incidents import mark_notified, pending_notifications, update_incidents
from monitor.messages import build_alerts

log = logging.getLogger("monitor.run")

EXIT_CRASHED = 1
EXIT_DB = 3
EXIT_NOT_DELIVERED = 4

# A resend whose report job failed (e.g. every channel down) waits this long before the next
# attempt: each attempt rebuilds the whole report (and its AI comment, when one is configured).
RESEND_RETRY_HOURS = 6


def _resend(month: str) -> int:
    """Run the report job for `month` in its "updated" version; returns its exit code."""
    from report.run import main as report_main  # lazy: it pulls in the whole report stack

    return report_main(["--mese", month, "--updated"])


def _stamp(conn: Any, when: datetime) -> Any:
    return when.isoformat() if _is_sqlite(conn) else when


def _deliver(conn: Any, alerts: list, now: datetime, notify_fn: Callable) -> bool:
    """Send every alert; mark notified what at least one channel received.
    Returns False when some alert reached no channel (it stays pending)."""
    all_delivered = True
    for alert in alerts:
        try:
            notify_fn(alert.message)
        except DeliveryError as exc:
            if not exc.delivered:
                log.error("alert %r reached no channel, retrying next cycle: %s",
                          alert.message.type, redact(str(exc)))
                all_delivered = False
                continue
            log.warning("alert %r not delivered on %s (delivered on %s)", alert.message.type,
                        ", ".join(exc.failed), ", ".join(exc.delivered))
        except Exception as exc:  # noqa: BLE001 — a broken channel must not stop the cycle
            log.error("alert %r could not be sent, retrying next cycle: %s",
                      alert.message.type, redact(f"{type(exc).__name__}: {exc}"))
            all_delivered = False
            continue
        # Delivered, or `notify` returned [] (type disabled / no channel configured by the
        # user): either way there is nothing to retry.
        mark_notified(conn, alert.opened_keys, alert.closed_ids, now)
    return all_delivered


def _report_failed_recently(conn: Any, now: datetime) -> bool:
    """The last run of the `report` job (recorded by `report.run`) failed less than
    `RESEND_RETRY_HOURS` ago."""
    if not table_exists(conn, "job_runs"):
        return False
    row = conn.execute("SELECT started_at, status FROM job_runs WHERE job = 'report' "
                       "ORDER BY started_at DESC, id DESC LIMIT 1").fetchone()
    return (row is not None and row[1] == "failed"
            and now - _aware(row[0]) < timedelta(hours=RESEND_RETRY_HOURS))


def resend_if_due(conn: Any, now: datetime, resend_fn: Callable[[str], int]) -> str | None:
    """Resend the latest monthly report as "updated" when it is due; returns the month resent.

    Due when: the last report is a `normal` one that flagged manual sources, it is for the
    latest month reported, no `updated` report exists for it, every flagged source is now
    complete (an accepted upload after the month end) and the resend alert type is enabled.
    After a failed attempt, the next one waits `RESEND_RETRY_HOURS`."""
    report = last_report(conn)
    if report is None or report["version"] != "normal" or not report["manual_incomplete"]:
        return None
    month = report["month"]
    if conn.execute("SELECT MAX(month) FROM reports_sent").fetchone()[0] != month:
        return None
    if not settings.get(get_alert_type("monthly_report_resend").enabled_setting):
        return None
    if updated_report_exists(conn, month):
        return None
    status = {s["provider_id"]: s for s in manual_sources_status(conn, month) or []}
    if not all(status.get(pid, {}).get("complete") for pid in report["manual_incomplete"]):
        return None
    if _report_failed_recently(conn, now):
        log.info("resend of the %s report waits: the last report run failed less than %s hours ago",
                 month, RESEND_RETRY_HOURS)
        return None
    code = resend_fn(month)
    if code != 0:
        log.error("resend of the %s report failed (exit code %s), retrying in %s hours",
                  month, code, RESEND_RETRY_HOURS)
        return None
    log.info("resent the %s report: %s now complete", month, ", ".join(report["manual_incomplete"]))
    return month


def _heartbeat(conn: Any, now: datetime) -> None:
    ph = _ph(conn)
    conn.execute(
        f"INSERT INTO monitor_heartbeat (id, last_run_at) VALUES (1, {ph}) "
        "ON CONFLICT (id) DO UPDATE SET last_run_at = EXCLUDED.last_run_at", (_stamp(conn, now),))
    conn.commit()


def cycle(conn: Any, now: datetime, *, notify_fn: Callable = notify,
          resend_fn: Callable[[str], int] = _resend, dry_run: bool = False) -> int:
    """One monitor cycle; returns the exit code (0, or 4 when something reached no channel)."""
    lang = settings.get("APP_LANGUAGE")
    first_run = last_monitor_run(conn) is None  # before the heartbeat is written
    found = collect_checks(CheckContext(conn=conn, now=now, lang=lang))
    update_incidents(conn, found.incidents, now, frozen_providers=found.crashed)
    alerts = build_alerts(pending_notifications(conn), first_run, lang)
    if dry_run:
        for alert in alerts:
            message = alert.message
            print(f"[{message.type}] {message.title}\n{message.text}\n")
        if not alerts:
            print("No alert to send.")
        conn.rollback()
        return 0
    conn.commit()
    code = 0 if _deliver(conn, alerts, now, notify_fn) else EXIT_NOT_DELIVERED
    resend_codes: list[int] = []

    def tracked_resend(month: str) -> int:
        resend_codes.append(resend_fn(month))
        return resend_codes[-1]

    try:
        resend_if_due(conn, now, tracked_resend)
        if any(resend_codes):
            code = code or EXIT_NOT_DELIVERED
    except Exception as exc:  # noqa: BLE001 — a failing resend must not stop the heartbeat
        log.error("resend check failed: %s", redact(f"{type(exc).__name__}: {exc}"))
        conn.rollback()
        code = code or EXIT_NOT_DELIVERED
    _heartbeat(conn, now)
    return code


def _connect() -> Any:
    import psycopg

    from core.db import pg_conninfo

    return psycopg.connect(**pg_conninfo())


def _run_once(connect: Callable[[], Any], dry_run: bool) -> int:
    overrides.apply()   # values saved from the page since the last cycle count in this one
    try:
        conn = connect()
    except Exception as exc:  # noqa: BLE001
        log.error("database unreachable: %s", redact(f"{type(exc).__name__}: {exc}"))
        return EXIT_DB
    try:
        return cycle(conn, datetime.now(timezone.utc), dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001
        log.error("cycle crashed: %s", redact(f"{type(exc).__name__}: {exc}"), exc_info=True)
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001 — the connection may be gone
            pass
        return EXIT_CRASHED
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m monitor.run", description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="run one cycle and exit (default)")
    mode.add_argument("--loop", action="store_true",
                      help="run a cycle every MONITOR_INTERVAL_MINUTES, forever")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the alerts, write nothing and send nothing")
    return parser


def main(argv: list[str] | None = None, *, connect: Callable[[], Any] = _connect,
         sleep: Callable[[float], None] = time.sleep) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    install_secret_filter()
    if not args.loop:
        return _run_once(connect, args.dry_run)
    overrides.apply()
    log.info("monitor started, one cycle every %s minutes", settings.get("MONITOR_INTERVAL_MINUTES"))
    try:
        while True:
            _run_once(connect, args.dry_run)
            # Read after the cycle, which applied the file: a changed interval is used at once.
            sleep(settings.get("MONITOR_INTERVAL_MINUTES") * 60)
    except KeyboardInterrupt:
        log.info("monitor stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
