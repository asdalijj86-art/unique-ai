"""Phase 13 — migration-drill tests (re-audit 2026-12-01, List 2 item 1).

The drill is code-side preparation only: mock providers, staging
settings files, temporary staging databases. No real host, no paid
service, no sign-ups, no network calls to a real provider.
"""

from __future__ import annotations

import json

import pytest

from providers.migration import (
    MigrationDrill,
    ProviderAdapter,
    build_adapter,
    load_staging_settings,
)


def test_adapter_probe_mock_is_ok(tmp_path):
    adapter = build_adapter("mock")
    assert isinstance(adapter, ProviderAdapter)
    assert adapter.name == "mock"
    assert adapter.model == "mock-1.0"
    assert adapter.is_configured() is True
    probe = adapter.probe()
    assert probe.ok is True
    assert probe.reason == "probe-ok"
    assert probe.latency_ms is not None and probe.latency_ms >= 0


def test_adapter_probe_unconfigured_gemini_never_calls(monkeypatch):
    # No key anywhere: the probe must report not-configured WITHOUT
    # calling the provider (no network, no auth error, no quota).
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    adapter = build_adapter("gemini")
    assert adapter.is_configured() is False
    probe = adapter.probe()
    assert probe.ok is False
    assert probe.reason == "not-configured"
    assert "not called" in probe.error


def test_adapter_unknown_provider_is_a_clear_error():
    with pytest.raises(ValueError, match="Unknown AI provider"):
        build_adapter("not-a-provider")


def test_load_staging_settings_requires_provider(tmp_path):
    good = tmp_path / "staging.json"
    good.write_text(json.dumps({"provider": "mock", "target_provider": "mock"}), encoding="utf-8")
    assert load_staging_settings(good)["provider"] == "mock"

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"target_provider": "mock"}), encoding="utf-8")
    with pytest.raises(ValueError, match="provider"):
        load_staging_settings(bad)

    with pytest.raises(FileNotFoundError):
        load_staging_settings(tmp_path / "does-not-exist.json")


def test_drill_mock_to_mock_is_ready(tmp_path):
    staging = tmp_path / "staging.json"
    staging.write_text(
        json.dumps({"provider": "mock", "target_provider": "mock"}), encoding="utf-8"
    )
    report = MigrationDrill(staging).run()
    assert report.ready is True, report.blockers
    assert report.blockers == []
    by_step = {s["step"]: s for s in report.steps}
    assert by_step["staging_settings"]["ok"] is True
    assert by_step["source_probe"]["ok"] is True
    assert by_step["provider_swap"]["ok"] is True
    assert by_step["provider_swap"]["swapped_by_settings_change_only"] is False
    assert by_step["data_round_trip"]["ok"] is True
    assert by_step["data_round_trip"]["seeded"] == {
        "memories": 2,
        "preferences": 1,
        "agent_tasks": 1,
    }
    assert by_step["data_round_trip"]["restored_counts"] == by_step["data_round_trip"]["seeded"]


def test_drill_mock_to_gemini_without_key_is_blocked_not_ready(tmp_path):
    staging = tmp_path / "staging.json"
    staging.write_text(
        json.dumps({"provider": "mock", "target_provider": "gemini"}), encoding="utf-8"
    )
    report = MigrationDrill(staging).run()
    assert report.ready is False
    by_step = {s["step"]: s for s in report.steps}
    assert by_step["source_probe"]["ok"] is True
    assert by_step["provider_swap"]["ok"] is False
    assert by_step["provider_swap"]["reason"] == "not-configured"
    # The data round-trip is independent of the provider swap — it still ran.
    assert by_step["data_round_trip"]["ok"] is True
    assert any("target probe failed" in b for b in report.blockers)


def test_drill_unknown_target_is_a_blocker_not_a_crash(tmp_path):
    staging = tmp_path / "staging.json"
    staging.write_text(
        json.dumps({"provider": "mock", "target_provider": "nope"}), encoding="utf-8"
    )
    report = MigrationDrill(staging).run()
    assert report.ready is False
    assert any("target provider unknown" in b for b in report.blockers)


def test_drill_cli_mock_to_mock_exits_zero(tmp_path, capsys):
    from scripts.migration_drill import main

    staging = tmp_path / "staging.json"
    staging.write_text(
        json.dumps({"provider": "mock", "target_provider": "mock"}), encoding="utf-8"
    )
    out = tmp_path / "drill-report.json"
    assert main(["--staging", str(staging), "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["ready"] is True
    assert report["source_provider"] == "mock"
    assert "Dry run only" in report["note"]
    captured = capsys.readouterr().out
    assert "READY" in captured
