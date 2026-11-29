"""Shared pytest fixtures for UNIQUE AI Phase 2 tests.

Each test gets a fresh temporary SQLite database (file-based, so expiry /
concurrency behaviour matches the real app). The Fernet key is generated
fresh per session — no real secret is ever used in tests.
"""

from __future__ import annotations

import os
import sys

import pytest
from cryptography.fernet import Fernet

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["UNIQUE_AI_SECRET_KEY"] = Fernet.generate_key().decode()

from security.memory_encryption import generate_memory_key

# Fresh AES-256 memory key per test session (security audit fix,
# Defect 1) — no real key is ever used in tests.
os.environ["UNIQUE_AI_MEMORY_KEY"] = generate_memory_key()
os.environ.pop("UNIQUE_AI_MEMORY_PREVIOUS_KEY", None)

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.main import create_app
from config.settings import Settings
from database.models import Base
from database.session import reset_engine


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture()
def settings(db_path):
    return Settings(database_url=f"sqlite:///{db_path}", session_expiry_hours=72)


@pytest.fixture()
def engine(settings):
    eng = create_engine(settings.database_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db_session(engine):
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    session = factory()
    yield session
    session.close()


@pytest.fixture()
def client(settings, engine):
    """A TestClient whose /api routes use the temp database."""
    reset_engine()
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def override_get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    from backend.main import get_db

    app = create_app(settings)
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    reset_engine()
