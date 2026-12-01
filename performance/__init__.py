"""Adaptive Performance (Master Plan 2 v3, Phase 11, §21/§22, T-9).

This package is the §22 machinery that did not exist before Phase 11:

- :mod:`performance.profiles` — resource-profile detection (RAM / CPU /
  storage / network), light-mode engagement on a low-resource profile,
  model selection by available resources, and the background-work policy.
- :mod:`performance.throttle` — the in-process gate that enforces the
  background-work policy (background OCR deferred on low profiles,
  concurrency caps everywhere).

Design notes (honest limits, stated here so no test can over-claim):

- Thresholds are the Phase 11 initial values from the test matrix
  (T-9): they are documented constants, not tuned against real
  low-end hardware — real-device tuning still needs the user's
  Chromebook (T-9's "کارکردگی کے ٹیسٹ حقیقی آلات پر ہوں گے").
- Detection reads the host with the standard library only (``/proc``,
  ``os.getloadavg``, ``shutil.disk_usage``) — the same sources as
  ``backend.main._system_resources``. No ``psutil`` dependency.
- The throttle gate has no production caller yet: no background job
  path consults it and no queue exists, so deferral-to-completion is
  unimplemented — the gate records the decision and its contract
  requires the caller to queue deferred work (Phase 12 item).
- Network is NOT probed by default: ``network_rtt_ms=None`` means
  "unknown", never "slow". A caller that measured a round-trip time
  may pass it in; a down/slow network only counts when measured.
- Model selection never changes the model for a running process by
  itself: :func:`performance.profiles.select_whisper_model` is the
  pure decision, and ``backend.main.create_app`` applies it once at
  startup when constructing the voice service (env override
  ``UNIQUE_AI_WHISPER_MODEL`` always wins). The <1 GB size target
  (§21) stays a TARGET, not a gate — see ``platforms/sizes.py``.
"""

from __future__ import annotations

from performance.profiles import (
    ResourceReadings,
    background_policy,
    classify_profile,
    collect_readings,
    describe_profile,
    light_mode_for,
    select_tts_profile,
    select_whisper_model,
)
from performance.throttle import BackgroundThrottle

__all__ = [
    "BackgroundThrottle",
    "ResourceReadings",
    "background_policy",
    "classify_profile",
    "collect_readings",
    "describe_profile",
    "light_mode_for",
    "select_tts_profile",
    "select_whisper_model",
]
