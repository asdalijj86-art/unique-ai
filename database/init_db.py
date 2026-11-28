"""Create the UNIQUE AI SQLite database (Master Plan 1, Phase 2).

Usage:
    python -m database.init_db [--database-url sqlite:////tmp/test.db]

Creates all tables defined in ``database/models.py``. Safe to run twice —
existing tables are left untouched. The database file itself is gitignored
and must never be committed (it will hold user data).
"""

from __future__ import annotations

import argparse
import os
import sys

# Allow running from the repo root without installing the package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import Settings
from database.session import init_db


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the UNIQUE AI database.")
    parser.add_argument("--database-url", default=None, help="SQLAlchemy URL (default: from settings/.env)")
    args = parser.parse_args()

    settings = Settings()
    if args.database_url:
        settings.database_url = args.database_url
    init_db(settings)
    print(f"Database initialised: {settings.database_url}")


if __name__ == "__main__":
    main()
