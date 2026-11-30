"""UNIQUE AI world_map package (Master Plan 1).

Master Plan 2 v3, Phase 8 (v3 §11, T-19) adds the map helpers in
``world_map/tools.py``: the verified major-cities layer, the
straight-line route display, and the backend geocode proxy (Nominatim,
1 req/s). The Phase 10 MapLibre map itself lives in the PWA
(``frontend/app.js`` ``initMap``) — see ``documentation/map.md``.
"""

from __future__ import annotations
