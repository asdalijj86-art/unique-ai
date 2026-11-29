"""Provider-independent database layer (Master Plan 2 v3, Phase 2 —
reordered cloud base: v3 §1 Hybrid, §2 database, §12 managed Postgres).

Two backends, one code path (user decision 1: PostgreSQL = central
cloud DB, SQLite = local/offline):

- SQLite (default when no ``DATABASE_URL`` is set): exactly as today —
  local file, offline-first, no server needed.
- Managed PostgreSQL (Neon Free Tier): ``DATABASE_URL`` set to a
  ``postgresql://`` URL. Same SQLAlchemy models, same queries; only
  the engine changes. No credentials are ever committed — the URL
  comes from the environment only, and no real Neon account or
  credential is created by this code (creating one needs the owner's
  account).

PostgreSQL support here is real code (SQLAlchemy dialect, connection
handling, Postgres-compatible schema/migrations), but it is tested
against SQLite in this VM plus SQLAlchemy dialect compilation for
PostgreSQL — there is no live Postgres server in this VM, so no live
Postgres test is claimed (see ``compile_postgres_ddl`` and the
Phase 2 tests).
"""

from __future__ import annotations

import re

from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from config.settings import Settings, get_settings
from database.models import Base

SQLITE = "sqlite"
POSTGRESQL = "postgresql"

# The DBAPI driver SQLAlchemy needs for a ``postgresql://`` URL. The
# ``postgresql+psycopg2://`` form is also accepted (same driver).
_POSTGRES_DRIVERS = ("psycopg2", "psycopg")


def detect_backend(database_url: str) -> str:
    """``"sqlite"`` or ``"postgresql"`` for a SQLAlchemy URL.

    Raises ValueError for anything else — the app supports exactly
    these two backends, so a typo'd URL fails loudly at startup
    instead of silently falling back to the wrong database.
    """
    url = (database_url or "").strip()
    if url.startswith("sqlite"):
        return SQLITE
    if url.startswith("postgres"):
        return POSTGRESQL
    raise ValueError(
        f"Unsupported DATABASE_URL scheme in {redact_url(url)!r}: "
        "use sqlite:///… (local) or postgresql://… (Neon cloud)."
    )


def redact_url(database_url: str) -> str:
    """A database URL with the password replaced (safe to log/show)."""
    if not database_url:
        return ""
    # postgresql://user:password@host:port/db → postgresql://user:***@host…
    return re.sub(r"(://[^:/@]+:)[^@/]+@", r"\1***@", database_url)


def postgres_driver_available() -> tuple[bool, str | None]:
    """Is a PostgreSQL DBAPI driver importable? Returns (ok, name)."""
    for name in _POSTGRES_DRIVERS:
        try:
            __import__(name)
            return True, name
        except ImportError:
            continue
    return False, None


def check_postgres_ready(database_url: str) -> None:
    """Fail loudly (before the engine is built) when a PostgreSQL URL
    is configured but no driver is installed — with the exact fix."""
    if detect_backend(database_url) != POSTGRESQL:
        return
    ok, _name = postgres_driver_available()
    if not ok:
        raise RuntimeError(
            "DATABASE_URL points at PostgreSQL but no driver is installed. "
            "Install one with: pip install psycopg2-binary "
            "(or add it to backend/requirements.txt and reinstall)."
        )


def build_engine(settings: Settings | None = None):
    """Build the SQLAlchemy engine for the configured backend.

    - SQLite: ``check_same_thread=False`` (FastAPI threaded server),
      as before.
    - PostgreSQL: ``pool_pre_ping=True`` (free-tier servers sleep and
      drop idle connections — a stale pooled connection must be
      detected, not served), plus a small pool (Neon Free Tier allows
      limited concurrent connections).
    """
    settings = settings or get_settings()
    check_postgres_ready(settings.database_url)
    backend = detect_backend(settings.database_url)
    if backend == SQLITE:
        return create_engine(
            settings.database_url,
            connect_args={"check_same_thread": False},
            future=True,
        )
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_recycle=300,
        future=True,
    )


def describe_database(settings: Settings | None = None) -> dict:
    """Honest, credential-free description of the configured database
    (for ``GET /api/v1/status`` and the dashboard). The URL is
    redacted; the password never leaves this function."""
    settings = settings or get_settings()
    backend = detect_backend(settings.database_url)
    driver_ok, driver_name = (
        postgres_driver_available() if backend == POSTGRESQL else (True, "sqlite3")
    )
    return {
        "backend": backend,
        "url": redact_url(settings.database_url),
        "driver_available": driver_ok,
        "driver": driver_name,
        "cloud": backend == POSTGRESQL,
        "local": backend == SQLITE,
    }


def compile_postgres_ddl() -> dict[str, str]:
    """Compile every table's CREATE TABLE statement for the PostgreSQL
    dialect — without any live connection. This is how the Postgres
    schema is verified in this VM (no Postgres server here): if a
    model used a SQLite-only type or construct, compilation for the
    Postgres dialect would fail or produce wrong DDL.

    Returns {table_name: DDL string}. Raises on any compile error.
    """
    dialect = postgresql.dialect()
    compiled: dict[str, str] = {}
    for table in Base.metadata.sorted_tables:
        compiled[table.name] = str(
            CreateTable(table).compile(dialect=dialect)
        )
    return compiled
