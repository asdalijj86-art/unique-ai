"""Migration-drill CLI (Master Plan 2 v3, Phase 13 — re-audit 2026-12-01,
List 2 item 1; §28 / rows F-5, B-31, B-4).

Dry-run provider swap + export/import round-trip against a STAGING
settings file. Code-side preparation only: no real host move, no paid
service, no sign-ups, no real provider account touched, no real
database touched (both staging databases are temporary files).

Usage (from the repo root):
    # 1. Write a staging settings file (template):
    .venv/bin/python scripts/migration_drill.py --init staging.json
    # 2. Dry-run the swap (target defaults to the file's target_provider):
    .venv/bin/python scripts/migration_drill.py --staging staging.json [--target gemini] [--out drill-report.json]

Exit code 0 = drill ready; 1 = blocked (blockers listed in the report).
Staging keys: when UNIQUE_AI_MEMORY_KEY / UNIQUE_AI_SECRET_KEY are not
set, the CLI generates fresh EPHEMERAL keys for this process only (the
staging databases are temporary files) and says so in the output —
nothing is persisted.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)


def _ensure_ephemeral_staging_keys() -> list[str]:
    """Fresh ephemeral keys for the staging run, process-local only."""
    notes = []
    if not os.environ.get("UNIQUE_AI_MEMORY_KEY"):
        from security.memory_encryption import generate_memory_key

        os.environ["UNIQUE_AI_MEMORY_KEY"] = generate_memory_key()
        notes.append("ephemeral UNIQUE_AI_MEMORY_KEY generated for this staging run (not persisted)")
    if not os.environ.get("UNIQUE_AI_SECRET_KEY"):
        from cryptography.fernet import Fernet

        os.environ["UNIQUE_AI_SECRET_KEY"] = Fernet.generate_key().decode()
        notes.append("ephemeral UNIQUE_AI_SECRET_KEY generated for this staging run (not persisted)")
    return notes


STAGING_TEMPLATE = {
    "provider": "mock",
    "target_provider": "mock",
    "note": (
        "STAGING ONLY — this file is never the live .env. "
        "Set target_provider to the provider the drill should swap to "
        "(e.g. gemini); without a key for it the drill reports the target "
        "as not-configured (a blocker), it never calls it."
    ),
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", help="Staging settings JSON file.")
    parser.add_argument("--target", help="Swap target provider (overrides the file).")
    parser.add_argument("--init", metavar="PATH", help="Write a staging template and exit.")
    parser.add_argument("--out", help="Write the JSON readiness report to this path.")
    args = parser.parse_args(argv)

    if args.init:
        with open(args.init, "w", encoding="utf-8") as handle:
            json.dump(STAGING_TEMPLATE, handle, ensure_ascii=False, indent=2)
        print(f"staging template: {args.init}")
        return 0

    if not args.staging:
        parser.error("--staging is required (or --init to write a template).")

    key_notes = _ensure_ephemeral_staging_keys()
    for note in key_notes:
        print(f"note: {note}")

    from providers.migration import MigrationDrill

    try:
        drill = MigrationDrill(args.staging, target_provider=args.target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"drill refused: {exc}")
        return 1

    report = drill.run()
    payload = report.as_dict()
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        print(f"report: {args.out}")

    print(
        f"migration drill: {report.source_provider} -> {report.target_provider} "
        f"— {'READY' if report.ready else 'BLOCKED'}"
    )
    for step in report.steps:
        print(f"  [{'ok ' if step.get('ok') else 'FAIL'}] {step['step']}: "
              f"{step.get('detail') or step.get('reason') or step.get('error', '')}")
    if report.blockers:
        print("blockers:")
        for blocker in report.blockers:
            print(f"  - {blocker}")
    print(payload["note"])
    return 0 if report.ready else 1


if __name__ == "__main__":
    sys.exit(main())
