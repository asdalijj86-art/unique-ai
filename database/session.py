"""Database engine / session handling for UNIQUE AI (Master Plan 1, Phase 2).

SQLite first (plan §9). The engine is built from ``Settings.database_url``,
so switching to PostgreSQL later means changing one environment variable —
no model or query code changes.

Master Plan 2 v3, Phase 2 (cloud base): the engine now comes from
``database.providers.build_engine`` (SQLite local / managed PostgreSQL
cloud — Neon Free Tier — same models), and ``init_db`` applies the
versioned migrations in ``database/migrations.py`` instead of only
``create_all``.
"""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from config.settings import Settings, get_settings
from database import providers
from database.migrations import apply_migrations

_engine = None
_SessionLocal = None


def get_engine(settings: Settings | None = None):
    """Create (once) and return the SQLAlchemy engine."""
    global _engine, _SessionLocal
    if _engine is None:
        settings = settings or get_settings()
        _engine = providers.build_engine(settings)
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False, future=True)
    return _engine


def get_session_factory(settings: Settings | None = None):
    get_engine(settings)
    assert _SessionLocal is not None
    return _SessionLocal


def get_db():
    """FastAPI dependency: yields a session, closes it afterwards."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


def new_session(settings: Settings | None = None) -> Session:
    """Open a standalone session (scripts, tests, services)."""
    return get_session_factory(settings)()


def init_db(settings: Settings | None = None) -> None:
    """Create all tables (no-op if they already exist) and apply any
    pending versioned migrations (``database/migrations.py``).

    The old lightweight SQLite ALTER TABLE migrations for Phase 5/7
    columns are subsumed by the versioned migrations (v1 creates the
    base schema, v2 adds the Phase 2 tables + session device columns,
    v3 adds the Phase 9 api_keys table); ``create_all`` inside the
    migrations stays idempotent, so calling ``init_db`` on an
    already-migrated database changes nothing.
    """
    engine = get_engine(settings)
    apply_migrations(engine)


def reset_engine() -> None:
    """Drop the cached engine (used by tests to point at a temp database)."""
    global _engine, _SessionLocal
    _engine = None
    _SessionLocal = None
