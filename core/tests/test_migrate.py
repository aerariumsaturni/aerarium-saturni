"""Migrations runner: pending/apply/baseline, the fresh-install path, built-in CLI names."""

from __future__ import annotations

import os
import re
import sqlite3
import uuid
from pathlib import Path

import pytest

from core import cli, migrate, providers

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_SQL = ROOT / "db" / "schema.sql"
MIGRATIONS = ROOT / "db" / "migrations"
PG_DSN = os.environ.get("PG_TEST_ADMIN_DSN", "").strip()


def _write(directory: Path, name: str, sql: str) -> None:
    (directory / name).write_text(sql, encoding="utf-8")


@pytest.fixture
def mdir(tmp_path):
    _write(tmp_path, "001-first.sql", "BEGIN;\nCREATE TABLE a (x INTEGER);\nCOMMIT;\n")
    _write(tmp_path, "002-second.sql", "CREATE TABLE b (x INTEGER);\n")
    _write(tmp_path, "003-third.sql", "CREATE TABLE c (x INTEGER);\n")
    return tmp_path


class _KeepOpen(sqlite3.Connection):
    """`migrate.main` closes its connection; the test still reads the database afterwards."""

    def close(self):
        pass

    def really_close(self):
        super().close()


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:", factory=_KeepOpen)
    yield conn
    conn.really_close()


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_fresh_schema_has_no_pending():
    """schema.sql records every migration file, so a fresh database has nothing pending."""
    schema = SCHEMA_SQL.read_text(encoding="utf-8")
    block = schema.split("INSERT INTO schema_migrations", 1)[1].split(";", 1)[0]
    recorded = set(re.findall(r"'(\d{3}-[^']+\.sql)'", block))
    on_disk = {f.name for f in MIGRATIONS.glob("[0-9][0-9][0-9]-*.sql")}
    assert recorded == on_disk
    assert {"015-scheduler.sql", "016-control.sql", "017-realized-pnl.sql"} <= on_disk


def test_fresh_database_runner_sees_nothing_pending(db, mdir):
    db.execute("CREATE TABLE schema_migrations (filename TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
    for f in sorted(mdir.glob("*.sql")):
        db.execute("INSERT INTO schema_migrations VALUES (?, '2026-12-21')", (f.name,))
    assert migrate.pending(db, directory=mdir) == []
    assert migrate.apply(db, directory=mdir) == []


def test_existing_db_without_table_requires_baseline(db, mdir):
    with pytest.raises(migrate.MigrationError) as err:
        migrate.pending(db, directory=mdir)
    assert "--baseline" in str(err.value)
    with pytest.raises(migrate.MigrationError):
        migrate.apply(db, directory=mdir)


def test_baseline_then_apply_runs_only_new(db, mdir):
    migrate.baseline(db, 2, directory=mdir)
    assert migrate.applied(db) == ["001-first.sql", "002-second.sql"]
    assert migrate.pending(db, directory=mdir) == ["003-third.sql"]
    assert migrate.apply(db, directory=mdir) == ["003-third.sql"]
    assert _tables(db) >= {"c"}
    assert not _tables(db) & {"a", "b"}  # baselined files are never executed
    assert migrate.pending(db, directory=mdir) == []


def test_apply_is_idempotent(db, mdir):
    migrate.baseline(db, 0, directory=mdir)
    assert migrate.apply(db, directory=mdir) == ["001-first.sql", "002-second.sql", "003-third.sql"]
    assert migrate.apply(db, directory=mdir) == []
    assert len(migrate.applied(db)) == 3


def test_failure_rolls_back_that_file_and_stops(db, mdir):
    _write(mdir, "002-second.sql", "CREATE TABLE b (x INTEGER);\nCREATE TABLE a (x INTEGER);\n")
    migrate.baseline(db, 0, directory=mdir)
    with pytest.raises(migrate.MigrationError) as err:
        migrate.apply(db, directory=mdir)
    assert "002-second.sql" in str(err.value)
    assert migrate.applied(db) == ["001-first.sql"]
    assert "b" not in _tables(db)  # rolled back
    assert "c" not in _tables(db)  # stopped


def test_builtin_names_not_provider_ids():
    assert set(cli.BUILTINS) <= cli.RESERVED >= {"migrate", "doctor"}
    assert not cli.RESERVED & set(providers.registry())


def test_builtin_is_matched_before_providers(monkeypatch):
    seen = []
    monkeypatch.setitem(cli.BUILTINS, "migrate", lambda args: seen.append(args) or 0)
    assert cli.main(["migrate", "--dry-run"]) == 0
    assert seen == [["--dry-run"]]


def test_migrate_command_dry_run_and_baseline_flags(monkeypatch, capsys, db, mdir):
    migrate.baseline(db, 1, directory=mdir)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", mdir)
    monkeypatch.setattr(migrate, "connect", lambda: db)
    assert migrate.main(["--dry-run"]) == 0
    assert "002-second.sql" in capsys.readouterr().out
    assert migrate.applied(db) == ["001-first.sql"]
    assert migrate.main([]) == 0
    assert migrate.applied(db) == ["001-first.sql", "002-second.sql", "003-third.sql"]


def test_migrate_command_without_table_points_to_baseline(monkeypatch, capsys, db, mdir):
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", mdir)
    monkeypatch.setattr(migrate, "connect", lambda: db)
    assert migrate.main([]) == 1
    assert "--baseline" in capsys.readouterr().err


@pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")
def test_postgres_fresh_schema_and_upgrade_path():
    psycopg = pytest.importorskip("psycopg")
    base = PG_DSN.rsplit("/", 1)[0]
    names = [f"test_migr_{uuid.uuid4().hex[:10]}" for _ in range(2)]
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        for n in names:
            admin.execute(f'CREATE DATABASE "{n}"')
    try:
        with psycopg.connect(f"{base}/{names[0]}") as fresh:
            fresh.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
            fresh.commit()
            assert migrate.pending(fresh) == []
            assert migrate.apply(fresh) == []
        with psycopg.connect(f"{base}/{names[1]}") as old:
            old.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
            old.execute("DROP TABLE schema_migrations")
            old.execute("DROP TABLE scheduler_state")
            old.execute("DROP TABLE job_requests")
            old.execute("DROP TABLE bank_accesses")
            old.execute("DROP TABLE realized_pnl")
            old.execute("DROP TABLE realized_coverage")
            old.commit()
            with pytest.raises(migrate.MigrationError):
                migrate.pending(old)
            migrate.baseline(old, 14)
            todo = ["015-scheduler.sql", "016-control.sql", "017-realized-pnl.sql"]
            assert migrate.pending(old) == todo
            assert migrate.apply(old) == todo
            assert migrate.apply(old) == []
            old.execute("INSERT INTO scheduler_state (job, last_status) VALUES ('__scheduler__', 'ok')")
            with pytest.raises(psycopg.errors.CheckViolation):
                old.execute("INSERT INTO scheduler_state (job, last_status) VALUES ('x', 'bad')")
            old.rollback()
            _check_016(old)
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as admin:
            for n in names:
                admin.execute(f'DROP DATABASE IF EXISTS "{n}"')


def _check_016(conn) -> None:
    """The tables of 016 behave as the contract says (Postgres)."""
    import psycopg

    conn.execute("INSERT INTO job_requests (job, params) VALUES ('ingest-bank', '{\"bank\": \"a\"}')")
    row = conn.execute("SELECT status, requested_at IS NOT NULL FROM job_requests").fetchone()
    assert row == ("queued", True)
    with pytest.raises(psycopg.errors.UniqueViolation):   # the same request, key order aside
        conn.execute("INSERT INTO job_requests (job, params) VALUES ('ingest-bank', '{\"bank\":\"a\"}')")
    conn.rollback()
    conn.execute("INSERT INTO job_requests (job, params) VALUES ('ingest-bank', '{\"bank\": \"a\"}')")
    conn.execute("UPDATE job_requests SET status = 'ok'")
    conn.execute("INSERT INTO job_requests (job, params) VALUES ('ingest-bank', '{\"bank\": \"a\"}')")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO job_requests (job, status) VALUES ('x', 'bad')")
    conn.rollback()
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO bank_accesses (bank, at, kind) VALUES ('a', now(), 'bad')")
    conn.rollback()
    conn.execute("INSERT INTO bank_accesses (bank, at, kind) VALUES ('a', now(), 'ingest')")
    conn.rollback()


@pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")
def test_postgres_016_rollback_forgets_the_migration_and_it_applies_again():
    psycopg = pytest.importorskip("psycopg")
    base = PG_DSN.rsplit("/", 1)[0]
    name = f"test_rollb_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(f"{base}/{name}") as conn:
            conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
            conn.commit()
            conn.execute("INSERT INTO scheduler_state (job) VALUES ('keep')")
            conn.execute((MIGRATIONS / "rollback" / "016-control-rollback.sql").read_text(encoding="utf-8"))
            conn.commit()
            tables = {r[0] for r in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
            assert not tables & {"job_requests", "bank_accesses"} and "scheduler_state" in tables
            assert migrate.pending(conn) == ["016-control.sql"]
            assert migrate.apply(conn) == ["016-control.sql"]
            assert conn.execute("SELECT job FROM scheduler_state").fetchall() == [("keep",)]
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}"')


@pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")
def test_postgres_017_rollback_forgets_the_migration_and_it_applies_again():
    psycopg = pytest.importorskip("psycopg")
    base = PG_DSN.rsplit("/", 1)[0]
    name = f"test_rollb_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(f"{base}/{name}") as conn:
            conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
            conn.commit()
            conn.execute("INSERT INTO scheduler_state (job) VALUES ('keep')")
            conn.execute((MIGRATIONS / "rollback" / "017-realized-pnl-rollback.sql").read_text(encoding="utf-8"))
            conn.commit()
            tables = {r[0] for r in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
            assert not tables & {"realized_pnl", "realized_coverage"} and {"trades", "corporate_actions"} <= tables
            assert migrate.pending(conn) == ["017-realized-pnl.sql"]
            assert migrate.apply(conn) == ["017-realized-pnl.sql"]
            assert conn.execute("SELECT job FROM scheduler_state").fetchall() == [("keep",)]
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}"')


# --- schema.sql against the migrations ----------------------------------------------------

SCHEMA_AT_014 = ROOT / "core" / "tests" / "fixtures" / "schema-at-014.sql"

_CATALOG_QUERIES = {
    "tables": """SELECT table_name, table_type FROM information_schema.tables
                  WHERE table_schema = 'public' ORDER BY 1""",
    # ordinal_position is left out on purpose: ALTER TABLE ... ADD COLUMN appends, a fresh
    # CREATE TABLE puts the column where the file lists it. The set of columns is what counts.
    "columns": """SELECT table_name, column_name, data_type, udt_name, is_nullable, column_default,
                         character_maximum_length, numeric_precision, numeric_scale,
                         is_identity, identity_generation
                    FROM information_schema.columns WHERE table_schema = 'public' ORDER BY 1, 2""",
    "constraints": """SELECT conrelid::regclass::text, contype::text, conname, pg_get_constraintdef(oid)
                        FROM pg_constraint
                       WHERE connamespace = 'public'::regnamespace ORDER BY 1, 3""",
    "indexes": "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2",
}


def _catalog(conn) -> dict[str, list]:
    return {name: [tuple(r) for r in conn.execute(sql).fetchall()] for name, sql in _CATALOG_QUERIES.items()}


@pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")
def test_postgres_schema_sql_matches_the_migrations():
    """`db/schema.sql` (a fresh install) and the upgrade path (the schema as it was at migration
    014, then every later migration) must end with the same tables, columns, types, constraints
    and indexes. A migration added without touching schema.sql, or the reverse, fails here.

    There is no database older than migration 001 to start from: schema.sql has always been
    kept current, so the upgrade side starts from a copy of schema.sql at 014 (the fixture)."""
    psycopg = pytest.importorskip("psycopg")
    base = PG_DSN.rsplit("/", 1)[0]
    names = [f"test_drift_{uuid.uuid4().hex[:10]}" for _ in range(2)]
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        for n in names:
            admin.execute(f'CREATE DATABASE "{n}"')
    try:
        with psycopg.connect(f"{base}/{names[0]}") as fresh:
            fresh.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
            fresh.commit()
            from_schema = _catalog(fresh)
        with psycopg.connect(f"{base}/{names[1]}") as upgraded:
            upgraded.execute(SCHEMA_AT_014.read_text(encoding="utf-8"))
            upgraded.commit()
            migrate.baseline(upgraded, 14)
            migrate.apply(upgraded)
            assert migrate.pending(upgraded) == []
            from_migrations = _catalog(upgraded)
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as admin:
            for n in names:
                admin.execute(f'DROP DATABASE IF EXISTS "{n}"')
    assert from_schema["tables"], "the catalog query went blind"
    for part in _CATALOG_QUERIES:
        assert from_schema[part] == from_migrations[part], f"schema.sql and the migrations differ in {part}"
