"""Research verification tests (Master Plan 2 v3, Phase 13 —
re-audit items 21+22, v3 §10).

Pins the "at least three independent credible sources" rule and its
companions: same-domain duplicates count as one source, thin
evidence is flagged UNVERIFIED (never silently passed), conflicting
claims produce a both-sides explanation, and the verification is
wired into the agents' live-web research path (default-on, with a
flag to disable) and into ``CoreBrain.chat`` when sources are
supplied.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agents.service import AgentService
from core_brain.brain import CoreBrain
from core_brain.providers.mock import MockProvider
from core_brain.verification import (
    MIN_INDEPENDENT_SOURCES,
    Source,
    VerificationError,
    detect_conflicts,
    format_verification_block,
    normalize_domain,
    verify_research_answer,
    verify_sources,
)
from database.models import User


def _make_user(db_session, username="owner"):
    user = User(username=username, password_hash="x", is_owner=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _mock_brain():
    return CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)


def _three_sources():
    return [
        Source(url="https://example.com/a", title="A on black holes"),
        Source(url="https://wikipedia.org/wiki/Black_hole", title="Black hole"),
        Source(url="https://nasa.gov/black-holes", title="NASA black holes"),
    ]


def _two_sources():
    return [
        Source(url="https://example.com/a", title="A on black holes"),
        Source(url="https://wikipedia.org/wiki/Black_hole", title="Black hole"),
    ]


class StubWorkspace:
    """A workspace manager returning canned live-search results."""

    def __init__(self, results):
        self.results = results

    def search(self, agent, query, engine=None):
        return {"status": "ready", "engine": "stub", "results": self.results}


# --- the rule itself ---------------------------------------------------------

def test_three_distinct_domains_pass():
    result = verify_sources(_three_sources(), question="What is a black hole?")
    assert result.independent_count == 3
    assert result.meets_minimum is True
    assert result.status == "verified"
    assert result.confidence == 1.0
    assert result.domains == ["example.com", "wikipedia.org", "nasa.gov"]
    assert "VERIFIED" in format_verification_block(result)


def test_two_sources_are_flagged_unverified():
    result = verify_sources(_two_sources(), question="What is a black hole?")
    assert result.independent_count == 2
    assert result.meets_minimum is False
    assert result.status == "unverified"
    assert "only 2 independent source(s)" in "; ".join(result.reasons)
    block = format_verification_block(result)
    assert "UNVERIFIED" in block
    assert "Do not treat this answer as settled" in block


def test_two_sources_are_rejected_in_strict_mode():
    with pytest.raises(VerificationError, match="only 2 independent"):
        verify_sources(_two_sources(), strict=True)
    with pytest.raises(VerificationError, match="only 2 independent"):
        verify_research_answer("An answer.", _two_sources(), enforce=True)


def test_same_domain_duplicates_count_as_one():
    sources = [
        Source(url="https://example.com/a", title="A"),
        Source(url="https://www.example.com/b", title="B"),
        Source(url="https://example.com/c", title="C"),
        Source(url="https://wikipedia.org/wiki/X", title="X"),
    ]
    result = verify_sources(sources)
    assert result.independent_count == 2  # example.com + wikipedia.org
    assert result.duplicates_merged == 2
    assert result.meets_minimum is False
    assert result.status == "unverified"


def test_minimum_is_three_by_default():
    assert MIN_INDEPENDENT_SOURCES == 3


def test_sources_without_url_or_title_are_not_credible():
    sources = [
        Source(url="https://example.com/a", title="A"),
        Source(url="", title="No URL at all"),
        Source(url="https://wikipedia.org/wiki/X", title=""),
        Source(url="not-a-url", title="Not a URL"),
    ]
    result = verify_sources(sources)
    assert result.total_sources == 4
    assert result.credible_count == 1
    assert result.independent_count == 1
    assert result.meets_minimum is False


def test_domain_normalization():
    assert normalize_domain("https://www.example.com/x") == "example.com"
    assert normalize_domain("https://news.example.co.uk/x") == "example.co.uk"
    assert normalize_domain("https://sub.nasa.gov:8080/x") == "nasa.gov"
    assert normalize_domain("not-a-url") == ""
    assert normalize_domain("") == ""


# --- conflicting claims ------------------------------------------------------

def test_conflicting_claims_produce_both_sides_explanation():
    sources = [
        Source(
            url="https://example.com/a", title="A",
            claim="Black holes destroy all information.",
        ),
        Source(
            url="https://wikipedia.org/wiki/X", title="X",
            claim="Black holes destroy all information.",
        ),
        Source(
            url="https://nasa.gov/y", title="Y",
            claim="Information may escape via Hawking radiation.",
        ),
    ]
    result = verify_sources(sources, question="Do black holes destroy information?")
    assert result.status == "contested"
    assert result.meets_minimum is True
    assert len(result.conflicts) == 1
    assert len(result.conflicts[0].sides) == 2
    both = result.both_sides_text
    assert "Side A" in both and "Side B" in both
    assert "Black holes destroy all information." in both
    assert "Information may escape via Hawking radiation." in both
    assert "example.com" in both and "nasa.gov" in both
    block = format_verification_block(result)
    assert "CONTESTED" in block
    assert "Side A" in block  # the explanation travels with the marking


def test_conflicting_stances_produce_both_sides_explanation():
    sources = [
        Source(
            url="https://example.com/a", title="A",
            claim="Coffee is healthy.", stance="supports",
        ),
        Source(
            url="https://wikipedia.org/wiki/X", title="X",
            claim="Coffee is healthy.", stance="refutes",
        ),
        Source(
            url="https://nasa.gov/y", title="Y",
            claim="Coffee is healthy.", stance="supports",
        ),
    ]
    conflicts = detect_conflicts(sources)
    assert len(conflicts) == 1
    assert len(conflicts[0].sides) == 2
    assert sum(len(side.sources) for side in conflicts[0].sides) == 3


def test_agreeing_sources_have_no_conflict():
    result = verify_sources(_three_sources())
    assert result.conflicts == []
    assert result.both_sides_text == ""


# --- uncertainty marking on a full answer ------------------------------------

def test_verify_research_answer_appends_marking():
    verified = verify_research_answer(
        "Black holes are dense.", _two_sources(),
        question="What is a black hole?",
    )
    assert verified.answer == "Black holes are dense."
    assert verified.verification.status == "unverified"
    assert verified.text.startswith("Black holes are dense.")
    assert "UNVERIFIED" in verified.text

    verified = verify_research_answer(
        "Black holes are dense.", _three_sources(),
        question="What is a black hole?",
    )
    assert "VERIFIED" in verified.text


def test_verify_sources_accepts_plain_dicts():
    result = verify_sources([
        {"url": "https://a.example.com/1", "title": "One"},
        {"url": "https://b.example.org/2", "title": "Two"},
        {"url": "https://c.example.net/3", "title": "Three"},
    ])
    assert result.independent_count == 3
    assert result.status == "verified"


# --- brain hook ---------------------------------------------------------------

def test_brain_chat_verifies_supplied_sources():
    brain = _mock_brain()
    result = brain.chat(
        "research black holes",
        research_sources=_three_sources(),
    )
    assert result.verification is not None
    assert result.verification.status == "verified"
    assert "VERIFIED" in result.answer

    result = brain.chat(
        "research black holes",
        research_sources=_two_sources(),
    )
    assert result.verification is not None
    assert result.verification.status == "unverified"
    assert "UNVERIFIED" in result.answer


def test_brain_chat_without_sources_is_unchanged():
    brain = _mock_brain()
    result = brain.chat("research black holes")
    assert result.verification is None
    assert "Research verification" not in result.answer


def test_brain_chat_verification_can_be_disabled():
    brain = _mock_brain()
    result = brain.chat(
        "research black holes",
        research_sources=_two_sources(),
        verify_research=False,
    )
    assert result.verification is None
    assert "UNVERIFIED" not in result.answer


# --- agent wiring: live-web research path ------------------------------------

def test_run_web_search_marks_thin_sources_unverified(db_session):
    user = _make_user(db_session)
    service = AgentService(
        db_session, user.id, brain=_mock_brain(),
        workspace_manager=StubWorkspace([
            {"title": "A", "url": "https://example.com/a"},
            {"title": "B", "url": "https://wikipedia.org/wiki/X"},
        ]),
    )
    row = service.run_web_search("NOVA", "black holes")
    assert row.status == "done"
    assert "UNVERIFIED" in row.result
    assert "only 2 independent source(s)" in row.result


def test_run_web_search_marks_three_domains_verified(db_session):
    user = _make_user(db_session)
    service = AgentService(
        db_session, user.id, brain=_mock_brain(),
        workspace_manager=StubWorkspace([
            {"title": "A", "url": "https://example.com/a"},
            {"title": "B", "url": "https://wikipedia.org/wiki/X"},
            {"title": "C", "url": "https://nasa.gov/y"},
        ]),
    )
    row = service.run_web_search("NOVA", "black holes")
    assert row.status == "done"
    assert "VERIFIED" in row.result
    assert "UNVERIFIED" not in row.result


def test_run_web_search_same_domain_duplicates_flagged(db_session):
    user = _make_user(db_session)
    service = AgentService(
        db_session, user.id, brain=_mock_brain(),
        workspace_manager=StubWorkspace([
            {"title": "A", "url": "https://example.com/a"},
            {"title": "B", "url": "https://example.com/b"},
            {"title": "C", "url": "https://example.com/c"},
        ]),
    )
    row = service.run_web_search("NOVA", "black holes")
    assert row.status == "done"
    assert "UNVERIFIED" in row.result
    assert "only 1 independent source(s)" in row.result


def test_create_task_appends_verification_to_live_web_results(db_session):
    user = _make_user(db_session)
    service = AgentService(
        db_session, user.id, brain=_mock_brain(),
        workspace_manager=StubWorkspace([
            {"title": "A", "url": "https://example.com/a"},
            {"title": "B", "url": "https://wikipedia.org/wiki/X"},
            {"title": "C", "url": "https://nasa.gov/y"},
        ]),
    )
    row = service.create_task(
        agent_name="ORION", title="research black holes",
        capability="research",
    )
    assert row.status == "done"
    assert "Live web results" in row.result
    assert "VERIFIED" in row.result


def test_agent_verification_can_be_disabled(db_session):
    user = _make_user(db_session)
    service = AgentService(
        db_session, user.id, brain=_mock_brain(),
        workspace_manager=StubWorkspace([
            {"title": "A", "url": "https://example.com/a"},
            {"title": "B", "url": "https://wikipedia.org/wiki/X"},
        ]),
        verify_research=False,
    )
    row = service.run_web_search("NOVA", "black holes")
    assert row.status == "done"
    assert "Research verification" not in row.result


def test_agent_verification_default_is_on(db_session):
    user = _make_user(db_session)
    service = AgentService(db_session, user.id, brain=_mock_brain())
    assert service.verify_research is True
