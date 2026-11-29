"""Free-server sleep / wake measurement (Master Plan 2 v3, Phase 2 —
cloud base: T-25, مفت سرور کی نیند سے واپسی).

Free-tier hosts sleep after idle time. The honest behaviour, stated
in the docs and measured here:

- A sleeping free server wakes on the first request; the first
  response can take up to ~120 seconds (T-25's initial threshold).
- ``measure_wake`` performs one real HTTP GET against a URL and
  records how long the first response took. It changes nothing on
  the target (a plain GET, no login, no write) and never follows a
  login or submits anything.
- This module cannot prove a live free host's sleep behaviour from
  inside this VM beyond one measurement at a time: the full T-25
  method (leave idle past the sleep threshold, request, repeat three
  times) needs the real deployed host and is a Phase 11 live test.
  What Phase 2 proves here is the measurement itself + the wake
  behaviour against a local server, and the Render check result
  recorded in documentation/cloud-base.md.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request

# T-25's initial pass threshold: first response within 120 seconds.
WAKE_TIMEOUT_SECONDS = 120


def measure_wake(url: str, timeout: int = WAKE_TIMEOUT_SECONDS) -> dict:
    """GET ``url`` once and time the first response.

    Returns {url, woke, seconds, status_code, error}. ``woke`` is True
    only when an HTTP response arrived inside ``timeout``. A timeout
    or connection error is reported as ``woke: False`` with the error
    — never as a pass it did not earn.
    """
    started = time.monotonic()
    try:
        request = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            resp.read(1024)  # first bytes only — we time the response, not the body
            seconds = round(time.monotonic() - started, 3)
            return {
                "url": url,
                "woke": True,
                "seconds": seconds,
                "status_code": resp.status,
                "error": None,
                "within_threshold": seconds <= WAKE_TIMEOUT_SECONDS,
            }
    except urllib.error.HTTPError as exc:
        # An HTTP error status IS a response: the server is awake.
        seconds = round(time.monotonic() - started, 3)
        return {
            "url": url,
            "woke": True,
            "seconds": seconds,
            "status_code": exc.code,
            "error": None,
            "within_threshold": seconds <= WAKE_TIMEOUT_SECONDS,
        }
    except Exception as exc:  # timeout, DNS, connection refused, …
        seconds = round(time.monotonic() - started, 3)
        return {
            "url": url,
            "woke": False,
            "seconds": seconds,
            "status_code": None,
            "error": f"{type(exc).__name__}: {exc}",
            "within_threshold": False,
        }


def describe_sleep_behaviour() -> dict:
    """The plain-language sleep/wake position (for docs + API)."""
    return {
        "free_servers_sleep": True,
        "true_24_7_on_free": False,
        "wake_threshold_seconds": WAKE_TIMEOUT_SECONDS,
        "behaviour": (
            "A free-tier server sleeps after idle time and wakes on the "
            "first request. The first response after sleep can take up "
            "to ~120 seconds. The app must degrade gracefully while the "
            "server is asleep (local features keep working offline) and "
            "never claim the server is always up."
        ),
    }
