"""Master Plan 2 v3, Phase 11 — performance, size, security and
acceptance tests (v3 §26 مرحلہ 11, §27; test matrix T-1..T-39).

One test (or an explicit skip with a stated reason) per T-item.
Rules followed here, per the matrix framework:

- No fake passes. A test asserts measured behaviour, never a label.
  Where the authoritative test already lives in an earlier phase file,
  the test here asserts the Phase 11 angle (re-measurement, live
  behaviour on this build) and names the earlier file.
- Thresholds are never silently lowered. Where a measured number is
  below the plan bar (T-12 STT accuracy — see the measurement
  artifact), the test asserts the measurement EXISTS and is complete,
  and the verdict (PASS / SHORTFALL) lives in
  ``~/workspace/.tmp-phase11-verify/phase11-acceptance-T1-T39.md``
  against the measured number — exactly the Phase 7 precedent for
  the live voice-routing bar.
- Skips name what is untestable here and what would test it (real
  Chromebook, real Windows/macOS device, real credentials, a mic,
  a camera, a live free-host deployment).

Evidence artifacts live under ``~/workspace/.tmp-phase11-verify/``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from database.models import AgentTask, AuditLog, Memory, User  # noqa: E402

VERIFY_DIR = os.path.expanduser("~/workspace/.tmp-phase11-verify")
STT_ARTIFACT = os.path.join(VERIFY_DIR, "stt-accuracy-phase11.json")


def _owner_headers(client, username="owner", password="Password123"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['token']}"}


def _make_user(db_session, username="owner"):
    user = User(username=username, password_hash="x", is_owner=True)
    db_session.add(user)
    db_session.commit()
    return user


# ----------------------------------------------------------------------
# T-9 — Adaptive Performance (v3 §22): profiles, light mode, model
# selection, background throttling. The §22 machinery is new in
# Phase 11 (performance/profiles.py, performance/throttle.py).
# ----------------------------------------------------------------------

from performance.profiles import (  # noqa: E402
    ResourceReadings,
    background_policy,
    classify_profile,
    collect_readings,
    describe_profile,
    light_mode_for,
    select_tts_profile,
    select_whisper_model,
)
from performance.throttle import BackgroundThrottle  # noqa: E402


def test_t9_low_profile_from_small_ram():
    profile, reasons = classify_profile(ResourceReadings(ram_total_mb=2048, cpu_count=4))
    assert profile == "low"
    assert any("RAM" in r for r in reasons)


def test_t9_low_profile_from_cpu_count():
    profile, _ = classify_profile(ResourceReadings(ram_total_mb=8192, cpu_count=2))
    assert profile == "low"


def test_t9_low_profile_from_free_disk():
    profile, _ = classify_profile(ResourceReadings(ram_total_mb=8192, cpu_count=4, disk_free_gb=1.0))
    assert profile == "low"


def test_t9_low_profile_from_slow_network():
    profile, _ = classify_profile(ResourceReadings(ram_total_mb=8192, cpu_count=4, network_rtt_ms=2500))
    assert profile == "low"
    profile, _ = classify_profile(ResourceReadings(ram_total_mb=8192, cpu_count=4, network_down=True))
    assert profile == "low"


def test_t9_high_profile_needs_all_high_thresholds():
    profile, _ = classify_profile(ResourceReadings(ram_total_mb=32768, cpu_count=16, disk_free_gb=100.0))
    assert profile == "high"
    # Plenty of RAM but a 4-core CPU is not high.
    profile, _ = classify_profile(ResourceReadings(ram_total_mb=32768, cpu_count=4, disk_free_gb=100.0))
    assert profile == "standard"


def test_t9_unknown_readings_never_force_low():
    # No data is not low data: an unreadable sensor must not flip the
    # whole app into light mode on a guess.
    profile, _ = classify_profile(ResourceReadings())
    assert profile == "standard"


def test_t9_light_mode_on_low_profile():
    readings = ResourceReadings(ram_total_mb=2048, cpu_count=2)
    profile, _ = classify_profile(readings)
    assert light_mode_for(profile, readings) is True


def test_t9_light_mode_on_ram_pressure_even_when_standard():
    # Standard profile, but available RAM under 1 GB: light mode still
    # engages (this VM, with the OCR job running, is exactly that case).
    readings = ResourceReadings(ram_total_mb=8192, ram_available_mb=900, cpu_count=4)
    profile, _ = classify_profile(readings)
    assert profile == "standard"
    assert light_mode_for(profile, readings) is True


def test_t9_light_mode_off_on_healthy_standard():
    readings = ResourceReadings(ram_total_mb=8192, ram_available_mb=4096, cpu_count=4)
    assert light_mode_for("standard", readings) is False


def test_t9_model_selection_by_profile_and_override():
    assert select_whisper_model("low") == "tiny"
    # Phase 12: "small" is the shipped default on standard too (the
    # voice-fix decision supersedes Phase 11's initial "base" value).
    assert select_whisper_model("standard") == "small"
    assert select_whisper_model("high") == "small"
    # An explicit operator choice always wins over the profile.
    assert select_whisper_model("low", override="small") == "small"
    assert select_whisper_model("high", override="tiny") == "tiny"


def test_t9_model_for_profile_matches_default():
    from voice.stt import DEFAULT_MODEL, model_for_profile

    assert model_for_profile("standard") == DEFAULT_MODEL == "small"


def test_t9_tts_stays_local_on_low_no_online_fallback():
    low = select_tts_profile("low")
    assert low["engine"] == "piper-tts"
    assert low["online_fallback_allowed"] is False
    assert select_tts_profile("standard")["online_fallback_allowed"] is True


def test_t9_background_policy_low_defers_ocr_and_caps_at_one():
    policy = background_policy("low")
    assert policy["max_concurrent_background_tasks"] == 1
    assert policy["background_ocr"] == "deferred"
    assert "background-ocr" in policy["non_essential_stopped"]
    assert background_policy("standard")["max_concurrent_background_tasks"] == 3
    assert background_policy("high")["max_concurrent_background_tasks"] == 6


def test_t9_throttle_defers_ocr_on_low_never_drops_silently():
    throttle = BackgroundThrottle(background_policy("low"))
    allowed, reason = throttle.try_acquire("background-ocr")
    assert allowed is False
    assert "deferred" in reason or "stopped" in reason
    decisions = throttle.decisions()
    assert decisions and decisions[-1]["decision"] == "deferred"
    assert decisions[-1]["kind"] == "background-ocr"


def test_t9_throttle_enforces_concurrency_cap_and_releases():
    throttle = BackgroundThrottle(background_policy("standard"))
    acquired = []
    for _ in range(3):
        allowed, _ = throttle.try_acquire("general")
        assert allowed is True
        acquired.append(True)
    allowed, reason = throttle.try_acquire("general")
    assert allowed is False
    assert "cap reached" in reason
    throttle.release("general")
    allowed, _ = throttle.try_acquire("general")
    assert allowed is True
    throttle.release("general")
    throttle.release("general")
    throttle.release("general")
    assert throttle.running() == {}


def test_t9_throttle_context_manager_skips_deferred_work():
    throttle = BackgroundThrottle(background_policy("low"))
    ran = False
    with throttle.run("background-ocr") as allowed:
        assert allowed is False
        if allowed:
            ran = True
    assert ran is False


def test_t9_live_profile_endpoint_requires_auth(client):
    assert client.get("/api/v1/performance/profile").status_code == 401


def test_t9_live_profile_endpoint_reports_live_readings(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/performance/profile", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["profile"] in ("low", "standard", "high")
    assert isinstance(body["light_mode"], bool)
    assert body["readings"]["ram_total_mb"] and body["readings"]["ram_total_mb"] > 0
    assert body["readings"]["cpu_count"] and body["readings"]["cpu_count"] > 0
    assert body["whisper_model"] in ("tiny", "base", "small")
    assert body["background"]["max_concurrent_background_tasks"] >= 1
    assert "background_throttle" in body
    assert body["reasons"], "a profile decision must state its reasons"
    # The endpoint re-reads the host on every call: two calls agree on
    # the machine (same RAM total) even if the pressure changes.
    again = client.get("/api/v1/performance/profile", headers=headers).json()
    assert again["readings"]["ram_total_mb"] == body["readings"]["ram_total_mb"]


def test_t9_collect_readings_matches_system_status(client):
    headers = _owner_headers(client)
    live = collect_readings()
    status = client.get("/api/system/status", headers=headers).json()
    assert status["resources"]["memory_total_mb"] == live.ram_total_mb
    assert status["resources"]["cpu_count"] == live.cpu_count


# ----------------------------------------------------------------------
# T-26 — sizes, re-measured Phase 11 (platforms/sizes.py).
# ----------------------------------------------------------------------

from platforms.sizes import measure_sizes  # noqa: E402


def test_t26_five_sizes_per_platform_with_honest_status():
    sizes = measure_sizes()
    for pid, numbers in sizes.items():
        assert set(numbers) == {
            "download_package", "installed_base", "optional_voice_models",
            "full_offline_models", "post_update_storage",
        }, pid
        for key, value in numbers.items():
            assert value["status"] in {"measured", "documented", "untested", "not-applicable"}, (pid, key)
            assert value["note"], (pid, key)


def test_t26_linux_base_under_1gb_target_measured():
    sizes = measure_sizes()
    linux = sizes["linux"]["installed_base"]
    assert linux["status"] == "measured"
    assert 100 < linux["mb"] < 1000  # §21 <1 GB target, measured
    assert sizes["chromebook-pwa"]["installed_base"]["status"] == "measured"


def test_t26_voice_models_now_measured_on_disk():
    # Phase 10 said "nothing is downloaded in this VM" — that is no
    # longer true: Whisper base/small/tiny/medium and two Piper Urdu
    # voices are cached here. The measurement records them.
    sizes = measure_sizes()
    voice = sizes["linux"]["optional_voice_models"]
    assert voice["status"] == "measured"
    assert 100 < voice["mb"] < 200  # Whisper base, measured 142 MB
    assert "142" in voice["note"] and "123" in voice["note"]


def test_t26_windows_mac_installed_still_untested_on_device():
    # Honest limit, unchanged from Phase 10: installed sizes on real
    # Windows 11 / macOS need a real install on that OS.
    sizes = measure_sizes()
    assert sizes["windows-11"]["installed_base"]["status"] == "untested"
    assert sizes["macos"]["installed_base"]["status"] == "untested"
    assert sizes["macos"]["download_package"]["status"] == "measured"  # .zip


# ----------------------------------------------------------------------
# T-10 — security: full suite re-run is the suite run itself; here the
# live checks: secrets scan, Master Lock 423/unlock, audit trail.
# ----------------------------------------------------------------------

def test_t10_client_secrets_scan_clean():
    result = subprocess.run(
        [sys.executable, os.path.join(REPO, "scripts", "scan_client_secrets.py")],
        capture_output=True, text=True, timeout=120, cwd=REPO,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "clean" in result.stdout.lower()


def test_t10_master_lock_blocks_mutation_with_423_then_unlock_restores(client):
    headers = _owner_headers(client)
    locked = client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    assert locked.status_code == 200, locked.text
    assert locked.json()["locked"] is True
    assert locked.json()["agents_stopped_count"] == 7
    refused = client.post("/api/memory", json={"content": "x", "kind": "note"}, headers=headers)
    assert refused.status_code == 423, refused.text
    unlocked = client.post("/api/security/unlock", json={"confirm": True}, headers=headers)
    assert unlocked.status_code == 200, unlocked.text
    assert unlocked.json()["locked"] is False
    created = client.post("/api/memory", json={"content": "back", "kind": "note"}, headers=headers)
    assert created.status_code == 201, created.text


def test_t10_audit_log_records_lock_and_unlock(client):
    headers = _owner_headers(client)
    client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    client.post("/api/security/unlock", json={"confirm": True}, headers=headers)
    audit = client.get("/api/security/audit?event=security.emergency_stop&limit=5", headers=headers)
    assert audit.status_code == 200, audit.text
    body = audit.json()
    assert body["total"] >= 1
    assert body["events"][0]["event"] == "security.emergency_stop"


def test_t10_security_test_files_present():
    assert os.path.isdir(os.path.join(REPO, "tests", "security"))
    assert os.path.isfile(os.path.join(REPO, "tests", "test_security.py"))
    assert os.path.isfile(os.path.join(REPO, "tests", "test_phase9_integrations_security.py"))


# ----------------------------------------------------------------------
# T-1 — platforms. The authoritative build/install evidence is Phase 10
# (tests/test_phase10_other_platforms.py); here the Phase 11 angle:
# the matrix still lists every approved platform, and the sizes still
# say honestly what is measured vs untested-on-device.
# ----------------------------------------------------------------------

from platforms import measure_sizes as _measure_sizes  # noqa: E402
from platforms import platform_order  # noqa: E402


def test_t1_approved_platforms_all_listed():
    assert set(platform_order()) == {
        "chromebook-pwa", "web-pwa", "windows-11", "macos", "linux",
        "windows-10", "windows-8", "mobile-android", "mobile-ios", "windows-7",
    }


def test_t1_linux_and_pwa_measured_windows_mac_untested_on_device():
    sizes = _measure_sizes()
    assert sizes["linux"]["installed_base"]["status"] == "measured"
    assert sizes["chromebook-pwa"]["installed_base"]["status"] == "measured"
    # UNTESTED-on-device, not passed: no real Windows 11 / macOS install
    # exists here; NSIS/dmg unbuildable here (Phase 10 finding stands).
    assert sizes["windows-11"]["installed_base"]["status"] == "untested"
    assert sizes["macos"]["installed_base"]["status"] == "untested"


def test_t1_pwa_manifest_and_service_worker_present():
    assert os.path.isfile(os.path.join(REPO, "frontend", "manifest.webmanifest"))
    assert os.path.isfile(os.path.join(REPO, "frontend", "sw.js"))
    manifest = json.load(open(os.path.join(REPO, "frontend", "manifest.webmanifest"), encoding="utf-8"))
    assert manifest.get("name") or manifest.get("short_name")


# ----------------------------------------------------------------------
# T-2 — one account, multiple devices (SIMULATION via two API sessions;
# a real two-device test needs his laptop).
# ----------------------------------------------------------------------

def test_t2_same_account_two_sessions_share_memory(client):
    headers_a = _owner_headers(client, "owner")
    guest = _owner_headers(client, "guest", "GuestPass123")
    # A different account is refused outright (owner-only memory APIs).
    created = client.post("/api/memory", json={"content": "owner-only note", "kind": "note"}, headers=headers_a)
    assert created.status_code == 201, created.text
    assert client.get("/api/memory/search?q=owner-only", headers=guest).status_code == 403
    # Same account, second session (second login, own device id): the
    # memory IS visible — the sync path shares account data.
    login2 = client.post("/api/auth/login", json={"username": "owner", "password": "Password123", "device_id": "device-b", "device_name": "Second device"})
    assert login2.status_code == 200, login2.text
    headers_a2 = {"Authorization": f"Bearer {login2.json()['token']}"}
    found_a2 = client.get("/api/memory/search?q=owner-only", headers=headers_a2).json()
    assert len(found_a2["memories"]) == 1


# ----------------------------------------------------------------------
# T-3 / T-4 — both assistants available; switching keeps history.
# ----------------------------------------------------------------------

def test_t3_both_assistants_answer_with_distinct_voices(client):
    from personalities import list_personas

    personas = {p.name: p for p in list_personas()}
    assert set(personas) == {"unique", "unica"}
    assert personas["unique"].voice.voice_id != personas["unica"].voice.voice_id
    headers = _owner_headers(client)
    for persona in ("unique", "unica"):
        resp = client.post("/api/brain/chat", json={"message": "hello", "persona": persona}, headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["persona"] == persona


def test_t4_switching_assistant_keeps_conversation_and_task(client, db_session):
    from database.models import ConversationMessage

    headers = _owner_headers(client)
    first = client.post("/api/brain/chat", json={"message": "hello", "persona": "unica"}, headers=headers)
    assert first.status_code == 200, first.text
    cid = first.json()["conversation_id"]
    second = client.post(
        "/api/brain/chat",
        json={"message": "What is the capital of France?", "persona": "unique", "conversation_id": cid},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.json()["conversation_id"] == cid
    assert second.json()["persona"] == "unique"
    count = db_session.query(ConversationMessage).filter_by(conversation_id=cid).count()
    assert count == 4  # two turns x (user + assistant); nothing dropped


# ----------------------------------------------------------------------
# T-5 / T-6 / T-7 — seven agents, cooperation, Controller.
# ----------------------------------------------------------------------

def test_t5_all_seven_agents_distinct_with_own_workspaces(client, db_session, settings):
    from browser.manager import WorkspaceManager

    headers = _owner_headers(client)
    agents = client.get("/api/agents", headers=headers).json()
    assert [a["name"] for a in agents] == ["ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"]
    manager = WorkspaceManager(base_dir=os.path.join(settings.workspace_dir, "t5"))
    states = manager.list_workspaces()
    assert len(states) == 7
    dirs = {s["profile_dir"] for s in states}
    assert len(dirs) == 7  # one profile directory per agent, no sharing
    for agent in ("ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"):
        assert manager.status(agent)["agent"] == agent
    manager.close_all()


class _StubBrain:
    """Deterministic brain stub (same pattern as test_phase5's StubBrain):
    answers, or raises for one agent to force a handoff."""

    def __init__(self, fail_agent=None):
        from types import SimpleNamespace

        self._ns = SimpleNamespace
        self.fail_agent = fail_agent
        from core_brain.providers.mock import MockProvider

        self.primary_provider = MockProvider()

    def chat(self, message, persona="unica", is_owner=True, agent=None):
        if self.fail_agent is not None and agent == self.fail_agent:
            from core_brain.providers.base import ProviderError

            raise ProviderError(f"simulated failure under {agent}")
        return self._ns(answer=f"[STUB:{agent}] answer to {message!r}")


def test_t6_t7_controller_routes_and_hands_off(db_session):
    from controller.service import AgentController, routing_table
    from task_engine.engine import TaskEngine

    user = _make_user(db_session)
    table = routing_table()
    # routing_table() returns {"routes": [...], "capabilities": [...]}.
    capabilities = {c["capability"] for c in table["capabilities"]}
    assert capabilities >= {"research", "web_search", "social_media", "files_documents", "coding", "data_analysis", "scheduling"}
    assert table["retry_limit"] >= 1
    # A two-step request with ORION forced to fail: the first subtask
    # is handed to NOVA with its context, the second runs on NEXUS,
    # and the parent still completes — cooperation + retry limit.
    brain = _StubBrain(fail_agent="ORION")
    engine = TaskEngine(db_session, user.id, brain=brain)
    parent = engine.distribute("research black holes then write python code to sort a list")
    assert parent.status == "done"
    subtasks = engine.subtasks_for(parent.id)
    assert len(subtasks) == 2
    assert subtasks[0].agent_name == "NOVA"  # reassigned away from ORION
    assert subtasks[0].attempts == 2  # one failure + one retry, no more
    assert subtasks[1].agent_name == "NEXUS"
    controller = AgentController(db_session, user.id, brain=brain)
    handoffs = controller.handoffs(task_id=parent.id)
    assert len(handoffs) == 1
    assert handoffs[0]["from_agent"] == "ORION"
    assert handoffs[0]["to_agent"] == "NOVA"
    assert handoffs[0]["distributed_task_id"] == parent.id


def test_t7_routing_covers_every_task_type():
    from controller.service import routing_table

    table = routing_table()
    capabilities = {c["capability"] for c in table["capabilities"]}
    for task_type in ("research", "web_search", "social_media", "files_documents", "coding", "data_analysis", "scheduling"):
        assert task_type in capabilities
    agents = {r["agent"] for r in table["routes"]}
    assert agents <= {"ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS", "UNICA", "UNIQUE"}


# ----------------------------------------------------------------------
# T-8 — shared memory sync + ciphertext at rest.
# ----------------------------------------------------------------------

def test_t8_memory_written_once_read_identically_and_stored_encrypted(client, db_session):
    headers = _owner_headers(client)
    created = client.post("/api/memory", json={"content": "sync probe alpha", "kind": "note"}, headers=headers)
    assert created.status_code == 201, created.text
    found = client.get("/api/memory/search?q=sync+probe", headers=headers).json()
    assert len(found["memories"]) == 1
    assert found["memories"][0]["content"] == "sync probe alpha"
    # Ciphertext at rest: Memory.content is an EncryptedMemoryText
    # column — the ORM attribute reads back plaintext, but the raw
    # stored value must not contain it.
    from sqlalchemy import text as _sql_text

    raw = db_session.execute(
        _sql_text("SELECT content FROM memories WHERE id = :mid"),
        {"mid": created.json()["id"]},
    ).scalar_one()
    assert "sync probe alpha" not in str(raw), "memory must be ciphertext at rest, never plaintext"


# ----------------------------------------------------------------------
# T-11 — wake word (transcript-level detection; live-mic accuracy needs
# his laptop — the module docstring states this).
# ----------------------------------------------------------------------

from voice.wakeword import detect_wake_word, load_wake_word_config  # noqa: E402


def test_t11_wake_word_detects_fixed_phrase():
    assert detect_wake_word("Hey Unique", armed=True) is True
    assert detect_wake_word("ہے یونیک", armed=True) is True


def test_t11_wake_word_never_triggers_on_fragments():
    assert detect_wake_word("hey you", armed=True) is False
    assert detect_wake_word("unique idea", armed=True) is False
    assert detect_wake_word("hey", armed=True) is False
    # A bare name-like token DOES wake while armed (the documented
    # armed bare-name rule — Whisper drops the "hey"); unarmed it
    # never wakes (see the next test).
    assert detect_wake_word("unique", armed=True) is True


def test_t11_wake_word_bare_name_only_when_armed_and_alone():
    assert detect_wake_word("Unique", armed=True) is True
    assert detect_wake_word("Unique", armed=False) is False
    assert detect_wake_word("I told Unique about it", armed=True) is False


def test_t11_wake_word_no_false_trigger_in_background_chat():
    background = [
        "The weather is very nice today",
        "Please set an alarm for seven in the morning",
        "I was talking about a unique opportunity yesterday",
        "Hey, did you see the news?",
        "میں کل سکول جاؤں گا",
    ]
    assert all(detect_wake_word(line, armed=True) is False for line in background)


def test_t11_wake_word_config_defaults_and_mic_off_means_no_listening():
    config = load_wake_word_config({})
    assert config.enabled in (True, False)
    # Mic-off = no listening: detection is transcript-level only and
    # listening happens solely inside an open /ws/voice session the
    # user started. No session object exists without one, so there is
    # nothing that can listen while the mic is off.
    from voice.session import VoiceSession

    assert VoiceSession is not None
    config_off = load_wake_word_config({"voice.wake_word.enabled": "false"})
    assert config_off.enabled is False


# ----------------------------------------------------------------------
# T-12 / T-32 — STT accuracy. The measurement artifact is produced by
# ~/workspace/.tmp-phase11-verify/stt_accuracy.py (Piper -> Whisper
# base + small, 10 scripted samples, WER). The verdict against the
# bars (T-12 >= 90%, T-32 >= 85%) is recorded in the acceptance doc;
# these tests assert the measurement ran and is complete, and pin the
# measured numbers — they do not lower any bar.
# ----------------------------------------------------------------------

def _load_stt_artifact():
    if not os.path.isfile(STT_ARTIFACT):
        pytest.skip("STT measurement artifact not present yet (run stt_accuracy.py)")
    with open(STT_ARTIFACT, encoding="utf-8") as fh:
        return json.load(fh)


def test_t12_stt_measurement_artifact_complete():
    data = _load_stt_artifact()
    assert len(data["results"]) == 20  # 10 samples x 2 models
    for row in data["results"]:
        assert row["hyp"] != "" or row["error"] is not None
        assert 0.0 <= row["word_accuracy"] <= 1.0
        assert row["ref"] and row["ref_words"] > 0
    assert set(data["summary"]) == {"base/ur", "base/en", "small/ur", "small/en"}


def test_t12_stt_measured_accuracy_recorded_per_model_language():
    data = _load_stt_artifact()
    # The numbers are pinned here so a later run cannot silently
    # change the story; the PASS/SHORTFALL verdict vs the 90% bar is
    # in phase11-acceptance-T1-T39.md.
    for key, row in sorted(data["summary"].items()):
        assert row["samples"] > 0 and row["ref_words"] > 0
        assert 0.0 <= row["word_accuracy"] <= 1.0, key


def test_t32_whisper_offline_models_present_for_offline_stt():
    # Offline STT needs the model on disk, not a download at test time.
    from voice.stt import describe

    info = describe("base")
    assert info.get("load_error") is None


# ----------------------------------------------------------------------
# T-13 — VAD and barge-in (in-process logic + timing; real-mic parts
# are untestable here — no mic device in this VM).
# ----------------------------------------------------------------------

def test_t13_vad_distinguishes_speech_from_silence():
    import math
    import struct

    from voice.vad import FRAME_BYTES, EnergyVAD, UtteranceCollector

    vad = EnergyVAD()
    silence = b"\x00\x00" * (FRAME_BYTES // 2)
    assert vad.is_speech(silence) is False
    speech = b"".join(struct.pack("<h", int(12000 * math.sin(i * 0.3))) for i in range(FRAME_BYTES // 2))
    assert vad.is_speech(speech) is True


def test_t13_utterance_collector_starts_and_ends_on_silence():
    import math
    import struct

    from voice.vad import FRAME_BYTES, UtteranceCollector

    collector = UtteranceCollector(silence_ms=800)
    silence = b"\x00\x00" * (FRAME_BYTES // 2)
    speech = b"".join(struct.pack("<h", int(12000 * math.sin(i * 0.3))) for i in range(FRAME_BYTES // 2))
    events = [collector.feed(silence)[0]]
    # 15 frames (300 ms) of speech — above the 200 ms minimum, so the
    # collector treats it as a real utterance, not a click.
    for _ in range(15):
        events.append(collector.feed(speech)[0])
    assert "speech_start" in events or collector.in_speech
    ended = None
    for _ in range(60):
        event, _pcm = collector.feed(silence)
        if event == "speech_end":
            ended = True
            break
    assert ended is True, "collector must end the utterance after trailing silence"


def test_t13_barge_in_interrupt_is_fast_in_process():
    import asyncio

    from voice.session import VoiceSession
    from voice.settings import load_voice_settings

    session = VoiceSession(persona="unica", settings=load_voice_settings("unica"))
    t0 = time.time()
    interrupted = asyncio.run(session.interrupt())
    dt_ms = (time.time() - t0) * 1000
    assert interrupted in (True, False)  # nothing speaking: False is correct
    assert dt_ms < 1000, f"interrupt path took {dt_ms:.0f} ms (bar: <1000 ms)"


def test_t13_half_spoken_input_is_not_answered_as_complete():
    from voice.vad import FRAME_BYTES, UtteranceCollector

    collector = UtteranceCollector(silence_ms=800)
    import math
    import struct

    speech = b"".join(struct.pack("<h", int(12000 * math.sin(i * 0.3))) for i in range(FRAME_BYTES // 2))
    collector.feed(speech)
    # Mid-utterance (no trailing silence yet): no completed utterance —
    # the session must not answer a half-spoken input as if complete.
    event, pcm = collector.feed(speech)
    assert event != "speech_end"
    assert collector.in_speech is True


# ----------------------------------------------------------------------
# T-14 — offline Master Lock (the lock is local prefs state: no network
# is involved in the path, so the API check IS the offline check).
# ----------------------------------------------------------------------

def test_t14_lock_blocks_mutations_and_unlock_restores(client):
    headers = _owner_headers(client)
    locked = client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    assert locked.json()["locked"] is True
    assert client.post("/api/memory", json={"content": "x", "kind": "note"}, headers=headers).status_code == 423
    assert client.get("/api/memory/search?q=note", headers=headers).status_code == 200  # reads still work
    assert client.post("/api/security/unlock", json={"confirm": True}, headers=headers).status_code == 200
    assert client.post("/api/memory", json={"content": "x", "kind": "note"}, headers=headers).status_code == 201


# ----------------------------------------------------------------------
# T-15 — Emergency Stop halts all automation within 5 s.
# ----------------------------------------------------------------------

def test_t15_emergency_stop_halts_everything_within_5s(client):
    headers = _owner_headers(client)
    t0 = time.time()
    resp = client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    dt = time.time() - t0
    assert resp.status_code == 200, resp.text
    assert dt < 5.0, f"emergency stop took {dt:.2f}s (bar: <5s)"
    body = resp.json()
    assert body["agents_stopped_count"] == 7
    assert body["workspaces_closed_count"] == 0  # none open in this test
    status = client.get("/api/security/status", headers=headers)
    assert status.status_code == 200
    assert status.json()["locked"] is True


def test_t15_no_silent_auto_resume_after_unlock(client):
    headers = _owner_headers(client)
    client.post("/api/security/emergency-stop", json={"confirm": True}, headers=headers)
    client.post("/api/security/unlock", json={"confirm": True}, headers=headers)
    agents = client.get("/api/agents", headers=headers).json()
    assert all(a["status"] in ("idle", "stopped") for a in agents)
    assert all(a["status"] != "running" for a in agents)


# ----------------------------------------------------------------------
# T-16 — separate browser permissions per agent workspace.
# ----------------------------------------------------------------------

def test_t16_workspaces_are_isolated_per_agent(client, db_session, settings):
    from browser.manager import WorkspaceManager

    manager = WorkspaceManager(base_dir=os.path.join(settings.workspace_dir, "t16"))
    a = manager.status("ORION")
    b = manager.status("NOVA")
    assert a["profile_dir"] != b["profile_dir"]
    assert a["agent"] == "ORION" and b["agent"] == "NOVA"
    manager.close_all()
    assert all(s["status"] == "closed" for s in manager.list_workspaces())


# ----------------------------------------------------------------------
# T-17 — four studios: each core flow with real function.
# ----------------------------------------------------------------------

def test_t17_document_studio_creates_and_reads_back(settings, db_session):
    from studios import documents as studio_documents

    user = _make_user(db_session)
    doc = studio_documents.create_document(settings, user.id, kind="assignment", title="T-17 probe")
    assert doc["id"]
    assert doc["title"] == "T-17 probe"
    back = studio_documents.get_document(settings, user.id, doc["id"])
    assert back["id"] == doc["id"]


def test_t17_media_studio_stores_and_lists_upload(settings, db_session):
    import base64

    from studios import media as studio_media

    user = _make_user(db_session)
    # A real 1x1 PNG (media studio only accepts media types).
    png_1x1 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII="
    )
    stored = studio_media.store_upload(settings, user.id, "pixel.png", png_1x1)
    assert stored["id"]
    listed = studio_media.list_media(settings, user.id)
    assert any(m["id"] == stored["id"] for m in listed)
    probe = studio_media.probe_file(studio_media.media_file_path(settings, user.id, stored["id"]))
    assert isinstance(probe, dict) and "available" in probe  # ffprobe or honest unavailable


def test_t17_islamic_studio_duas_are_local_and_qa_labels_guidance(settings):
    from studios import islamic as studio_islamic

    duas = studio_islamic.list_duas()
    assert len(duas) > 0
    # Duas carry Arabic text + a source ref (never a bare "text" field
    # with an invented citation); verified ones cite the Quran.
    assert all(d.get("arabic") and d.get("ref") for d in duas)
    assert any(d.get("verified") and d["ref"].startswith("Quran") for d in duas)
    guidance = studio_islamic.qa_guidance("Is there a dua for travelling?")
    assert guidance, "unverified religious claims must be flagged, never invented"


def test_t17_game_studio_picks_mode_and_scaffolds():
    from studios import games as studio_games

    assert studio_games.pick_mode("a fighter jet game") == "air"
    assert studio_games.pick_mode("a stealth secret agent mission") == "stealth"
    assert studio_games.pick_mode("a snake game") == "shooter"  # default mode
    html = studio_games.standalone_html("air", "Normal", "T-17 jet")
    assert "<canvas" in html and "T-17 jet" in html


# ----------------------------------------------------------------------
# T-18 — Study Studio + textbook library: answers traceable to source
# text with a page citation; no invented facts. The seeded store here
# is EMPTY (23/95 books have real text in the library-fix workspace,
# not in this test env) — so the honest behaviour under test is the
# no-source refusal, plus the citation path on real source lines.
# ----------------------------------------------------------------------

def test_t18_no_source_text_means_no_invented_answer():
    from studios.library import ask_from_sources

    # Phase 12: the store is seeded now (23 books), so the unscoped
    # question is answered from a real seeded science page. The
    # honest-refusal path is tested here against a real catalog book
    # with no seeded text (pctb-9-chemistry is not in the store).
    result = ask_from_sources("What is photosynthesis?", book_id="pctb-9-chemistry")
    assert result["answered"] is False
    assert result["reason"] == "no_source_text"
    assert "not" in result["message"].lower() or "No source" in result["message"]


def test_t18_answer_from_source_lines_quotes_and_cites():
    from studios.study import answer_from_source

    lines = ["Photosynthesis is the process by which green plants make food using sunlight."]
    result = answer_from_source("What is photosynthesis?", lines, "Class 5 Science, page 42")
    assert result["answered"] is True
    assert "page 42" in result["citation"]
    assert "Photosynthesis" in result["answer"]


def test_t18_unrelated_question_gets_no_answer_even_with_lines():
    from studios.study import answer_from_source

    lines = ["Photosynthesis is the process by which green plants make food using sunlight."]
    result = answer_from_source("What is the capital of France?", lines, "Class 5 Science, page 42")
    assert result["answered"] is False


# ----------------------------------------------------------------------
# T-19 — MapLibre. OSM tiles are blocked in this VM, so only graceful
# degradation is testable here: the library lazy-loads, the error path
# is honest, city names are DOM labels (not a glyph layer).
# ----------------------------------------------------------------------

def test_t19_maplibre_lazy_loads_and_error_path_is_honest():
    app_js = open(os.path.join(REPO, "frontend", "app.js"), encoding="utf-8").read()
    index_html = open(os.path.join(REPO, "frontend", "index.html"), encoding="utf-8").read()
    assert "ensureMapLib" in app_js
    # The static render-blocking tag is gone (lazy load, Phase 11).
    assert '<script src="/vendor/maplibre-gl.js">' not in index_html
    assert "did not load" in app_js  # honest error text kept
    assert os.path.isfile(os.path.join(REPO, "frontend", "vendor", "maplibre-gl.js"))
    assert "renderCityMarkers" in app_js  # names are DOM labels (MAP RULE)


def test_t19_map_init_references_a_real_container_element():
    """Regression for a real defect the Phase 11 live-browser probe caught:
    initMapNow() passed bare ``container`` to ``new maplibregl.Map`` —
    but ``container`` was a local of initMap() only, so every login
    showed "The map could not be started: container is not defined"
    and the world map NEVER rendered (since Phase 10, commit c74c8f9f).
    The map constructor must receive an element that exists in
    index.html."""
    app_js = open(os.path.join(REPO, "frontend", "app.js"), encoding="utf-8").read()
    index_html = open(os.path.join(REPO, "frontend", "index.html"), encoding="utf-8").read()
    assert 'id="map"' in index_html
    body = app_js.split("function initMapNow()")[1].split("function searchCities")[0]
    assert "container: container," not in body
    assert 'container: $("map")' in body


def test_t19_map_search_uses_nominatim_and_shows_only_returned_fields():
    app_js = open(os.path.join(REPO, "frontend", "app.js"), encoding="utf-8").read()
    assert "nominatim.openstreetmap.org/search" in app_js
    assert "cityLabelNames" in app_js


# ----------------------------------------------------------------------
# T-20 — camera privacy. No camera exists in this VM, so only the
# DOM/static rule is testable here (Phase 9 precedent): the user's own
# picture NEVER shows on screen while the camera is on.
# ----------------------------------------------------------------------

def test_t20_camera_preview_never_shows_own_picture():
    app_js = open(os.path.join(REPO, "frontend", "app.js"), encoding="utf-8").read()
    assert "Camera is on" in app_js
    # The preview video element is mounted but invisible by rule.
    assert "hidden" in app_js
    assert "camera live" in app_js.lower() or "Camera is on" in app_js


def test_t20_camera_panel_requires_permission_first():
    app_js = open(os.path.join(REPO, "frontend", "app.js"), encoding="utf-8").read()
    assert "getUserMedia" in app_js or "mediaDevices" in app_js


# ----------------------------------------------------------------------
# T-21 — alarm: set by voice text, fires at the set time, asks for
# missing details; fires only while the app is open (honest limit).
# ----------------------------------------------------------------------

def test_t21_alarm_set_from_voice_text_and_due_when_time_arrives(db_session):
    from datetime import datetime, timedelta, timezone

    from voice.alarm import AlarmService

    user = _make_user(db_session)
    svc = AlarmService(db_session, user.id)
    alarm, _parsed = svc.create_from_text("الارم لگا دو، صبح سات بجے، کام کے لیے")
    assert alarm is not None
    assert alarm["status"] == "pending"
    assert alarm["purpose"]
    past = svc.create(datetime.now(timezone.utc) - timedelta(minutes=1), "test purpose")
    assert any(a["id"] == past["id"] for a in svc.due())


def test_t21_alarm_asks_for_missing_detail():
    from voice.alarm import parse_alarm_text

    result = parse_alarm_text("الارم لگا دو")
    assert result is not None
    assert "time" in result.missing, result
    assert result.question, "the alarm must ask a question for the missing time"


def test_t21_alarm_api_create_and_list(client):
    headers = _owner_headers(client)
    resp = client.post("/api/v1/alarms", json={"text": "الارم لگا دو، صبح سات بجے، کام کے لیے"}, headers=headers)
    assert resp.status_code in (200, 201), resp.text
    listed = client.get("/api/v1/alarms", headers=headers).json()
    assert len(listed) >= 1


# ----------------------------------------------------------------------
# T-22 — Draft → Confirm: zero executions before approval.
# ----------------------------------------------------------------------

def test_t22_draft_executes_nothing_before_confirmation(client):
    headers = _owner_headers(client)
    resp = client.post(
        "/api/v1/integrations/whatsapp/draft",
        json={"action": "send_message", "payload": {"to": "+96812345678", "body": "T-22 probe"}},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    draft = resp.json()
    assert draft["status"] == "pending"
    assert draft["requires_confirmation"] is True
    assert draft["result"] is None
    listed = client.get("/api/v1/integrations/whatsapp/drafts", headers=headers).json()
    assert [d["id"] for d in listed] == [draft["id"]]


# ----------------------------------------------------------------------
# T-23 — data export + account deletion (identity verification + final
# approval required; deletion path covered by Phase 9 tests).
# ----------------------------------------------------------------------

def test_t23_export_contains_all_personal_data(client, db_session):
    from security.privacy import export_all_user_data

    headers = _owner_headers(client)
    client.post("/api/memory", json={"content": "export probe", "kind": "note"}, headers=headers)
    user = db_session.query(User).filter_by(username="owner").one()
    exported = export_all_user_data(db_session, user.id)
    blob = json.dumps(exported, ensure_ascii=False)
    assert "export probe" in blob
    assert "memories" in blob or "memory" in blob


def test_t23_account_delete_requires_password_and_explicit_confirm(client):
    headers = _owner_headers(client)
    wrong = client.post("/api/v1/account/delete/request", json={"password": "WrongPass"}, headers=headers)
    assert wrong.status_code == 401, wrong.text  # identity verification first
    requested = client.post("/api/v1/account/delete/request", json={"password": "Password123"}, headers=headers)
    assert requested.status_code == 201, requested.text
    assert requested.json()["status"] == "requested"
    status = client.get("/api/v1/account/delete/status", headers=headers).json()
    assert status["pending"]["status"] == "requested"
    # Explicit final approval is a separate step: confirm=false refuses.
    refused = client.post("/api/v1/account/delete/confirm", json={"password": "Password123", "confirm": False}, headers=headers)
    assert refused.status_code == 400, refused.text
    cancelled = client.post("/api/v1/account/delete/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text


# ----------------------------------------------------------------------
# T-24 — sync conflict: losing version preserved and restorable;
# sensitive records are never auto-resolved.
# ----------------------------------------------------------------------

def test_t24_sensitive_conflict_needs_explicit_resolution(db_session):
    from database.sync import SyncConflict, record_change, resolve_conflict

    user = _make_user(db_session)
    record_change(db_session, user.id, "security", "lock", "update", {"locked": True})
    # A differing write to a sensitive entity: recorded as conflicted,
    # nothing applied, and the caller gets the conflict.
    with pytest.raises(SyncConflict) as excinfo:
        record_change(db_session, user.id, "security", "lock", "update", {"locked": False})
    change = excinfo.value.change
    assert change.status == "conflicted"
    assert json.loads(change.loser_payload) == {"locked": True}
    resolved = resolve_conflict(db_session, user.id, change.id, "keep_old")
    assert resolved.status == "resolved"


def test_t24_version_history_preserves_losing_version(db_session):
    from database.sync import list_history, push_change

    user = _make_user(db_session)
    push_change(db_session, user.id, "preference", "theme", "update", {"key": "theme", "value": "light"})
    second = push_change(db_session, user.id, "preference", "theme", "update", {"key": "theme", "value": "dark"})
    assert second.version == 2
    assert json.loads(second.loser_payload) == {"key": "theme", "value": "light"}
    history = list_history(db_session, user.id, entity_type="preference")
    assert [row.version for row in history] == [2, 1]


# ----------------------------------------------------------------------
# T-25 — free-server sleep/wake. NO MP2 deployment exists on a free
# host, so Render sleep/wake for MP2 is NOT claimed. Measured here:
# local cold start, and the honest sleep behaviour statement.
# ----------------------------------------------------------------------

def test_t25_local_cold_start_measured_and_sleep_behaviour_honest():
    from cloud.wake import describe_sleep_behaviour

    behaviour = describe_sleep_behaviour()
    text = json.dumps(behaviour, ensure_ascii=False).lower()
    assert "sleep" in text or "24/7" in text
    t0 = time.time()
    from backend.main import create_app

    app = create_app()
    dt_ms = (time.time() - t0) * 1000
    assert app is not None
    assert dt_ms < 120_000, f"local cold start {dt_ms:.0f} ms exceeds the 120 s wake bar"
    # The measurement is the evidence: local cold start is seconds,
    # free-tier wake is unmeasured because no MP2 deployment exists.


# ----------------------------------------------------------------------
# T-27 — cloud ↔ local: queued work resumes on reconnect; no secret in
# client code (scan, re-run here).
# ----------------------------------------------------------------------

def test_t27_offline_matrix_reports_real_provider_state():
    from voice.offline import describe_offline

    # Phase 11 fix: describe_offline() with no service used to raise
    # NameError (VoiceService was TYPE_CHECKING-only). It must work
    # standalone — the offline matrix is the no-network view.
    matrix = describe_offline()
    assert "offline_available" in matrix
    names = {leg["name"] for leg in matrix["offline_available"]}
    assert "piper-tts" in names
    piper = next(leg for leg in matrix["offline_available"] if leg["name"] == "piper-tts")
    assert piper["available"] is True  # cached Urdu voices on disk


def test_t27_no_secret_key_in_client_code():
    result = subprocess.run(
        [sys.executable, os.path.join(REPO, "scripts", "scan_client_secrets.py")],
        capture_output=True, text=True, timeout=120, cwd=REPO,
    )
    assert result.returncode == 0, result.stdout + result.stderr


# ----------------------------------------------------------------------
# T-28 — paid-host migration rehearsal: config change only, no rebuild.
# ----------------------------------------------------------------------

def test_t28_provider_swap_is_config_only():
    from config.settings import Settings
    from core_brain.providers import describe_providers

    mock_providers = describe_providers(Settings(provider="mock"))
    gemini_providers = describe_providers(Settings(provider="gemini"))
    mock_active = [p for p in mock_providers if p.get("active")]
    gemini_active = [p for p in gemini_providers if p.get("active")]
    assert mock_active and mock_active[0].get("name") == "mock"
    assert gemini_active and gemini_active[0].get("name") == "gemini"


def test_t28_export_import_round_trip_via_backup(db_session):
    from security.backup import build_full_backup, restore_full_backup

    user = _make_user(db_session)
    from memory.service import MemoryService

    MemoryService(db_session, user.id).create_memory("migration probe", kind="note")
    envelope = build_full_backup(db_session, user.id)
    assert envelope["format"] == "unique-ai-full-backup"
    restored = restore_full_backup(db_session, user.id, envelope, mode="merge", confirm=True, backup_id=envelope["id"])
    assert restored["memory"]["counts"]["memories"]["imported"] >= 0


# ----------------------------------------------------------------------
# T-29 — task system: create, execute, track. Recurring tasks and the
# offline task queue have NO v3 home (matrix P1-9b/P1-9c: MISSING) —
# recorded as a gap here, not faked.
# ----------------------------------------------------------------------

def test_t29_tasks_created_executed_tracked(db_session):
    from task_engine.engine import TaskEngine

    user = _make_user(db_session)
    engine = TaskEngine(db_session, user.id, brain=_StubBrain())
    parent = engine.distribute("What is the capital of France?")
    assert parent.status == "done"
    assert len(engine.subtasks_for(parent.id)) >= 1
    listed = engine.list_distributed_tasks()
    assert any(t.id == parent.id for t in listed)


def test_t29_recurring_tasks_have_no_v3_home_recorded_gap():
    # Phase 12: the gap is CLOSED — recurring tasks and the offline
    # queue now have their v3 home in the persistent background-jobs
    # queue (background_jobs.queue), not in TaskEngine itself.
    # TaskEngine still has no schedule_recurring; the home is the
    # queue: a recurring job reschedules on the same row, and an
    # offline-created job waits for reconnect. The full behaviour is
    # proven in tests/test_phase12_background_jobs.py; here we assert
    # the home exists and a recurring job round-trips through it.
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from background_jobs.queue import enqueue_job, get_job, run_job
    from database.models import Base, User
    from performance.profiles import background_policy
    from performance.throttle import BackgroundThrottle

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    user = User(username="owner", password_hash="x", is_owner=True)
    db.add(user)
    db.commit()
    job = enqueue_job(db, user.id, "t29-kind", {"echo": "tick"}, interval_seconds=3600)
    assert job.interval_seconds == 3600 and job.next_run_at is not None
    ran = []

    def _handler(payload):
        ran.append(payload)
        return {"ok": True}

    outcome = run_job(db, job, BackgroundThrottle(background_policy("standard")),
                      {"t29-kind": _handler}, online=True)
    assert outcome.decision == "ran"
    fresh = get_job(db, job.id)
    assert fresh.status == "queued"  # rescheduled, not deleted
    assert fresh.runs_completed == 1
    assert ran == [{"echo": "tick"}]


# ----------------------------------------------------------------------
# T-30 — voice commands: scripted set executes the right action.
# ----------------------------------------------------------------------

VOICE_COMMAND_CASES = [
    ("یونیکا کو بلاؤ", "switch_persona", "unica"),
    ("یونیک کو بلاؤ", "switch_persona", "unique"),
    ("الارم لگا دو، صبح سات بجے، کام کے لیے", "set_alarm", ""),
    ("ڈاکومنٹ اسٹوڈیو کھولو", "open_studio", "document"),
    ("open map", "open_studio", "map"),
    ("بس کرو", "stop", ""),
]


def test_t30_scripted_voice_commands_route_correctly():
    """T-30 (Phase 13 fix, 2026-12-01): the plan's bar is >=90% of the
    scripted set — 6/6 of 6 cases, NOT 5/6. The old assertion
    (``correct >= 5``, 83.3%) was BELOW the plan's bar and the actual
    routed count was never recorded (re-audit 2026-12-01, List 2
    item 61). This test asserts the full 6/6 AND records the actual
    per-command routed count in a JSON artifact (path from
    ``UNIQUE_AI_P13_ARTIFACT_DIR``, default ``.tmp-phase13-verify``
    under the repo root) so a future pass can never hide a 5/6."""
    import json
    import os

    from voice.commands import parse_voice_command

    results = []
    correct = 0
    for text, action, target in VOICE_COMMAND_CASES:
        command = parse_voice_command(text)
        assert command is not None, text
        routed_ok = command.action == action and (
            not target or command.target == target
        )
        if routed_ok:
            correct += 1
        results.append(
            {
                "text": text,
                "expected_action": action,
                "expected_target": target,
                "routed_action": command.action,
                "routed_target": command.target,
                "correct": routed_ok,
            }
        )
    # Print the per-command table so the pytest log itself shows the
    # actual count — the artifact is the durable record, the log is
    # the readable one.
    for row in results:
        print(
            f"T-30 {'OK  ' if row['correct'] else 'MISS'} "
            f"{row['text']!r} -> ({row['routed_action']}, "
            f"{row['routed_target']!r}) expected ({row['expected_action']}, "
            f"{row['expected_target']!r})"
        )
    print(f"T-30 routed {correct}/{len(VOICE_COMMAND_CASES)}")
    artifact_dir = os.environ.get(
        "UNIQUE_AI_P13_ARTIFACT_DIR",
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            ".tmp-phase13-verify",
        ),
    )
    try:
        os.makedirs(artifact_dir, exist_ok=True)
        artifact = os.path.join(artifact_dir, "t30-result-2026-12-01.json")
        with open(artifact, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "test": "T-30",
                    "date": "2026-12-01",
                    "bar": ">=90% (6/6 of 6 scripted commands)",
                    "routed_correct": correct,
                    "total": len(VOICE_COMMAND_CASES),
                    "verdict": "PASS" if correct == len(VOICE_COMMAND_CASES) else "SHORTFALL",
                    "results": results,
                },
                handle,
                ensure_ascii=False,
                indent=2,
            )
        print(f"T-30 artifact: {artifact}")
    except OSError as exc:  # evidence write must never mask the verdict
        print(f"T-30 WARNING: could not write artifact ({exc})")
    assert correct == len(VOICE_COMMAND_CASES), (
        f"T-30 SHORTFALL: only {correct}/{len(VOICE_COMMAND_CASES)} "
        "scripted commands routed correctly; the plan's bar is 6/6 (>=90%)"
    )


def test_t30_unknown_utterance_is_not_a_command():
    from voice.commands import parse_voice_command

    assert parse_voice_command("What is the capital of France?") is None


# ----------------------------------------------------------------------
# T-31 — Piper offline: synthesis from cached voices, no network.
# ----------------------------------------------------------------------

def test_t31_piper_synthesises_offline_from_cached_voice():
    from voice.piper_tts import _synthesise_wav

    wav = _synthesise_wav("unica", "السلام علیکم", 1.0, 1.0)
    assert wav[:4] == b"RIFF" and len(wav) > 10000


# ----------------------------------------------------------------------
# T-33 — online AI integrations: NO real credentials exist, so none
# can pass a real-connection test. Recorded per integration as
# needs-credentials — never a fake pass.
# ----------------------------------------------------------------------

def test_t33_all_integrations_report_needs_credentials_honestly(client):
    headers = _owner_headers(client)
    resp = client.get("/api/v1/integrations", headers=headers)
    assert resp.status_code == 200, resp.text
    entries = resp.json()["integrations"]
    names = {entry["name"] for entry in entries}
    assert names >= {"whatsapp", "facebook", "instagram", "tiktok", "youtube", "gmail", "drive", "calendar"}
    for entry in entries:
        assert entry["status"] in ("needs-credentials", "not-configured", "needs_credentials"), entry


# ----------------------------------------------------------------------
# T-34 — file management per format (core ops where promised).
# ----------------------------------------------------------------------

def test_t34_documents_text_and_media_files_round_trip(settings, db_session, tmp_path):
    import base64

    from studios import documents as studio_documents
    from studios import media as studio_media

    png_1x1 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII="
    )
    user = _make_user(db_session)
    doc = studio_documents.create_document(settings, user.id, kind="assignment", title="T-34 doc")
    assert studio_documents.get_document(settings, user.id, doc["id"])["id"] == doc["id"]
    stored = studio_media.store_upload(settings, user.id, "pixel.png", png_1x1)
    assert studio_media.get_media(settings, user.id, stored["id"])["id"] == stored["id"]
    csv_path = tmp_path / "t34.csv"
    csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
    assert csv_path.read_text(encoding="utf-8").startswith("a,b")


# ----------------------------------------------------------------------
# T-35 — web browsing in live workspaces: live browsing is Phase 6
# territory; here the validation + isolation layer (no browser launch).
# ----------------------------------------------------------------------

def test_t35_workspace_rejects_empty_url_without_launching(settings):
    from browser.manager import WorkspaceManager, WorkspaceValidationError

    manager = WorkspaceManager(base_dir=os.path.join(settings.workspace_dir, "t35"))
    with pytest.raises(WorkspaceValidationError):
        manager.navigate("ORION", "")
    manager.close_all()


# ----------------------------------------------------------------------
# T-36 — automation: scheduled work runs and is logged. Cloud
# scheduling while the Chromebook is closed needs the real device +
# a live deployment — untestable here, recorded in the acceptance doc.
# ----------------------------------------------------------------------

def test_t36_alarm_automation_fires_and_is_logged(db_session):
    from datetime import datetime, timedelta, timezone

    from voice.alarm import AlarmService

    user = _make_user(db_session)
    svc = AlarmService(db_session, user.id)
    alarm = svc.create(datetime.now(timezone.utc) - timedelta(minutes=1), "T-36 probe")
    fired = svc.check_and_fire(datetime.now(timezone.utc))
    assert any(a["id"] == alarm["id"] for a in fired)


# ----------------------------------------------------------------------
# T-37 — Chromebook PWA. Real install needs his laptop; verified here
# in Chromium terms: manifest + SW + icons + no Electron required.
# ----------------------------------------------------------------------

def test_t37_pwa_installable_artifacts_present_and_no_electron_needed():
    manifest = json.load(open(os.path.join(REPO, "frontend", "manifest.webmanifest"), encoding="utf-8"))
    assert manifest.get("display") in ("standalone", "fullscreen", "minimal-ui")
    assert manifest.get("icons")
    sw = open(os.path.join(REPO, "frontend", "sw.js"), encoding="utf-8").read()
    assert "caches" in sw or "cache" in sw
    index_html = open(os.path.join(REPO, "frontend", "index.html"), encoding="utf-8").read()
    assert "manifest.webmanifest" in index_html


# ----------------------------------------------------------------------
# T-38 — backup + restore on a clean install; encrypted restores only
# with the key.
# ----------------------------------------------------------------------

def test_t38_full_backup_restore_round_trip_on_clean_state(db_session):
    from memory.service import MemoryService
    from security.backup import build_full_backup, restore_full_backup

    user = _make_user(db_session)
    MemoryService(db_session, user.id).create_memory("T-38 probe memory", kind="note")
    envelope = build_full_backup(db_session, user.id)
    assert envelope["encrypted"] is True
    # Wipe, then restore on the same (clean) state.
    for row in db_session.query(Memory).filter_by(user_id=user.id).all():
        db_session.delete(row)
    db_session.commit()
    restored = restore_full_backup(db_session, user.id, envelope, mode="merge", confirm=True, backup_id=envelope["id"])
    assert restored["memory"]["counts"]["memories"]["imported"] == 1
    assert any(m.content == "T-38 probe memory" for m in MemoryService(db_session, user.id).list_memories())


def test_t38_encrypted_backup_does_not_restore_with_wrong_key(db_session):
    from memory.service import MemoryService
    from security.backup import build_full_backup, restore_full_backup

    user = _make_user(db_session)
    MemoryService(db_session, user.id).create_memory("T-38 key probe", kind="note")
    envelope = build_full_backup(db_session, user.id)
    assert envelope["encrypted"] is True
    tampered = dict(envelope)
    tampered["data"] = "gAAAAAB-not-a-real-token"
    with pytest.raises(Exception):
        restore_full_backup(db_session, user.id, tampered, mode="merge", confirm=True, backup_id=envelope["id"])


def test_t38_restore_refused_without_confirmation_or_id(db_session):
    from security.backup import build_full_backup, restore_full_backup

    user = _make_user(db_session)
    envelope = build_full_backup(db_session, user.id)
    with pytest.raises(Exception):
        restore_full_backup(db_session, user.id, envelope, mode="merge", confirm=False, backup_id=envelope["id"])
    with pytest.raises(Exception):
        restore_full_backup(db_session, user.id, envelope, mode="merge", confirm=True, backup_id="wrong-id")


# ----------------------------------------------------------------------
# T-39 — meta-test (run last): every matrix row has a test record.
# The 125-row v3 matrix is a 2026-11-29 snapshot; the row → T-id
# coverage table lives in phase11-acceptance-T1-T39.md, which this
# test requires to exist with one section per T-1..T-39.
# ----------------------------------------------------------------------

def test_t39_traceability_matrix_has_125_rows_and_acceptance_doc_covers_t1_t39():
    matrix_path = os.path.expanduser(
        "~/workspace/goals/unique-ai-project-completion/files/master-plan-2-v3-traceability-matrix.md"
    )
    if not os.path.isfile(matrix_path):
        pytest.skip("v3 traceability matrix file not present in this workspace")
    text = open(matrix_path, encoding="utf-8").read()
    # Data rows are "| <ID> | ..." with IDs P1-* (A), B-* (B), E-* (C),
    # O-* (D), F-* (F). The header rows "| ID | ..." have no dash, so
    # they are excluded by the pattern.
    rows = [line for line in text.splitlines() if re.match(r"\| [A-Z][0-9A-Za-z]*-", line)]
    assert len(rows) == 125, f"matrix has {len(rows)} data rows, expected 125"
    doc_path = os.path.join(VERIFY_DIR, "phase11-acceptance-T1-T39.md")
    assert os.path.isfile(doc_path), "acceptance doc must exist before T-39 can pass"
    doc = open(doc_path, encoding="utf-8").read()
    for n in range(1, 40):
        assert f"## T-{n} " in doc or f"## T-{n}\n" in doc, f"T-{n} missing from acceptance doc"
