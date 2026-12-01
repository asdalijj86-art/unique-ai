# T-19 / T-30 CORRECTIONS — 2026-12-01 (Phase 13)

**Source:** Master Plan 2 re-audit 2026-12-01 (`master-plan-2-reaudit-2026-12-01.md`),
List 2 items 23 (T-19) and 61 (T-30), §7 items 3–4. **This note corrects
the record; it does NOT rewrite the Phase 12 acceptance document**
(`phase12-acceptance-T1-T39.md`), which stays as written for history.

## T-19 — MapLibre: recorded "PASS (live)" → PARTIAL

**What the Phase 12 acceptance recorded:** T-19 "PASS (live)".

**What the re-audit found (NOT-SUPPORTED as written):**

- OSM raster tiles were **never seen live** — blocked by VM egress in every
  phase; the map `load` event fired and the city layer rendered, but no
  raster tile was ever observed.
- The in-app city search (Nominatim) was **never run live**. Coordinates
  were verified live via Nominatim on 2026-11-30 (Phase 8 §2), but the
  in-app search flow was not run.
- Only **city labels were proven live**: 13/13 named cities, DOM markers
  (`renderCityMarkers`), Phase 8 fix + Phase 11/12 live probes 13/13 and
  16/16.

**Corrected verdict: PARTIAL.** A live PASS needs all three — labels
proven, tiles observed rendered in the live map, in-app search run live
— pinned by `derive_t19_verdict` in
`tests/test_phase8_study_studios_map.py`
(`test_t19_verdict_is_partial_labels_proven_tiles_unverified`).

**New evidence, 2026-12-01:** a raw tile URL
(`https://tile.openstreetmap.org/0/0/0.png`) returned HTTP 200 with a
6,803-byte PNG from this VM during the Phase 13 re-proof (artifact
`t19-result-2026-12-01.json`). That is tile-URL **reachability**, not a
tile **rendered in the live map** — it does not change the verdict. The
verdict becomes a live PASS only when a tile is observed rendered in the
live map AND the in-app search is run live (needs a real network +
live-browser check; the OSM tile behaviour on a real network is List 2
item 25, still open).

**What still has to happen for a live PASS:** (1) open the map in a live
browser on a real network and observe OSM raster tiles rendering;
(2) run the in-app city search live and record the result; (3) attach
screenshots + the search log as the T-19 evidence.

## T-30 — Voice commands: threshold below the plan's bar → fixed, 6/6 PASS

**What the test asserted:** `assert correct >= 5` out of 6 scripted
commands (83.3%) in `tests/test_phase11_performance_security.py`
(`test_t30_scripted_voice_commands_route_correctly`).

**What the plan requires:** the test-matrix T-30 row states a ≥90% bar —
6/6 of the 6 scripted commands. A pass at 5/6 would have failed the
plan's own bar. The actual routed count was also never recorded.

**Fix (Phase 13, 2026-12-01):** the test now asserts the full 6/6
(`correct == len(VOICE_COMMAND_CASES)`) and records the actual
per-command routed count in `t30-result-2026-12-01.json` (path from
`UNIQUE_AI_P13_ARTIFACT_DIR`) and in the pytest log.

**Measured result at the corrected bar: 6/6 routed correctly — PASS.**

| Scripted command | Expected | Routed | Result |
|---|---|---|---|
| یونیکا کو بلاؤ | switch_persona / unica | switch_persona / unica | OK |
| یونیک کو بلاؤ | switch_persona / unique | switch_persona / unique | OK |
| الارم لگا دو، صبح سات بجے، کام کے لیے | set_alarm | set_alarm / alarm | OK |
| ڈاکومنٹ اسٹوڈیو کھولو | open_studio / document | open_studio / document | OK |
| open map | open_studio / map | open_studio / map | OK |
| بس کرو | stop | stop | OK |

**What still has to happen:** nothing for T-30 itself — the bar is now the
plan's bar and the measured result meets it. Any future change to the
voice-command parser must keep this test at 6/6; a 5/6 result is a
SHORTFALL, never a pass.

## Files touched by these corrections

- `tests/test_phase11_performance_security.py` — T-30 assertion 5/6 → 6/6
  + per-command artifact.
- `tests/test_phase8_study_studios_map.py` — T-19 verdict rule +
  `test_t19_verdict_is_partial_labels_proven_tiles_unverified`.
- `master-plan-2-test-matrix-detailed.md` — dated result notes on the
  T-19 and T-30 rows (framework definition unchanged).
- This note. The Phase 12 acceptance document is intentionally untouched.
