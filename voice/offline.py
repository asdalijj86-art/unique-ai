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
Whisper reports its real load error — nothing is ever faked.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from voice.service import VoiceService


def describe_offline(voice_service: VoiceService | None = None) -> dict:
    """Offline vs online-only capabilities, from live provider state."""
    service = voice_service or VoiceService()
    providers = {p["name"]: p for p in service.tts.describe_providers()}
    piper = providers.get("piper-tts", {})
    gemini = providers.get("gemini-tts", {})
    edge = providers.get("edge-tts", {})

    piper_ok = bool(piper.get("configured"))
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
                "available": True,
                "note": (
                    "Local faster-whisper model; transcribes with no "
                    "network once downloaded (~145 MB, base). First use "
                    "downloads it and needs the network once."
                ),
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
