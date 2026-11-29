"""Free-infrastructure provider registry (Master Plan 2 v3, Phase 2 —
cloud base: v3 §20 free infrastructure, user decision 5 free-first).

The free stack, exactly as v3 §20 names it: Cloudflare Pages /
Workers (hosting), Neon Free PostgreSQL (central DB), Cloudflare R2
(backups), Gemini Flash-Lite free tier (AI), GitHub (source), and
UptimeRobot (uptime checks).

Rules, from the user's decisions and the verification report:
- FREE ONLY. Nothing here activates, subscribes to, or pays for
  anything. No card or payment info is ever asked for or entered.
- A provider with no credentials configured honestly reports
  ``needs-credentials`` and the server keeps working locally —
  the same pattern as the eight integrations.
- The free limits are stated plainly, including the honest position
  that there is NO true 24/7 on the free tier: free servers sleep
  after idle time and wake slowly (see ``cloud/wake.py`` and T-25).
- Only the PRESENCE of a credential is ever checked (``bool(env)``).
  No credential value is read, returned, or logged by this module.
"""

from __future__ import annotations

import os

from config.settings import Settings, get_settings

# Honest free-tier limits, stated plainly (v3 §20 + verification).
# "true_24_7" is False on purpose: free hosting sleeps, has quotas,
# and can be down — a paid server for true 24/7 needs the user's
# explicit approval + budget (user decision 5). Never promise it.
FREE_TIER_LIMITS = {
    "true_24_7": False,
    "free_servers_sleep": True,
    "sleep_wake_note": (
        "Free-tier servers sleep after idle time (Render free: ~15 min "
        "idle). The first request after sleep wakes the server and can "
        "take up to ~120 seconds (T-25 threshold). Plan for the wake, "
        "never promise instant replies while asleep."
    ),
    "providers": {
        "cloudflare_pages": "Free tier: unlimited bandwidth for static sites; Workers free: 100,000 requests/day.",
        "neon_postgres": "Free tier: 0.25 compute units, 3 GB storage, 1 project; compute scales to zero after ~5 min idle (cold start a few seconds).",
        "cloudflare_r2": "Free tier: 10 GB storage, 1M Class A / 10M Class B operations per month; no egress fees.",
        "gemini_flash_lite": "Free tier: rate-limited requests per minute/day (see Google AI Studio quotas); no key = provider honestly reports needs-credentials.",
        "github": "Free: public + private repos, Actions minutes limited per month.",
        "uptime_robot": "Free tier: 50 monitors, 5-minute check interval.",
    },
}

# One entry per free provider: how "configured" is detected (env-var
# PRESENCE only), and what it is for. No values are read here.
PROVIDERS = (
    {
        "name": "cloudflare_pages",
        "label": "Cloudflare Pages / Workers",
        "role": "Hosts the web app + PWA (Phase 3) and serverless API routes.",
        "env_vars": ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_PAGES_URL"),
        "configured_note": "Pages URL or API token present.",
    },
    {
        "name": "neon_postgres",
        "label": "Neon Free PostgreSQL",
        "role": "Central cloud database (user decision 1).",
        "env_vars": ("DATABASE_URL",),
        "configured_note": "DATABASE_URL is a postgresql:// URL.",
        "configured_check": "postgres_url",
    },
    {
        "name": "cloudflare_r2",
        "label": "Cloudflare R2",
        "role": "Backup storage (encrypted full-app backups).",
        "env_vars": ("CLOUDFLARE_R2_BUCKET", "R2_ACCESS_KEY_ID"),
        "configured_note": "R2 bucket / credentials present.",
    },
    {
        "name": "gemini_flash_lite",
        "label": "Gemini Flash-Lite (free tier)",
        "role": "Cloud AI provider (primary when a key is set).",
        "env_vars": ("GEMINI_API_KEY",),
        "configured_note": "GEMINI_API_KEY present.",
    },
    {
        "name": "github",
        "label": "GitHub",
        "role": "Source hosting + versioned releases (per-phase saved version).",
        "env_vars": ("GITHUB_TOKEN",),
        "configured_note": "GitHub token present (only needed for API writes; public reads need none).",
    },
    {
        "name": "uptime_robot",
        "label": "UptimeRobot",
        "role": "Uptime checks + sleep/wake monitoring (T-25).",
        "env_vars": ("UPTIME_ROBOT_API_KEY", "UPTIME_ROBOT_MONITOR_URL"),
        "configured_note": "UptimeRobot key or monitor URL present.",
    },
)


def _is_configured(entry: dict, settings: Settings) -> bool:
    if entry.get("configured_check") == "postgres_url":
        from database.providers import detect_backend

        try:
            return detect_backend(settings.database_url) == "postgresql"
        except ValueError:
            return False
    return any(bool(os.environ.get(var, "")) for var in entry["env_vars"])


def provider_statuses(settings: Settings | None = None) -> list[dict]:
    """Honest status of every free provider: ``configured`` or
    ``needs-credentials``. No credential value is ever included."""
    settings = settings or get_settings()
    out = []
    for entry in PROVIDERS:
        configured = _is_configured(entry, settings)
        out.append(
            {
                "name": entry["name"],
                "label": entry["label"],
                "role": entry["role"],
                "status": "configured" if configured else "needs-credentials",
                "configured": configured,
                "free_limit": FREE_TIER_LIMITS["providers"][entry["name"]],
                "note": entry["configured_note"] if configured else (
                    "Not configured — the server keeps working locally; "
                    "this cloud feature stays unavailable until the "
                    "owner adds its credentials."
                ),
            }
        )
    return out


def free_tier_summary(settings: Settings | None = None) -> dict:
    """The free-infrastructure position in one object (for
    ``GET /api/v1/cloud/status`` and the docs)."""
    statuses = provider_statuses(settings)
    return {
        "free_only": True,
        "true_24_7": False,
        "free_servers_sleep": True,
        "sleep_wake_note": FREE_TIER_LIMITS["sleep_wake_note"],
        "configured_count": sum(1 for s in statuses if s["configured"]),
        "total_providers": len(statuses),
        "providers": statuses,
    }
