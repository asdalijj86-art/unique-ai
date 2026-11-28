"""Instruction understanding — intent routing (Master Plan 1, Phase 3).

Two layers, in order:

1. **LLM-backed routing** when a real provider is configured: the brain
   asks the model to classify the message as one JSON intent. If the model
   call fails or the reply is not valid JSON, routing falls back to layer 2
   — a failed classification never fails the whole request.
2. **Deterministic rules** — keyword matching (English + Roman Urdu/Urdu
   keywords). This is the whole router when the provider is the test mock
   (asking a fake provider to classify would prove nothing) or when no
   real provider is configured.
"""

from __future__ import annotations

import json
import re

from core_brain.providers.base import BaseProvider, ChatMessage

INTENTS = (
    "greeting",
    "question",
    "research",
    "web_search",
    "read_document",
    "write_code",
    "run_code",
    "data_analysis",
    "scheduling",
    "social_media",
    "general",
)

# Keyword rules: intent -> regex (case-insensitive). Order matters — the
# first matching intent wins.
_RULES: list[tuple[str, str]] = [
    ("greeting", r"\b(hello|hi|hey|salam|assalam|aoa|good morning|good evening)\b"),
    (
        "run_code",
        r"\b(run|execute)\b.*\b(code|python|script)\b|\bpython\b.*\b(run|execute)\b",
    ),
    (
        "write_code",
        r"\b(write|create|make|build|generate)\b.*\b(code|function|script|program|app)\b|\bpython\b.*\b(code|function|script)\b",
    ),
    (
        "read_document",
        r"\b(read|open|summarise|summarize|explain)\b.*\b(document|file|note|readme|\.md|\.txt)\b|\bread\b.*\bfile\b",
    ),
    ("research", r"\b(research|investigate|deep dive|find out|learn about)\b"),
    (
        "web_search",
        r"\b(search|google|look up|find)\b.*\b(web|online|internet)\b|\bsearch\b.*\bfor\b",
    ),
    (
        "data_analysis",
        r"\b(analys|analyze|analyse|data|statistics|stats|chart|numbers|calculate)\b",
    ),
    (
        "scheduling",
        r"\b(schedule|remind|alarm|calendar|appointment|meeting|task|todo)\b",
    ),
    (
        "social_media",
        r"\b(post|tweet|facebook|instagram|tiktok|youtube|whatsapp|share)\b",
    ),
    ("question", r"\b(what|why|how|when|where|who|which|is|are|can|could|should)\b.*\?|\?$"),
]

_LLM_PROMPT = (
    "Classify the user's message into exactly one of these intents: "
    + ", ".join(INTENTS)
    + ". Reply with ONLY a JSON object like {\"intent\": \"question\"} — no other text."
)


def classify_rules(message: str) -> str:
    """Deterministic keyword routing. Never raises; returns 'general'."""
    text = (message or "").strip().lower()
    if not text:
        return "general"
    for intent, pattern in _RULES:
        if re.search(pattern, text):
            return intent
    return "general"


def classify_with_llm(provider: BaseProvider, message: str) -> str | None:
    """Ask a real provider to classify. Returns None on any failure so the
    caller falls back to the rules (a bad classification must never fail
    the request)."""
    try:
        response = provider.chat(
            [
                ChatMessage(role="system", content=_LLM_PROMPT),
                ChatMessage(role="user", content=message),
            ]
        )
        parsed = json.loads(response.text.strip())
        intent = str(parsed.get("intent", "")).strip().lower()
        return intent if intent in INTENTS else None
    except Exception:
        return None


def classify(message: str, provider: BaseProvider | None = None) -> str:
    """Route a message to an intent.

    LLM-backed when a real, configured provider is given; deterministic
    rules otherwise (mock provider, no provider, or LLM failure).
    """
    if provider is not None and provider.name != "mock" and provider.is_configured():
        llm_intent = classify_with_llm(provider, message)
        if llm_intent is not None:
            return llm_intent
    return classify_rules(message)
