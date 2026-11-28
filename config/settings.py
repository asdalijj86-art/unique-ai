"""UNIQUE AI — configuration (Master Plan 1, Phase 2).

All settings come from the environment (see ``.env.example``). No secret is
ever hardcoded. A ``.env`` file in the repo root is loaded when present.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _default_database_url() -> str:
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return "sqlite:///" + os.path.join(here, "database", "unique_ai.db")


@dataclass
class Settings:
    """Runtime settings for the UNIQUE AI Python backend."""

    # SQLite first (plan §9); the SQLAlchemy layer is written so the URL can
    # later point at PostgreSQL, e.g. postgresql+psycopg2://user:pass@host/db.
    database_url: str = field(default_factory=lambda: os.environ.get("DATABASE_URL", _default_database_url()))
    # Fernet key (base64 urlsafe 32-byte key) for encrypting stored secrets.
    # Generate one with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    secret_key: str = os.environ.get("UNIQUE_AI_SECRET_KEY", "")
    # Session lifetime in hours.
    session_expiry_hours: int = int(os.environ.get("UNIQUE_AI_SESSION_HOURS", "72"))
    host: str = os.environ.get("UNIQUE_AI_HOST", "127.0.0.1")
    port: int = int(os.environ.get("UNIQUE_AI_PORT", "8000"))
    environment: str = os.environ.get("UNIQUE_AI_ENV", "development")


def get_settings() -> Settings:
    return Settings()
