# Lip sync + facial expressions — wiring note (Phase 13, re-audit item 8)

## What exists now (no wiring yet)

- `voice/lipsync.py` — deterministic grapheme→viseme timeline,
  Urdu + English, word-level timing, monotonic timestamps, empty
  text safe. Pure function: `build_viseme_timeline(text, rate=1.0)`.
- `voice/expressions.py` — facial-expression state machine:
  `ExpressionMachine` (emotion → brow/eyes/mouth/head pose, smooth
  interpolated transitions), keyword sentiment for Urdu + English
  (`sentiment_of`, `emotion_for_message`).
- `voice/service.py::VoiceService.synthesize_with_lipsync(settings, text, emotion=None)`
  — returns `{"provider", "media_type", "audio", "muted", "visemes",
  "duration_s", "emotion", "expression"}`. Muted → no provider call,
  empty audio, empty visemes. Existing `synthesize()` behaviour is
  unchanged except that muted settings now yield nothing.
- `voice/service.py::VoiceService.new_expression_machine(persona, emotion)`
  — fresh machine per conversation (UNICA starts warm, UNIQUE neutral).
- `frontend/lipsync.js` — standalone `LipSyncPlayer` (SVG face,
  viseme mouth shapes, expression poses). **Not imported by
  `frontend/app.js`** — this file is unwired by design (Phase 13
  package scope forbids editing `frontend/app.js`).
- Tests: `tests/test_phase13_lipsync.py` (lip sync, expressions, mute).

## Backend wiring (coordinator / main agent — NOT done here)

`backend/main.py` was not edited in this package. To expose the
metadata, add one endpoint next to the existing `/api/voice/synthesize`:

```python
# POST /api/voice/synthesize-with-lipsync  (owner only, same auth as /api/voice/synthesize)
# Body: {"persona": "unica", "text": "...", "emotion": null}
#   - settings = voice_service.get_settings(persona, prefs)
#   - result = await voice_service.synthesize_with_lipsync(settings, text, emotion)
# Response (JSON, audio as base64):
#   {"provider": ..., "media_type": ..., "audio_base64": ...,
#    "muted": false, "visemes": [...], "duration_s": ...,
#    "emotion": "happy", "expression": {...}}
```

Notes:

- Keep the existing `/api/voice/synthesize` byte-stream endpoint as
  it is; the new endpoint is additive.
- `emotion` is optional; when omitted the service derives it from
  the message sentiment (Urdu/English keywords), falling back to the
  persona default.
- Mute is a per-persona persisted setting (`voice.<persona>.muted`,
  see `voice/settings.py`): the existing settings endpoint should
  accept and persist a `muted` boolean alongside rate/volume/pitch
  (the `VoiceService.update_settings(..., muted=...)` and
  `VoiceSettings.to_prefs()` support already exists — only the HTTP
  mapping is missing). The status endpoint already reports it: each
  persona in `GET /api/voice/status` now carries `"muted"`.

## Frontend wiring (coordinator / main agent — NOT done here)

1. Add `<script src="lipsync.js"></script>` to `frontend/index.html`
   (after `app.js`, or load it lazily when the avatar is shown).
2. Add an avatar container where the face should appear, e.g.
   `<div id="avatar"></div>`.
3. In `app.js`, when a voice reply arrives:
   ```js
   const player = new LipSyncPlayer(document.getElementById('avatar'));
   const reply = await fetchSynthesizeWithLipsync(text); // new endpoint above
   player.setExpression(reply.expression);
   player.playVisemes(reply.visemes);
   playAudio(reply.audio_base64, reply.media_type); // existing audio path
   ```
   Start `playVisemes` at the same moment audio playback starts;
   the player clocks the timeline with `performance.now()`, so any
   delay between fetch and playback start shifts the mouth. If the
   audio element exposes `currentTime`, prefer driving the player
   from that instead (small change to `playVisemes` — pass the audio
   element's clock in).
4. For live conversation (WebSocket), call
   `player.setExpression(...)` per reply and `player.stop()` on
   barge-in/interrupt.

## Known limits (honest)

- The timeline is a **grapheme approximation**, not a phoneme-level
  forced alignment: it estimates durations from the text (14
  graphemes/second at rate 1.0) because no aligner exists in the
  stack and the audio comes from an external provider. On long
  replies the mouth may drift from the audio by a fraction of a
  second; per-word timing keeps the drift bounded per word rather
  than accumulating over the whole reply.
- Sentiment is keyword-based (Urdu + English word lists), not a
  model — it reads the reply's words, so sarcasm and mixed feelings
  are not detected.
- The SVG face in `frontend/lipsync.js` is a minimal placeholder
  avatar (circle face, brows, eyes, mouth). A designed avatar can
  replace `buildFace()` without changing the player API.
