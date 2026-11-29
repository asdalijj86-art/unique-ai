"""Interactive world map tests (Master Plan 1, Phase 10, plan §7).

Covers: the vendored MapLibre GL JS files served at
/vendor/maplibre-gl.js + /vendor/maplibre-gl.css (exact files only —
no open directory), the map panel markers in index.html, that no
Phase 10 placeholder text remains anywhere in the dashboard, and that
serving the vendor files does not shadow /api routes (unknown /api
paths still 404). Tile loading and live geocoding are proven by the
render check (scripts/verify_map.py), not by unit tests — they need
the network.
"""

from __future__ import annotations


def _register_and_login(client, username="owner", password="OwnerPass1"):
    client.post("/api/auth/register", json={"username": username, "password": password})
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['token']}"}


def test_vendor_maplibre_js_served(client):
    response = client.get("/vendor/maplibre-gl.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    assert "maplibregl" in response.text
    assert "5.7.0" in response.text
    assert len(response.text) > 100_000, "vendored library must be the full build, not a stub"


def test_vendor_maplibre_css_served(client):
    response = client.get("/vendor/maplibre-gl.css")
    assert response.status_code == 200
    assert "text/css" in response.headers["content-type"]
    assert "maplibre" in response.text.lower()
    assert len(response.text) > 10_000


def test_vendor_routes_serve_only_the_two_files(client):
    # No open directory listing and no path escape through /vendor/.
    assert client.get("/vendor/").status_code in (404, 405)
    assert client.get("/vendor/other.js").status_code == 404
    assert client.get("/vendor/maplibre-gl.js.map").status_code == 404
    assert client.get("/vendor/%2e%2e/backend/main.py").status_code == 404


def test_dashboard_has_real_map_panel_not_placeholder(client):
    body = client.get("/").text
    # The real map panel.
    for marker in (
        'id="map"',
        'id="mapSearchInput"',
        'id="mapSearchBtn"',
        'id="mapSearchResults"',
        'id="mapResetBtn"',
        'id="mapInfo"',
        'id="mapClearBtn"',
        "/vendor/maplibre-gl.js",
        "/vendor/maplibre-gl.css",
    ):
        assert marker in body, f"missing map panel marker: {marker}"
    # The Phase 9 placeholder is gone — text and artwork alike.
    assert "Interactive map arrives in Phase 10" not in body
    assert "map-placeholder" not in body
    assert "map-art" not in body
    assert "This panel is a placeholder" not in body


def test_app_js_wires_map_search_tiles_and_markers(client):
    js = client.get("/app.js").text
    assert "tile.openstreetmap.org" in js
    assert "nominatim.openstreetmap.org/search" in js
    assert "maplibregl.Map" in js
    assert "maplibregl.Marker" in js
    assert "NavigationControl" in js
    assert "flyTo" in js
    assert "mapSearchInput" in js
    assert "mapClearBtn" in js
    # No static map image: the JS must never set an <img> map source.
    assert "staticmap" not in js.lower()


def test_styles_define_map_container(client):
    css = client.get("/styles.css").text
    assert ".map {" in css
    assert ".map-search" in css
    assert ".map-info" in css
    assert "map-placeholder" not in css


def test_vendor_routes_do_not_shadow_api(client):
    assert client.get("/api/no-such-endpoint").status_code == 404
    assert client.get("/health").status_code == 200


def test_system_status_reports_map_available(client):
    headers = _register_and_login(client)
    data = client.get("/api/system/status", headers=headers).json()
    feature = data["features"]["interactive_map"]
    assert feature["available"] is True
    assert feature["phase"] == 10
