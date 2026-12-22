"""Migrations runner: records what `db/migrations/NNN-*.sql` has been applied.

    docker compose run --rm cli migrate [--baseline NNN] [--dry-run]

`db/schema.sql` (the fresh-install path) records every migration file it already contains, so a
new database has nothing pending. An older database has no `schema_migrations` table: it must be
told once, with `--baseline NNN`, which migrations it already has. Each file is applied in one
transaction together with its record; a failure rolls that file back and stops the run.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from core.db import is_sqlite as _is_sqlite
from core.i18n import t

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "db" / "migrations"
_FILE_RE = re.compile(r"^(\d{3})-.+\.sql$")
# Migration files carry their own BEGIN/COMMIT so they can be run by hand with psql. The runner
# owns the transaction (the record goes in with the file), so it strips those two lines.
_TX_LINE = re.compile(r"^\s*(BEGIN|COMMIT)\s*;\s*(--.*)?$", re.I | re.M)

_CREATE = ("CREATE TABLE IF NOT EXISTS schema_migrations "
           "(filename TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL)")


class MigrationError(Exception):
    """A user-facing runner failure; the message is already translated."""


def _ph(conn: Any) -> str:
    return "?" if _is_sqlite(conn) else "%s"


def _now(conn: Any) -> Any:
    now = datetime.now(timezone.utc)
    return now.isoformat() if _is_sqlite(conn) else now


def _has_table(conn: Any) -> bool:
    if _is_sqlite(conn):
        row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                           "AND name='schema_migrations'").fetchone()
    else:
        row = conn.execute("SELECT to_regclass('schema_migrations')").fetchone()
        return row is not None and row[0] is not None
    return row is not None


def files(directory: Path | None = None) -> list[Path]:
    """Migration files in numeric order."""
    folder = directory or MIGRATIONS_DIR
    found = [p for p in folder.iterdir() if _FILE_RE.match(p.name)]
    return sorted(found, key=lambda p: (int(p.name[:3]), p.name))


def applied(conn: Any) -> list[str]:
    """Filenames recorded as applied, in numeric order; raises when the table is missing."""
    if not _has_table(conn):
        raise MigrationError(t("migrate.no_table"))
    rows = conn.execute("SELECT filename FROM schema_migrations").fetchall()
    return sorted((r[0] for r in rows), key=lambda n: (n[:3], n))


def pending(conn: Any, directory: Path | None = None) -> list[str]:
    """Migration files not yet recorded, in numeric order."""
    done = set(applied(conn))
    return [p.name for p in files(directory) if p.name not in done]


def baseline(conn: Any, upto: int, directory: Path | None = None) -> None:
    """Creates `schema_migrations` if needed and marks every file numbered <= `upto` as applied
    (without running it). Files already recorded keep their original timestamp."""
    conn.execute(_CREATE)
    have = {r[0] for r in conn.execute("SELECT filename FROM schema_migrations").fetchall()}
    for p in files(directory):
        if int(p.name[:3]) <= upto and p.name not in have:
            conn.execute(f"INSERT INTO schema_migrations (filename, applied_at) "
                         f"VALUES ({_ph(conn)}, {_ph(conn)})", (p.name, _now(conn)))
    conn.commit()


def _run_file(conn: Any, path: Path) -> None:
    sql = _TX_LINE.sub("", path.read_text(encoding="utf-8"))
    if _is_sqlite(conn):
        quoted = path.name.replace("'", "''")
        conn.executescript(f"BEGIN;\n{sql}\nINSERT INTO schema_migrations (filename, applied_at) "
                           f"VALUES ('{quoted}', '{_now(conn)}');\nCOMMIT;")
    else:
        conn.execute(sql)
        conn.execute("INSERT INTO schema_migrations (filename, applied_at) VALUES (%s, %s)",
                     (path.name, _now(conn)))
        conn.commit()


def apply(conn: Any, directory: Path | None = None) -> list[str]:
    """Applies every pending file in order; returns the filenames applied. A failing file is
    rolled back and raises `MigrationError`; the files before it stay applied."""
    todo = set(pending(conn, directory))
    done: list[str] = []
    for path in files(directory):
        if path.name not in todo:
            continue
        try:
            _run_file(conn, path)
        except Exception as exc:
            conn.rollback()
            raise MigrationError(t("migrate.failed", file=path.name,
                                   error=f"{type(exc).__name__}: {exc}")) from exc
        done.append(path.name)
    return done


def connect() -> Any:
    import psycopg

    from core.db import pg_conninfo

    return psycopg.connect(**pg_conninfo())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="migrate", add_help=True)
    parser.add_argument("--baseline", type=int, metavar="NNN", help=t("migrate.help_baseline"))
    parser.add_argument("--dry-run", action="store_true", help=t("migrate.help_dry_run"))
    args = parser.parse_args(list(argv or []))
    try:
        conn = connect()
    except Exception as exc:
        print(t("migrate.connect_failed", error=f"{type(exc).__name__}: {exc}"), file=sys.stderr)
        return 1
    try:
        if args.baseline is not None:
            if args.dry_run:
                names = [p.name for p in files() if int(p.name[:3]) <= args.baseline]
                print(t("migrate.would_baseline", count=len(names)))
            else:
                baseline(conn, args.baseline)
                print(t("migrate.baselined", upto=f"{args.baseline:03d}"))
        if args.baseline is not None and args.dry_run:
            todo = [p.name for p in files() if int(p.name[:3]) > args.baseline]
        else:
            todo = pending(conn)
        if args.dry_run:
            print(t("migrate.pending", count=len(todo)))
            for name in todo:
                print(f"  {name}")
            return 0
        for name in apply(conn):
            print(t("migrate.applied", file=name))
        print(t("migrate.up_to_date"))
        return 0
    except MigrationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
