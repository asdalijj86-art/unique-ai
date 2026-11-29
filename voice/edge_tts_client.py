"""Edge TTS WebSocket client (Master Plan 1, Phase 11, plan §10).

Primary TTS provider: Microsoft Edge TTS — free, no API key, neural
voices, streaming MP3 (``audio-24khz-48kbitrate-mono-mp3``). The wire
protocol is the same one the ``edge-tts`` package speaks (same
endpoint, headers, SSML and DRM token — its pure helpers are reused
below); the transport is OUR OWN ``aiohttp`` session instead of
``edge_tts.Communicate`` because that class pins
``ssl.create_default_context(cafile=certifi.where())``, and certifi's
bundle does not contain this VM's egress MITM CA — every request
failed with ``CERTIFICATE_VERIFY_FAILED`` (verified 2026-11-29).
Our session uses :func:`voice.proxy.default_ssl_context`, which
honours ``SSL_CERT_FILE`` and connects fine here, and the proxy is
passed explicitly (``trust_env`` off) so ``httpx``/``aiohttp`` never
trip over this VM's bracketed-IPv6 ``NO_PROXY`` entries.

On a normal network the same code works unchanged: no proxy is
configured, the default context is just the system CA bundle.

Cancellation: the async generator is cancelled by closing the
generator / cancelling the awaiting task — the ``async with``
WebSocket closes on the way out, which is what barge-in relies on.
"""

from __future__ import annotations

import asyncio
import ssl
from collections.abc import AsyncGenerator
from xml.sax.saxutils import escape as _xml_escape

import aiohttp

from voice.errors import TTSError
from voice.proxy import default_ssl_context, resolve_proxy

try:  # Protocol helpers from the pinned edge-tts package (pure code).
    from edge_tts.communicate import (
        connect_id,
        date_to_string,
        get_headers_and_data,
        mkssml,
        ssml_headers_plus_data,
    )
    from edge_tts.constants import SEC_MS_GEC_VERSION, WSS_HEADERS, WSS_URL
    from edge_tts.data_classes import TTSConfig
    from edge_tts.drm import DRM

    _EDGE_TTS_HELPERS = True
except Exception:  # pragma: no cover - edge-tts is a pinned dependency
    _EDGE_TTS_HELPERS = False


# Socket-phase timeouts for the Edge WebSocket (Phase 14 fix).
#
# The session used to carry ``total=120`` only. That bounds the whole
# attempt, but a stalled handshake still burns most of it: measured
# 2026-11-29 (after a service restart changed the egress behaviour),
# ``POST /api/voice/synthesize`` took 88 s before the Edge handshake
# finally failed and Piper spoke — the user waits a minute and a half
# for every reply. Before the restart the same handshake failed fast
# (HTTP 403). So the handshake phases get their own tight bounds:
# ``connect``/``sock_connect`` 10 s (TCP + TLS + proxy CONNECT) and
# ``sock_read`` 20 s (no data at all — a healthy Edge stream sends
# audio chunks steadily, so a 20 s silence means the service is
# stuck). ``total`` stays 120 s for a long utterance once audio is
# flowing. On failure the TTS service falls through to Piper, which
# is why a fast failure here is a feature, not a loss.
_EDGE_CONNECT_TIMEOUT_S = 10
_EDGE_SOCK_READ_TIMEOUT_S = 20


def rate_to_edge(rate: float) -> str:
    """Speaking-rate multiplier (0.5–2.0) → Edge TTS ``rate`` string.

    ``1.0`` → ``"+0%"``, ``1.25`` → ``"+25%"``, ``0.8`` → ``"-20%"``.
    """
    return f"{int(round((rate - 1.0) * 100)):+d}%"


def volume_to_edge(volume: float) -> str:
    """Playback-volume multiplier (0.0–1.0) → Edge TTS ``volume`` string.

    ``1.0`` → ``"+0%"`` (full volume), ``0.5`` → ``"-50%"``.
    """
    return f"{int(round((volume - 1.0) * 100)):+d}%"


def pitch_to_edge(pitch: float) -> str:
    """Pitch multiplier (0.5–2.0) → Edge TTS ``pitch`` string in Hz.

    Edge TTS takes pitch as a relative Hz offset; we map the
    multiplier linearly (``1.0`` → ``"+0Hz"``, ``1.1`` → ``"+10Hz"``).
    It is an approximation — the exact perceptual shift is up to the
    Edge voice — and it is documented as such in ``documentation/voice.md``.
    """
    return f"{int(round((pitch - 1.0) * 100)):+d}Hz"


class EdgeTTSClient:
    """Minimal streaming Edge TTS client.

    ``stream_audio`` yields raw MP3 bytes as they arrive — the caller
    (``voice.tts`` / the ``/api/voice/synthesize`` endpoint) forwards
    them straight to the client, so first audio arrives without
    waiting for the whole utterance.
    """

    def __init__(self, proxy: str | None = None, ssl_context: ssl.SSLContext | None = None):
        self._proxy = proxy if proxy is not None else resolve_proxy()
        self._ssl_context = ssl_context or default_ssl_context()

    async def stream_audio(
        self,
        text: str,
        voice_id: str,
        rate: float = 1.0,
        volume: float = 1.0,
        pitch: float = 1.0,
    ) -> AsyncGenerator[bytes, None]:
        """Yield MP3 chunks for ``text`` spoken in ``voice_id``.

        Raises :class:`voice.errors.TTSError` when the service cannot
        be reached, rejects the request, or returns no audio at all.
        ``asyncio.CancelledError`` propagates untouched so barge-in
        can cancel a synthesis mid-stream.
        """
        if not _EDGE_TTS_HELPERS:  # pragma: no cover - defensive
            raise TTSError("edge-tts package helpers are unavailable.")
        if not (text or "").strip():
            raise TTSError("Cannot synthesise empty text.")
        config = TTSConfig(
            voice=voice_id,
            rate=rate_to_edge(rate),
            volume=volume_to_edge(volume),
            pitch=pitch_to_edge(pitch),
            boundary="SentenceBoundary",
        )
        ssml = mkssml(config, _xml_escape(text))
        url = (
            f"{WSS_URL}&Sec-MS-GEC={DRM.generate_sec_ms_gec()}"
            f"&Sec-MS-GEC-Version={SEC_MS_GEC_VERSION}"
            f"&ConnectionId={connect_id()}"
        )
        audio_received = False
        try:
            timeout = aiohttp.ClientTimeout(
                total=120,
                connect=_EDGE_CONNECT_TIMEOUT_S,
                sock_connect=_EDGE_CONNECT_TIMEOUT_S,
                sock_read=_EDGE_SOCK_READ_TIMEOUT_S,
            )
            async with aiohttp.ClientSession(timeout=timeout) as session, session.ws_connect(
                url,
                compress=15,
                proxy=self._proxy,
                headers=WSS_HEADERS,
                ssl=self._ssl_context,
            ) as websocket:
                await websocket.send_str(
                    f"X-Timestamp:{date_to_string()}\r\n"
                    "Content-Type:application/json; charset=utf-8\r\n"
                    "Path:speech.config\r\n\r\n"
                    '{"context":{"synthesis":{"audio":{"metadataoptions":{'
                    '"sentenceBoundaryEnabled":"true","wordBoundaryEnabled":"false"'
                    "},"
                    '"outputFormat":"audio-24khz-48kbitrate-mono-mp3"'
                    "}}}}\r\n"
                )
                await websocket.send_str(
                    ssml_headers_plus_data(connect_id(), date_to_string(), ssml)
                )
                async for received in websocket:
                    if received.type == aiohttp.WSMsgType.BINARY:
                        if len(received.data) < 2:
                            raise TTSError("Edge TTS sent a truncated binary message.")
                        header_length = int.from_bytes(received.data[:2], "big")
                        if header_length > len(received.data):
                            raise TTSError("Edge TTS sent a corrupt binary message.")
                        parameters, data = get_headers_and_data(
                            received.data, header_length
                        )
                        if parameters.get(b"Path") != b"audio":
                            raise TTSError("Edge TTS sent a non-audio binary message.")
                        content_type = parameters.get(b"Content-Type", None)
                        if content_type not in (b"audio/mpeg", None):
                            raise TTSError(
                                f"Edge TTS sent unexpected audio type {content_type!r}."
                            )
                        if content_type is None and len(data) != 0:
                            raise TTSError("Edge TTS sent audio with no content type.")
                        if data:
                            audio_received = True
                            yield data
                    elif received.type == aiohttp.WSMsgType.TEXT:
                        encoded = received.data.encode("utf-8")
                        parameters, _data = get_headers_and_data(
                            encoded, encoded.find(b"\r\n\r\n")
                        )
                        if parameters.get(b"Path") == b"turn.end":
                            break
                        # "response" / "turn.start" / "audio.metadata" need
                        # no action for audio streaming.
                    elif received.type == aiohttp.WSMsgType.ERROR:
                        raise TTSError(
                            f"Edge TTS WebSocket error: {received.data or 'unknown error'}"
                        )
        except TTSError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # network / TLS / handshake failures
            raise TTSError(f"Edge TTS failed: {type(exc).__name__}: {exc}") from exc
        if not audio_received:
            raise TTSError(
                "Edge TTS returned no audio. Check the voice id and the text."
            )
