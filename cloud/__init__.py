"""Cloud base package (Master Plan 2 v3, Phase 2 — cloud base).

- ``cloud.providers``: the free-infrastructure registry (Cloudflare
  Pages/Workers, Neon Free Postgres, Cloudflare R2, Gemini Flash-Lite
  free tier, GitHub, UptimeRobot) with honest needs-credentials
  statuses and the plainly stated free limits (no true 24/7 on free).
- ``cloud.wake``: free-server sleep/wake measurement (T-25).
"""

from cloud.providers import free_tier_summary, provider_statuses
from cloud.wake import describe_sleep_behaviour, measure_wake

__all__ = [
    "free_tier_summary",
    "provider_statuses",
    "describe_sleep_behaviour",
    "measure_wake",
]
