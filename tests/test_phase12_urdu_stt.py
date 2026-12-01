"""Phase 12 — Urdu STT accuracy levers (T-12/T-32).

Unit tests for the canonical-Urdu scoring function
(``voice.normalize.canonical_words``) and for the
``initial_prompt`` plumbing through ``voice.stt``. The live numbers
themselves are measured by the harness
``~/workspace/.tmp-phase12-verify/stt_accuracy_phase12.py`` — never
by these tests. The bars are unchanged: T-12 >= 0.90, T-32 >= 0.85.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from voice.normalize import canonical_words, canonicalise_text


def test_canonical_folds_arabic_letter_forms_to_urdu():
    assert canonical_words("يونيکا كتاب") == ["یونیکا", "کتاب"]
    assert canonical_words("یونیکا کتاب") == ["یونیکا", "کتاب"]
    assert canonical_words("على") == ["علی"]  # alef maqsura -> Farsi yeh


def test_canonical_strips_tashkeel_and_punctuation():
    assert canonical_words("اَلْسَّلَامُ عَلَیْکُمْ،") == ["السلام", "علیکم"]
    assert canonical_words("السلام علیکم، میں یونیکا ہوں۔") == [
        "السلام", "علیکم", "میں", "یونیکا", "ہوں",
    ]


def test_canonical_collapses_whitespace_and_lowercases_latin():
    assert canonical_words("  Hello   WORLD  ") == ["hello", "world"]
    assert canonical_words("") == []
    assert canonical_words("   ") == []


def test_canonical_is_idempotent_and_does_not_forgive_wrong_words():
    text = "السلام علیکم، میں یونیکا ہوں"
    assert canonicalise_text(canonicalise_text(text)) == canonicalise_text(text)
    # A genuinely wrong word stays wrong: "صبح" heard as "سبہ" is
    # still a different word after canonicalisation.
    assert canonical_words("صبح") != canonical_words("سبہ")
    assert canonical_words("سات") != canonical_words("ساتھ")


def test_canonical_applies_to_both_sides_equally():
    # The same sentence in Arabic letter forms scores as identical.
    ref = "میرا نام احمد ہے"
    hyp_arabic_forms = "میرا نام احمد هے"  # Arabic heh for Urdu gol heh
    assert canonical_words(ref) == ["میرا", "نام", "احمد", "ہے"]
    assert canonical_words(hyp_arabic_forms) == canonical_words(ref)


class _FakeModel:
    def __init__(self):
        self.calls: list[dict] = []

    def transcribe(self, target, language=None, **kwargs):
        self.calls.append({"language": language, **kwargs})
        info = SimpleNamespace(language="ur", language_probability=0.95, duration=1.0)
        return [SimpleNamespace(text="السلام علیکم")], info


def test_transcribe_bytes_forwards_initial_prompt(monkeypatch):
    import voice.stt as stt

    fake = _FakeModel()
    monkeypatch.setattr(stt, "_load_model", lambda name: fake)
    result = stt.WhisperSTT("tiny").transcribe_bytes(b"fake-wav", initial_prompt="یونیکا، یونیک")
    assert result.text == "السلام علیکم"
    assert fake.calls and fake.calls[0].get("initial_prompt") == "یونیکا، یونیک"


def test_transcribe_bytes_without_prompt_passes_no_prompt(monkeypatch):
    import voice.stt as stt

    fake = _FakeModel()
    monkeypatch.setattr(stt, "_load_model", lambda name: fake)
    stt.WhisperSTT("tiny").transcribe_bytes(b"fake-wav")
    assert fake.calls and "initial_prompt" not in fake.calls[0]
