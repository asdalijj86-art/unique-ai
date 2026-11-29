# Interactive world map (Master Plan 1, Phase 10, plan §7)

The CENTER panel of the dashboard is a real interactive world map — not
a static image, not a placeholder.

## Library — MapLibre GL JS 5.7.0, vendored

- **Version:** MapLibre GL JS **5.7.0** (3-Clause BSD licence).
- **Source:** downloaded from the official unpkg CDN release:
  - https://unpkg.com/maplibre-gl@5.7.0/dist/maplibre-gl.js
  - https://unpkg.com/maplibre-gl@5.7.0/dist/maplibre-gl.css
- **Vendored at:** `frontend/vendor/maplibre-gl.js` (939,369 bytes) and
  `frontend/vendor/maplibre-gl.css` (69,430 bytes), served by the backend
  as explicit routes `GET /vendor/maplibre-gl.js` and
  `GET /vendor/maplibre-gl.css` (`backend/main.py` — only those two exact
  files; no directory listing, no path escape, see `tests/test_map.py`).
- **Why vendored:** the dashboard is plain HTML/CSS/JS with no build step
  and no CDN dependency (Phase 9 doctrine) — the map works the same in
  this VM, on the user's laptop, and later inside Electron, with no
  stale-bundle risk. The library is loaded from the local server, never
  from a CDN at runtime.
- **Why MapLibre:** the plan (§7, §13) names MapLibre GL JS, and the
  user's binding decision confirmed it. The feasibility report's Leaflet
  recommendation is superseded — Leaflet is not used anywhere.

## Tiles — OpenStreetMap standard raster tiles (free, no key)

- **URL template:** `https://tile.openstreetmap.org/{z}/{x}/{y}.png`
  (256 px tiles, max zoom 19), as a MapLibre `raster` source + layer.
- **Attribution:** `© OpenStreetMap contributors` — shown by MapLibre's
  attribution control on the map and repeated under the panel.
- **Usage-policy note (honest):** the OSM tile servers are a shared
  community resource — their tile usage policy asks for attribution
  (done), no bulk downloading, and no heavy use beyond normal browsing.
  This app is a single-user desktop dashboard, which is normal browsing
  use. If usage ever grows (many users, embedded at scale), switch to a
  self-hosted tile server or a commercial tile provider instead of
  leaning harder on tile.openstreetmap.org.
- **Why OSM tiles and not CARTO Voyager:** OSM standard tiles need no
  API key, use a single host (no `{s}` subdomain template to get wrong),
  and carry city labels directly on the raster tiles. CARTO Voyager
  basemaps are the documented fallback if OSM tiles ever become
  unavailable — same attribution pattern, `© OpenStreetMap contributors
  © CARTO`.
- **City labels:** the raster tiles themselves carry place labels at
  every zoom; searched/selected cities additionally get a labelled
  gold marker + popup.

## City search — Nominatim (free, no key)

- **Endpoint:** `https://nominatim.openstreetmap.org/search`
  (`format=jsonv2&addressdetails=1&limit=8&q=…`), called directly from
  the browser (no backend proxy, no key).
- **Rate limit:** Nominatim's usage policy allows **1 request per
  second**. The dashboard enforces it client-side: input is debounced
  500 ms and consecutive requests are spaced at least 1,000 ms apart.
- **Attribution:** results are OpenStreetMap data; the panel credits
  "City search: Nominatim / OpenStreetMap".
- **What the info panel shows:** only fields Nominatim actually returns
  — full display name, class/type, country, state/region, city/town/
  village, postcode, latitude, longitude, and `importance` when present.
  **Population is never shown** — Nominatim does not return it, and
  inventing it would violate the no-lie rule.

## Features (all wired, all real)

| Plan §7 item | How it works |
|---|---|
| Global map | MapLibre raster map, world view (centre 0°E, 20°N, zoom 2) |
| Search by city name | Search box above the map; debounced Nominatim search; results list |
| City labels | Raster tile labels + labelled marker for the selected city |
| Zoom in / out | MapLibre navigation control (+/− buttons), scroll zoom, keyboard +/− when the map is focused |
| Map movement | Drag to pan, arrow keys pan when the map is focused |
| Search results | Clickable list; Enter in the box picks the top result; selecting a result highlights it |
| Location markers | Gold marker + name popup at the selected city; "Clear marker" removes it and hides the info panel |
| Selected-city information | Info panel under the map (name, type, country, state, city, postcode, lat/lon) |
| Reset view | "Reset view" button flies back to the world view |

Tile failures are reported honestly: a MapLibre `error` event on the
tile source counts tile errors and shows a message in the panel instead
of silently leaving an empty map. `window.__uniqueMap` exposes
`{ready, zoom, center, marker, tileErrors}` for the render check.

## Backend + tests

- `GET /vendor/maplibre-gl.js`, `GET /vendor/maplibre-gl.css` (explicit
  file routes; unknown `/api` paths still 404).
- `GET /api/system/status` now reports
  `features.interactive_map: {available: true, phase: 10, ...}`.
- `tests/test_map.py` (8 tests): vendor files served with the right
  content types and the real library, only the two files served, map
  panel markers present, no Phase 10 placeholder text remains, app.js
  wires search/tiles/markers, styles define the map container, /api
  404 behaviour intact, system-status feature flag.
- Render check: `scripts/verify_map.py` — real server on a throwaway
  DB, headless Chromium through the Phase 8 egress relay, proves the
  map loads, tiles actually arrive, "Muscat" search returns real
  results and selecting one moves the map + drops a marker + shows
  real info, zoom buttons change the zoom, zero page errors and zero
  failed local requests. Screenshot: `/tmp/phase10-verify/map.png`.

## Honest limits

- Tiles and geocoding need internet — there is no offline tile pack
  (a single-user desktop app downloading the planet is not feasible).
  With no connection the map shows its error message and search fails
  with a plain message; neither is faked.
- Raster tiles: labels are baked into the tiles (no vector restyling,
  no dark-mode tiles). The dashboard's dark theme does not recolour
  the map.
- Nominatim is a shared public service: searches are rate-limited to
  1/sec and results follow OpenStreetMap's data (a place missing from
  OSM will not be found).
- WebGL is required — MapLibre cannot render on a browser without it.
  The dashboard shows a plain error if the library or WebGL fails.
