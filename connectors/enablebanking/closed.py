"""Closing an account the current consent no longer covers.

Nobody but the user knows whether such an account was closed or only left out of the approval, so
nothing here runs by itself: the settings page asks. A closed account gets a balance of 0, so that
its last balance stops counting in the net worth, and loses the date of its last fetch, so that no
check waits for it. The two together are what marks it (`closed_accounts`). Its movements and past balances stay. If the bank gives it again, the next run
writes its balance and its date (`db.write_normalized`).

No import of the connector: the settings service loads this module.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable

from core.state import _ph

SOURCE = "enablebanking"
BASE_CURRENCY = "EUR"       # as `db.BASE_CURRENCY`


def last_balances(conn: Any, accounts: Iterable[int]) -> dict[int, tuple[float, str, str]]:
    """Account -> amount, currency and day (ISO) of its newest balance."""
    accounts = list(accounts)
    if not accounts:
        return {}
    ph = _ph(conn)
    rows = conn.execute(
        "SELECT account_id, balance, currency, as_of_date FROM balances "
        f"WHERE account_id IN ({', '.join([ph] * len(accounts))}) ORDER BY as_of_date, id",
        tuple(accounts)).fetchall()
    return {int(a): (float(amount), currency, str(day)[:10]) for a, amount, currency, day in rows}


def closed_accounts(conn: Any) -> set[int]:
    """The accounts closed here. `conn`: a connection or a cursor."""
    rows = conn.execute(
        f"SELECT a.id FROM accounts a WHERE a.source = '{SOURCE}' AND a.ultimo_fetch IS NULL AND "
        "(SELECT b.balance FROM balances b WHERE b.account_id = a.id "
        "ORDER BY b.as_of_date DESC, b.id DESC LIMIT 1) = 0").fetchall()
    return {int(row[0]) for row in rows}


def close(conn: Any, accounts: Iterable[int], today: date) -> None:
    """Close the accounts (ids of `accounts`), in one transaction."""
    accounts = list(accounts)
    ph = _ph(conn)
    known = last_balances(conn, accounts)
    for account in accounts:
        if account in known:
            _, currency, day = known[account]
            conn.execute(
                "INSERT INTO balances (account_id, balance, currency, balance_base, as_of_date, "
                f"base_currency) VALUES ({ph}, 0, {ph}, 0, {ph}, {ph}) "
                "ON CONFLICT (account_id, currency, as_of_date) DO UPDATE SET balance = 0, "
                "balance_base = 0",
                (account, currency, max(day, today.isoformat()), BASE_CURRENCY))
        conn.execute(f"UPDATE accounts SET ultimo_fetch = NULL WHERE id = {ph} AND source = {ph}",
                     (account, SOURCE))
    conn.commit()
