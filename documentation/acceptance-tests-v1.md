# OLD 10 ACCEPTANCE TESTS — FULL DEFINITIONS (v1 §19)

**Date:** 2026-12-01 (Phase 13) · **Closes:** re-audit 2026-12-01, List 2 item 67
("Old 10 acceptance tests, detailed definition + #5/#7/#9 full conditions:
NEVER PRODUCED — Phase 1 §7: 'only v1 §19 one-liners; test 9 has nothing
at all'").

**Sources (quoted, never invented):**

- The v1 one-liners: `master-plan-2-unique-ai-development.md` §19
  ("Acceptance Tests"), items 1–10, quoted verbatim below.
- The full conditions: v3 §27 "mandatory" items 1–10, as detailed in
  `master-plan-2-test-matrix-detailed.md` (T-1–T-10) and reconciled in
  `master-plan-2-v3-amendments.md` §B.5 — the reconciled 39-item list
  (user decision 9, 2026-11-29) maps the old 10 onto T-1–T-10 unchanged.
  Where v3 §27's own wording is quoted, it is marked as such.
- **Threshold convention (from the test matrix, framework rule 2):**
  where the plan gives no number, the pass criterion is an INITIAL
  threshold, marked "(initial)". No bar is invented silently. The v1
  plan gives NO number for any of the 10 — every number below comes
  from v3 §27 / the detailed matrix and is marked where it is initial.

**Status column:** the recorded verdict as of the re-audit 2026-12-01
(Appendix B). "SUPPORTED" = the verdict is accurate as written;
"PARTIALLY-SUPPORTED" = recorded as PASS but the pass rests on
in-process/static substitutes for live/on-device criteria.

---

## Old test 1 — معاون پلیٹ فارمز پر ایپلیکیشن کامیابی سے چل سکے۔

- **v1 §19 one-liner (verbatim):** «معاون پلیٹ فارمز پر ایپلیکیشن کامیابی سے چل سکے۔»
- **Reconciled as:** T-1 (v3 §27 mandatory 1).
- **Method:** Build/package the app for every approved platform in the
  corrected §19 order (Chromebook PWA, Web + PWA, Windows 11, macOS +
  Linux, Windows 10, Windows 8/8.1 light web). Install and launch on each
  target (real device where available; representative environment
  otherwise, named in the evidence). On each, run the smoke suite: sign
  in, dashboard loads, one chat round-trip, one agent call.
- **Pass criterion:** The app installs and launches on EVERY approved
  platform with no platform-specific crash, and the smoke suite is green
  on each. Any platform that cannot be tested on real hardware is marked
  UNTESTED for that platform, not passed. (The plan states no numeric
  threshold for this test.)
- **Failure handling:** The failing platform is blocked from release;
  defect filed with platform, build log and crash trace; re-tested from a
  fresh install after the fix.
- **Evidence:** Per-platform install + launch log, smoke results, one
  screenshot per platform.
- **Recorded status (re-audit 2026-12-01):** PARTIAL — SUPPORTED as
  written. Windows 11/macOS untested-on-device; NSIS installer and macOS
  dmg cannot be built in this VM. (One cited reason in the Phase 12
  acceptance — "stale mac .blockmap not regenerated" — is FALSE; the
  blockmap was regenerated. See re-audit §7.1.)

## Old test 2 — ایک ہی اکاؤنٹ مختلف ڈیوائسز پر کام کرے۔

- **v1 §19 one-liner (verbatim):** «ایک ہی اکاؤنٹ مختلف ڈیوائسز پر کام کرے۔»
- **Reconciled as:** T-2 (v3 §27 mandatory 2).
- **Method:** Create one account on device A. Sign in with the same
  account on device B. Create memory and a task on A; check they appear
  on B after sync. Edit the same record on both while offline, reconnect,
  and check the conflict path (see T-24).
- **Pass criterion:** The same account signs in on ≥2 devices; shared
  memory and tasks are visible on both after sync; no data is lost in
  either direction. (The plan states no numeric threshold for this test.)
- **Failure handling:** Sync log preserved; losing version must be
  recoverable (see T-24); fix and re-test the full two-device flow.
- **Evidence:** Sync logs and before/after state dumps from both devices.
- **Recorded status (re-audit 2026-12-01):** PASS (simulation) —
  PARTIALLY-SUPPORTED. The real two-device flow needs his laptop; only
  the simulation ran.

## Old test 3 — UNIQUE اور UNICA دونوں دستیاب ہوں۔

- **v1 §19 one-liner (verbatim):** «UNIQUE اور UNICA دونوں دستیاب ہوں۔»
- **Reconciled as:** T-3 (v3 §27 mandatory 3).
- **Method:** With the default set to the user's last preference, invoke
  each assistant by name in separate sessions. Verify each answers in its
  own voice and personality. Switch the default and repeat.
- **Pass criterion:** Both assistants respond; their voices are distinct
  (different voice IDs, confirmed in configuration); a conversation
  continues correctly after switching the default. (The plan states no
  numeric threshold for this test.)
- **Failure handling:** Block; fix the assistant routing/voice assignment;
  re-test both assistants from scratch.
- **Evidence:** Session logs, voice-ID records for both assistants, one
  audio sample per assistant.
- **Recorded status (re-audit 2026-12-01):** PASS — PARTIALLY-SUPPORTED.
  Both assistants answer with distinct voice IDs; voice distinction by
  ear / native-listener check was not run.

## Old test 4 — دونوں شخصیات کے درمیان سوئچ کرنے سے کام ضائع نہ ہو۔

- **v1 §19 one-liner (verbatim):** «دونوں شخصیات کے درمیان سوئچ کرنے سے کام ضائع نہ ہو۔»
- **Reconciled as:** T-4 (v3 §27 mandatory 4).
- **Method:** Start a multi-turn task with one assistant (e.g. research +
  file draft). Mid-task, switch to the other assistant. Ask it to continue
  the same task. Compare conversation history and task state before and
  after the switch.
- **Pass criterion:** Full conversation history and task state are present
  after the switch; no message or task step is dropped or duplicated.
  (The plan states no numeric threshold for this test.)
- **Failure handling:** State-diff report (before/after snapshots) attached
  to the defect; fix; re-test.
- **Evidence:** State snapshots before and after the switch.
- **Recorded status (re-audit 2026-12-01):** PASS — SUPPORTED. Mid-task
  switch, 6 messages in order, 5 tasks, no drop/dupe.

## Old test 5 — ساتوں ایجنٹس الگ شناخت اور ورک اسپیس کے ساتھ کام کریں۔

- **v1 §19 one-liner (verbatim):** «ساتوں ایجنٹس الگ شناخت اور ورک اسپیس کے ساتھ کام کریں۔»
- **Reconciled as:** T-5 (v3 §27 mandatory 5).
- **Method:** Invoke each of the seven agents (ORION, NOVA, PIXEL, ATLAS,
  NEXUS, QUANTUM, CHRONOS). For each, check: separate identity profile,
  separate live browser workspace, separate work history.
- **Pass criterion:** All 7 agents are distinct; each has its own
  workspace (own profile directory / session) and its own history; no
  agent can read another agent's workspace or session. (The plan states
  no numeric threshold for this test.)
- **Failure handling:** Block; fix the workspace separation; re-test all
  seven agents.
- **Evidence:** Workspace listing (per-agent directories/profiles) and one
  invocation log per agent.
- **Recorded status (re-audit 2026-12-01):** PASS — PARTIALLY-SUPPORTED.
  7 distinct workspaces proven; live-browser aspects of the roster were
  not re-run live in the acceptance. (Phase 13 re-runs the live proofs:
  `tests/test_phase13_live_workspaces.py`, items 11–12.)

## Old test 6 — تمام ایجنٹس ضرورت کے مطابق ایک دوسرے سے تعاون کر سکیں۔

- **v1 §19 one-liner (verbatim):** «تمام ایجنٹس ضرورت کے مطابق ایک دوسرے سے تعاون کر سکیں۔»
- **Reconciled as:** T-6 (v3 §27 mandatory 6).
- **Method:** Run a multi-agent task end-to-end (e.g. ORION researches,
  ATLAS files the result, CHRONOS schedules the follow-up). Trace the
  handoff chain in the Controller log.
- **Pass criterion:** The task completes through ≥2 agents with a correct
  handoff at each step, and the final result is delivered back to the
  central assistant. (The plan states no numeric threshold for this test.)
- **Failure handling:** Handoff trace attached to the defect; retry /
  reassignment limits respected (see T-7); fix; re-test.
- **Evidence:** Controller log and handoff trace for the task.
- **Recorded status (re-audit 2026-12-01):** PASS — SUPPORTED. Handoff
  trace ORION→NOVA, ORION→ATLAS→CHRONOS.

## Old test 7 — مرکزی Agent Controller کاموں کی تقسیم اور نگرانی کرے۔

- **v1 §19 one-liner (verbatim):** «مرکزی Agent Controller کاموں کی تقسیم اور نگرانی کرے۔»
- **Reconciled as:** T-7 (v3 §27 mandatory 7).
- **Method:** Submit tasks of varied types (research, web, file, coding,
  data, scheduling, social) and varied load. Check routing to the correct
  agent, progress visibility, and behaviour when one agent fails (limited
  retry, then reassignment).
- **Pass criterion:** Routing is correct for every task type; progress is
  visible to the user; a single agent's failure does not stop the system;
  retries stay within the stated limit. (The plan states no numeric
  threshold for this test; the retry limit itself — 1 retry, max 2
  attempts, then reassignment — is stated in v3 §5.)
- **Failure handling:** Controller log analysis attached; fix routing or
  retry logic; re-test the full task set.
- **Evidence:** Controller logs and the routing table for the test task set.
- **Recorded status (re-audit 2026-12-01):** PASS — PARTIALLY-SUPPORTED.
  Controller verification proven in-process; live/on-device criteria
  substituted.

## Old test 8 — مشترکہ میموری مختلف ڈیوائسز پر ہم آہنگ ہو۔

- **v1 §19 one-liner (verbatim):** «مشترکہ میموری مختلف ڈیوائسز پر ہم آہنگ ہو۔»
- **Reconciled as:** T-8 (v3 §27 mandatory 8).
- **Method:** Write a memory via one assistant/agent/device; read it via
  another assistant/agent/device. Repeat across the four memory tiers
  (conversation, user, agent, shared cloud). Check encrypted-at-rest
  storage (AES-256-GCM) in the database.
- **Pass criterion:** The memory is identical for every reader within the
  sync window; a conflicting edit is detected and the losing version is
  preserved and restorable; stored memory is ciphertext only in the
  database. (The plan states no numeric threshold for this test.)
- **Failure handling:** Conflict log attached; fix; re-test across all
  four tiers.
- **Evidence:** Memory dumps from each reader, sync logs, one raw database
  read showing ciphertext only.
- **Recorded status (re-audit 2026-12-01):** PASS — PARTIALLY-SUPPORTED.
  Memory written once, read identically, ciphertext-only; the four-tier
  cross-read was not re-proven in the Phase 12 acceptance. **Phase 13
  re-proof:** `tests/test_phase13_memory_crossread.py` re-proves the
  cross-read (write once via one tier/session, read identically via the
  other three tiers; raw `SELECT` shows ciphertext-only).

## Old test 9 — کم اور زیادہ طاقت والے کمپیوٹرز پر مناسب کارکردگی ملے۔

- **v1 §19 one-liner (verbatim):** «کم اور زیادہ طاقت والے کمپیوٹرز پر مناسب کارکردگی ملے۔»
- **Note on the source:** this is the test Phase 1 §7 flagged as having
  "nothing at all" beyond the one-liner. Its full conditions below come
  from v3 §27 mandatory 9 (Adaptive Performance), as reconciled — v1
  gives no method, no threshold and no evidence for it, and none is
  invented here beyond what v3 §27 states.
- **Reconciled as:** T-9 (v3 §27 mandatory 9).
- **Method:** Run the app on a low-resource profile (limited RAM/CPU/
  storage and slow network — the Chromebook's measured limits are the
  reference). Check that light mode engages, model selection adapts,
  background work is throttled, and non-essential processes stop.
- **Pass criterion (initial):** The UI stays responsive — user-visible
  actions respond within 2 seconds on the low-end profile; heavy models
  are not forced onto the device; no out-of-memory failure during a
  30-minute session. (Both the 2-second bar and the 30-minute session are
  INITIAL thresholds from the detailed matrix, to be confirmed against a
  measured run on real low-end hardware — not yet measured.)
- **Failure handling:** Resource profiles (RAM/CPU/storage/network) logged
  with the defect; fix the adaptation logic; re-test on the same profile.
- **Evidence:** Resource measurements and the mode-switch log for the
  session.
- **Recorded status (re-audit 2026-12-01):** PASS — PARTIALLY-SUPPORTED.
  Throttle gap closed (real caller in `background_jobs/queue.py`);
  thresholds unit-pinned, not tuned on real low-end hardware; no timed
  30-minute low-end session measured.

## Old test 10 — تمام معاون پلیٹ فارمز پر مطابقت اور سیکیورٹی ٹیسٹ کامیاب ہوں۔

- **v1 §19 one-liner (verbatim):** «تمام معاون پلیٹ فارمز پر مطابقت اور سیکیورٹی ٹیسٹ کامیاب ہوں۔»
- **Reconciled as:** T-10 (v3 §27 mandatory 10).
- **Method:** Run the full security test suite (362 tests at Plan 1 head
  `c1548b63`, including the 29 security tests) plus auth/session/audit
  checks, on every platform build. Check: no secrets in client code,
  Master Lock blocks protected mutations with HTTP 423, audit logs are
  written, encrypted backups restore only with the key.
- **Pass criterion:** ALL security tests pass on every platform build; no
  secret key is present in client code (grep scan clean); Master Lock
  behaviour verified live; audit logs present for protected actions.
  (The "ALL" bar is the plan's own wording — no numeric threshold is
  added.)
- **Failure handling:** Release blocked. Fix; full security suite re-run
  from scratch on all platforms. A security failure is never waived.
- **Evidence:** Full suite output per platform, secrets-scan result, live
  Master Lock check log, audit-log samples.
- **Recorded status (re-audit 2026-12-01):** PASS — SUPPORTED. Security
  suite 51/51, RC=0 (builder + verifier).

---

## Coverage note

All 10 old tests now have full conditions. They are the same 10 items as
T-1–T-10 in the reconciled 39-test framework — the old tests are not a
separate suite; this document is their detailed definition, which the
re-audit found missing. The governing framework remains the 39-test
matrix (`master-plan-2-test-matrix-detailed.md`), approved by the user
(decision 9).
