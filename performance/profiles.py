"""Resource profiles, light mode and model selection (v3 §22, T-9).

Pure functions over :class:`ResourceReadings` plus a stdlib-only host
reader, so every decision is unit-testable without the machine it runs
on — the low-resource profile is exercised with synthetic readings in
``tests/test_phase11_performance_security.py`` (the real Chromebook
profile still needs the user's laptop; T-9 says performance tests run
on real devices).

Thresholds (Phase 11 initial values — documented, not tuned on real
low-end hardware):

- LOW: total RAM < 4 GB, OR available RAM < 512 MB, OR ≤ 2 CPUs, OR
  free disk < 2 GB, OR measured network RTT > 1000 ms / network down.
  Any one low condition makes the profile low.
- HIGH: total RAM ≥ 16 GB AND ≥ 8 CPUs AND free disk ≥ 20 GB (and no
  low condition). Anything else is STANDARD.
- Light mode engages on LOW, and also whenever available RAM drops
  below 1 GB even if the profile is otherwise standard (a machine
  under sudden memory pressure must not wait for reclassification).

Model selection (Whisper, local STT — §21 "بھاری AI ماڈلز اختیاری
ڈاؤن لوڈ"):

- low → ``tiny`` (fastest, smallest; measurably worse on Urdu — the
  trade is stated, not hidden; see ``voice/stt.py``).
- standard → ``base`` (the standing default, ~145 MB).
- high → ``small`` (more accurate; ~500 MB download, more CPU).
- An explicit ``UNIQUE_AI_WHISPER_MODEL`` env value always wins over
  the profile choice — an operator's explicit model is never
  silently overridden by a profile.

TTS: Piper (local) is the engine on every profile — offline-first by
design (§18). On low profiles the online TTS fallbacks (Edge/Gemini)
are NOT used, to save bandwidth and CPU; standard/high may fall back
online when Piper is unavailable (the existing provider chain in
``voice/tts.py`` is unchanged — this only records the policy).

Background policy (§22 "بیک گراؤنڈ کام کنٹرول کرنا، غیر ضروری عمل
روکنا"):

- low → at most 1 concurrent background job; background OCR is
  DEFERRED (not dropped — it runs when resources recover); tile and
  provider prefetch stop; sync every 5 minutes.
- standard → 3 concurrent; OCR allowed; sync every 2 minutes.
- high → 6 concurrent; OCR allowed; sync every minute.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field

# --- thresholds (Phase 11 initial values; see module docstring) -------
LOW_RAM_TOTAL_MB = 4096
LOW_RAM_AVAILABLE_MB = 512
LOW_CPU_COUNT = 2
LOW_DISK_FREE_GB = 2.0
LOW_RAM_AVAILABLE_MB_LIGHT_MODE = 1024
SLOW_NETWORK_RTT_MS = 1000
HIGH_RAM_TOTAL_MB = 16384
HIGH_CPU_COUNT = 8
HIGH_DISK_FREE_GB = 20.0

WHISPER_MODEL_LOW = "tiny"
WHISPER_MODEL_STANDARD = "small"  # Phase 12: the shipped default is
# "small" (voice-fix decision, measured 70-75% live routing vs 30% for
# base); the profile path must agree with voice/stt.py DEFAULT_MODEL,
# or the startup model would silently stay "base".
WHISPER_MODEL_HIGH = "small"

_NON_ESSENTIAL_LOW = ["background-ocr", "tile-prefetch", "provider-prefetch"]


@dataclass(frozen=True)
class ResourceReadings:
    """One snapshot of host resources. ``None`` = unknown, never a
    guessed value — an unknown reading never triggers a low profile
    on its own (only a measured low value does)."""

    ram_total_mb: int | None = None
    ram_available_mb: int | None = None
    cpu_count: int | None = None
    load_1m: float | None = None
    disk_free_gb: float | None = None
    disk_total_gb: float | None = None
    network_rtt_ms: float | None = None
    network_down: bool = False


def collect_readings() -> ResourceReadings:
    """Read the live host with the standard library only.

    Mirrors ``backend.main._system_resources`` (same sources) so the
    profile endpoint and the dashboard can never disagree about the
    machine. Never raises: an unreadable source yields ``None``.
    """
    ram_total = ram_available = None
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                key, _, value = line.partition(":")
                if key == "MemTotal":
                    ram_total = int(value.split()[0]) // 1024
                elif key == "MemAvailable":
                    ram_available = int(value.split()[0]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    load_1m = None
    try:
        load_1m = os.getloadavg()[0]
    except (AttributeError, OSError):
        pass
    disk_free = disk_total = None
    try:
        usage = shutil.disk_usage(os.path.dirname(os.path.abspath(__file__)))
        disk_free = round(usage.free / (1024**3), 1)
        disk_total = round(usage.total / (1024**3), 1)
    except OSError:
        pass
    return ResourceReadings(
        ram_total_mb=ram_total,
        ram_available_mb=ram_available,
        cpu_count=os.cpu_count(),
        load_1m=load_1m,
        disk_free_gb=disk_free,
        disk_total_gb=disk_total,
    )


def classify_profile(readings: ResourceReadings) -> tuple[str, list[str]]:
    """Classify ``readings`` as ``"low"`` / ``"standard"`` / ``"high"``.

    Returns ``(profile, reasons)`` — every reason is a human-readable
    sentence naming the reading that decided it, so a T-9 defect
    report can quote the profile decision verbatim.
    """
    reasons: list[str] = []
    low = False
    if readings.ram_total_mb is not None and readings.ram_total_mb < LOW_RAM_TOTAL_MB:
        low = True
        reasons.append(f"total RAM {readings.ram_total_mb} MB < {LOW_RAM_TOTAL_MB} MB")
    if readings.ram_available_mb is not None and readings.ram_available_mb < LOW_RAM_AVAILABLE_MB:
        low = True
        reasons.append(
            f"available RAM {readings.ram_available_mb} MB < {LOW_RAM_AVAILABLE_MB} MB"
        )
    if readings.cpu_count is not None and readings.cpu_count <= LOW_CPU_COUNT:
        low = True
        reasons.append(f"CPU count {readings.cpu_count} <= {LOW_CPU_COUNT}")
    if readings.disk_free_gb is not None and readings.disk_free_gb < LOW_DISK_FREE_GB:
        low = True
        reasons.append(f"free disk {readings.disk_free_gb} GB < {LOW_DISK_FREE_GB} GB")
    if readings.network_down:
        low = True
        reasons.append("network measured down")
    if readings.network_rtt_ms is not None and readings.network_rtt_ms > SLOW_NETWORK_RTT_MS:
        low = True
        reasons.append(
            f"network RTT {readings.network_rtt_ms} ms > {SLOW_NETWORK_RTT_MS} ms"
        )
    if low:
        return "low", reasons
    high = (
        readings.ram_total_mb is not None
        and readings.ram_total_mb >= HIGH_RAM_TOTAL_MB
        and readings.cpu_count is not None
        and readings.cpu_count >= HIGH_CPU_COUNT
        and readings.disk_free_gb is not None
        and readings.disk_free_gb >= HIGH_DISK_FREE_GB
    )
    if high:
        reasons.append(
            f"total RAM {readings.ram_total_mb} MB, {readings.cpu_count} CPUs, "
            f"free disk {readings.disk_free_gb} GB — all high thresholds met"
        )
        return "high", reasons
    reasons.append("no low condition met; high thresholds not all met")
    return "standard", reasons


def light_mode_for(profile: str, readings: ResourceReadings) -> bool:
    """True when the UI must run in light mode: low profile, or
    available RAM under 1 GB (memory pressure, regardless of profile)."""
    if profile == "low":
        return True
    return (
        readings.ram_available_mb is not None
        and readings.ram_available_mb < LOW_RAM_AVAILABLE_MB_LIGHT_MODE
    )


def select_whisper_model(profile: str, override: str | None = None) -> str:
    """Whisper model for ``profile``. ``override`` (the
    ``UNIQUE_AI_WHISPER_MODEL`` env value when set) always wins."""
    if override:
        return override
    return {
        "low": WHISPER_MODEL_LOW,
        "high": WHISPER_MODEL_HIGH,
    }.get(profile, WHISPER_MODEL_STANDARD)


def select_tts_profile(profile: str) -> dict:
    """TTS policy for ``profile`` — Piper local always; online
    fallbacks only off the low profile."""
    return {
        "engine": "piper-tts",
        "engine_note": "Local Piper TTS on every profile (offline-first, v3 §18).",
        "online_fallback_allowed": profile != "low",
        "online_fallback_note": (
            "Online TTS fallback disabled on low profiles to save bandwidth/CPU."
            if profile == "low"
            else "Edge/Gemini fallback allowed when Piper is unavailable."
        ),
    }


def background_policy(profile: str) -> dict:
    """Background-work policy for ``profile`` (§22)."""
    if profile == "low":
        return {
            "max_concurrent_background_tasks": 1,
            "background_ocr": "deferred",
            "background_ocr_note": (
                "Background OCR is deferred on low profiles — the caller must queue it; "
                "no production caller is wired yet, so deferral-to-completion is "
                "unimplemented (Phase 12 item)."
            ),
            "sync_interval_seconds": 300,
            "non_essential_stopped": list(_NON_ESSENTIAL_LOW),
        }
    if profile == "high":
        return {
            "max_concurrent_background_tasks": 6,
            "background_ocr": "allowed",
            "background_ocr_note": "Background OCR allowed.",
            "sync_interval_seconds": 60,
            "non_essential_stopped": [],
        }
    return {
        "max_concurrent_background_tasks": 3,
        "background_ocr": "allowed",
        "background_ocr_note": "Background OCR allowed.",
        "sync_interval_seconds": 120,
        "non_essential_stopped": [],
    }


def describe_profile(readings: ResourceReadings | None = None) -> dict:
    """Full live profile description — the ``GET
    /api/v1/performance/profile`` payload. ``readings=None`` reads the
    live host."""
    readings = readings or collect_readings()
    profile, reasons = classify_profile(readings)
    override = os.environ.get("UNIQUE_AI_WHISPER_MODEL") or None
    return {
        "profile": profile,
        "reasons": reasons,
        "light_mode": light_mode_for(profile, readings),
        "readings": {
            "ram_total_mb": readings.ram_total_mb,
            "ram_available_mb": readings.ram_available_mb,
            "cpu_count": readings.cpu_count,
            "load_1m": readings.load_1m,
            "disk_free_gb": readings.disk_free_gb,
            "disk_total_gb": readings.disk_total_gb,
            "network_rtt_ms": readings.network_rtt_ms,
            "network_down": readings.network_down,
        },
        "whisper_model": select_whisper_model(profile, override),
        "whisper_model_override": override,
        "tts": select_tts_profile(profile),
        "background": background_policy(profile),
        "size_target_note": (
            "Base-install <1 GB is a TARGET (v3 §21, amendments §F), not a hard "
            "gate; no feature is cut to hit it. Measured sizes: platforms/sizes.py."
        ),
    }
