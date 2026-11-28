"""Database engine / session handling for UNIQUE AI (Master Plan 1, Phase 2).

SQLite first (plan §9). The engine is built from ``Settings.database_url``,
so switching to PostgreSQL later means changing one environment variable —
no model or query code changes.
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from config.settings import Settings, get_settings
from database.models import Base

_engine = None
_SessionLocal = None


def get_engine(settings: Settings | None = None):
    """Create (once) and return the SQLAlchemy engine."""
    global _engine, _SessionLocal
    if _engine is None:
        settings = settings or get_settings()
        connect_args = {}
        if settings.database_url.startswith("sqlite"):
            # Required for SQLite when used from FastAPI's threaded server.
            connect_args = {"check_same_thread": False}
        _engine = create_engine(settings.database_url, connect_args=connect_args, future=True)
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
    """Create all tables (no-op if they already exist).

    Also applies the lightweight Phase 5 migration for SQLite databases
    created before it: if the ``memories`` table has no ``project_id``
    column, it is added with ALTER TABLE (SQLite supports ADD COLUMN;
    the column is nullable, so existing rows are unaffected). Other
    dialects (PostgreSQL later) get the column from create_all on a
    fresh database; migrating an existing PostgreSQL database is a
    Phase 14 deployment concern, not done silently here.
    """
    from sqlalchemy import text

    engine = get_engine(settings)
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "sqlite":
        with engine.begin() as conn:
            columns = [row[1] for row in conn.execute(text("PRAGMA table_info(memories)"))]
            if columns and "project_id" not in columns:
                conn.execute(text("ALTER TABLE memories ADD COLUMN project_id INTEGER"))


def reset_engine() -> None:
    """Drop the cached engine (used by tests to point at a temp database)."""
    global _engine, _SessionLocal
    _engine = None
    _SessionLocal = None
