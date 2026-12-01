"""Per-persona voice settings (Master Plan 1, Phase 11, plan §10).

Speed, volume and pitch are independent per persona (UNIQUE male,
UNICA female). The API layer persists them as preference rows
(``voice.<persona>.rate`` / ``.volume`` / ``.pitch``) through the
existing Phase 5 preferences table — no new table, no migration —
and :func:`load_voice_settings` merges stored values over the
defaults from ``personalities/definitions.py``.
"""

from __future__ import annotations

from dataclasses import dataclass

from personalities.definitions import get_persona

# Hard limits — enforced here AND in the API (400 on out-of-range).
RATE_MIN, RATE_MAX = 0.5, 2.0
VOLUME_MIN, VOLUME_MAX = 0.0, 1.0
PITCH_MIN, PITCH_MAX = 0.5, 2.0


@dataclass(frozen=True)
class VoiceSettings:
    """Effective voice settings for one persona."""

    persona: str
    rate: float = 1.0
    volume: float = 1.0
    pitch: float = 1.0
    # Phase 13 (re-audit item 76): discrete mute control. When muted
    # the TTS path produces no audio at all (see voice/service.py) —
    # it is not a volume of 0, it is "do not speak".
    muted: bool = False

    @property
    def voice_id(self) -> str:
        return get_persona(self.persona).voice.voice_id

    @property
    def fallback_voice_id(self) -> str:
        return get_persona(self.persona).voice.fallback_voice_id

    def to_prefs(self) -> dict[str, str]:
        """Preference rows the API stores for this persona."""
        prefix = f"voice.{self.persona}"
        return {
            f"{prefix}.rate": repr(self.rate),
            f"{prefix}.volume": repr(self.volume),
            f"{prefix}.pitch": repr(self.pitch),
            f"{prefix}.muted": "true" if self.muted else "false",
        }


def validate_settings(rate: float, volume: float, pitch: float) -> None:
    """Raise ValueError when any value is outside its allowed range."""
    if not (RATE_MIN <= rate <= RATE_MAX):
        raise ValueError(f"rate must be between {RATE_MIN} and {RATE_MAX}.")
    if not (VOLUME_MIN <= volume <= VOLUME_MAX):
        raise ValueError(f"volume must be between {VOLUME_MIN} and {VOLUME_MAX}.")
    if not (PITCH_MIN <= pitch <= PITCH_MAX):
        raise ValueError(f"pitch must be between {PITCH_MIN} and {PITCH_MAX}.")


def parse_muted(raw: str | None) -> bool | None:
    """Parse a stored mute value; ``None`` when absent or unparseable.

    Accepts true/false, 1/0, yes/no, on/off (any case). A corrupt
    row returns ``None`` so the caller keeps the default — a bad
    preference must never break voice.
    """
    if raw is None:
        return None
    lowered = str(raw).strip().lower()
    if lowered in ("true", "1", "yes", "on"):
        return True
    if lowered in ("false", "0", "no", "off"):
        return False
    return None


def is_muted(persona: str, prefs: dict[str, str] | None = None) -> bool:
    """Whether ``persona`` is muted per stored preferences."""
    definition = get_persona(persona)
    muted = parse_muted((prefs or {}).get(f"voice.{definition.name}.muted"))
    return bool(muted)


def load_voice_settings(persona: str, prefs: dict[str, str] | None = None) -> VoiceSettings:
    """Effective settings for ``persona``: stored preference values
    over the persona definition's defaults. A stored value that fails
    to parse or falls outside its range is ignored (the default is
    used) — a corrupt preference row must never break voice."""
    definition = get_persona(persona)
    voice = definition.voice
    assert voice is not None
    rate, volume, pitch = voice.rate, voice.volume, voice.pitch
    prefs = prefs or {}
    prefix = f"voice.{definition.name}"
    for key, current, low, high in (
        (f"{prefix}.rate", rate, RATE_MIN, RATE_MAX),
        (f"{prefix}.volume", volume, VOLUME_MIN, VOLUME_MAX),
        (f"{prefix}.pitch", pitch, PITCH_MIN, PITCH_MAX),
    ):
        raw = prefs.get(key)
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if low <= value <= high:
            if key.endswith(".rate"):
                rate = value
            elif key.endswith(".volume"):
                volume = value
            else:
                pitch = value
    muted = parse_muted(prefs.get(f"{prefix}.muted"))
    return VoiceSettings(
        persona=definition.name,
        rate=rate,
        volume=volume,
        pitch=pitch,
        muted=bool(muted),
    )
