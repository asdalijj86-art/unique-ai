"""Master Plan 2 v3, Phase 8 — map additions (v3 §11, T-19).

What Phase 8 adds on top of the Phase 10 MapLibre map (vendored
library, OSM tiles, Nominatim search — see ``documentation/map.md``):

- **Major-cities layer** — 13 cities whose coordinates were VERIFIED
  live against Nominatim on 2026-11-30 (this VM). The layer carries
  names, never dots alone (the user's binding MAP RULE).
- **Route display** — a straight line between two selected places +
  the straight-line (great-circle) distance, honestly labelled
  "straight line, not road routing": no routing key exists and no road
  route is ever claimed.
- **Backend geocode proxy** — ``GET /api/v1/map/geocode`` forwards one
  Nominatim search with the 1 req/s usage-policy limit enforced
  server-side, as a fallback for the browser's direct call.
"""

from __future__ import annotations

import math
import threading
import time

import httpx

# Coordinates verified live against Nominatim 2026-11-30 (this VM).
# lat/lon as Nominatim returned them, rounded to 4 decimals.
MAJOR_CITIES = [
    {"name": "Muscat", "country": "Oman", "lat": 23.6124, "lon": 58.5938},
    {"name": "Dubai", "country": "United Arab Emirates", "lat": 25.0743, "lon": 55.1886},
    {"name": "Karachi", "country": "Pakistan", "lat": 24.8547, "lon": 67.0207},
    {"name": "Lahore", "country": "Pakistan", "lat": 31.5657, "lon": 74.3142},
    {"name": "Islamabad", "country": "Pakistan", "lat": 33.6938, "lon": 73.0652},
    {"name": "Makkah", "country": "Saudi Arabia", "lat": 21.4208, "lon": 39.8269},
    {"name": "Madinah", "country": "Saudi Arabia", "lat": 24.4712, "lon": 39.6111},
    {"name": "Cairo", "country": "Egypt", "lat": 30.0444, "lon": 31.2357},
    {"name": "Istanbul", "country": "Türkiye", "lat": 41.0064, "lon": 28.9759},
    {"name": "London", "country": "United Kingdom", "lat": 51.5074, "lon": -0.1278},
    {"name": "Paris", "country": "France", "lat": 48.8589, "lon": 2.32},
    {"name": "New York", "country": "United States", "lat": 40.7127, "lon": -74.006},
    {"name": "Tokyo", "country": "Japan", "lat": 35.6769, "lon": 139.7639},
]

EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km (straight line, not road routing)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def route_between(a: dict, b: dict) -> dict:
    """A route between two places: a GeoJSON straight line + the
    straight-line distance. The label is part of the contract — a road
    route is never claimed."""
    for place in (a, b):
        for key in ("lat", "lon"):
            value = place.get(key)
            if not isinstance(value, (int, float)):
                raise ValueError(f"Invalid coordinate {key}={value!r}.")
            if key == "lat" and not (-90 <= value <= 90):
                raise ValueError(f"Invalid coordinate lat={value!r}.")
            if key == "lon" and not (-180 <= value <= 180):
                raise ValueError(f"Invalid coordinate lon={value!r}.")
    distance = haversine_km(a["lat"], a["lon"], b["lat"], b["lon"])
    return {
        "from": {"name": a.get("name") or "From", "lat": a["lat"], "lon": a["lon"]},
        "to": {"name": b.get("name") or "To", "lat": b["lat"], "lon": b["lon"]},
        "distance_km": round(distance, 1),
        "kind": "straight line, not road routing",
        "geojson": {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [[a["lon"], a["lat"]], [b["lon"], b["lat"]]],
            },
            "properties": {"kind": "straight line, not road routing"},
        },
    }


# -- geocode proxy (Nominatim, 1 req/s usage policy, enforced here) -----

_geocode_lock = threading.Lock()
_last_geocode_at: float = 0.0


def geocode(query: str) -> list[dict]:
    """One Nominatim search through the server (fallback for the
    browser's direct call). Enforces the 1 req/s policy by waiting.
    Raises RuntimeError on network / upstream failure (→ 502)."""
    query = (query or "").strip()
    if len(query) < 2:
        raise ValueError("query must be at least 2 characters.")
    global _last_geocode_at
    with _geocode_lock:
        wait = 1.0 - (time.monotonic() - _last_geocode_at)
        if wait > 0:
            time.sleep(wait)
        _last_geocode_at = time.monotonic()
    from voice.proxy import default_ssl_context, resolve_proxy

    try:
        with httpx.Client(
            proxy=resolve_proxy(),
            trust_env=False,
            verify=default_ssl_context(),
            timeout=30.0,
        ) as client:
            response = client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"format": "jsonv2", "addressdetails": "1", "limit": "8", "q": query},
                headers={"Accept": "application/json", "User-Agent": "UniqueAI/1.0 (Phase 8 geocode proxy)"},
            )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Geocoder network error: {exc}") from exc
    if response.status_code != 200:
        raise RuntimeError(f"Geocoder answered HTTP {response.status_code}.")
    try:
        results = response.json()
    except ValueError as exc:
        raise RuntimeError("Geocoder returned unparsable JSON.") from exc
    out = []
    for r in results if isinstance(results, list) else []:
        try:
            out.append({
                "name": (r.get("display_name") or "").split(",")[0] or r.get("name") or "Unnamed place",
                "display_name": r.get("display_name"),
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "type": r.get("type"),
                "class": r.get("class"),
                "address": r.get("address") or {},
                "importance": r.get("importance"),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out
