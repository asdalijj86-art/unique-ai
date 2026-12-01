# Voice licences — Piper / Whisper / onnxruntime (re-audit item 15)

Checked 2026-12-01 (Asia/Muscat) for Master Plan 2, Phase 13.
Pins are from `backend/requirements.txt`. This is a licence
**record**, not legal advice; if the app is ever distributed as a
closed product, get a lawyer to confirm the GPL-3.0 rows.

## Verdict up front

The old assumption ("Piper is MIT") is **wrong for the pinned
version**. `piper-tts==1.3.0` is **GPL-3.0-or-later**: the relicence
landed in 1.3.0 (2026-07-10, OHF changelog "Change license to
GPLv3") when development moved from the archived `rhasspy/piper`
(MIT) to `OHF-Voice/piper1-gpl`. Everything else in the voice stack
is permissive (MIT / BSD / Apache-2.0 / LGPLv3 for edge-tts). The
Urdu voice models themselves are MIT per their MODEL_CARDs.

## Table

| Component | Pinned / resolved version | Licence | Source of the licence fact |
|---|---|---|---|
| piper-tts (Python package, Piper TTS engine) | **1.3.0** (pinned) | **GPL-3.0-or-later** | **Verified from installed package metadata**: `piper-tts-1.3.0.dist-info/METADATA` — `License: GPL-3.0-or-later`, `License-File: COPYING`, home-page `github.com/OHF-Voice/piper1-gpl`. Corroborated upstream by the OHF-Voice/piper1-gpl changelog ("Change license to GPLv3", v1.3.0, 2026-07-10) and three independent third-party licence audits. |
| Piper Urdu voice `ur_PK-fasih-medium` | model files in `~/.cache/unique-ai/piper-voices` | **MIT** | MODEL_CARD (`license: mit`), rhasspy/piper-voices; source dataset UAT (Urdu), base checkpoint hi_IN-rohan. |
| Piper Urdu voice `ur_PK-aegis_female-medium` | model files in `~/.cache/unique-ai/piper-voices` | **MIT** | MODEL_CARD (`license: mit`), rhasspy/piper-voices. |
| espeak-ng (phonemiser embedded in piper-tts ≥1.3.0) | bundled with piper-tts 1.3.0 | **GPL-3.0** | Upstream piper1-gpl; espeak-ng is GPL-3.0. This is part of why piper-tts 1.3.0+ is GPL. |
| faster-whisper (STT) | **1.2.1** (pinned) | **MIT** | **Verified from installed package metadata**: `faster_whisper-1.2.1.dist-info/METADATA` — `License: MIT`, `License-File: LICENSE`. Also SYSTRAN/faster-whisper LICENSE (MIT). |
| CTranslate2 (faster-whisper engine) | 4.9.1 (resolved in shared venv) | **MIT** | Verified from installed package metadata: `ctranslate2-4.9.1.dist-info/METADATA` — `License: MIT`. |
| onnxruntime (Piper + faster-whisper inference) | 1.32.0 (resolved in shared venv) | **MIT** | Verified from installed package metadata: `onnxruntime-1.32.0.dist-info/METADATA` — `License: MIT License`. |
| av / PyAV (faster-whisper audio decoding) | 14.2.0 (pinned) | **BSD-3-Clause** (PyAV source) | Verified from installed package metadata: `av-14.2.0.dist-info/METADATA` — `License: BSD-3-Clause`. Note: the PyAV wheel bundles FFmpeg libraries under LGPL-2.1-or-later; that is a wheel-redistribution condition, not a PyAV-code condition. |
| Whisper model weights (`small`, default; `base`/`tiny`/`medium` selectable) | Systran converted weights via faster-whisper | **MIT** per the Systran conversion card; **note the ambiguity**: the `openai/whisper` Hub card carries an `apache-2.0` tag while the openai/whisper GitHub LICENSE is MIT. Both are permissive; the discrepancy is recorded, not resolved, here. | SYSTRAN/faster-whisper model cards; openai/whisper repo LICENSE (MIT). |
| edge-tts (primary TTS, Microsoft Edge voices) | **7.2.1** (pinned) | **LGPLv3** (all files except `srt_composer.py`, which is MIT) | **Verified from installed package metadata**: `edge_tts-7.2.1.dist-info/METADATA` classifier `License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)` and bundled `licenses/LICENSE` (GNU LGPL text). The library licence does not grant Microsoft service access or voice-use rights — Edge voices are used under Microsoft's service terms, not under the library licence. |
| tqdm (faster-whisper dep) | resolved with faster-whisper | **MPL-2.0 AND MIT** (file-specific) | Upstream tqdm licensing; keep its notices. |
| huggingface-hub, tokenizers (faster-whisper deps) | resolved with faster-whisper | **Apache-2.0** | Upstream project licences. |

## What this means for UNIQUE AI

1. **piper-tts 1.3.0 is copyleft (GPL-3.0-or-later).** `voice/piper_tts.py`
   does `from piper import PiperVoice` in-process, so a distribution
   of the app that includes piper-tts is a combined work under GPL
   terms: distributing it requires shipping the GPL-3.0 text, the
   corresponding source (or a written offer), and preserving notices.
   This project is currently a personal, single-user app, not a
   distributed closed product — but **before any public release,
   installer, container image, or app-store package that bundles
   piper-tts, the GPL-3.0 obligations must be satisfied or Piper
   must be moved out of the distributed bundle** (e.g. run as a
   separate service/process, as other projects have done, or replaced
   by a permissive engine). This is a coordinator/user decision, not
   a code change made here.
2. **Attribution to keep:** MIT notices for faster-whisper,
   CTranslate2, onnxruntime, and the two Urdu voice MODEL_CARDs
   (keep the MODEL_CARD attribution when redistributing the voice
   files); BSD-3-Clause notice for PyAV; LGPLv3 notice + source
   availability for edge-tts. No attribution is needed in the UI;
   the notices belong in the distributed package / repo.
3. **Voice models are NOT GPL** — the GPL covers the piper-tts
   *code*, not the voice weights. Each voice's MODEL_CARD is the
   source of truth for that voice; both Urdu voices used here are
   MIT. Do not assume that for any future voice: check its
   MODEL_CARD first (some Piper voices are non-commercial).
4. **No licence text is bundled in this repo yet.** The GPL-3.0 and
   LGPLv3 texts are not in the tree. If/when the app is distributed,
   add them (`licenses/` directory) as part of that release work.
5. **`voice/*.py` attribution check:** no licence header is required
   in our own files (they are original code), and no third-party
   code is copied into `voice/`. The only attribution need is the
   package-level notices in §2 above.

## Verification method

- Installed metadata: `importlib.metadata` / `dist-info/METADATA`
  read directly in the shared Phase 13 venv for piper-tts 1.3.0,
  faster-whisper 1.2.1, edge-tts 7.2.1, av 14.2.0, ctranslate2
  4.9.1, onnxruntime 1.32.0 (2026-12-01) — all six verified.
- Upstream: web search + project repositories for the piper-tts
  relicence, the two Urdu MODEL_CARDs, and the Whisper weight
  licences (2026-12-01).
- No licence row in this document is unverified from installed
  metadata any more, except the voice-model rows (verified from
  their MODEL_CARDs, not from package metadata) and the transitive
  deps (tqdm, huggingface-hub, tokenizers — upstream licences).
