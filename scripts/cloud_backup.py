"""Cloud-base backup / restore CLI (Master Plan 2 v3, Phase 2 — cloud
base: T-38, بیک اپ اور ریکوری کام کریں).

The full backup procedure, as a command the owner (or a test) can run:

- ``backup --out FILE`` — build the encrypted full-app backup for
  the owner (memory + permissions + voice settings + integration
  metadata, never secret values) and write it to FILE, together with
  the source version (``git rev-parse HEAD``) and the schema version,
  so a restore can prove which build the backup came from.
- ``restore --in FILE --confirm`` — restore that file into the
  configured database (merge by default, ``--mode replace`` wipes
  first). ``--confirm`` is required — a restore never happens by
  accident. An encrypted backup restores ONLY with the correct
  ``UNIQUE_AI_SECRET_KEY`` (no back door); a wrong key fails loudly.
- ``verify --in FILE`` — check an envelope decrypts + validates,
  without changing any data.

Full source backup is via git (the repo itself is the source
backup; every phase is a saved version — a previous build restores
by checking out its commit). DB + config backups are this file's
job. The restore procedure is documented in
documentation/backup-recovery.md.

Usage (from the repo root):
    .venv/bin/python scripts/cloud_backup.py backup --out backup.json
    .venv/bin/python scripts/cloud_backup.py verify --in backup.json
    .venv/bin/python scripts/cloud_backup.py restore --in backup.json --confirm
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)


def git_head() -> str | None:
    """Current commit SHA, or None when git is unavailable."""
    try:
        out = subprocess.run(
            ["git", "-C", REPO, "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def build_cloud_backup_file(db, settings, path: str, user_id: int) -> dict:
    """Build the owner's full backup and write it to ``path``.

    Returns the envelope (with ``source`` provenance added). The
    file holds the encrypted envelope only — never a secret value.
    """
    from database.migrations import get_schema_version
    from security.backup import build_full_backup

    envelope = build_full_backup(db, user_id)
    envelope["source"] = {
        "git_head": git_head(),
        "schema_version": get_schema_version(db.get_bind()),
        "database_backend": settings.database_backend,
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(envelope, handle, ensure_ascii=False, indent=2)
    return envelope


def restore_cloud_backup_file(db, settings, path: str, user_id: int, mode: str = "merge") -> dict:
    """Restore a backup file into the configured database.

    ``mode`` is ``merge`` (default) or ``replace``. Raises
    BackupValidationError on a bad envelope, a wrong key, or a
    version mismatch — nothing is half-restored.
    """
    from security.backup import restore_full_backup

    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    # The CLI's own --confirm gate already ran in main(); the backup's
    # own id is read from the envelope itself.
    return restore_full_backup(
        db, user_id, payload, mode=mode, confirm=True, backup_id=payload.get("id")
    )


def verify_cloud_backup_file(path: str) -> dict:
    """Decrypt + validate a backup envelope without changing any
    data. Returns {ok, id, encrypted, created_at}."""
    from security.backup import _unwrap_full_backup  # noqa: SLF001 — same package's validator

    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    document = _unwrap_full_backup(payload)
    return {
        "ok": True,
        "id": payload.get("id"),
        "encrypted": bool(payload.get("encrypted")),
        "created_at": payload.get("created_at"),
        "memories": len(document.get("memory", {}).get("memories", [])),
        "conversations": len(document.get("memory", {}).get("conversations", [])),
    }


def _open_owner_session(settings):
    """Open a DB session + resolve the owner user (CLI context)."""
    from database.session import init_db, new_session
    from database.models import User

    init_db(settings)
    db = new_session(settings)
    owner = db.query(User).filter(User.is_owner.is_(True)).first()
    if owner is None:
        db.close()
        raise SystemExit("No owner account exists in this database — register one first.")
    return db, owner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UNIQUE AI cloud-base backup/restore (Phase 2, T-38).")
    sub = parser.add_subparsers(dest="command", required=True)
    backup_p = sub.add_parser("backup", help="Write an encrypted full backup to a file.")
    backup_p.add_argument("--out", required=True)
    restore_p = sub.add_parser("restore", help="Restore a backup file (needs --confirm).")
    restore_p.add_argument("--in", dest="in_path", required=True)
    restore_p.add_argument("--mode", default="merge", choices=["merge", "replace"])
    restore_p.add_argument("--confirm", action="store_true")
    verify_p = sub.add_parser("verify", help="Check a backup file decrypts + validates (no changes).")
    verify_p.add_argument("--in", dest="in_path", required=True)
    args = parser.parse_args(argv)

    from config.settings import get_settings

    settings = get_settings()
    if args.command == "verify":
        try:
            result = verify_cloud_backup_file(args.in_path)
        except Exception as exc:  # bad envelope / wrong key — report, don't crash with a traceback
            print(f"INVALID: {exc}")
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    db, owner = _open_owner_session(settings)
    try:
        if args.command == "backup":
            envelope = build_cloud_backup_file(db, settings, args.out, owner.id)
            print(
                f"Backup {envelope['id']} written to {args.out} "
                f"(encrypted={envelope['encrypted']}, "
                f"git_head={envelope['source']['git_head']}, "
                f"schema_version={envelope['source']['schema_version']})."
            )
            return 0
        # restore
        if not args.confirm:
            print("Refused: restore needs explicit confirmation — pass --confirm.")
            return 2
        result = restore_cloud_backup_file(db, settings, args.in_path, owner.id, mode=args.mode)
        print(f"Restored (mode={args.mode}): {json.dumps(result, ensure_ascii=False)}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
