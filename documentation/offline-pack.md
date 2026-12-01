# OFFLINE PACK — single-pack definition (Phase 13, 2026-12-01)

**Closes:** re-audit 2026-12-01, List 2 item 52 ("Full offline models as a
single pack: UNTESTED — 'full offline pack: untested (no single pack
defined)'", T-26 table; row F-9 PARTIAL — 4 of 5 ways measured).
**Status:** DEFINED + measured on disk in this VM. The pack as a single
installed unit is still UNTESTED end-to-end on a fresh machine — this
document defines it; the fresh-install test is the remaining step (see
"Still open" below). **Nothing in this pack is downloaded by the
definition work** — sizes below are measured from disk where the files
exist, stated where they do not.

## What the pack is

One offline pack = every model + asset the app needs to run fully
offline (local memory, local tasks, Piper, Whisper, alarm, Master Lock,
local files, map rendering, PWA shell). Install it once on a machine
and the app works with the network off. Generated manifest:
`scripts/offline_pack_manifest.py` (run it for the machine's own
numbers — the table below is this VM, 2026-12-01).

## Contents + sizes (measured 2026-12-01, this VM)

| # | Entry | Size (bytes) | Size source | Present here |
|---|---|---|---|---|
| 1 | Whisper `tiny` — `Systran/faster-whisper-tiny`, `model.bin` | 75,538,270 (~72.0 MiB) | measured | yes |
| 2 | Whisper `base` — `Systran/faster-whisper-base`, `model.bin` | 145,217,532 (~138.5 MiB) | measured | yes |
| 3 | Whisper `small` — `Systran/faster-whisper-small`, `model.bin` | 483,546,902 (~461.1 MiB) | measured | yes — SHIPPED DEFAULT |
| 4 | Whisper `medium` — `Systran/faster-whisper-medium`, `model.bin` | 1,600,000,000 (~1.6 GB) | **stated** (Phase 11 §3) | **NO — optional** |
| 5 | Piper `ur_PK-fasih-medium.onnx` (UNIQUE, male) | 64,832,023 (~61.8 MiB) | measured | yes |
| 6 | Piper `ur_PK-fasih-medium.onnx.json` | 3,237 | measured | yes |
| 7 | Piper `ur_PK-aegis_female-medium.onnx` (UNICA, female) | 63,515,589 (~60.6 MiB) | measured | yes |
| 8 | Piper `ur_PK-aegis_female-medium.onnx.json` | 5,236 | measured | yes |
| 9 | MapLibre `frontend/vendor/maplibre-gl.js` | 939,369 | measured | yes |
| 10 | MapLibre `frontend/vendor/maplibre-gl.css` | 69,430 | measured | yes |
| 11 | PWA shell `frontend/index.html` | 13,594 | measured | yes |
| 12 | PWA shell `frontend/app.js` | 201,116 | measured | yes |
| 13 | PWA shell `frontend/styles.css` | 18,645 | measured | yes |
| 14 | PWA shell `frontend/sw.js` | 2,553 | measured | yes |
| 15 | PWA shell `frontend/manifest.webmanifest` | 500 | measured | yes |
| 16 | PWA icon `frontend/icons/icon-192.png` | 5,234 | measured | yes |
| 17 | PWA icon `frontend/icons/icon-512.png` | 22,409 | measured | yes |

**Totals (this VM):** 16/17 entries present; **833,931,639 bytes
(~833.9 MB / ~795.3 MiB)** present on disk; required total the same
833,931,639 bytes (all required entries present). With the optional
`medium` model the pack would be ~2.43 GB.

**About `medium`:** its snapshot directory exists but `model.bin` is
absent — the download stalled and only `.incomplete` blobs (~1.61 GB of
partial data) sit on disk. Those partial blobs are unusable and are NOT
counted in the pack total. `medium` is optional: the app never requires
it (`small` is the shipped default; `medium` was never measured for
accuracy — re-audit item 13). To add it later, finish the download and
re-run the manifest; do not count the partial blobs as the model.

## Where each part lives (install layout)

| Part | Destination on the machine |
|---|---|
| Whisper models | Hugging Face cache: `$HF_HOME` / `$HF_HUB_CACHE`, else `~/.cache/huggingface/hub/models--Systran--faster-whisper-<size>/snapshots/<rev>/` (`model.bin` + `config.json` + `tokenizer.json` + `vocabulary.txt` in the same snapshot dir) |
| Piper voices | `$UNIQUE_AI_PIPER_VOICE_DIR`, else `~/.cache/unique-ai/piper-voices/` (`<stem>.onnx` + `<stem>.onnx.json`) |
| MapLibre + PWA shell | In the release itself: `frontend/` (vendored `vendor/`, `app.js`, `sw.js`, `manifest.webmanifest`, `icons/`) — no separate install step; the service worker caches the 8 `APP_SHELL` assets on first load |

## Install steps (fresh machine)

1. Install the release (the repo / the built app) — this brings the
   PWA shell + MapLibre (entries 9–17).
2. Copy the model directories onto the machine, preserving the layout
   above:
   - `~/.cache/huggingface/hub/models--Systran--faster-whisper-{tiny,base,small}/`
   - `~/.cache/unique-ai/piper-voices/` (both voices + their `.json` files)
   
   A plain file copy is enough — faster-whisper and Piper both read
   straight from these cache dirs; no installer, no registry step.
   (Copying the `medium` snapshot is optional; without it the app
   still runs — `small` is the default and `medium` is never selected
   unless `UNIQUE_AI_WHISPER_MODEL=medium` is set.)
3. Run the verification command (below). It must report all required
   entries present and `verify: 16/17 OK` or better (17/17 if `medium`
   was copied too).

## Verification command

From the repo root:

```sh
.venv/bin/python scripts/offline_pack_manifest.py --verify
```

Expected output on a complete pack: `pack complete (all required
present): True`, `verify: 16/17 OK, 1 missing, 0 failed` (the 1 missing
is the optional `medium`), exit code 0. With `--out FILE` the same run
writes the machine's manifest JSON (per-entry path, size, sha256,
present/missing) for the install record.

Offline smoke check after install (network off): start the app, run
`T-31` (Piper offline) and `T-32` (Whisper offline) — both are in the
acceptance suite and prove the pack actually speaks and listens with no
network. The PWA shell is proven by loading the app from cache with the
network off (T-37).

## What is NOT in the pack (online-only by design)

- Edge / Gemini voices (online TTS chain) — Piper is the offline voice.
- OSM raster tiles — fetched live; the service worker explicitly does
  NOT cache them (`frontend/sw.js`: "tiles, geocoder: browser cache
  only"). Offline, the map shows the city layer + routes from the
  vendored MapLibre code, but no raster tiles.
- Nominatim geocoding (live search) — the in-app search needs the
  network; the 13 verified cities ship in the app data.
- PCTB library PDFs / book text — the library store ships in the repo
  data (`studios/data/library_sources.json`), not in this pack.
- Cloud backup (R2) — online backup path; the local encrypted backup
  files are the offline backup path (T-38).

## Still open

- **Fresh-machine install test:** the pack is defined and measured, but
  no clean machine has installed it from this definition yet (T-26's
  "full offline models" cell stays untested as a single pack until
  that run). Needs his laptop or a clean VM: copy the pack per the
  steps above, run `--verify`, then T-31 + T-32 with the network off.
- **`medium` model:** finish its download (or drop it from the pack
  definition by a user decision) — until then it stays optional +
  missing, and its 1.6 GB of partial blobs should not be mistaken for
  the model.
- **Post-update storage** (T-26's fifth size) is still unmeasured and
  is not part of this pack definition.
