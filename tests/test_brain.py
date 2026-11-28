"""Core Brain unit tests (Master Plan 1, Phase 3).

Covers: intent routing (rules + LLM fallback), planning (single-step vs
multi-step with dependencies), the tool registry (typed arguments), the
document reader, authorized code execution (allow-list), image
understanding (honest "unsupported" on the mock), and retry + fallback
across providers.
"""

from __future__ import annotations

import pytest

from core_brain.brain import BrainError, CoreBrain
from core_brain.code_exec import CodeExecError, run_authorized_command, run_python_code
from core_brain.documents import DocumentError, read_document
from core_brain.images import UnsupportedCapabilityError, describe_image
from core_brain.intent import classify, classify_rules
from core_brain.planning import plan_for
from core_brain.providers.base import ChatMessage, ChatResponse, ProviderError
from core_brain.providers.mock import MockProvider
from core_brain.tools import ToolError, ToolRegistry


# --- Intent routing ------------------------------------------------------

def test_routing_rules():
    assert classify_rules("hello there") == "greeting"
    assert classify_rules("What is the capital of France?") == "question"
    assert classify_rules("research quantum computing for me") == "research"
    assert classify_rules("search the web for cheap flights") == "web_search"
    assert classify_rules("read the file notes.md please") == "read_document"
    assert classify_rules("write python code to sort a list") == "write_code"
    assert classify_rules("run this python code: print(1)") == "run_code"
    assert classify_rules("analyse this data and chart it") == "data_analysis"
    assert classify_rules("remind me at 6pm to call mum") == "scheduling"
    assert classify_rules("post this on facebook") == "social_media"
    assert classify_rules("blorp wibble") == "general"


def test_routing_uses_rules_with_mock_provider():
    # The mock is test-only: asking it to classify would prove nothing,
    # so the brain must use the deterministic rules with it.
    assert classify("hello there", MockProvider()) == "greeting"
    assert classify("research black holes", MockProvider()) == "research"


def test_routing_llm_failure_falls_back_to_rules():
    class BrokenLlmProvider(MockProvider):
        name = "broken-llm"

        def chat(self, messages, **kwargs):
            raise ProviderError("boom")

    # classify_with_llm is only used for non-mock providers; simulate one
    # whose LLM call fails — the rules must still answer.
    from core_brain.intent import classify_with_llm

    assert classify_with_llm(BrokenLlmProvider(), "hello") is None
    assert classify("hello", BrokenLlmProvider()) == "greeting"


def test_routing_llm_json_answer_used_when_valid():
    class FakeLlmProvider(MockProvider):
        name = "fake-llm"

        def chat(self, messages, **kwargs):
            return ChatResponse(text='{"intent": "research"}', model="x", provider="fake-llm")

    assert classify("something ambiguous", FakeLlmProvider()) == "research"


# --- Planning ------------------------------------------------------------

def test_plan_simple_request_is_one_step():
    plan = plan_for("question", "What is the capital of France?")
    assert plan.intent == "question"
    assert len(plan.steps) == 1
    assert plan.steps[0].agent == "ORION"
    assert plan.steps[0].depends_on == []


def test_plan_multi_step_has_dependencies():
    plan = plan_for(
        "general", "research solar panels then compare prices then write a summary"
    )
    assert len(plan.steps) == 3
    assert plan.steps[0].depends_on == []
    assert plan.steps[1].depends_on == [0]
    assert plan.steps[2].depends_on == [1]


def test_plan_numbered_steps():
    plan = plan_for("general", "1. research the topic\n2. draft the outline\n3. write it up")
    assert len(plan.steps) == 3
    assert plan.steps[2].depends_on == [1]


def test_plan_assigns_agent_by_intent():
    assert plan_for("write_code", "write code").steps[0].agent == "NEXUS"
    assert plan_for("scheduling", "remind me").steps[0].agent == "CHRONOS"
    assert plan_for("read_document", "read notes.md").steps[0].agent == "ATLAS"
    assert plan_for("read_document", "read notes.md").steps[0].tool == "read_document"


# --- Tool registry ---------------------------------------------------------

def test_tool_registry_typed_calls():
    registry = ToolRegistry()
    registry.register_function(
        "add", "Add two numbers.", {"a": "int", "b": "int"}, lambda a, b: a + b
    )
    assert registry.call("add", {"a": 2, "b": 3}) == 5
    assert registry.list_tools() == ["add"]
    with pytest.raises(ToolError, match="missing required argument"):
        registry.call("add", {"a": 2})
    with pytest.raises(ToolError, match="must be int"):
        registry.call("add", {"a": "two", "b": 3})
    with pytest.raises(ToolError, match="Unknown tool"):
        registry.call("nope", {})


def test_tool_registry_rejects_duplicate_registration():
    registry = ToolRegistry()
    registry.register_function("echo", "Echo.", {"text": "str"}, lambda text: text)
    with pytest.raises(ToolError, match="already registered"):
        registry.register_function("echo", "Echo.", {"text": "str"}, lambda text: text)


# --- Documents -----------------------------------------------------------

def test_read_document_ok(tmp_path):
    doc = tmp_path / "notes.md"
    doc.write_text("# Hello\nSome notes.", encoding="utf-8")
    assert read_document("notes.md", str(tmp_path)) == "# Hello\nSome notes."


def test_read_document_refuses_traversal(tmp_path):
    outside = tmp_path.parent / "secret.md"
    outside.write_text("secret", encoding="utf-8")
    with pytest.raises(DocumentError, match="outside the allowed directory"):
        read_document("../secret.md", str(tmp_path))


def test_read_document_refuses_wrong_suffix(tmp_path):
    (tmp_path / "run.py").write_text("print(1)", encoding="utf-8")
    with pytest.raises(DocumentError, match="only .txt and .md"):
        read_document("run.py", str(tmp_path))


def test_read_document_missing(tmp_path):
    with pytest.raises(DocumentError, match="not found"):
        read_document("nope.md", str(tmp_path))


# --- Authorized code execution -------------------------------------------

def test_code_exec_version_allowed():
    result = run_authorized_command(["python3", "--version"])
    assert result.returncode == 0
    assert "Python 3" in result.stdout + result.stderr
    assert result.timed_out is False


def test_code_exec_python_snippet_allowed():
    result = run_python_code("print(2 + 3)")
    assert result.returncode == 0
    assert result.stdout.strip() == "5"


def test_code_exec_rejects_other_commands():
    for argv in (
        ["rm", "-rf", "/"],
        ["bash", "-c", "echo hi"],
        ["curl", "https://example.com"],
        ["python3", "--version; rm -rf /"],
        ["python3", "-c", "print(1)", "extra"],
        [],
    ):
        with pytest.raises(CodeExecError, match="Refused"):
            run_authorized_command(argv)


def test_code_exec_timeout_enforced():
    result = run_python_code("import time; time.sleep(5)", timeout=1)
    assert result.timed_out is True


# --- Image understanding ---------------------------------------------------

def test_describe_image_unsupported_on_mock():
    with pytest.raises(UnsupportedCapabilityError, match="unsupported by the current provider"):
        describe_image(MockProvider(), b"\x89PNG...", "image/png")


# --- Brain: retry + fallback ----------------------------------------------

class FailingProvider(MockProvider):
    name = "failing"

    def __init__(self, failures: int = 99) -> None:
        super().__init__()
        self.failures = failures
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            raise ProviderError("simulated provider failure")
        return super().chat(messages, **kwargs)


def test_brain_retries_then_succeeds_on_same_provider():
    failing = FailingProvider(failures=1)
    brain = CoreBrain(providers=[failing], sleep_fn=lambda s: None)
    result = brain.chat("hello")
    assert failing.calls == 2  # 1 failure + 1 retry
    assert "Hello" in result.answer
    assert result.provider == "failing"


def test_brain_falls_back_to_next_provider():
    failing = FailingProvider(failures=99)
    brain = CoreBrain(providers=[failing, MockProvider()], sleep_fn=lambda s: None)
    result = brain.chat("What is the capital of France?")
    assert result.provider == "mock"
    assert "Paris" in result.answer


def test_brain_raises_when_all_providers_fail():
    brain = CoreBrain(providers=[FailingProvider()], sleep_fn=lambda s: None)
    with pytest.raises(BrainError, match="All configured providers failed"):
        brain.chat("hello")


def test_brain_chat_end_to_end_with_mock(tmp_path):
    (tmp_path / "notes.md").write_text("The vault code is 1234.", encoding="utf-8")
    brain = CoreBrain(
        providers=[MockProvider()], documents_base_dir=str(tmp_path), sleep_fn=lambda s: None
    )
    result = brain.chat("read the file notes.md", is_owner=True)
    assert result.intent == "read_document"
    assert result.tools_used == ["read_document"]
    assert "vault code is 1234" in result.plan.steps[0].outcome
    assert result.provider == "mock"


def test_brain_code_tool_refused_for_non_owner():
    brain = CoreBrain(providers=[MockProvider()], sleep_fn=lambda s: None)
    result = brain.chat("run this python code: ```python\nprint(1)\n```", is_owner=False)
    assert result.intent == "run_code"
    assert result.tools_used == []
    assert "only the owner" in result.plan.steps[0].outcome
