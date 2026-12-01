"""Offline capability matrix (Master Plan 2 v3, Phase 7, §18).

With the network off, these keep working locally — Piper TTS, Whisper
STT, alarms, Master Lock (v3 §18's offline list, minus local memory /
files / settings, which are Phase 2 behaviour and unchanged here).
Online-only features — Gemini, web search, cloud sync, integrations —
are listed as unavailable, never as a fake "always-on" claim.

The server cannot see the browser's network state, so this matrix
states which legs NEED the network, from live provider data (Piper
models cached on disk? Whisper model loaded? Gemini key configured?).
The PWA combines it with ``navigator.onLine`` and shows the honest
offline state. A leg that is down is shown as down: Piper with no
models on disk reports ``available: false`` with the reason, and
Whisper reports its real load state from ``voice.stt.describe()`` —
``available`` is False exactly when a load was attempted and failed
(``load_error`` set); before the first transcription in a fresh
process the model is not loaded yet, and the matrix says so in the
note instead of claiming a loaded model. Nothing is ever faked.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from voice.stt import describe as describe_stt

if TYPE_CHECKING:
    from voice.service import VoiceService


def describe_offline(voice_service: VoiceService | None = None) -> dict:
    """Offline vs online-only capabilities, from live provider state."""
    # Phase 11 fix (defect found by T-27): VoiceService was only
    # imported under TYPE_CHECKING, so calling describe_offline() with
    # no service raised NameError. The import is local because
    # voice/service.py imports this module at top level (a top-level
    # import here would be circular).
    if voice_service is None:
        from voice.service import VoiceService as _VoiceService

        voice_service = _VoiceService()
    service = voice_service
    providers = {p["name"]: p for p in service.tts.describe_providers()}
    piper = providers.get("piper-tts", {})
    gemini = providers.get("gemini-tts", {})
    edge = providers.get("edge-tts", {})

    piper_ok = bool(piper.get("configured"))
    # Whisper leg, from live leg state (voice/stt.py describe()):
    # available unless a load was attempted and failed. ``loaded`` is
    # True only once a transcription has actually loaded the model in
    # this process, so a fresh process reports "not loaded yet" in the
    # note — the first transcription loads it (one-time download,
    # needs the network once). A failed load is never reported as
    # available: that was the old hardcoded True. The download size
    # in the note is the shipped model's measured size (Phase 11:
    # tiny 75 MB, base 142 MB, small 464 MB, medium 1.6 GB) — it was
    # "~145 MB" when the default was base; the default is small
    # since the 2026-11-30 voice decision, so the note follows the
    # model instead of naming a stale size.
    _WHISPER_MODEL_MB = {"tiny": 75, "base": 142, "small": 464, "medium": 1600}
    _model_mb = _WHISPER_MODEL_MB.get(service.stt.model_name)
    _size_note = (f"~{_model_mb} MB" if _model_mb else "a one-time download")
    stt_info = describe_stt(service.stt.model_name)
    whisper_error = stt_info.get("load_error")
    whisper_loaded = bool(stt_info.get("loaded"))
    whisper_ok = whisper_error is None
    if whisper_error:
        whisper_note = (
            "Whisper model could not be loaded: "
            f"{whisper_error} — transcription is unavailable until "
            "the model loads."
        )
    elif whisper_loaded:
        whisper_note = (
            "Local faster-whisper model, loaded in this process; "
            "transcribes with no network."
        )
    else:
        whisper_note = (
            f"Local faster-whisper model ({service.stt.model_name}); not loaded yet in this "
            "process — the first transcription loads it (downloads "
            f"{_size_note} once, needs the network once)."
        )
    return {
        "offline_available": [
            {
                "name": "piper-tts",
                "label": "Piper TTS (local voice)",
                "available": piper_ok,
                "note": (
                    "Local neural TTS, models cached on disk — speaks "
                    "with no network."
                    if piper_ok
                    else "Local Piper models are not downloaded yet — "
                    "the first synthesis downloads them (~65 MB per "
                    "voice) and needs the network once."
                ),
            },
            {
                "name": "whisper-stt",
                "label": "Whisper STT (local transcription)",
                "available": whisper_ok,
                "note": whisper_note,
            },
            {
                "name": "alarm",
                "label": "Alarms (local)",
                "available": True,
                "note": (
                    "Alarms are stored locally and fire from the local "
                    "database — no network needed. They fire only while "
                    "the laptop is on and the app is open."
                ),
            },
            {
                "name": "master-lock",
                "label": "Master Lock (local)",
                "available": True,
                "note": "The lock is enforced locally; it works with no network.",
            },
        ],
        "online_only": [
            {
                "name": "edge-tts",
                "label": "Edge TTS (primary voice)",
                "available": False,
                "needs_network": True,
                "note": (
                    "Needs the network (Microsoft Edge voices). In this "
                    "VM its WebSocket handshake is refused (HTTP 403), "
                    "so Piper speaks here instead."
                    if edge
                    else "Needs the network."
                ),
            },
            {
                "name": "gemini-tts",
                "label": "Gemini TTS (fallback voice)",
                "available": bool(gemini.get("configured")),
                "needs_network": True,
                "note": (
                    "Needs the network and a Gemini API key."
                    if not gemini.get("configured")
                    else "Configured, but still needs the network."
                ),
            },
            {
                "name": "web-search",
                "label": "Web search",
                "available": False,
                "needs_network": True,
                "note": "Needs the network — no local search index exists.",
            },
            {
                "name": "cloud-sync",
                "label": "Cloud sync / backup",
                "available": False,
                "needs_network": True,
                "note": "Needs the network; work queues locally and syncs on reconnect.",
            },
            {
                "name": "integrations",
                "label": "Online integrations",
                "available": False,
                "needs_network": True,
                "note": "WhatsApp, Facebook, Instagram, TikTok, YouTube, Gmail, Drive, Calendar — all need the network and their own credentials.",
            },
        ],
        "honest_limits": [
            "Alarms fire only while the laptop is on and the app is open.",
            "Offline TTS/STT need their models downloaded once first.",
            "No feature is shown as working offline unless it is listed above as available.",
        ],
    }
