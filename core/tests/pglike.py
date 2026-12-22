"""A sqlite3 connection with the psycopg 3 surface the monitor code runs on in production.

A plain sqlite3 connection hides two Postgres behaviours: `Connection.executemany` does not
exist in psycopg 3 (only cursors have it), and after a failed statement every statement fails
until `rollback()` (aborted transaction). This wrapper has both, plus `%s` placeholders and
dates passed as ISO text, so the SQLite tests catch what only a real Postgres showed.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any, Iterable


class AbortedTransaction(Exception):
    """Like psycopg's InFailedSqlTransaction."""


def _params(params: Iterable[Any]) -> tuple:
    return tuple(p.isoformat() if isinstance(p, date) else p for p in params)


class PgLikeCursor:
    def __init__(self, conn: "PgLikeConnection"):
        self._conn = conn
        self._cursor = conn._raw.cursor()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> "PgLikeCursor":
        self._conn._run(lambda: self._cursor.execute(sql.replace("%s", "?"), _params(params)))
        return self

    def executemany(self, sql: str, seq: Iterable[Iterable[Any]]) -> "PgLikeCursor":
        rows = [_params(p) for p in seq]
        self._conn._run(lambda: self._cursor.executemany(sql.replace("%s", "?"), rows))
        return self

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def close(self) -> None:
        self._cursor.close()

    def __enter__(self) -> "PgLikeCursor":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class PgLikeConnection:
    """Wraps a sqlite3 connection; `raw` stays available for test setup and assertions."""

    def __init__(self, raw: sqlite3.Connection):
        self._raw = raw
        self._aborted = False

    @property
    def raw(self) -> sqlite3.Connection:
        return self._raw

    def _run(self, call):
        if self._aborted:
            raise AbortedTransaction("current transaction is aborted, "
                                     "commands ignored until end of transaction block")
        try:
            return call()
        except Exception:
            self._aborted = True
            raise

    def cursor(self) -> PgLikeCursor:
        return PgLikeCursor(self)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> PgLikeCursor:
        return self.cursor().execute(sql, params)

    def commit(self) -> None:
        if self._aborted:  # Postgres turns the COMMIT of an aborted transaction into a ROLLBACK
            self.rollback()
            return
        self._raw.commit()

    def rollback(self) -> None:
        self._aborted = False
        self._raw.rollback()

    def close(self) -> None:
        self._raw.close()
