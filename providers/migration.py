"""Paid-migration drill preparation (Master Plan 2 v3, Phase 13 —
re-audit 2026-12-01, List 2 item 1; §28 / rows F-5, B-31, B-4).

The re-audit's finding: paid-migration readiness was config-rehearsal
only (T-28 PASS = provider swap ``mock`` -> ``gemini`` by Settings
change + export/import round-trip) — "no real host or provider was
moved to", no provider adapters, no drill run. This module is the
CODE-SIDE preparation for a real drill:

- :class:`ProviderAdapter` — the provider-adapter interface a migration
  needs: one adapter wraps one :class:`~core_brain.providers.base.BaseProvider`
  and adds the migration lifecycle (``probe`` — is this provider usable
  right now, without ever calling an unconfigured real provider).
  It does NOT rebuild the providers in ``core_brain/providers`` and it
  does NOT change ``providers/registry.py`` — the registry stays the
  lookup/build layer; the adapter is the migration-facing wrapper.
- :class:`MigrationDrill` — a DRY RUN, nothing more: (1) load a staging
  settings file (never the live ``.env``); (2) probe the source provider;
  (3) swap to the target provider by a Settings change alone (no rebuild,
  no code change) and probe it; (4) export/import round-trip of a seeded
  staging database into a second staging database and compare counts.
  It reports readiness as data — ready or blocked, with the exact
  blocker — and it NEVER touches a real database, a real host, a paid
  service, or a real provider account. Both staging databases are
  temporary files, discarded after the run.

Run it from the CLI: ``scripts/migration_drill.py``.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field

from config.settings import Settings
from core_brain.providers import available_provider_names, build_provider
from core_brain.providers.base import (
    BaseProvider,
    ChatMessage,
    ProviderError,
)

PROBE_MESSAGE = "migration drill probe — reply briefly"


@dataclass
class ProbeResult:
    """What one provider probe found."""

    provider: str
    model: str
    configured: bool
    ok: bool
    reason: str = ""
    latency_ms: float | None = None
    error: str = ""

    def as_dict(self) -> dict:
        return {
            "provider": self.provider,
            "model": self.model,
            "configured": self.configured,
            "ok": self.ok,
            "reason": self.reason,
            "latency_ms": self.latency_ms,
            "error": self.error,
        }


class ProviderAdapter:
    """The provider-adapter interface for migration.

    Wraps one provider with the lifecycle a provider swap needs:
    identity (name/model/capabilities), configured-ness, and a safe
    ``probe``. ``probe`` NEVER calls a provider that reports itself
    unconfigured — a real provider without a key is reported as
    ``not-configured``, not called (calling it would only produce an
    auth error, and must never spend quota or touch a real account
    during a dry run).
    """

    def __init__(self, provider: BaseProvider) -> None:
        self._provider = provider

    @property
    def provider(self) -> BaseProvider:
        return self._provider

    @property
    def name(self) -> str:
        return self._provider.name

    @property
    def model(self) -> str:
        return self._provider.model

    @property
    def capabilities(self):
        return self._provider.capabilities

    def is_configured(self) -> bool:
        return self._provider.is_configured()

    def probe(self) -> ProbeResult:
        """One minimal chat round-trip — or an honest not-configured."""
        if not self.is_configured():
            return ProbeResult(
                provider=self.name,
                model=self.model,
                configured=False,
                ok=False,
                reason="not-configured",
                error=(
                    f"Provider {self.name!r} is not configured "
                    "(no key present); not called."
                ),
            )
        started = time.monotonic()
        try:
            response = self._provider.chat(
                [ChatMessage(role="user", content=PROBE_MESSAGE)]
            )
        except ProviderError as exc:
            return ProbeResult(
                provider=self.name,
                model=self.model,
                configured=True,
                ok=False,
                reason="probe-failed",
                latency_ms=round((time.monotonic() - started) * 1000, 1),
                error=str(exc),
            )
        return ProbeResult(
            provider=self.name,
            model=self.model,
            configured=True,
            ok=True,
            reason="probe-ok",
            latency_ms=round((time.monotonic() - started) * 1000, 1),
        )


def build_adapter(name: str, settings: Settings | None = None) -> ProviderAdapter:
    """Build the adapter for one provider name (``mock`` / ``gemini``).

    Raises ValueError for an unknown name — the drill records that as a
    blocker, it never invents a provider.
    """
    clean = (name or "").strip().lower()
    if clean not in available_provider_names():
        raise ValueError(
            f"Unknown AI provider {name!r}. Available: "
            + ", ".join(available_provider_names())
            + "."
        )
    return ProviderAdapter(build_provider(clean, settings))


def load_staging_settings(path: str | os.PathLike) -> dict:
    """Load a staging settings file (JSON). Staging ONLY — this never
    reads the live ``.env`` and never writes one.

    Required key: ``"provider"`` (the source provider name). Optional:
    ``"target_provider"`` (the swap target; defaults to the source).
    """
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Staging settings {path} must be a JSON object.")
    if not isinstance(data.get("provider"), str) or not data["provider"].strip():
        raise ValueError(
            f"Staging settings {path} needs a non-empty \"provider\" string."
        )
    return data


def settings_with_provider(provider_name: str) -> Settings:
    """A Settings object with ONLY the provider name changed — this is
    the swap mechanism (v3 §28: provider swap by Settings change alone,
    no rebuild). The database URL stays the staging default (a temp
    SQLite file supplied by the caller via the settings object)."""
    return Settings(provider=provider_name.strip().lower())


@dataclass
class DrillReport:
    """The drill's readiness report (JSON-serialisable)."""

    staging_path: str
    source_provider: str
    target_provider: str
    steps: list[dict] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    ready: bool = False

    def as_dict(self) -> dict:
        return {
            "drill": "paid-migration dry run (code-side preparation only)",
            "date": "2026-12-01",
            "staging_path": self.staging_path,
            "source_provider": self.source_provider,
            "target_provider": self.target_provider,
            "steps": self.steps,
            "blockers": self.blockers,
            "ready": self.ready,
            "note": (
                "Dry run only: no real host moved to, no paid service used, "
                "no real provider account touched. A ready drill means the "
                "code path works with the providers named here — the live "
                "move still needs credentials, a target host, and the "
                "user's explicit approval."
            ),
        }


class MigrationDrill:
    """Dry-run provider swap + export/import round-trip on staging data."""

    def __init__(self, staging_path: str | os.PathLike, target_provider: str | None = None):
        self.staging_path = str(staging_path)
        self._staging = load_staging_settings(staging_path)
        self.source_provider = self._staging["provider"].strip().lower()
        self.target_provider = (
            (target_provider or self._staging.get("target_provider") or self.source_provider)
            .strip()
            .lower()
        )

    # -- staging databases (temporary, discarded) -----------------------

    @staticmethod
    def _staging_session(tmpdir: str, name: str):
        """A fresh temp SQLite session (own file, own user)."""
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from database.models import Base

        path = os.path.join(tmpdir, name)
        engine = create_engine(
            f"sqlite:///{path}", connect_args={"check_same_thread": False}
        )
        Base.metadata.create_all(bind=engine)
        factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
        return engine, factory()

    @staticmethod
    def _seed_staging_data(db, user_id: int) -> dict:
        """Seed one user with a small, countable dataset."""
        from database.models import AgentTask

        from memory.service import MemoryService

        service = MemoryService(db, user_id)
        service.create_memory(content="drill memory one", kind="fact", persona="shared")
        service.create_memory(content="drill memory two", kind="note", persona="shared")
        service.set_preference("drill.theme", "dark")
        db.add(
            AgentTask(
                user_id=user_id,
                agent_name="ORION",
                title="drill research task",
                status="done",
                result="drill result",
            )
        )
        db.commit()
        return {"memories": 2, "preferences": 1, "agent_tasks": 1}

    def run(self) -> DrillReport:
        report = DrillReport(
            staging_path=self.staging_path,
            source_provider=self.source_provider,
            target_provider=self.target_provider,
        )
        steps = report.steps

        # Step 1 — staging settings loaded (already done in __init__).
        steps.append(
            {
                "step": "staging_settings",
                "ok": True,
                "detail": (
                    f"source={self.source_provider} "
                    f"target={self.target_provider} (staging file only)"
                ),
            }
        )

        # Step 2 — probe the source provider.
        try:
            source = build_adapter(
                self.source_provider, settings_with_provider(self.source_provider)
            )
            probe = source.probe()
            steps.append({"step": "source_probe", "ok": probe.ok, **probe.as_dict()})
            if not probe.ok:
                report.blockers.append(f"source probe failed: {probe.reason} ({probe.error})")
        except ValueError as exc:
            steps.append({"step": "source_probe", "ok": False, "error": str(exc)})
            report.blockers.append(f"source provider unknown: {exc}")

        # Step 3 — swap by Settings change alone, probe the target.
        swapped = self.source_provider != self.target_provider
        try:
            target = build_adapter(
                self.target_provider, settings_with_provider(self.target_provider)
            )
            probe = target.probe()
            steps.append(
                {
                    "step": "provider_swap",
                    "ok": probe.ok,
                    "swapped_by_settings_change_only": swapped,
                    "note": (
                        "Target built from a Settings object with only the "
                        "provider name changed — no rebuild, no code change."
                        if swapped
                        else "Target is the source (no swap requested)."
                    ),
                    **probe.as_dict(),
                }
            )
            if not probe.ok:
                report.blockers.append(
                    f"target probe failed: {probe.reason} ({probe.error})"
                )
        except ValueError as exc:
            steps.append({"step": "provider_swap", "ok": False, "error": str(exc)})
            report.blockers.append(f"target provider unknown: {exc}")

        # Step 4 — export/import round-trip on staging databases.
        try:
            from security.auth import register_user
            from security.backup import build_full_backup, restore_full_backup

            with tempfile.TemporaryDirectory(prefix="migration-drill-") as tmpdir:
                engine_a, db_a = self._staging_session(tmpdir, "staging-a.db")
                try:
                    user_a = register_user(db_a, "drill-owner", "Password123")
                    seeded = self._seed_staging_data(db_a, user_a.id)
                    envelope = build_full_backup(db_a, user_a.id)
                finally:
                    db_a.close()
                    engine_a.dispose()
                engine_b, db_b = self._staging_session(tmpdir, "staging-b.db")
                try:
                    user_b = register_user(db_b, "drill-owner", "Password123")
                    restored = restore_full_backup(
                        db_b,
                        user_b.id,
                        envelope,
                        mode="merge",
                        confirm=True,
                        backup_id=envelope["id"],
                    )
                    from memory.service import MemoryService

                    service_b = MemoryService(db_b, user_b.id)
                    got = {
                        "memories": len(service_b.list_memories()),
                        "preferences": len(
                            [p for p in service_b.list_preferences()
                             if p.key == "drill.theme"]
                        ),
                        "agent_tasks": len(
                            service_b.agent_task_history(agent_name="ORION")
                        ),
                    }
                finally:
                    db_b.close()
                    engine_b.dispose()
            counts_ok = got == seeded
            steps.append(
                {
                    "step": "data_round_trip",
                    "ok": counts_ok,
                    "seeded": seeded,
                    "restored_counts": got,
                    "restore_report": restored.get("counts", {}),
                    "detail": (
                        "Export from staging DB A, restore into staging DB B; "
                        "counts identical."
                        if counts_ok
                        else f"Counts differ after restore: {got} != {seeded}."
                    ),
                }
            )
            if not counts_ok:
                report.blockers.append("data round-trip counts differ after restore")
        except Exception as exc:  # noqa: BLE001 - a drill step failure is a blocker, not a crash
            steps.append({"step": "data_round_trip", "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            report.blockers.append(f"data round-trip failed: {exc}")

        report.ready = not report.blockers
        return report
