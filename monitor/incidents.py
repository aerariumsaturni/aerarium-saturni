"""Incident state machine with hysteresis, and the notification bookkeeping.

`update_incidents` turns the incidents found by one monitor cycle into rows of `incidents`:
new key → open row; present again → refreshed; absent → one more miss, closed at
`misses_to_close` clean cycles in a row (so a flapping source opens and closes nothing).
The open incidents of a provider whose checks crashed (`frozen_providers`) are carried over as
still present: neither a miss nor a close.
It never sets `notified_*`: `pending_notifications` lists what still has to be announced,
and `mark_notified` records what a channel received. A failed delivery therefore retries on
the next cycle, and a delivered one is never repeated.

Transactions: `update_incidents` leaves its transaction open (the cycle commits it, or rolls
it back for `--dry-run`); `mark_notified` commits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable

from core.providers import Incident, owns_key
from core.state import _aware, _is_sqlite, _ph

DEFAULT_MISSES_TO_CLOSE = 2


@dataclass
class Transition:
    """What changed (or is waiting to be announced).

    `opened`: incidents that are open; `opened_at` maps their key to when they opened.
    `closed`: dicts with `id`, `key`, `title`, `alert_type`, `opened_at`, `closed_at`."""
    opened: list[Incident] = field(default_factory=list)
    closed: list[dict] = field(default_factory=list)
    opened_at: dict[str, datetime] = field(default_factory=dict)


def _ts(conn: Any, when: datetime) -> Any:
    return when.isoformat() if _is_sqlite(conn) else when


def update_incidents(conn: Any, present: list[Incident], now: datetime,
                     misses_to_close: int = DEFAULT_MISSES_TO_CLOSE,
                     frozen_providers: Iterable[str] = ()) -> Transition:
    """Apply one cycle's findings. Returns the incidents opened and closed by this cycle.
    An open incident whose key belongs to one of `frozen_providers` (`owns_key`) and is not in
    `present` is carried over: its misses go back to 0 and nothing else changes."""
    frozen = tuple(frozen_providers)
    ph = _ph(conn)
    stamp = _ts(conn, now)
    by_key = {incident.key: incident for incident in present}  # one per key (the last wins)
    transition = Transition()
    try:
        open_rows = {row[1]: (row[0], row[2]) for row in conn.execute(
            "SELECT id, key, misses FROM incidents WHERE closed_at IS NULL").fetchall()}
        for key, incident in by_key.items():
            if key in open_rows:
                conn.execute(
                    f"UPDATE incidents SET title = {ph}, detail = {ph}, fix_steps = {ph}, "
                    f"alert_type = {ph}, last_seen_at = {ph}, misses = 0 WHERE id = {ph}",
                    (incident.title, incident.detail, incident.fix_steps, incident.alert_type,
                     stamp, open_rows[key][0]))
                continue
            conn.execute(
                "INSERT INTO incidents (key, title, detail, fix_steps, alert_type, opened_at, "
                f"last_seen_at, misses) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, 0)",
                (key, incident.title, incident.detail, incident.fix_steps, incident.alert_type,
                 stamp, stamp))
            transition.opened.append(incident)
            transition.opened_at[key] = now
        for key, (row_id, misses) in open_rows.items():
            if key in by_key:
                continue
            if any(owns_key(provider_id, key) for provider_id in frozen):
                conn.execute(f"UPDATE incidents SET misses = 0 WHERE id = {ph}", (row_id,))
                continue
            if misses + 1 < misses_to_close:
                conn.execute(f"UPDATE incidents SET misses = {ph} WHERE id = {ph}", (misses + 1, row_id))
                continue
            conn.execute(f"UPDATE incidents SET misses = {ph}, closed_at = {ph} WHERE id = {ph}",
                         (misses + 1, stamp, row_id))
            transition.closed.append(_closed_row(conn, row_id))
    except Exception:
        conn.rollback()
        raise
    return transition


def _closed_row(conn: Any, row_id: int) -> dict:
    row = conn.execute("SELECT id, key, title, alert_type, opened_at, closed_at FROM incidents "
                       f"WHERE id = {_ph(conn)}", (row_id,)).fetchone()
    return {"id": row[0], "key": row[1], "title": row[2], "alert_type": row[3],
            "opened_at": _aware(row[4]), "closed_at": _aware(row[5])}


def pending_notifications(conn: Any) -> Transition:
    """Open incidents not yet announced, and closed ones whose recovery was not yet announced.
    An incident that closed before its opening was ever delivered stays silent: a recovery
    for something nobody was told about would only confuse."""
    transition = Transition()
    for key, title, detail, fix_steps, alert_type, opened_at in conn.execute(
            "SELECT key, title, detail, fix_steps, alert_type, opened_at FROM incidents "
            "WHERE closed_at IS NULL AND notified_open_at IS NULL ORDER BY id").fetchall():
        transition.opened.append(Incident(key, title, detail or "", fix_steps or "", alert_type))
        transition.opened_at[key] = _aware(opened_at)
    transition.closed = [
        {"id": r[0], "key": r[1], "title": r[2], "alert_type": r[3],
         "opened_at": _aware(r[4]), "closed_at": _aware(r[5])}
        for r in conn.execute(
            "SELECT id, key, title, alert_type, opened_at, closed_at FROM incidents "
            "WHERE closed_at IS NOT NULL AND notified_close_at IS NULL "
            "AND notified_open_at IS NOT NULL ORDER BY id").fetchall()]
    return transition


def mark_notified(conn: Any, opened_keys: list[str], closed_ids: list[int], now: datetime) -> None:
    """Record that a channel received the opening of the open incidents `opened_keys` and the
    recovery of the closed incidents `closed_ids`. Commits."""
    ph = _ph(conn)
    stamp = _ts(conn, now)
    for key in opened_keys:
        conn.execute(f"UPDATE incidents SET notified_open_at = {ph} "
                     f"WHERE key = {ph} AND closed_at IS NULL AND notified_open_at IS NULL", (stamp, key))
    for row_id in closed_ids:
        conn.execute(f"UPDATE incidents SET notified_close_at = {ph} "
                     f"WHERE id = {ph} AND notified_close_at IS NULL", (stamp, row_id))
    conn.commit()
