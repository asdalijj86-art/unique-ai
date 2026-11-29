"""Client secrets scan (Master Plan 2 v3, Phase 2 — cloud base: T-27).

NO secret keys in the client — ever. This script scans the client
code shipped to the browser for anything that looks like a hardcoded
secret: API keys, provider tokens, passwords, or bearer tokens.
Scanned files (Phase 3): ``frontend/app.js``, ``frontend/index.html``,
``frontend/styles.css``, ``frontend/manifest.webmanifest`` and
``frontend/sw.js``. Directories passed by mistake are skipped, not
crashed on (Phase 3 fix for the Phase 2 IsADirectoryError wart).

What is NOT flagged:
- the login/register forms reading ``password`` from their own input
  fields (a value the user types, never a literal in the code);
- the dashboard line that only DISPLAYS whether stored secrets are
  encrypted ("Stored secrets encrypted: Yes/No") — a status label,
  not a secret;
- ``frontend/vendor/`` (the vendored MapLibre library — third-party
  code, scanned separately by the test suite's vendor note, not by
  this script; it is minified library code, not our client code).

Exit code 0 = clean, 1 = findings (printed as file:line: match).
Used by ``tests/test_phase2_cloud_base.py`` (T-27) and runnable by hand:
    .venv/bin/python scripts/scan_client_secrets.py
"""

from __future__ import annotations

import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Patterns that must never appear as literals in client code.
PATTERNS = (
    ("api_key assignment", re.compile(r"""api[_-]?key\s*[:=]\s*["'][A-Za-z0-9_\-]{8,}["']""", re.IGNORECASE)),
    ("apikey assignment", re.compile(r"""apikey\s*[:=]\s*["'][A-Za-z0-9_\-]{8,}["']""", re.IGNORECASE)),
    ("GEMINI_API_KEY literal", re.compile(r"GEMINI_API_KEY\s*[:=]")),
    ("secret assignment", re.compile(r"""secret\s*[:=]\s*["'][A-Za-z0-9_\-]{8,}["']""", re.IGNORECASE)),
    ("password literal", re.compile(r"""password\s*[:=]\s*["'][^"']{4,}["']""", re.IGNORECASE)),
    ("OpenAI-style key", re.compile(r"sk-[A-Za-z0-9]{16,}")),
    ("AWS access key id", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Slack/chat token", re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("hardcoded bearer token", re.compile(r"""Bearer\s+[A-Za-z0-9_\-\.]{16,}""")),
    ("private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)

DEFAULT_FILES = (
    os.path.join(REPO, "frontend", "app.js"),
    os.path.join(REPO, "frontend", "index.html"),
    os.path.join(REPO, "frontend", "styles.css"),
    os.path.join(REPO, "frontend", "manifest.webmanifest"),
    os.path.join(REPO, "frontend", "sw.js"),
)


def scan_files(paths: tuple[str, ...] = DEFAULT_FILES) -> list[dict]:
    """Scan ``paths`` for secret patterns. Returns a list of findings:
    {file, line, pattern}. Empty list = clean."""
    findings: list[dict] = []
    for path in paths:
        if os.path.isdir(path):
            # Directories are not scannable files (Phase 2 wart: this
            # used to crash with IsADirectoryError). Skip, do not fail.
            continue
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as handle:
            for lineno, line in enumerate(handle, start=1):
                for name, pattern in PATTERNS:
                    if pattern.search(line):
                        findings.append(
                            {"file": path, "line": lineno, "pattern": name}
                        )
    return findings


def main(argv: list[str] | None = None) -> int:
    paths = tuple(argv) if argv else DEFAULT_FILES
    findings = scan_files(paths)
    if not findings:
        print("Client secrets scan: clean — no secret keys in the client.")
        return 0
    for finding in findings:
        print(f"{finding['file']}:{finding['line']}: {finding['pattern']}")
    print(f"Client secrets scan: {len(findings)} finding(s) — fix before shipping.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or None))
