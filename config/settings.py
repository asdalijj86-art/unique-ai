"""UNIQUE AI — configuration (Master Plan 1, Phase 2).

All settings come from the environment (see ``.env.example``). No secret is
ever hardcoded. A ``.env`` file in the repo root is loaded when present.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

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
    # AES-256 key (base64-encoded 32 bytes) for encrypting long-term
    # memory at rest (security audit fix, Defect 1). Generate one with:
    # python -c "from security.memory_encryption import generate_memory_key; print(generate_memory_key())"
    memory_key: str = os.environ.get("UNIQUE_AI_MEMORY_KEY", "")
    memory_key_configured: bool = field(default_factory=lambda: bool(os.environ.get("UNIQUE_AI_MEMORY_KEY", "")))
    # Session lifetime in hours.
    session_expiry_hours: int = int(os.environ.get("UNIQUE_AI_SESSION_HOURS", "72"))
    host: str = os.environ.get("UNIQUE_AI_HOST", "127.0.0.1")
    port: int = int(os.environ.get("UNIQUE_AI_PORT", "8000"))
    environment: str = os.environ.get("UNIQUE_AI_ENV", "development")
    # --- AI provider (Phase 3, plan §8) ---
    # Primary provider name: "mock" (default, test-only, no key needed) or
    # "gemini" (real; needs GEMINI_API_KEY). See documentation/core-brain.md.
    provider: str = field(default_factory=lambda: os.environ.get("UNIQUE_AI_PROVIDER", "mock"))
    # --- Master Plan 2 v3, Phase 2 (cloud base) ---
    # Free-infrastructure endpoints (non-secret config only — the
    # credentials themselves, if any, are separate env vars and are
    # never returned by any API). Empty = not configured = the
    # matching cloud feature honestly reports "needs-credentials"
    # and the server keeps working locally. See
    # documentation/cloud-base.md for the free-tier limits.
    cloudflare_pages_url: str = field(default_factory=lambda: os.environ.get("CLOUDFLARE_PAGES_URL", ""))
    r2_bucket: str = field(default_factory=lambda: os.environ.get("CLOUDFLARE_R2_BUCKET", ""))
    uptime_robot_monitor_url: str = field(default_factory=lambda: os.environ.get("UPTIME_ROBOT_MONITOR_URL", ""))

    @property
    def database_backend(self) -> str:
        """``"sqlite"`` (local/offline) or ``"postgresql"`` (Neon cloud)."""
        from database.providers import detect_backend

        return detect_backend(self.database_url)

    @property
    def is_cloud_database(self) -> bool:
        return self.database_backend == "postgresql"
    # Comma-separated fallback providers, tried in order when the primary
    # keeps failing. Empty by default — the mock is NEVER an implicit
    # fallback (a silent fallback to fake answers would be a lie).
    fallback_providers: str = field(
        default_factory=lambda: os.environ.get("UNIQUE_AI_FALLBACK_PROVIDERS", "")
    )
    # Gemini API key — env only, never hardcoded, never written to a file.
    gemini_api_key: str = field(default_factory=lambda: os.environ.get("GEMINI_API_KEY", ""))
    gemini_model: str = field(
        default_factory=lambda: os.environ.get("UNIQUE_AI_GEMINI_MODEL", "gemini-2.5-flash")
    )
    # --- Browser workspaces (Phase 8, plan §5) ---
    # Where each agent's persistent browser profile lives. Profiles are
    # OUTSIDE the repo (never committed) — one directory per agent.
    # Override with UNIQUE_AI_WORKSPACE_DIR.
    workspace_dir: str = field(
        default_factory=lambda: os.environ.get(
            "UNIQUE_AI_WORKSPACE_DIR",
            str(Path.home() / ".unique-ai" / "workspaces"),
        )
    )
    # --- Studios + Study Studio (Master Plan 2 v3, Phase 8, §12/§13) ---
    # Where per-user studio files live (documents, media, games, study
    # exams — real files on disk + a JSON index per studio, NO new DB
    # table: the 15-table pin in test_postgres_ddl_compiles_for_all_tables
    # forbids one). OUTSIDE the repo, never committed.
    # Override with UNIQUE_AI_STUDIO_DIR (tests point it at a tmp dir).
    studio_dir: str = field(
        default_factory=lambda: os.environ.get(
            "UNIQUE_AI_STUDIO_DIR",
            str(Path.home() / ".unique-ai" / "studios"),
        )
    )
    # --- WebAuthn biometrics (Phase 13, plan §12) ---
    # Relying-party id: the hostname the authenticator binds the key
    # to. "localhost" is correct for the desktop app served on
    # localhost:5000. Allowed origins for the ceremony (a ceremony from
    # any other origin is refused — anti-phishing).
    webauthn_rp_id: str = field(default_factory=lambda: os.environ.get("UNIQUE_AI_RP_ID", "localhost"))
    webauthn_allowed_origins: str = field(
        default_factory=lambda: os.environ.get(
            "UNIQUE_AI_ALLOWED_ORIGINS",
            "http://localhost:5000,http://127.0.0.1:5000,"
            "http://localhost:8000,http://127.0.0.1:8000",
        )
    )


def get_settings() -> Settings:
    return Settings()
