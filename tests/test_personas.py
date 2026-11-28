"""Persona unit tests (Master Plan 1, Phase 4, plan §2).

Covers: both definitions are complete, the default is UNICA, voice
configs are present and distinct per persona, unknown personas/agents
are rejected, and the delegation interface validates its inputs.
"""

from __future__ import annotations

import pytest

from personalities import (
    AGENT_NAMES,
    DEFAULT_PERSONA,
    UNICA,
    UNIQUE,
    default_persona,
    delegate_to_agent,
    get_persona,
    is_valid_persona,
    list_personas,
    memory_scope,
    normalize_persona,
    persona_system_prompts,
)


def test_both_personas_exist_and_are_complete():
    personas = list_personas()
    assert [p.name for p in personas] == ["unica", "unique"]  # default first
    for persona in personas:
        assert persona.display_name in ("UNIQUE", "UNICA")
        assert persona.gender in ("male", "female")
        assert persona.description.strip()
        assert len(persona.system_prompt) > 200
        assert persona.shared_memory is True
        assert persona.coordinated_agents == AGENT_NAMES


def test_default_persona_is_unica():
    assert DEFAULT_PERSONA == "unica"
    assert default_persona() is UNICA
    assert UNICA.is_default is True
    assert UNIQUE.is_default is False


def test_personas_have_equal_capabilities():
    # Equal intelligence and capabilities (plan §2): same languages,
    # same agent coordination, same memory sharing.
    assert UNIQUE.languages == UNICA.languages
    assert set(UNIQUE.languages) == {"Urdu", "English", "Roman Urdu"}
    assert UNIQUE.coordinated_agents == UNICA.coordinated_agents
    assert len(UNIQUE.coordinated_agents) == 7
    assert UNIQUE.shared_memory == UNICA.shared_memory is True
    # Each system prompt names the other persona (shared context).
    assert "UNICA" in UNIQUE.system_prompt
    assert "UNIQUE" in UNICA.system_prompt
    assert UNIQUE.system_prompt != UNICA.system_prompt


def test_voice_configs_present_distinct_and_honest():
    assert UNIQUE.voice is not None
    assert UNICA.voice is not None
    assert UNIQUE.voice.gender == "male"
    assert UNICA.voice.gender == "female"
    # Distinct voices — the two personas must not sound the same.
    assert UNIQUE.voice.voice_id != UNICA.voice.voice_id
    assert UNIQUE.voice.fallback_voice_id != UNICA.voice.fallback_voice_id
    # Honest status: config only — the TTS/STT wiring is Phase 11.
    for voice in (UNIQUE.voice, UNICA.voice):
        assert voice.status == "defined-not-wired"
        assert voice.implemented_in_phase == 11
        assert voice.provider and voice.voice_id
        assert voice.fallback_provider and voice.fallback_voice_id
        assert voice.language == "ur-PK"
        assert 0.0 < voice.volume <= 1.0


def test_normalize_and_lookup_are_case_insensitive():
    assert normalize_persona("UNICA") == "unica"
    assert normalize_persona("  Unique ") == "unique"
    assert get_persona("UNICA") is UNICA
    assert get_persona("unique") is UNIQUE
    assert is_valid_persona("unica") is True
    assert is_valid_persona("UNIQUE") is True
    assert is_valid_persona("someone-else") is False
    assert is_valid_persona("") is False
    assert is_valid_persona(None) is False


def test_unknown_persona_rejected():
    with pytest.raises(ValueError, match="Unknown persona"):
        normalize_persona("someone-else")
    with pytest.raises(ValueError, match="Unknown persona"):
        get_persona("uniqa")  # old name — the plan name is UNICA, not Uniqa


def test_system_prompts_map_covers_both_personas():
    prompts = persona_system_prompts()
    assert set(prompts) == {"unique", "unica"}
    assert prompts["unique"] == UNIQUE.system_prompt
    assert prompts["unica"] == UNICA.system_prompt


def test_memory_scope_is_shared_with_per_persona_notes():
    scope = memory_scope("unica")
    assert scope["persona"] == "unica"
    assert scope["shared_with"] == "unique"
    assert scope["shared_memory"] is True
    assert scope["shared_conversation_context"] is True
    assert scope["per_persona_notes_key"] == "unica"
    other = memory_scope("unique")
    assert other["shared_with"] == "unica"
    assert other["per_persona_notes_key"] == "unique"


def test_delegation_interface_validates_agent_and_persona():
    delegation = UNIQUE.delegate("orion", "Research solar panels")
    assert delegation.persona == "unique"
    assert delegation.agent_name == "ORION"
    assert delegation.title == "Research solar panels"
    assert delegation.status == "pending"

    record = delegate_to_agent("unica", "CHRONOS", "Remind me at 18:30", "story release")
    assert record.persona == "unica"
    assert record.agent_name == "CHRONOS"
    assert record.detail == "story release"

    with pytest.raises(ValueError, match="Unknown agent"):
        UNIQUE.delegate("DANIAL", "old roster name is not an agent")
    with pytest.raises(ValueError, match="Unknown persona"):
        delegate_to_agent("someone-else", "ORION", "title")
    with pytest.raises(ValueError, match="must not be empty"):
        UNICA.delegate("NOVA", "   ")
