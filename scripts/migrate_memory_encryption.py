"""Migrate legacy plaintext memory rows to AES-256-GCM (security
audit fix, Defect 1).

Takes a BACKUP FIRST (Fernet-encrypted, via the existing backup
service) and then encrypts every plaintext ``memories.content`` row
in place. Idempotent — re-running changes nothing on rows that are
already encrypted. After the run it prints a raw scan proving zero
plaintext rows remain.

Usage:
    .venv/bin/python scripts/migrate_memory_encryption.py [--user-id N] [--backup-dir DIR] [--scan-only]

- ``--scan-only``: report the raw scan (total / encrypted /
  plaintext / empty) and exit without migrating.
- Without ``--scan-only``: backup, migrate, verify, print the result
  as JSON. Exit code 0 only when zero plaintext rows remain and no
  row failed; otherwise exit 1 and print the failures (safe messages
  only — never memory content).

The memory key comes only from ``UNIQUE_AI_MEMORY_KEY`` in the
environment / ``.env``. Without it the script fails loudly before
touching any row. Never run this against the live database unless the
owner has said so — it rewrites stored memory values (ciphertext for
plaintext, same plaintext back on read).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from config.settings import get_settings  # noqa: E402
from database.session import init_db, new_session  # noqa: E402
from memory.migration import (  # noqa: E402
    migrate_memory_encryption,
    scan_memory_plaintext,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", type=int, default=None)
    parser.add_argument("--backup-dir", default=None)
    parser.add_argument("--scan-only", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    init_db(settings)
    db = new_session(settings)
    try:
        if args.scan_only:
            print(json.dumps(scan_memory_plaintext(db, args.user_id), indent=2))
            return 0
        result = migrate_memory_encryption(
            db, user_id=args.user_id, backup_dir=args.backup_dir
        )
        print(json.dumps(result, indent=2))
        if result["failed"] or not result["zero_plaintext"]:
            return 1
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
