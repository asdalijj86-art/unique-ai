"""File-by-file verification of Plan 1 features vs the Phase 12 tree.

Phase 13 worker (re-audit List 2 item 68 / §30 C): the 125-row
traceability matrix (2026-11-29 snapshot) maps every Plan 1 feature,
but no file-by-file verification of those features against the final
tree was ever recorded. This script performs that check at file +
symbol-grep level (no imports, no code execution, stdlib only).

For each of the 33 P1 matrix rows it checks that the implementing
file(s) exist in this tree and that the key symbol / endpoint / marker
exists in them, and records the first matching ``file:line`` as
evidence. Verdicts:

- PASS ......... every required file + symbol found (current tree
                 matches the re-audit Appendix A "Current" status).
- PASS* ........ PASS with a recorded caveat (e.g. a stale detail or
                 an unverified sub-control — see the row note).
- PARTIAL ...... core files/symbols present but a named part of the
                 feature is absent (the absence is itself evidenced).
- MISSING ...... a required file or key symbol is absent. Rows marked
                 "(by design)" are MISSING because the plan says so.
- REMOVED ...... verified absent, as the plan / user order requires.
- SUPERSEDED ... the feature is complete historically but its live
                 rule is superseded by v3 (documentary, not code).

Usage (stdlib only; run from the repo root):

    TMPDIR=~/workspace/.tmp-p13-verify python3 \
        scripts/verify_plan1_file_by_file.py \
        --out-md documentation/plan1-file-verification.md \
        --out-json ~/workspace/.tmp-p13-verify/plan1-verification.json

Exit code 0 means the script itself ran to completion and every row
got a verdict; it does NOT mean every feature passed — read the
totals in the output. The matrix snapshot status and the re-audit
Appendix A "Current" status are recorded per row so a reader can see
exactly where this check agrees or disagrees with either.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EXPECTED_HEAD_PREFIX = "d5e69edf"  # remote master-plan-2-phase12-final-release
MATRIX_PATH = Path(
    "/home/hatch/workspace/goals/unique-ai-project-completion/files"
    "/master-plan-2-v3-traceability-matrix.md"
)


@dataclass
class FileCheck:
    path: str
    patterns: list[str]  # regexes; each must match at least once


@dataclass
class AbsenceCheck:
    """A pattern that must NOT occur under the given paths (files or dirs)."""
    paths: list[str]
    pattern: str
    note: str


@dataclass
class Feature:
    fid: str
    name: str
    matrix_status: str  # 2026-11-29 snapshot status
    expected_current: str  # re-audit Appendix A "Current" status
    kind: str  # exists | partial | missing-by-design | removed | superseded | documentary
    files: list[FileCheck] = field(default_factory=list)
    absence: list[AbsenceCheck] = field(default_factory=list)
    note: str = ""


FEATURES: list[Feature] = [
    Feature("P1-1", "Real desktop app (Electron)", "EXISTS", "EXISTS", "exists",
            [FileCheck("deployment/electron/package.json",
                       [r'"electron": "\^35\.0\.0"', r'"name":'])],
            note="Caret range ^35.0.0, not pinned (blocker E) — install proved 35.7.5."),
    Feature("P1-2", "UNIQUE — male personality", "EXISTS", "EXISTS", "exists",
            [FileCheck("personalities/definitions.py",
                       [r"UNIQUE", r'fallback_voice_id="Salman"'])],
            note="Voice lock: Salman."),
    Feature("P1-3", "UNICA — female personality", "EXISTS", "EXISTS", "exists",
            [FileCheck("personalities/definitions.py",
                       [r"UNICA", r'fallback_voice_id="Sulafat"'])],
            note="Spelling UNICA; old 'Uniqa' not restored."),
    Feature("P1-4", "Equal intelligence, switchable, shared memory",
            "EXISTS", "EXISTS", "exists",
            [FileCheck("core_brain/brain.py", [r"class CoreBrain", r"def chat"]),
             FileCheck("personalities/service.py", [r"active_persona"]),
             FileCheck("memory/service.py", [r"def "])],
            note="Switch keeps conversation/task (T-4 PASS); memory shared (T-8 PASS)."),
    Feature("P1-5", "Default assistant = last preference (was: UNICA)",
            "EXISTS", "EXISTS", "exists",
            [FileCheck("personalities/service.py",
                       [r"active_persona", r"last preference"])],
            note="CONFLICT resolved by user ruling D-3: default = user's last "
                 "preference, UNICA first-run default only."),
    Feature("P1-6", "Voice settings: choice, speed, volume, mute, languages",
            "EXISTS", "EXISTS (caveat)", "exists",
            [FileCheck("voice/settings.py", [r"rate", r"volume", r"pitch"]),
             FileCheck("voice/service.py", [r"language"])],
            note="CAVEAT: rate/volume/pitch/language verified; no discrete "
                 "'mute' symbol found in voice/*.py — the mute control itself "
                 "is unverified (re-audit List 2 item 76)."),
    Feature("P1-7", "Seven agents", "EXISTS", "EXISTS", "exists",
            [FileCheck("agents/roster.py",
                       [r"ORION", r"NOVA", r"PIXEL", r"ATLAS", r"NEXUS",
                        r"QUANTUM", r"CHRONOS"])],
            note="All 7 in the roster docstring + routing table."),
    Feature("P1-8", "All agents equally capable", "EXISTS", "EXISTS", "exists",
            [FileCheck("agents/__init__.py",
                       [r"not restrictions", r"ORION|NOVA|PIXEL"])],
            note="Names are default specialties, not restrictions."),
    Feature("P1-9", "Task engine (split, distribute, monitor, verify)",
            "EXISTS", "EXISTS", "exists",
            [FileCheck("task_engine/engine.py",
                       [r"def ", r"AUDIT_SUBTASK_FAIL"]),
             FileCheck("controller/service.py", [r"def ", r"handoff|route"])],
            note="No-7-way-split rule restated in task_engine/engine.py."),
    Feature("P1-9b", "Recurring tasks (cron-style)", "MISSING", "EXISTS", "exists",
            [FileCheck("background_jobs/queue.py",
                       [r"interval_seconds", r"next_run_at"])],
            note="Built in Phase 12 (was MISSING in the snapshot)."),
    Feature("P1-9c", "Offline task queue", "MISSING", "EXISTS", "exists",
            [FileCheck("background_jobs/queue.py",
                       [r"requires_online", r"def enqueue|class.*Queue"])],
            note="Built in Phase 12 (was MISSING in the snapshot)."),
    Feature("P1-9d", "Failed-task notification to user", "MISSING", "MISSING",
            "missing-by-design",
            [FileCheck("task_engine/engine.py", [r"AUDIT_SUBTASK_FAIL"])],
            [AbsenceCheck(["task_engine", "controller", "backend/main.py"],
                          r"notify_user|send_notification|notify\(",
                          "no user-notification call for failed tasks")],
            note="Error reports are saved only (audit rows); no notification "
                 "endpoint or failure->user-notify call exists. §5 specifies "
                 "no user notification — MISSING, not a defect vs the plan."),
    Feature("P1-10", "One live browser workspace per agent (Playwright)",
            "EXISTS", "EXISTS", "exists",
            [FileCheck("browser/manager.py",
                       [r"profile", r"def open|def navigate|Chromium|chromium"])],
            note="Persistent Chromium contexts, one profile per agent."),
    Feature("P1-11", "Central dashboard", "EXISTS", "EXISTS", "exists",
            [FileCheck("frontend/app.js",
                       [r"openDrawer", r"Studios", r"Study Studio"])],
            note="Dashboard + drawers; item set differs from v2's 14 screens."),
    Feature("P1-12", "Interactive world map (MapLibre)", "EXISTS", "EXISTS", "exists",
            [FileCheck("frontend/app.js", [r"function ensureMapLib"]),
             FileCheck("world_map/tools.py", [r"def "])],
            note="Vendored MapLibre GL JS 5.7.0, OSM tiles, Nominatim."),
    Feature("P1-13", "CORE BRAIN", "EXISTS", "EXISTS", "exists",
            [FileCheck("core_brain/brain.py",
                       [r"class CoreBrain", r"def chat", r"primary_provider"])],
            note="Provider-independent interface; /api/brain/chat live."),
    Feature("P1-14", "Memory system (per-user, per-agent)", "EXISTS", "EXISTS",
            "exists",
            [FileCheck("memory/service.py", [r"def "]),
             FileCheck("database/models.py", [r"class .*Memory|memory", r"Preference"]),
             FileCheck("security/memory_encryption.py", [r"AESGCM", r"mem-v1"])],
            note="AES-256-GCM at rest (see P1-18b)."),
    Feature("P1-15", "Voice system (Whisper + Edge/Gemini + Piper)",
            "EXISTS", "EXISTS", "exists",
            [FileCheck("voice/stt.py", [r"DEFAULT_MODEL"]),
             FileCheck("voice/service.py", [r"def "]),
             FileCheck("voice/offline.py", [r"def |Piper|Whisper"])],
            note="Chain Edge -> Gemini -> Piper; EnergyVAD; barge-in."),
    Feature("P1-16", "Voice providers (Piper/Whisper/Edge/Gemini)",
            "EXISTS", "EXISTS (detail changed)", "exists",
            [FileCheck("voice/stt.py",
                       [r'DEFAULT_MODEL = os\.environ\.get\("UNIQUE_AI_WHISPER_MODEL", "small"\)']),
             FileCheck("personalities/definitions.py",
                       [r"Salman", r"Sulafat"])],
            note="STALE DETAIL: matrix recorded Whisper 'base' (~145 MB); "
                 "shipped default is now 'small' (464 MB) — voice/stt.py. "
                 "Status EXISTS still holds."),
    Feature("P1-16b", "Wake word ('Hey Unique')", "MISSING", "PARTIAL", "partial",
            [FileCheck("voice/wakeword.py",
                       [r'WAKE_WORD = "Hey Unique"', r"def detect_wake_word",
                        r"def strip_wake_word"])],
            note="PARTIAL: transcript-level detection only; live-mic accuracy "
                 "untested (T-11 PARTIAL, no mic in this VM). No dedicated "
                 "on-device wake-word engine."),
    Feature("P1-17", "Eight integrations", "EXISTS", "EXISTS", "exists",
            [FileCheck("integrations/registry.py",
                       [r"whatsapp", r"facebook", r"instagram", r"tiktok",
                        r"youtube", r"gmail", r"drive", r"calendar"])],
            note="All 8 names in the registry; real connections need "
                 "credentials (T-33 NEEDS-CREDENTIALS)."),
    Feature("P1-17b", "TikTok/YouTube direct video publishing",
            "MISSING (by design)", "MISSING (by design)", "missing-by-design",
            [FileCheck("integrations/tiktok.py", [r"available=False"]),
             FileCheck("integrations/youtube.py", [r"available=False"])],
            note="Both publish_video available=False, drafts refused. "
                 "Matches v3 §16 honest rule — by design, not a defect."),
    Feature("P1-18", "Security: Master Lock, biometrics, agent permissions",
            "EXISTS", "EXISTS", "exists",
            [FileCheck("security/lock.py", [r"Master", r"423|LOCKED"]),
             FileCheck("security/webauthn.py", [r"def |class "]),
             FileCheck("security/permissions.py", [r"def |class "]),
             FileCheck("backend/main.py", [r"HTTP_423_LOCKED"])],
            note="Master Lock + 423; WebAuthn module present, live biometrics "
                 "untested."),
    Feature("P1-18b", "AES-GCM memory encryption", "EXISTS", "EXISTS", "exists",
            [FileCheck("security/memory_encryption.py",
                       [r"AESGCM", r"mem-v1", r"AES-256-GCM"])],
            note="AES-256-GCM, per-record nonce, mem-v1: prefix."),
    Feature("P1-18c", "API Lock (named feature)", "EXISTS", "EXISTS", "exists",
            [FileCheck("backend/main.py", [r"HTTP_423_LOCKED"]),
             FileCheck("security/lock.py", [r"Master"])],
            note="Master Lock IS the API Lock implementation (HTTP 423), by "
                 "design; no separate 'API Lock' feature."),
    Feature("P1-19", "Account deletion", "REMOVED (by design)", "EXISTS", "exists",
            [FileCheck("security/account_deletion.py",
                       [r"class AccountDeletionError", r"account\.deletion_requested"]),
             FileCheck("backend/main.py",
                       [r"/api/v1/account/delete/request",
                        r"/api/v1/account/delete/confirm",
                        r"/api/v1/account/delete/cancel"])],
            note="Built per ruling E.2 after the snapshot (was REMOVED by "
                 "design in Plan 1); T-23 PASS."),
    Feature("P1-20", "File management", "PARTIAL", "EXISTS", "exists",
            [FileCheck("studios/documents.py",
                       [r"def create_document", r"def render_pdf",
                        r"def supported_document_formats",
                        r"def export_document_office",
                        r"def list_documents", r"def delete_document"]),
             FileCheck("studios/media.py",
                       [r"def probe_file", r"def store_upload",
                        r"def list_media", r"def delete_media"]),
             FileCheck("studios/office.py",
                       [r"def extract_docx", r"def extract_xlsx",
                        r"def extract_pptx", r"def create_docx",
                        r"def create_xlsx", r"def create_pptx"])],
            note="RE-ADJUDICATED Phase 13 (2026-12-01): the re-audit's two "
                 "named deficiencies are closed by the Phase 13 docs "
                 "package — Word/Excel/PowerPoint handling now exists "
                 "(studios/office.py + export registry in "
                 "studios/documents.py) and render_pdf is exercised in "
                 "tests/test_phase13_documents.py (T-34). The remaining "
                 "phrase ('no Document-Studio-grade management') has no "
                 "checkable remainder: create/edit/list/get/delete/export "
                 "exist for documents and upload/list/metadata/delete/"
                 "probe/store/edit exist for media; the studios spec "
                 "check (item 27) found Document Studio verified 1:1 on "
                 "constants with only the Word gap, now closed. Matrix "
                 "status stays PARTIAL (the 2026-11-29 snapshot); current "
                 "status is EXISTS."),
    Feature("P1-21", "Automation + scheduling (CHRONOS)", "PARTIAL", "PARTIAL",
            "partial",
            [FileCheck("voice/alarm.py", [r"class AlarmService"]),
             FileCheck("agents/roster.py", [r"CHRONOS"])],
            [AbsenceCheck(["cloud"],
                          r"background_jobs|run_job|schedule",
                          "no cloud-side task execution in cloud/")],
            note="PARTIAL: alarm/scheduler code exists (T-21 PASS); fires only "
                 "while the laptop is on and the app is open; cloud/ holds "
                 "only providers.py + wake.py."),
    Feature("P1-22", "Stack: Python/FastAPI + Electron + MapLibre + SQLite",
            "EXISTS", "EXISTS", "exists",
            [FileCheck("backend/main.py", [r"FastAPI"]),
             FileCheck("deployment/electron/package.json", [r'"electron"']),
             FileCheck("database/providers.py", [r"SQLite|sqlite", r"PostgreSQL|postgres"]),
             FileCheck("frontend/app.js", [r"ensureMapLib"])],
            note="DB tension persists in softened form: SQLite default, "
                 "Postgres via DATABASE_URL, no live Neon."),
    Feature("P1-23", "14 phases, in strict order", "EXISTS", "SUPERSEDED",
            "superseded", [],
            note="14 Plan-1 phases completed historically; superseded as a "
                 "live rule by v3's 12 phases (Phase 12 pushed at d5e69edf, "
                 "this tree's HEAD — see the HEAD check below)."),
    Feature("P1-24", "Blueprint Lock", "EXISTS", "EXISTS", "documentary",
            [FileCheck("documentation/security.md", [r"."]),
             FileCheck("documentation/task-engine.md", [r"."])],
            note="Governance in v3 §29; the 125-row matrix is the per-feature "
                 "record. Matrix file itself checked separately (see HEAD / "
                 "matrix note below)."),
    Feature("P1-25", "24/7 availability (code-ready)", "EXISTS", "EXISTS", "exists",
            [FileCheck("cloud/wake.py",
                       [r"def describe_sleep_behaviour",
                        r"free_servers_sleep"])],
            note="Code-ready only, honest wording; no deployment (T-25 "
                 "UNTESTED). True 24/7 ≈ $14/mo minimum."),
    Feature("P1-26", "Remove ALL old things, work ONLY per the plan",
            "REMOVED", "REMOVED", "removed", [],
            [AbsenceCheck(["backend", "frontend", "studios", "agents",
                           "core_brain", "integrations", "voice", "security"],
                          r"\bcanva\b|Microsoft 365|microsoft365",
                          "old tools (Canva, Microsoft 365-style) absent "
                          "(HTML5 'canvas' mentions excluded by word boundary)"),
             AbsenceCheck(["."],
                          r"^client/",
                          "old React client/ tree absent")],
            note="Old front removed (Plan 1 Phase 9); old tools not restored. "
                 "Vintage question (which era's features count) still open — "
                 "see re-audit List 2 item 71."),
]


def repo_head() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO,
                             capture_output=True, text=True, timeout=30)
        return out.stdout.strip()
    except Exception:
        return ""


def search_file(path: Path, pattern: str) -> int | None:
    """First 1-based line matching regex, or None."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(pattern, line):
            return i
    return None


def search_scope(paths: list[str], pattern: str) -> list[str]:
    """All file:line hits for regex under the given repo-relative paths."""
    hits: list[str] = []
    rx = re.compile(pattern, re.IGNORECASE)
    for rel in paths:
        p = REPO / rel
        targets: list[Path] = []
        if p.is_dir():
            targets = [q for q in p.rglob("*") if q.is_file()
                       and q.suffix in (".py", ".js", ".ts", ".tsx", ".md", ".json")]
            # "client/" absence check: match a top-level dir name instead.
            if rel == ".":
                targets = []
        elif p.is_file():
            targets = [p]
        for q in targets:
            try:
                text = q.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{q.relative_to(REPO)}:{i}")
    # Special case: top-level directory existence check for "^client/".
    if pattern == r"^client/":
        if (REPO / "client").exists():
            hits.append("client/ (directory exists)")
    return hits


def check_feature(f: Feature) -> dict:
    evidence: list[str] = []
    problems: list[str] = []
    gap_confirmations: list[str] = []
    for fc in f.files:
        path = REPO / fc.path
        if not path.exists():
            problems.append(f"FILE MISSING: {fc.path}")
            continue
        for pat in fc.patterns:
            line = search_file(path, pat)
            if line is None:
                problems.append(f"SYMBOL MISSING: {fc.path} :: /{pat}/")
            else:
                evidence.append(f"{fc.path}:{line} :: /{pat}/")
    for ab in f.absence:
        hits = search_scope(ab.paths, ab.pattern)
        if f.kind in ("missing-by-design", "removed", "partial"):
            if hits:
                if f.kind == "partial":
                    problems.append(
                        f"EXPECTED-ABSENT pattern FOUND ({ab.note}): "
                        + "; ".join(hits[:5]))
                else:
                    problems.append(
                        f"EXPECTED-ABSENT pattern FOUND ({ab.note}): "
                        + "; ".join(hits[:5]))
            else:
                gap_confirmations.append(f"absent as expected: {ab.note}")
        else:
            if hits:
                problems.append(f"UNEXPECTED hits for /{ab.pattern}/: "
                                + "; ".join(hits[:5]))
    if f.kind == "exists":
        verdict = "PASS" if not problems else "FAIL"
    elif f.kind == "partial":
        verdict = "PARTIAL" if not problems else "FAIL"
    elif f.kind == "missing-by-design":
        verdict = "MISSING" if not problems else "FAIL"
    elif f.kind == "removed":
        verdict = "REMOVED" if not problems else "FAIL"
    elif f.kind == "superseded":
        verdict = "SUPERSEDED"
    elif f.kind == "documentary":
        verdict = "PASS" if not problems else "FAIL"
    else:  # pragma: no cover
        verdict = "FAIL"
    if verdict == "PASS" and f.note.startswith("CAVEAT"):
        verdict = "PASS*"
    return {
        "id": f.fid, "name": f.name, "matrix_status": f.matrix_status,
        "expected_current": f.expected_current, "verdict": verdict,
        "evidence": evidence, "problems": problems,
        "gap_confirmations": gap_confirmations, "note": f.note,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-md", default="documentation/plan1-file-verification.md")
    ap.add_argument("--out-json", default=None)
    args = ap.parse_args()

    head = repo_head()
    head_ok = head.startswith(EXPECTED_HEAD_PREFIX)
    matrix_exists = MATRIX_PATH.exists()

    results = [check_feature(f) for f in FEATURES]
    totals: dict[str, int] = {}
    for r in results:
        totals[r["verdict"]] = totals.get(r["verdict"], 0) + 1
    agree = sum(1 for r in results
                if r["verdict"] in ("PASS", "PASS*")
                and r["expected_current"].startswith("EXISTS"))
    agree += sum(1 for r in results
                 if r["verdict"] == "PARTIAL"
                 and r["expected_current"] == "PARTIAL")
    agree += sum(1 for r in results
                 if r["verdict"] == "MISSING"
                 and "MISSING" in r["expected_current"])
    agree += sum(1 for r in results
                 if r["verdict"] == "REMOVED"
                 and r["expected_current"] == "REMOVED")
    agree += sum(1 for r in results
                 if r["verdict"] == "SUPERSEDED"
                 and r["expected_current"] == "SUPERSEDED")

    lines: list[str] = []
    lines.append("# Plan 1 — file-by-file verification vs the Phase 12 tree")
    lines.append("")
    lines.append("Re-audit List 2 item 68 (§30 C). Method: file + symbol grep "
                 "(no imports, no code execution, stdlib only) by "
                 "`scripts/verify_plan1_file_by_file.py` — one row per Plan 1 "
                 "feature (the 33 P1 rows of "
                 "`master-plan-2-v3-traceability-matrix.md`).")
    lines.append("")
    lines.append(f"- Repo HEAD: `{head or 'unknown'}` "
                 f"(expected prefix `{EXPECTED_HEAD_PREFIX}`: "
                 f"{'MATCH' if head_ok else 'MISMATCH — tree is not the Phase 12 head'})")
    lines.append(f"- Matrix file present at the goals path: "
                 f"{'yes' if matrix_exists else 'NO — matrix status column '
                  'could not be re-read from the file; snapshot statuses '
                  'below are as quoted in the re-audit'}")
    lines.append(f"- Rows checked: {len(results)}")
    lines.append("- Totals: " + ", ".join(
        f"{k}={v}" for k, v in sorted(totals.items())))
    lines.append(f"- Agreement with the re-audit Appendix A 'Current' "
                 f"status: {agree}/{len(results)} rows")
    readjudicated = [r["id"] for r in results
                     if "RE-ADJUDICATED" in r["note"]]
    if readjudicated:
        lines.append(f"- Re-adjudicated vs Appendix A (Phase 13, see row "
                     f"notes — the agreement count above includes these "
                     f"rows under their new expected status): "
                     f"{', '.join(readjudicated)}")
    lines.append("")
    lines.append("Verdict meanings: **PASS** — every required file + symbol "
                 "found. **PASS\\*** — PASS with a recorded caveat. **PARTIAL** "
                 "— core present, a named part absent (absence evidenced). "
                 "**MISSING** — required file/symbol absent ('(by design)' "
                 "where the plan says so). **REMOVED** — verified absent as "
                 "required. **SUPERSEDED** — complete historically, live rule "
                 "superseded by v3. **FAIL** — this check disagrees with the "
                 "expected status (investigate the row).")
    lines.append("")
    lines.append("| ID | Feature | Matrix (2026-11-29) | Expected now (re-audit App. A) | "
                 "Verdict | Evidence (file:line) |")
    lines.append("|---|---|---|---|---|---|")
    for r in results:
        ev = "; ".join(r["evidence"]) if r["evidence"] else "—"
        if r["problems"]:
            ev += " **PROBLEMS:** " + "; ".join(r["problems"])
        if r["gap_confirmations"]:
            ev += " [" + "; ".join(r["gap_confirmations"]) + "]"
        lines.append(f"| {r['id']} | {r['name']} | {r['matrix_status']} | "
                     f"{r['expected_current']} | **{r['verdict']}** | {ev} |")
    lines.append("")
    lines.append("## Row notes")
    lines.append("")
    for r in results:
        lines.append(f"- **{r['id']}** — {r['note']}")
    lines.append("")
    lines.append("## What this check does NOT prove")
    lines.append("")
    lines.append("- It proves files + key symbols exist (or are absent); it "
                 "does not run the code, so it does not prove runtime "
                 "behaviour, live accuracy, or on-device results. Those are "
                 "the acceptance tests' (T-1..T-39) job.")
    lines.append("- P1-23 SUPERSEDED is documentary: the 14 Plan-1 phases "
                 "are a historical fact (master-plan-1 branch, head "
                 "`c1548b63`); the live rule is v3's 12 phases.")
    lines.append("- P1-24 PASS is documentary + file-level: the governance "
                 "record is the matrix + phase reports, which live outside "
                 "this repo tree.")
    md = "\n".join(lines) + "\n"

    out_md = REPO / args.out_md
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(md, encoding="utf-8")

    payload = {"head": head, "head_expected_prefix": EXPECTED_HEAD_PREFIX,
               "head_match": head_ok, "matrix_file_present": matrix_exists,
               "totals": totals, "agreement_with_reaudit_appendix_a": agree,
               "rows": results}
    if args.out_json:
        Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_json).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8")

    print(f"rows={len(results)} totals={totals} "
          f"agreement={agree}/{len(results)} head_match={head_ok}")
    for r in results:
        print(f"{r['id']}: {r['verdict']} "
              f"(expected {r['expected_current']})")
    print(f"wrote {out_md}")
    if args.out_json:
        print(f"wrote {args.out_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
