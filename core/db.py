"""Postgres connection parameters for core modules.

Kept here so `core` never depends on `analytics` (whose report module pulls in packages the
jobs image does not ship). Same environment variables as `analytics.monthly_report._pg_conninfo`.
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any


def pg_conninfo() -> dict[str, str]:
    """Connection parameters from the environment; raises if a required variable is missing."""
    missing = [k for k in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if not os.environ.get(k)]
    if missing:
        raise RuntimeError(f"Missing environment variables: {', '.join(missing)} (set them in .env).")
    return {
        "host": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "port": os.environ.get("POSTGRES_PORT", "5432"),
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
        "dbname": os.environ["POSTGRES_DB"],
    }


def is_sqlite(conn: Any) -> bool:
    """Whether `conn` is a sqlite3 connection (tests use SQLite twins of the Postgres schema);
    subclasses count."""
    return isinstance(conn, sqlite3.Connection)
