"""Research verification (Master Plan 2 v3, Phase 13 — re-audit items
21+22, v3 §10).

The plan's §10 rule — «کم از کم تین آزاد معتبر ذرائع» (at least three
independent credible sources) — had NO enforcement anywhere: no module
checked a source count, and no test pinned a minimum. This module is
that enforcement, plus the two companion pieces the re-audit found
missing: uncertainty marking and a conflicting-claims explanation.

What it does
------------
- **Independent-source count.** Sources are deduplicated by
  registrable domain (``example.com`` and ``www.example.com`` are one
  source; three URLs from ``example.com`` count as ONE). The default
  minimum is :data:`MIN_INDEPENDENT_SOURCES` = 3.
- **Credibility, honestly.** A source is *credible* here when it
  carries a usable ``http(s)`` URL with a real domain AND a non-empty
  title. That is a checkable floor, not a reputation judgement: this
  module does NOT invent a reputation score for a domain it has never
  seen. Callers that maintain a trust list can pass
  ``trusted_domains`` / ``untrusted_domains``; an untrusted domain is
  never counted as credible, a trusted one always is.
- **Uncertainty marking.** Every verification carries a confidence
  score (0.0–1.0) and a status: ``verified`` (≥3 independent credible
  sources, no disagreement), ``contested`` (sources disagree), or
  ``unverified`` (too few independent sources, or none credible).
  ``format_verification_block`` renders the marking that is appended
  to a research answer — an answer is never delivered as settled
  when its evidence is thin or disagreeing.
- **Conflicting claims.** A source may carry the claim it asserts
  (``claim``) and/or a stance towards the question (``stance`` =
  ``"supports"`` / ``"refutes"``). When sources disagree, the result
  holds a both-sides explanation: each side, its claim, and the
  sources behind it — plus what would settle it. The explanation
  never invents a reason for the disagreement; it states the
  disagreement and what is missing.

Where it is enforced
--------------------
- ``agents/service.py``: every live web result appended to a task row
  (``_append_live_web_results`` and ``run_web_search``) is verified
  and the verification block is appended to the row's result.
  Default-on; ``AgentService(verify_research=False)`` disables it.
- ``core_brain/brain.py``: ``CoreBrain.chat(..., research_sources=[...])``
  verifies supplied sources and appends the block to the answer.
  With no sources supplied nothing changes — the brain cannot verify
  an answer it was given no sources for, and it says so nowhere by
  pretending.
- Strict mode: ``verify_sources(..., strict=True)`` (or
  ``verify_research_answer(..., enforce=True)``) raises
  :class:`VerificationError` instead of returning an ``unverified``
  result. The agent wiring uses the flagging mode (mark + deliver),
  because a thin-but-real result is still real evidence; strict mode
  is for callers that must refuse a thin answer outright.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

MIN_INDEPENDENT_SOURCES = 3

# Confidence = 0.6 * coverage + 0.4 * agreement, where coverage is the
# independent-source count capped at the minimum and agreement is 1.0
# with no conflicts, 0.5 when sources disagree. A fully-sourced,
# agreeing answer scores 1.0; two agreeing sources score 0.8 but are
# still UNVERIFIED — the score measures evidence strength, the status
# enforces the rule.
_COVERAGE_WEIGHT = 0.6
_AGREEMENT_WEIGHT = 0.4
_CONFLICT_AGREEMENT = 0.5

# Second-level labels that make a domain's registrable part three
# labels long (``example.co.uk`` is one source, not ``co.uk``).
_MULTI_LEVEL_SUFFIXES = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk", "co.jp", "co.nz", "com.au",
    "co.za", "com.br", "co.in", "co.kr", "com.mx", "co.il",
})

_UNTRUSTED_SCHEMES = frozenset({"", "ftp", "file", "javascript", "data"})


class VerificationError(ValueError):
    """Strict-mode refusal: a research answer did not meet the
    minimum-source rule (or had no credible source at all)."""


@dataclass
class Source:
    """One source behind a research answer.

    ``url`` and ``title`` are the evidence floor (both needed for the
    source to count as credible). ``author`` is recorded when known
    and shown in the both-sides explanation. ``claim`` is the claim
    this source asserts about the question; ``stance`` is
    ``"supports"`` / ``"refutes"`` / ``None`` towards the question.
    """

    url: str = ""
    title: str = ""
    author: str | None = None
    claim: str | None = None
    stance: str | None = None

    def normalized_stance(self) -> str | None:
        value = (self.stance or "").strip().lower()
        return value if value in ("supports", "refutes") else None

    def normalized_claim(self) -> str:
        return re.sub(r"\s+", " ", (self.claim or "").strip().lower())


@dataclass
class ConflictSide:
    """One side of a disagreement: its claim + the sources behind it."""

    claim: str
    sources: list[Source] = field(default_factory=list)

    @property
    def domains(self) -> list[str]:
        seen: list[str] = []
        for source in self.sources:
            domain = normalize_domain(source.url)
            if domain and domain not in seen:
                seen.append(domain)
        return seen


@dataclass
class Conflict:
    """Sources disagree. ``sides`` holds every side (≥2)."""

    sides: list[ConflictSide] = field(default_factory=list)


@dataclass
class VerificationResult:
    """The verdict on one research answer's sources."""

    question: str = ""
    total_sources: int = 0
    independent_count: int = 0
    credible_count: int = 0
    duplicates_merged: int = 0
    min_independent_sources: int = MIN_INDEPENDENT_SOURCES
    meets_minimum: bool = False
    confidence: float = 0.0
    # "verified" | "contested" | "unverified"
    status: str = "unverified"
    reasons: list[str] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)

    @property
    def marking(self) -> str:
        """One-line uncertainty marking, e.g. ``UNVERIFIED (confidence
        0.80)`` — the text that must accompany the answer."""
        return f"{self.status.upper()} (confidence {self.confidence:.2f})"

    @property
    def both_sides_text(self) -> str:
        """The conflicting-claims explanation, or "" when sources agree."""
        if not self.conflicts:
            return ""
        lines: list[str] = ["Sources disagree:"]
        for conflict in self.conflicts:
            for i, side in enumerate(conflict.sides, start=1):
                label = chr(ord("A") + i - 1)
                domains = ", ".join(side.domains) or "unknown source"
                lines.append(
                    f"- Side {label} ({len(side.sources)} source(s): "
                    f"{domains}) claims: {side.claim!r}"
                )
        lines.append(
            "These claims cannot both be right as stated. Treat neither "
            "side as settled until a further independent source confirms "
            "one of them, or the difference behind them (date, definition, "
            "scope) is resolved."
        )
        return "\n".join(lines)


def normalize_domain(url: str) -> str:
    """Registrable domain of a URL ("" when the URL has no host).

    ``https://www.example.com/x`` → ``example.com``;
    ``https://news.example.co.uk/x`` → ``example.co.uk``. The host is
    lowercased, a leading ``www.`` is stripped, and a port is dropped.
    """
    try:
        host = (urlparse(url or "").hostname or "").strip().lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host:
        return ""
    labels = host.split(".")
    suffix = ".".join(labels[-2:])
    if suffix in _MULTI_LEVEL_SUFFIXES and len(labels) >= 3:
        return ".".join(labels[-3:])
    return suffix


def is_credible(
    source: Source,
    trusted_domains: frozenset[str] | set[str] | None = None,
    untrusted_domains: frozenset[str] | set[str] | None = None,
) -> bool:
    """The checkable credibility floor: a usable http(s) URL with a
    real domain AND a non-empty title.

    An untrusted domain is never credible; a trusted domain is
    credible on its URL alone (its title may be missing from a bare
    link). Anything else needs both URL and title — a bare link with
    no title cannot be checked, and a title with no URL cannot be
    traced back to its source.
    """
    domain = normalize_domain(source.url)
    if untrusted_domains and domain in untrusted_domains:
        return False
    if trusted_domains and domain in trusted_domains:
        return True
    try:
        scheme = (urlparse(source.url or "").scheme or "").lower()
    except ValueError:
        return False
    if scheme in _UNTRUSTED_SCHEMES or scheme not in ("http", "https"):
        return False
    return bool(domain) and bool((source.title or "").strip())


def independent_sources(
    sources: list[Source],
    trusted_domains: frozenset[str] | set[str] | None = None,
    untrusted_domains: frozenset[str] | set[str] | None = None,
) -> tuple[list[Source], int, list[str]]:
    """Deduplicate credible sources by domain.

    Returns ``(representatives, duplicates_merged, domains)``: one
    representative source per distinct registrable domain (the first
    credible source seen for that domain), how many extra sources
    collapsed into those domains, and the domains in first-seen order.
    Same-domain duplicates count as ONE independent source.
    """
    representatives: list[Source] = []
    domains: list[str] = []
    merged = 0
    for source in sources:
        if not is_credible(source, trusted_domains, untrusted_domains):
            continue
        domain = normalize_domain(source.url)
        if domain in domains:
            merged += 1
            continue
        domains.append(domain)
        representatives.append(source)
    return representatives, merged, domains


def detect_conflicts(sources: list[Source]) -> list[Conflict]:
    """Find disagreements among the (credible) sources.

    Stance wins when present: a ``supports`` group and a ``refutes``
    group on the same question conflict. Otherwise sources are
    grouped by their normalized claim text — two or more distinct
    non-empty claims about the same question conflict. A single claim
    (or no claims at all) is agreement, not a conflict.
    """
    credible = [s for s in sources if s.normalized_stance() or s.normalized_claim()]
    if not credible:
        return []
    supporters = [s for s in credible if s.normalized_stance() == "supports"]
    refuters = [s for s in credible if s.normalized_stance() == "refutes"]
    if supporters and refuters:
        return [
            Conflict(
                sides=[
                    ConflictSide(
                        claim=supporters[0].claim or "the question as asked",
                        sources=supporters,
                    ),
                    ConflictSide(
                        claim=refuters[0].claim or "the opposite of the question",
                        sources=refuters,
                    ),
                ]
            )
        ]
    by_claim: dict[str, list[Source]] = {}
    for source in credible:
        claim = source.normalized_claim()
        if claim:
            by_claim.setdefault(claim, []).append(source)
    if len(by_claim) < 2:
        return []
    # Keep the caller's original claim wording on the first source.
    sides = [
        ConflictSide(claim=group[0].claim or "", sources=group)
        for group in by_claim.values()
    ]
    return [Conflict(sides=sides)]


def verify_sources(
    sources: list[Source] | list[dict] | None,
    question: str = "",
    min_independent_sources: int = MIN_INDEPENDENT_SOURCES,
    trusted_domains: frozenset[str] | set[str] | None = None,
    untrusted_domains: frozenset[str] | set[str] | None = None,
    strict: bool = False,
) -> VerificationResult:
    """Verify a research answer's sources against the §10 rule.

    ``sources`` may be :class:`Source` objects or plain dicts with
    the same keys (``url`` / ``title`` / ``author`` / ``claim`` /
    ``stance``). ``strict=True`` raises :class:`VerificationError`
    when the minimum is not met instead of returning an ``unverified``
    result.
    """
    if min_independent_sources < 1:
        raise ValueError("min_independent_sources must be at least 1.")
    parsed: list[Source] = []
    for raw in sources or []:
        if isinstance(raw, Source):
            parsed.append(raw)
        elif isinstance(raw, dict):
            parsed.append(
                Source(
                    url=str(raw.get("url") or ""),
                    title=str(raw.get("title") or ""),
                    author=raw.get("author"),
                    claim=raw.get("claim"),
                    stance=raw.get("stance"),
                )
            )
        else:
            raise TypeError(f"Unsupported source: {raw!r}")
    representatives, merged, domains = independent_sources(
        parsed, trusted_domains, untrusted_domains
    )
    credible = sum(
        1
        for s in parsed
        if is_credible(s, trusted_domains, untrusted_domains)
    )
    independent = len(representatives)
    conflicts = detect_conflicts(representatives)
    meets = independent >= min_independent_sources
    coverage = min(1.0, independent / min_independent_sources)
    agreement = _CONFLICT_AGREEMENT if conflicts else 1.0
    confidence = round(
        _COVERAGE_WEIGHT * coverage + _AGREEMENT_WEIGHT * agreement, 2
    )
    if independent == 0:
        confidence = 0.0
    reasons: list[str] = []
    if not meets:
        reasons.append(
            f"only {independent} independent source(s) "
            f"(minimum {min_independent_sources} required)"
        )
    if merged:
        reasons.append(
            f"{merged} same-domain duplicate(s) counted as one source each"
        )
    if credible < len(parsed):
        reasons.append(
            f"{len(parsed) - credible} source(s) had no usable URL/title "
            "and were not counted as credible"
        )
    if conflicts:
        reasons.append(
            f"sources disagree ({len(conflicts[0].sides)} sides) — "
            "see the both-sides explanation"
        )
    if meets and not conflicts:
        status = "verified"
    elif conflicts and meets:
        status = "contested"
    else:
        status = "unverified"
    result = VerificationResult(
        question=(question or "").strip(),
        total_sources=len(parsed),
        independent_count=independent,
        credible_count=credible,
        duplicates_merged=merged,
        min_independent_sources=min_independent_sources,
        meets_minimum=meets,
        confidence=confidence,
        status=status,
        reasons=reasons,
        conflicts=conflicts,
        domains=domains,
    )
    if strict and not meets:
        raise VerificationError(
            "Research answer rejected: " + "; ".join(reasons)
            if reasons
            else "Research answer rejected: no independent sources."
        )
    return result


def format_verification_block(result: VerificationResult) -> str:
    """The uncertainty marking appended to a research answer.

    Always present (verified or not) so a reader can see the evidence
    grade at a glance; contested answers carry the both-sides
    explanation with them.
    """
    if result.status == "verified":
        head = (
            f"[Research verification — VERIFIED: "
            f"{result.independent_count} independent source(s). "
            f"Confidence {result.confidence:.2f}.]"
        )
    else:
        detail = "; ".join(result.reasons) or "insufficient evidence"
        head = (
            f"[Research verification — {result.status.upper()}: "
            f"{detail}. Confidence {result.confidence:.2f}. "
            f"Do not treat this answer as settled.]"
        )
    if result.both_sides_text:
        return head + "\n" + result.both_sides_text
    return head


@dataclass
class VerifiedAnswer:
    """A research answer with its verification attached."""

    answer: str
    verification: VerificationResult
    text: str  # answer + verification block


def verify_research_answer(
    answer: str,
    sources: list[Source] | list[dict] | None,
    question: str = "",
    min_independent_sources: int = MIN_INDEPENDENT_SOURCES,
    trusted_domains: frozenset[str] | set[str] | None = None,
    untrusted_domains: frozenset[str] | set[str] | None = None,
    enforce: bool = False,
) -> VerifiedAnswer:
    """Verify a research answer and return it with its marking.

    ``enforce=True`` raises :class:`VerificationError` when the
    minimum is not met (strict mode); otherwise the answer is
    returned flagged ``UNVERIFIED`` / ``CONTESTED`` as applicable.
    """
    result = verify_sources(
        sources,
        question=question,
        min_independent_sources=min_independent_sources,
        trusted_domains=trusted_domains,
        untrusted_domains=untrusted_domains,
        strict=enforce,
    )
    text = (answer or "").rstrip() + "\n\n" + format_verification_block(result)
    return VerifiedAnswer(answer=answer or "", verification=result, text=text)
