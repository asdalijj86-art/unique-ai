"""Versioned schema migrations (Master Plan 2 v3, Phase 2 — cloud base).

The schema has a version, recorded in the ``schema_migrations`` table
(one row per applied version). Migrations are idempotent: running
them twice changes nothing the second time. They work on both
backends (SQLite local, PostgreSQL cloud) — dialect differences are
handled explicitly (``ADD COLUMN IF NOT EXISTS`` on PostgreSQL,
inspector check + plain ``ADD COLUMN`` on SQLite), never with a
SQLite-only PRAGMA on the Postgres path.

Versions:
- v1 — the Master Plan 1 base schema (all Plan 1 tables).
- v2 — Phase 2 cloud base: per-device session columns, the sync
  change-history + offline-queue tables, and the account-deletion
  request table (user decision 1 + 2).
- v3 — Phase 9 (integrations, security, privacy): the per-person
  encrypted API-key store (``api_keys`` table, one row per
  (owner, provider)). A pre-Phase-9 database at v2 gains the table
  here; fresh databases get it from ``create_all`` in the v1 branch
  and this step is a no-op for them.
- v4 — Phase 12 (T-29): the persistent background-jobs queue
  (``background_jobs`` + ``background_job_events``) — the v3 home
  for recurring tasks and the offline task queue. Same pattern as
  v3: pre-Phase-12 databases gain the tables here; fresh databases
  already have them (``create_all``, v1) and this step is a no-op.
- v5 — Phase 13 (re-audit item 74 / P1-9d): failed-task user
  notifications (``task_notifications``). Same pattern as v3/v4: a
  pre-Phase-13 database gains the table here; fresh databases
  already have it (``create_all``, v1) and this step is a no-op.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    inspect,
    text,
)

from database.models import ApiKey, BackgroundJob, BackgroundJobEvent, Base, TaskNotification

SCHEMA_VERSION = 5

_MIGRATION_TABLE = "schema_migrations"


def _migration_table() -> Table:
    return Table(
        _MIGRATION_TABLE,
        MetaData(),
        Column("version", Integer, primary_key=True),
        Column("applied_at", DateTime(timezone=True), nullable=False),
    )


def get_schema_version(engine) -> int:
    """Highest applied migration version (0 = never migrated)."""
    inspector = inspect(engine)
    if _MIGRATION_TABLE not in inspector.get_table_names():
        return 0
    table = _migration_table()
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT MAX(version) FROM {_MIGRATION_TABLE}")
        ).fetchone()
    return int(rows[0]) if rows and rows[0] is not None else 0


def _record_version(conn, version: int) -> None:
    conn.execute(
        text(
            f"INSERT INTO {_MIGRATION_TABLE} (version, applied_at) "
            "VALUES (:version, :applied_at)"
        ),
        {
            "version": version,
            "applied_at": datetime.now(timezone.utc),
        },
    )


# Columns added to pre-existing tables by earlier phases (Phase 5:
# ``memories.project_id``; Phase 7: the ``agent_tasks``
# distributed-task link). ``create_all`` never adds a column to a
# table that already exists, so these are ensured explicitly — the
# old ``init_db`` did the same with raw SQLite ALTER TABLE. Kept
# here so a genuine pre-Phase-7 database still migrates.
_LEGACY_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("memories", "project_id", "INTEGER"),
    ("agent_tasks", "distributed_task_id", "INTEGER"),
    ("agent_tasks", "step_index", "INTEGER"),
    ("agent_tasks", "depends_on", "TEXT"),
    ("agent_tasks", "attempts", "INTEGER"),
)


def _ensure_legacy_columns(conn, dialect_name: str) -> None:
    """Add the pre-Phase-2 columns to tables that already exist
    without them (no-op when the table is missing — ``create_all``
    creates it with the columns — or when the column is present)."""
    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    for table, column, ddl_type in _LEGACY_COLUMNS:
        if table not in existing_tables:
            continue
        _ensure_column(conn, dialect_name, table, column, ddl_type)


def _ensure_column(conn, dialect_name: str, table: str, column: str, ddl_type: str) -> None:
    """Add ``column`` to ``table`` if it is not already there.

    SQLite: check via the inspector, then plain ADD COLUMN. PostgreSQL:
    ``ADD COLUMN IF NOT EXISTS`` (safe to run twice). Other dialects:
    inspector check + plain ADD COLUMN.
    """
    if dialect_name == "postgresql":
        conn.execute(
            text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ddl_type}")
        )
        return
    inspector = inspect(conn)
    existing = {c["name"] for c in inspector.get_columns(table)}
    if column not in existing:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))


def _ensure_api_keys_table(conn, dialect_name: str) -> None:
    """Create the Phase 9 ``api_keys`` table on a pre-Phase-9 database.

    No-op when the table already exists (fresh databases get it from
    ``create_all`` in the v1 branch, and a second run changes
    nothing). The DDL matches ``database.models.ApiKey`` exactly —
    including the ``uq_api_keys_user_provider`` unique constraint and
    the three indexes — so a migrated database and a fresh database
    end up with the same table.

    PostgreSQL: explicit ``CREATE TABLE IF NOT EXISTS`` + ``CREATE
    INDEX IF NOT EXISTS`` (``TIMESTAMP WITH TIME ZONE`` for the
    model's ``DateTime(timezone=True)`` columns). SQLite / other
    dialects: inspector check, then create the model's table.
    """
    inspector = inspect(conn)
    if "api_keys" in inspector.get_table_names():
        return
    if dialect_name == "postgresql":
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS api_keys ("
                "id SERIAL PRIMARY KEY, "
                "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
                "provider VARCHAR(32) NOT NULL, "
                "encrypted_value TEXT NOT NULL, "
                "key_hint VARCHAR(8) NOT NULL DEFAULT '', "
                "rotated_at TIMESTAMP WITH TIME ZONE NULL, "
                "created_at TIMESTAMP WITH TIME ZONE NOT NULL, "
                "updated_at TIMESTAMP WITH TIME ZONE NOT NULL, "
                "CONSTRAINT uq_api_keys_user_provider UNIQUE (user_id, provider)"
                ")"
            )
        )
        for index, columns in (
            ("ix_api_keys_user_provider", "user_id, provider"),
            ("ix_api_keys_user_id", "user_id"),
            ("ix_api_keys_provider", "provider"),
        ):
            conn.execute(
                text(f"CREATE INDEX IF NOT EXISTS {index} ON api_keys ({columns})")
            )
        return
    ApiKey.__table__.create(bind=conn, checkfirst=True)


def apply_migrations(engine) -> int:
    """Apply every pending migration, in order. Returns the schema
    version afterwards. Safe to call on every startup (``init_db``)."""
    table = _migration_table()
    table.create(bind=engine, checkfirst=True)
    current = get_schema_version(engine)
    with engine.begin() as conn:
        if current < 1:
            # v1 — the whole Plan 1 base schema (no-op on a fresh DB
            # beyond create_all; on an existing DB it creates only
            # the tables that are missing) + the legacy columns for
            # tables that already exist without them (Phase 5/7).
            Base.metadata.create_all(bind=engine)
            _ensure_legacy_columns(conn, engine.dialect.name)
            _record_version(conn, 1)
            current = 1
        if current < 2:
            # v2 — Phase 2 tables (create_all is idempotent) + the
            # per-device columns on the pre-existing sessions table.
            # Legacy columns are ensured again: a database that
            # recorded v1 before this code existed must still gain
            # them.
            Base.metadata.create_all(bind=engine)
            _ensure_legacy_columns(conn, engine.dialect.name)
            for column, ddl_type in (
                ("device_id", "VARCHAR(128)"),
                ("device_name", "VARCHAR(128)"),
                ("last_seen_at", "TIMESTAMP"),
            ):
                _ensure_column(conn, engine.dialect.name, "sessions", column, ddl_type)
            _record_version(conn, 2)
            current = 2
        if current < 3:
            # v3 — Phase 9 per-person encrypted API-key store. A
            # pre-Phase-9 database gains the api_keys table here;
            # fresh databases already have it (create_all, v1) and
            # this step is a no-op for them.
            _ensure_api_keys_table(conn, engine.dialect.name)
            _record_version(conn, 3)
            current = 3
        if current < 4:
            # v4 — Phase 12 persistent background-jobs queue. Same
            # pattern as v3: a pre-Phase-12 database gains the two
            # tables here; fresh databases already have them
            # (create_all, v1) and this step is a no-op for them.
            _ensure_background_jobs_tables(conn, engine.dialect.name)
            _record_version(conn, 4)
            current = 4
        if current < 5:
            # v5 — Phase 13 failed-task user notifications. Same
            # pattern as v3/v4: a pre-Phase-13 database gains the
            # table here; fresh databases already have it
            # (create_all, v1) and this step is a no-op for them.
            _ensure_task_notifications_table(conn, engine.dialect.name)
            _record_version(conn, 5)
            current = 5
    return current


def _ensure_background_jobs_tables(conn, dialect_name: str) -> None:
    """Create the Phase 12 ``background_jobs`` +
    ``background_job_events`` tables on a pre-Phase-12 database.

    No-op when both tables already exist. The DDL matches
    ``database.models.BackgroundJob`` /
    ``BackgroundJobEvent`` exactly, so a migrated database and a
    fresh database end up with the same tables.

    PostgreSQL: explicit ``CREATE TABLE IF NOT EXISTS`` (+ the
    composite index). SQLite / other dialects: inspector check,
    then create the model's tables.
    """
    inspector = inspect(conn)
    existing = set(inspector.get_table_names())
    if {"background_jobs", "background_job_events"} <= existing:
        return
    if dialect_name == "postgresql":
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS background_jobs ("
                "id SERIAL PRIMARY KEY, "
                "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
                "kind VARCHAR(64) NOT NULL, "
                "payload TEXT NOT NULL DEFAULT '{}', "
                "status VARCHAR(16) NOT NULL DEFAULT 'queued', "
                "interval_seconds INTEGER NULL, "
                "next_run_at TIMESTAMP WITH TIME ZONE NULL, "
                "requires_online BOOLEAN NOT NULL DEFAULT FALSE, "
                "attempts INTEGER NOT NULL DEFAULT 0, "
                "runs_completed INTEGER NOT NULL DEFAULT 0, "
                "last_error TEXT NOT NULL DEFAULT '', "
                "last_result TEXT NOT NULL DEFAULT '{}', "
                "last_run_at TIMESTAMP WITH TIME ZONE NULL, "
                "created_at TIMESTAMP WITH TIME ZONE NOT NULL, "
                "updated_at TIMESTAMP WITH TIME ZONE NOT NULL"
                ")"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS background_job_events ("
                "id SERIAL PRIMARY KEY, "
                "job_id INTEGER NOT NULL REFERENCES background_jobs(id) ON DELETE CASCADE, "
                "decision VARCHAR(16) NOT NULL, "
                "reason TEXT NOT NULL DEFAULT '', "
                "created_at TIMESTAMP WITH TIME ZONE NOT NULL"
                ")"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_background_jobs_user_status_next "
                "ON background_jobs (user_id, status, next_run_at)"
            )
        )
        return
    BackgroundJob.__table__.create(bind=conn, checkfirst=True)
    BackgroundJobEvent.__table__.create(bind=conn, checkfirst=True)


def _ensure_task_notifications_table(conn, dialect_name: str) -> None:
    """Create the Phase 13 ``task_notifications`` table on a
    pre-Phase-13 database.

    No-op when the table already exists. The DDL matches
    ``database.models.TaskNotification`` exactly, so a migrated
    database and a fresh database end up with the same table.

    PostgreSQL: explicit ``CREATE TABLE IF NOT EXISTS`` (+ the
    composite index). SQLite / other dialects: inspector check,
    then create the model's table.
    """
    inspector = inspect(conn)
    if "task_notifications" in set(inspector.get_table_names()):
        return
    if dialect_name == "postgresql":
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS task_notifications ("
                "id SERIAL PRIMARY KEY, "
                "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
                "distributed_task_id INTEGER NULL REFERENCES distributed_tasks(id) ON DELETE SET NULL, "
                "subtask_id INTEGER NULL REFERENCES agent_tasks(id) ON DELETE SET NULL, "
                "kind VARCHAR(32) NOT NULL DEFAULT 'subtask_failed', "
                "agent_name VARCHAR(16) NULL, "
                "title TEXT NOT NULL DEFAULT '', "
                "reason TEXT NOT NULL DEFAULT '', "
                "status VARCHAR(16) NOT NULL DEFAULT 'unread', "
                "created_at TIMESTAMP WITH TIME ZONE NOT NULL, "
                "updated_at TIMESTAMP WITH TIME ZONE NOT NULL"
                ")"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_task_notifications_user_status "
                "ON task_notifications (user_id, status)"
            )
        )
        return
    TaskNotification.__table__.create(bind=conn, checkfirst=True)
