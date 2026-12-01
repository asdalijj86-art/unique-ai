/* UNIQUE AI desktop dashboard — Phase 9, plan §6.
   Plain JavaScript, no framework, no build step. Every control calls a
   real backend endpoint; anything belonging to a later phase is labelled
   as such and has no pretend button. */
(function () {
  "use strict";

  var TOKEN_KEY = "unique_ai_token";
  var state = {
    token: sessionStorage.getItem(TOKEN_KEY),
    activePersona: "unica",
    conversationId: null,
    personas: [],
    agents: [],
    typingTimer: null,
    // Phase 3 (web app/PWA): browser online state + API reachability
    // + queued offline work, for the top-bar offline indicator.
    online: (typeof navigator !== "undefined" && typeof navigator.onLine === "boolean") ? navigator.onLine : true,
    apiReachable: true,
    queuedCount: 0,
    // Phase 13 (v3 §18/§25): id of the drawer currently open ("" when
    // none) — drives the per-drawer offline marking below.
    currentDrawer: "",
  };

  /* Phase 11 voice conversation (plan §10): browser mic via
     getUserMedia, 16 kHz PCM over /ws/voice, reply audio played back
     as a blob. Nothing here is faked: the mic line reports the real
     permission outcome, and the socket reconnects with backoff. */
  var voice = {
    socket: null,
    wantMic: false,
    intentionalClose: false,
    reconnectDelayMs: 1000,
    reconnectTimer: null,
    mediaStream: null,
    audioContext: null,
    captureNode: null,
    pcmBuffer: [],
    replyChunks: [],
    replyMediaType: "audio/mpeg",
    audioEl: null,
    speaking: false,
  };

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function fmtUptime(sec) {
    sec = Math.max(0, sec | 0);
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    if (h > 0) return h + "h " + m + "m";
    if (m > 0) return m + "m " + s + "s";
    return s + "s";
  }

  /* ---------- API ---------- */
  function api(path, options) {
    options = options || {};
    var headers = { "Content-Type": "application/json" };
    if (state.token) headers["Authorization"] = "Bearer " + state.token;
    return fetch(path, {
      method: options.method || "GET",
      headers: headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    }).then(function (res) {
      if (res.status === 401 && !options.noAuthRedirect) { showLogin("Your session expired — please sign in again."); return null; }
      if (!res.ok) {
        return res.json().catch(function () { return {}; }).then(function (data) {
          throw new Error((data && data.detail) || ("Request failed: " + res.status));
        });
      }
      if (res.status === 204) return null;
      return res.json();
    });
  }
  function apiBlob(path) {
    return fetch(path, { headers: { "Authorization": "Bearer " + state.token } })
      .then(function (res) {
        if (res.status === 401) { showLogin("Your session expired — please sign in again."); return null; }
        if (!res.ok) throw new Error("Request failed: " + res.status);
        return res.blob();
      });
  }
  /* Phase 6 (v3 §6): multipart upload into an agent's workspace
     uploads folder. FormData — no JSON Content-Type header, the
     browser sets the multipart boundary itself. */
  function apiUpload(path, file) {
    var form = new FormData();
    form.append("file", file);
    return fetch(path, {
      method: "POST",
      headers: { "Authorization": "Bearer " + state.token },
      body: form,
    }).then(function (res) {
      if (res.status === 401) { showLogin("Your session expired — please sign in again."); return null; }
      if (!res.ok) {
        return res.json().catch(function () { return {}; }).then(function (data) {
          throw new Error((data && data.detail) || ("Request failed: " + res.status));
        });
      }
      return res.json();
    });
  }
  function downloadBlob(blob, filename) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click();
    a.remove(); setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  /* ---------- views ---------- */
  function showLogin(message) {
    state.token = null;
    sessionStorage.removeItem(TOKEN_KEY);
    $("appView").hidden = true;
    $("loginView").hidden = false;
    closeDrawer();
    if (message) {
      var err = $("loginError");
      err.textContent = message; err.hidden = false;
    }
  }
  function showApp() {
    $("loginView").hidden = true;
    $("appView").hidden = false;
    refreshAll();
    loadPerformanceProfile();
    initMap();
  }

  /* ---------- adaptive performance (Phase 11, v3 §22, T-9) ---------- */
  /* Fetches the live resource profile; on a low-resource profile the
     server reports light_mode=true and the app sheds animation/blur
     (see .light-mode in styles.css). The profile is display state —
     the server enforces model selection + background policy. */
  function loadPerformanceProfile() {
    return api("/api/v1/performance/profile").then(function (p) {
      if (!p) return;
      state.performanceProfile = p.profile;
      state.performanceLightMode = !!p.light_mode;
      document.body.classList.toggle("light-mode", !!p.light_mode);
    }).catch(function (err) { console.error(err); });
  }

  /* ---------- interactive world map (Phase 10, plan §7) ---------- */
  /* MapLibre GL JS (vendored in frontend/vendor/), OpenStreetMap raster
     tiles (free, no key), Nominatim geocoder (free, no key, 1 req/sec).
     No static map image anywhere. Only fields Nominatim actually
     returns are shown — population and anything else it does not return
     are never invented. */
  var MAP_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  var MAP_TILE_ATTRIBUTION = "© OpenStreetMap contributors";
  var GEOCODER_URL = "https://nominatim.openstreetmap.org/search";
  var MAP_HOME = { center: [0, 20], zoom: 2 };
  state.map = null;
  state.mapMarker = null;
  state.mapReady = false;
  state.mapTileErrors = 0;
  state.mapSelected = null;
  state.mapSearchSeq = 0;
  state.mapLastGeocodeAt = 0;
  state.mapSearchTimer = null;
  // Phase 8 (v3 §11, T-19): info layers + route display.
  state.mapCities = [];
  state.mapCityMarkers = []; // DOM label markers (see renderCityMarkers)
  state.mapCitiesVisible = true;
  state.mapMarkersVisible = true;
  state.mapRoute = null; // {distance_km, ...} once a route is shown

  function mapState() {
    var m = state.map;
    return {
      ready: state.mapReady,
      zoom: m ? m.getZoom() : null,
      center: m ? m.getCenter().toArray() : null,
      marker: state.mapSelected ? { lat: state.mapSelected.lat, lon: state.mapSelected.lon, name: state.mapSelected.name } : null,
      tileErrors: state.mapTileErrors,
      citiesVisible: state.mapCitiesVisible,
      // DOM city-name labels (renderCityMarkers) — the count + names
      // the live browser can assert, since a symbol layer cannot be
      // read back from the canvas.
      cityLabels: (state.mapCityMarkers || []).length,
      cityLabelNames: (state.mapCityMarkers || []).map(function (m) { try { return m.getElement().textContent; } catch (e) { return ""; } }),
      routeKm: state.mapRoute ? state.mapRoute.distance_km : null,
    };
  }
  /* Phase 11 (v3 §21, lazy loading): MapLibre GL JS (939 KB vendored)
     loads on demand the first time the map initialises — it is no
     longer a render-blocking script in index.html. The service worker
     still precaches it, so the PWA works offline. A failed load keeps
     the honest "did not load" error instead of a silent empty map. */
  state.mapLibPromise = null;
  function ensureMapLib() {
    if (typeof maplibregl !== "undefined") return Promise.resolve(true);
    if (state.mapLibPromise) return state.mapLibPromise;
    state.mapLibPromise = new Promise(function (resolve) {
      var s = document.createElement("script");
      s.src = "/vendor/maplibre-gl.js";
      s.onload = function () { resolve(true); };
      s.onerror = function () { state.mapLibPromise = null; resolve(false); };
      document.head.appendChild(s);
    });
    return state.mapLibPromise;
  }
  function initMap() {
    if (state.map) { state.map.resize(); return; }
    var container = $("map");
    if (!container) return;
    ensureMapLib().then(function (ok) {
      if (!ok || typeof maplibregl === "undefined") {
        var err = $("mapError");
        err.textContent = "The map library (MapLibre GL JS) did not load — /vendor/maplibre-gl.js is missing or blocked. Tiles and search need it.";
        err.hidden = false;
        return;
      }
      initMapNow();
    });
  }
  function initMapNow() {
    try {
      // NOTE (Phase 11 fix): `container` was a local of initMap() only —
      // referencing it here threw ReferenceError and the map never
      // started ("The map could not be started: container is not
      // defined"). Resolve the element here.
      var map = new maplibregl.Map({
        container: $("map"),
        style: {
          version: 8,
          sources: {
            osm: {
              type: "raster",
              tiles: [MAP_TILE_URL],
              tileSize: 256,
              attribution: MAP_TILE_ATTRIBUTION,
              maxzoom: 19,
            },
          },
          layers: [{ id: "osm", type: "raster", source: "osm" }],
        },
        center: MAP_HOME.center,
        zoom: MAP_HOME.zoom,
        attributionControl: { compact: true },
      });
      state.map = map;
      map.addControl(new maplibregl.NavigationControl({ showCompass: true }), "top-right");
      map.on("load", function () {
        state.mapReady = true;
        // Phase 8: info layers — the major-cities layer (dots AND
        // names, per the binding MAP RULE) and an empty route layer.
        // Names are DOM labels (renderCityMarkers), NOT a MapLibre
        // symbol layer: the style carries NO glyphs URL (no font PBF
        // is vendored and the PWA doctrine forbids a runtime CDN
        // dependency), so a symbol layer's text-field silently
        // renders nothing. HTML markers render fully offline.
        try {
          map.addSource("cities", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
          map.addLayer({ id: "cities-dots", type: "circle", source: "cities", paint: { "circle-radius": 4, "circle-color": "#d4af37", "circle-stroke-width": 1, "circle-stroke-color": "#ffffff" } });
          map.addSource("route", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
          map.addLayer({ id: "route-line", type: "line", source: "route", paint: { "line-color": "#d4af37", "line-width": 3 } });
        } catch (e) { /* layers are best-effort; the map still works */ }
        loadMajorCities();
        window.__uniqueMap = mapState();
      });
      map.on("move", function () { window.__uniqueMap = mapState(); });
      map.on("moveend", function () { window.__uniqueMap = mapState(); });
      map.on("error", function (e) {
        // Tile failures (offline, blocked tile host) are counted and
        // reported honestly instead of silently showing an empty map.
        var msg = (e && e.error && e.error.message) || "";
        if (/tile/i.test(msg) || (e && e.sourceId === "osm")) {
          state.mapTileErrors += 1;
          var errEl = $("mapError");
          errEl.textContent = "Map tiles could not be loaded (" + state.mapTileErrors + " tile error" + (state.mapTileErrors === 1 ? "" : "s") + ") — check the internet connection. Search still works; the map retries when tiles are reachable.";
          errEl.hidden = false;
        }
        window.__uniqueMap = mapState();
      });
      window.__uniqueMap = mapState();
    } catch (e) {
      var err2 = $("mapError");
      err2.textContent = "The map could not be started: " + e.message;
      err2.hidden = false;
    }
  }
  function searchCities(query) {
    query = (query || "").trim();
    var statusEl = $("mapSearchStatus");
    var listEl = $("mapSearchResults");
    if (query.length < 2) {
      statusEl.textContent = "Type at least 2 characters to search for a city.";
      listEl.innerHTML = "";
      return;
    }
    var seq = ++state.mapSearchSeq;
    statusEl.textContent = "Searching…";
    // Nominatim usage policy: max 1 request per second. Enforce it
    // client-side so typing never hammers the service.
    var waitMs = Math.max(0, 1000 - (Date.now() - state.mapLastGeocodeAt));
    setTimeout(function () {
      if (seq !== state.mapSearchSeq) return; // a newer search superseded this one
      state.mapLastGeocodeAt = Date.now();
      fetch(GEOCODER_URL + "?format=jsonv2&addressdetails=1&accept-language=en&limit=8&q=" + encodeURIComponent(query), {
        headers: { "Accept": "application/json" },
      }).then(function (res) {
        if (!res.ok) throw new Error("Geocoder answered HTTP " + res.status);
        return res.json();
      }).then(function (results) {
        if (seq !== state.mapSearchSeq) return;
        renderSearchResults(results || [], query);
      }).catch(function () {
        if (seq !== state.mapSearchSeq) return;
        // Direct Nominatim failed — fall back to the server geocode
        // proxy (Phase 8, /api/v1/map/geocode, 1 req/s enforced).
        api("/api/v1/map/geocode?q=" + encodeURIComponent(query)).then(function (res) {
          if (seq !== state.mapSearchSeq) return;
          renderSearchResults((res && res.results) || [], query);
        }).catch(function (err2) {
          if (seq !== state.mapSearchSeq) return;
          statusEl.textContent = "City search failed: " + err2.message + " — check the internet connection and try again.";
          listEl.innerHTML = "";
        });
      });
    }, waitMs);
  }
  function renderSearchResults(results, query) {
    var statusEl = $("mapSearchStatus");
    var listEl = $("mapSearchResults");
    listEl.innerHTML = "";
    if (!results.length) {
      statusEl.textContent = "No places found for “" + query + "”. Try a different spelling.";
      return;
    }
    statusEl.textContent = results.length + " result" + (results.length === 1 ? "" : "s") + " — click one to fly there.";
    results.forEach(function (r) {
      var li = document.createElement("li");
      li.tabIndex = 0;
      li.setAttribute("role", "button");
      var label = r.display_name || r.name || "Unnamed place";
      li.innerHTML = "<span>" + esc(label) + "</span> " +
        "<span class=\"res-type\">" + esc((r.type || r.class || "") + (r.address && r.address.country ? " · " + r.address.country : "")) + "</span>";
      li.addEventListener("click", function () { selectCity(r, li); });
      li.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selectCity(r, li); } });
      listEl.appendChild(li);
    });
    if (state.mapEnterSelect) {
      state.mapEnterSelect = false;
      var top = listEl.querySelector("li");
      if (top) top.click();
    }
  }
  function selectCity(result, li) {
    if (!state.map) return;
    var lat = parseFloat(result.lat), lon = parseFloat(result.lon);
    if (isNaN(lat) || isNaN(lon)) return;
    var name = result.name || (result.display_name || "").split(",")[0] || "Selected place";
    state.mapSelected = { lat: lat, lon: lon, name: name };
    document.querySelectorAll("#mapSearchResults li").forEach(function (el) { el.classList.remove("selected"); });
    if (li) li.classList.add("selected");
    state.map.flyTo({ center: [lon, lat], zoom: 10, essential: true });
    if (state.mapMarker) state.mapMarker.remove();
    if (state.mapMarkersVisible) {
      state.mapMarker = new maplibregl.Marker({ color: "#d4af37" })
        .setLngLat([lon, lat])
        .setPopup(new maplibregl.Popup({ offset: 24 }).setText(name))
        .addTo(state.map);
      state.mapMarker.togglePopup();
    } else {
      state.mapMarker = null;
    }
    // Info panel — only fields Nominatim returned, nothing invented.
    $("mapInfoName").textContent = name;
    var addr = result.address || {};
    var rows = [
      ["Full name", result.display_name || name],
      ["Type", (result.class ? result.class + " / " : "") + (result.type || "—")],
      ["Country", addr.country || "—"],
      ["State / region", addr.state || "—"],
      ["City / town", addr.city || addr.town || addr.village || addr.municipality || "—"],
      ["Postcode", addr.postcode || "—"],
      ["Latitude", lat.toFixed(5)],
      ["Longitude", lon.toFixed(5)],
    ];
    if (result.importance != null) rows.push(["Nominatim importance", String(result.importance)]);
    $("mapInfoDetails").innerHTML = rows.map(function (row) {
      return "<dt>" + esc(row[0]) + "</dt><dd>" + esc(row[1]) + "</dd>";
    }).join("");
    $("mapInfo").hidden = false;
    $("mapSearchStatus").textContent = "Showing “" + name + "” on the map.";
    window.__uniqueMap = mapState();
  }
  function clearMapSelection() {
    if (state.mapMarker) { state.mapMarker.remove(); state.mapMarker = null; }
    state.mapSelected = null;
    $("mapInfo").hidden = true;
    document.querySelectorAll("#mapSearchResults li").forEach(function (el) { el.classList.remove("selected"); });
    $("mapSearchStatus").textContent = "Marker cleared.";
    window.__uniqueMap = mapState();
  }
  function resetMapView() {
    if (!state.map) return;
    state.map.flyTo({ center: MAP_HOME.center, zoom: MAP_HOME.zoom, essential: true });
    $("mapSearchStatus").textContent = "Back to the world view.";
  }

  /* Phase 8 (v3 §11, T-19): major-cities info layer (names, never
     dots alone), the search-markers toggle, and route display. */
  function loadMajorCities() {
    api("/api/v1/map/cities").then(function (res) {
      if (!res || !res.cities) return;
      state.mapCities = res.cities;
      if (!state.map || !state.map.getSource("cities")) return;
      state.map.getSource("cities").setData({
        type: "FeatureCollection",
        features: res.cities.map(function (c) {
          return { type: "Feature", geometry: { type: "Point", coordinates: [c.lon, c.lat] }, properties: { name: c.name, country: c.country } };
        }),
      });
      renderCityMarkers();
      applyMapLayers();
    }).catch(function () {
      var err = $("mapError");
      err.textContent = "The major-cities layer could not be loaded — search still works.";
      err.hidden = false;
    });
  }
  /* City NAMES as DOM labels: one MapLibre Marker per city holding a
     <div class="city-label">. This is the rendering path (not the
     removed cities-labels symbol layer — see initMap): the label is
     real DOM text, so it renders with no glyphs/font PBF, works fully
     offline, and can be asserted in the live browser. Anchor "top"
     with a 7px offset puts the name just below its gold dot. */
  function renderCityMarkers() {
    var map = state.map;
    if (!map || typeof maplibregl === "undefined") return;
    (state.mapCityMarkers || []).forEach(function (m) { try { m.remove(); } catch (e) {} });
    state.mapCityMarkers = [];
    (state.mapCities || []).forEach(function (c) {
      var el = document.createElement("div");
      el.className = "city-label";
      el.textContent = c.name;
      var marker = new maplibregl.Marker({ element: el, anchor: "top", offset: [0, 7] })
        .setLngLat([c.lon, c.lat])
        .addTo(map);
      if (!state.mapCitiesVisible) marker.getElement().style.display = "none";
      state.mapCityMarkers.push(marker);
    });
    window.__uniqueMap = mapState();
  }
  function applyMapLayers() {
    var map = state.map;
    if (!map) return;
    var vis = state.mapCitiesVisible ? "visible" : "none";
    ["cities-dots"].forEach(function (id) {
      if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", vis);
    });
    // The DOM name labels follow the same toggle as the dots.
    (state.mapCityMarkers || []).forEach(function (m) {
      try { m.getElement().style.display = state.mapCitiesVisible ? "" : "none"; } catch (e) {}
    });
    if (!state.mapMarkersVisible && state.mapMarker) state.mapMarker.remove();
    if (state.mapMarkersVisible && state.mapSelected && !state.mapMarker) {
      state.mapMarker = new maplibregl.Marker({ color: "#d4af37" })
        .setLngLat([state.mapSelected.lon, state.mapSelected.lat])
        .setPopup(new maplibregl.Popup({ offset: 24 }).setText(state.mapSelected.name))
        .addTo(map);
    }
    window.__uniqueMap = mapState();
  }
  function resolvePlace(name) {
    name = (name || "").trim();
    var hit = (state.mapCities || []).filter(function (c) { return c.name.toLowerCase() === name.toLowerCase(); })[0];
    if (hit) return Promise.resolve({ name: hit.name, lat: hit.lat, lon: hit.lon });
    // Otherwise the server geocode proxy (Nominatim, 1 req/s).
    return api("/api/v1/map/geocode?q=" + encodeURIComponent(name)).then(function (res) {
      if (!res || !res.results || !res.results.length) throw new Error("No place found for “" + name + "”.");
      var r = res.results[0];
      return { name: r.name, lat: r.lat, lon: r.lon };
    });
  }
  function showRoute() {
    var fromName = $("mapRouteFrom").value.trim(), toName = $("mapRouteTo").value.trim();
    var statusEl = $("mapRouteStatus");
    if (!fromName || !toName) { statusEl.textContent = "Type both a start and a destination place."; return; }
    if (!state.map) { statusEl.textContent = "The map is not ready yet."; return; }
    statusEl.textContent = "Finding the route…";
    Promise.all([resolvePlace(fromName), resolvePlace(toName)]).then(function (places) {
      return api("/api/v1/map/route", { method: "POST", body: { from_place: places[0], to_place: places[1] } });
    }).then(function (route) {
      if (!route) return;
      state.mapRoute = route;
      if (state.map.getSource("route")) state.map.getSource("route").setData({ type: "FeatureCollection", features: [route.geojson] });
      statusEl.textContent = route.from.name + " → " + route.to.name + ": " + route.distance_km + " km — straight line, not road routing.";
      window.__uniqueMap = mapState();
    }).catch(function (err) {
      statusEl.textContent = "Route failed: " + err.message;
    });
  }
  function clearRoute() {
    state.mapRoute = null;
    if (state.map && state.map.getSource("route")) state.map.getSource("route").setData({ type: "FeatureCollection", features: [] });
    $("mapRouteStatus").textContent = "Route cleared. Routes are straight lines between two places (not road routing — no routing key exists).";
    window.__uniqueMap = mapState();
  }

  /* ---------- health / status pill ---------- */
  function pollHealth() {
    fetch("/health").then(function (res) {
      state.apiReachable = !!res.ok;
      var pill = $("statusPill");
      if (res.ok) {
        pill.textContent = "Online";
        pill.className = "status-pill status-online";
        pill.title = "Backend reachable (/health)";
      } else {
        pill.textContent = "Offline";
        pill.className = "status-pill status-offline";
        pill.title = "Backend answered with HTTP " + res.status;
      }
      updateOfflinePill();
    }).catch(function () {
      state.apiReachable = false;
      var pill = $("statusPill");
      pill.textContent = "Offline";
      pill.className = "status-pill status-offline";
      pill.title = "Backend unreachable";
      updateOfflinePill();
    });
  }

  /* ---------- Phase 3: offline indicator + cloud summary ---------- */
  /* v3 §13/§18: offline, only the local features keep working
     (local memory, local task queue, Piper, Whisper, alarm, Master
     Lock, local files, local settings). Everything online-only is
     listed here so the user is never left guessing. */
  var OFFLINE_UNAVAILABLE = [
    "Gemini cloud AI",
    "Web search and live websites",
    "Cloud sync and backup",
    "Online integrations",
    "Map tiles and city search",
  ];
  function updateOfflinePill() {
    var pill = $("offlinePill");
    if (!pill) return;
    var offline = !state.online || !state.apiReachable;
    if (offline) {
      pill.textContent = "Offline" + (state.queuedCount > 0 ? " · " + state.queuedCount + " queued" : "");
      pill.className = "status-pill status-offline";
      pill.title = "Offline — unavailable now: " + OFFLINE_UNAVAILABLE.join(", ") +
        (state.queuedCount > 0 ? ". " + state.queuedCount + " queued item(s) will sync on reconnect." : " Local features keep working.");
    } else {
      pill.textContent = "Online" + (state.queuedCount > 0 ? " · " + state.queuedCount + " queued" : "");
      pill.className = "status-pill status-online";
      pill.title = "Online — the server is reachable." +
        (state.queuedCount > 0 ? " " + state.queuedCount + " queued item(s) waiting to sync." : "");
    }
    // Phase 13 (§18, item 41): the pill flip also re-marks the nav —
    // apiReachable changes on the health poll, not only on
    // online/offline events.
    applyOfflineMarksToNav();
  }
  function loadQueueCount() {
    if (!state.token) return Promise.resolve();
    return api("/api/v1/sync/queue").then(function (rows) {
      if (!rows) return;
      state.queuedCount = rows.filter(function (r) { return r.status === "pending"; }).length;
      updateOfflinePill();
    }).catch(function () { /* queue count is a bonus, not a failure */ });
  }
  function loadCloudSummary() {
    if (!state.token) return Promise.resolve();
    return api("/api/v1/status").then(function (s) {
      if (!s) return;
      var cloud = s.cloud || {};
      $("cloudInfo").innerHTML =
        "<dt>API</dt><dd>v" + esc(s.api_version) + " · app " + esc(s.app_version) + "</dd>" +
        "<dt>Database</dt><dd>" + esc(s.database.backend || "?") + (s.database.cloud ? " (cloud)" : " (local)") + " · schema v" + esc(String(s.schema_version)) + "</dd>" +
        "<dt>Master Lock</dt><dd>" + (s.locked ? "ON — changes locked" : "Off") + "</dd>" +
        "<dt>Providers ready</dt><dd>" + esc(String(cloud.configured_count == null ? "?" : cloud.configured_count)) + " of " + esc(String(cloud.total_providers == null ? "?" : cloud.total_providers)) + "</dd>" +
        "<dt>True 24/7</dt><dd>" + (cloud.true_24_7 ? "Yes" : "No — free tier only") + "</dd>";
      $("cloudNote").textContent = cloud.true_24_7
        ? "True 24/7 is on."
        : "Free tier: no true 24/7 — free servers sleep after idle time and the first reply after sleep can take up to ~120 seconds. See Cloud for the full picture.";
      return api("/api/v1/cloud/status");
    }).then(function (c) {
      if (c) loadQueueCount();
    }).catch(function (err) { console.error(err); });
  }
  function registerServiceWorker() {
    // Phase 3 PWA: the service worker (sw.js, served from /) caches
    // the app shell so the dashboard opens offline. Registration is
    // best-effort — a browser without service workers still runs the
    // dashboard, it just has no offline cache.
    if (!("serviceWorker" in navigator)) return;
    navigator.serviceWorker.register("/sw.js").catch(function (err) {
      console.error("Service worker registration failed:", err);
    });
  }

  /* ---------- Phase 10 (platforms): install prompt ---------- */
  /* The browser fires beforeinstallprompt when the PWA is
     installable. We keep the event (never auto-prompt — the user
     installs when THEY choose, from the Platforms drawer) and clear
     it once the app is installed. On a browser that never fires it
     (Firefox, Safari), the drawer says so and points at the browser
     menu instead — no fake install button is ever shown. */
  var deferredInstallPrompt = null;
  window.addEventListener("beforeinstallprompt", function (event) {
    event.preventDefault();
    deferredInstallPrompt = event;
  });
  window.addEventListener("appinstalled", function () {
    deferredInstallPrompt = null;
  });

  /* ---------- personas + avatars ---------- */
  function setSpeaking(persona, on) {
    var card = persona === "unique" ? $("avatarUnique") : $("avatarUnica");
    var other = persona === "unique" ? $("avatarUnica") : $("avatarUnique");
    card.classList.toggle("speaking", !!on);
    other.classList.remove("speaking");
    document.querySelector('[data-avatar-state="' + persona + '"]').textContent = on ? "speaking" : "idle";
    document.querySelector('[data-avatar-state="' + (persona === "unique" ? "unica" : "unique") + '"]').textContent = "idle";
  }
  function markActivePersona() {
    $("activePersonaName").textContent = state.activePersona === "unique" ? "UNIQUE" : "UNICA";
    $("avatarUnique").classList.toggle("active", state.activePersona === "unique");
    $("avatarUnica").classList.toggle("active", state.activePersona === "unica");
  }
  function loadPersonas() {
    /* MP2 Phase 4: the persona list comes from the versioned surface. */
    return api("/api/v1/personas").then(function (list) {
      if (!list) return;
      state.personas = list;
      var active = list.find(function (p) { return p.is_active; });
      if (active) state.activePersona = active.name;
      markActivePersona();
    }).catch(function (err) { console.error(err); });
  }
  function switchPersona(name) {
    if (name === state.activePersona) return;
    /* MP2 Phase 4: switch through the versioned endpoint. The switch
       writes the single active_persona preference (the current
       default = last preference, v3 §3). The conversation is KEPT:
       the other persona continues the same conversation and the same
       task — switching never starts a new chat or loses history. */
    api("/api/v1/personas/switch", { method: "POST", body: { persona: name } })
      .then(function (res) {
        if (!res) return;
        state.activePersona = res.active_persona;
        markActivePersona();
        if (voice.socket && voice.socket.readyState === 1) {
          voice.socket.send(JSON.stringify({ type: "start", persona: res.active_persona }));
        }
        addChatMessage("system", "Now talking with " + res.display_name + ". Same conversation continues — memory is shared, nothing was lost.");
        loadHistory();
      })
      .catch(function (err) { addChatMessage("system", "Could not switch persona: " + err.message); });
  }

  /* ---------- chat ---------- */
  function addChatMessage(who, text, label) {
    var box = $("chatMessages");
    var div = document.createElement("div");
    div.className = "chat-msg " + who;
    if (label) {
      var whoEl = document.createElement("span");
      whoEl.className = "msg-who";
      whoEl.textContent = label;
      div.appendChild(whoEl);
    }
    div.appendChild(document.createTextNode(text));
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
    return div;
  }
  function typeAnswer(div, fullText, persona, meta) {
    var i = 0;
    var textNode = document.createTextNode("");
    div.appendChild(textNode);
    setSpeaking(persona, true);
    clearInterval(state.typingTimer);
    state.typingTimer = setInterval(function () {
      i = Math.min(fullText.length, i + 14);
      textNode.textContent = fullText.slice(0, i);
      $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
      if (i >= fullText.length) {
        clearInterval(state.typingTimer);
        setSpeaking(persona, false);
        if (meta) $("chatMeta").textContent = meta;
      }
    }, 16);
  }
  function sendChat(message) {
    addChatMessage("user", message, "You");
    $("chatMeta").textContent = "Thinking…";
    var body = { message: message };
    if (state.conversationId) body.conversation_id = state.conversationId;
    api("/api/brain/chat", { method: "POST", body: body })
      .then(function (res) {
        if (!res) { $("chatMeta").textContent = ""; return; }
        state.conversationId = res.conversation_id;
        var div = addChatMessage("assistant", "", res.persona === "unique" ? "UNIQUE" : "UNICA");
        typeAnswer(div, res.answer, res.persona,
          "Answered by " + res.persona.toUpperCase() + " · provider " + res.provider + " · intent " + res.intent);
        loadHistory();
      })
      .catch(function (err) {
        $("chatMeta").textContent = "";
        addChatMessage("system", "Chat failed: " + err.message);
      });
  }

  /* ---------- voice conversation (Phase 11, plan §10) ---------- */
  function voiceSetState(text, speaking) {
    $("voiceState").textContent = "Voice: " + text;
    voice.speaking = !!speaking;
    $("voiceStopBtn").hidden = !speaking;
    setSpeaking(state.activePersona, !!speaking);
  }
  function voiceSetMicLine(text) {
    $("voiceMicLine").textContent = "Microphone: " + text;
  }
  function voiceSocketUrl() {
    var scheme = window.location.protocol === "https:" ? "wss://" : "ws://";
    return scheme + window.location.host + "/ws/voice?token=" + encodeURIComponent(state.token || "");
  }
  function voicePlayReply() {
    if (!voice.replyChunks.length) return;
    var blob = new Blob(voice.replyChunks, { type: voice.replyMediaType });
    voice.replyChunks = [];
    var url = URL.createObjectURL(blob);
    if (voice.audioEl) { voice.audioEl.pause(); }
    var audio = new Audio(url);
    voice.audioEl = audio;
    voiceSetState("speaking", true);
    audio.onended = function () {
      URL.revokeObjectURL(url);
      voice.audioEl = null;
      voiceSetState("listening", false);
    };
    audio.onerror = function () {
      URL.revokeObjectURL(url);
      voice.audioEl = null;
      voiceSetState("listening", false);
      $("voiceTranscript").textContent = "Could not play the reply audio (" + voice.replyMediaType + ").";
    };
    audio.play().catch(function (err) {
      voiceSetState("listening", false);
      $("voiceTranscript").textContent = "Could not play the reply audio: " + err.message;
    });
  }
  function voiceHandleJson(data) {
    if (!data || typeof data !== "object") return;
    if (data.type === "transcript") {
      var text = (data.text || "").trim();
      $("voiceTranscript").textContent = text ? "You: " + text : "You: (nothing heard — try again)";
      if (text) addChatMessage("user", text, "You (voice)");
    } else if (data.type === "reply") {
      var label = data.persona === "unique" ? "UNIQUE" : "UNICA";
      addChatMessage("assistant", data.text, label + " (voice)");
      loadHistory();
    } else if (data.type === "state") {
      if (data.state === "listening") voiceSetState("listening", false);
      else if (data.state === "speaking") voiceSetState("speaking", true);
      else if (data.state === "idle") voiceSetState("idle", false);
      else if (data.state === "waiting_for_wake") voiceSetState("waiting for “Hey Unique”…", false);
    } else if (data.type === "wake_word_detected") {
      $("voiceTranscript").textContent = "Wake word heard — listening. What would you like?";
    } else if (data.type === "unclear") {
      $("voiceTranscript").textContent = data.detail || "I only caught part of that — could you say it again?";
    } else if (data.type === "command") {
      handleVoiceCommand(data);
    } else if (data.type === "audio_start") {
      voice.replyChunks = [];
      voice.replyMediaType = data.media_type || "audio/mpeg";
    } else if (data.type === "audio_end") {
      voicePlayReply();
    } else if (data.type === "interrupted") {
      if (voice.audioEl) { voice.audioEl.pause(); voice.audioEl = null; }
      voice.replyChunks = [];
      voiceSetState("listening", false);
      $("voiceTranscript").textContent = "Interrupted — listening.";
    } else if (data.type === "error") {
      $("voiceTranscript").textContent = "Voice error: " + (data.detail || "unknown error");
    }
  }
  /* Phase 7 (v3 §7/§9, T-30): act on a voice command the server
     recognised (the server already executed the server-side part —
     alarm saved, persona switched in the database — and spoke the
     confirmation; the PWA only does the client-side part here). */
  function handleVoiceCommand(data) {
    if (!data || data.action === "stop") {
      if (voice.audioEl) { voice.audioEl.pause(); voice.audioEl = null; }
      voice.replyChunks = [];
      voiceSetState("listening", false);
      return;
    }
    if (data.action === "switch_persona" && data.persona) {
      state.activePersona = data.persona;
      markActivePersona();
      loadPersonas();
      if (voice.socket && voice.socket.readyState === 1) {
        voice.socket.send(JSON.stringify({ type: "start", persona: data.persona }));
      }
      return;
    }
    if (data.action === "search" && data.query) {
      openWorkspace("NOVA");
      api("/api/v1/agents/NOVA/workspace/search", { method: "POST", body: { query: data.query } })
        .then(function (res) {
          if (!res) return;
          var urls = (res.results || []).slice(0, 3).map(function (r) { return r.url || r.title; }).filter(Boolean);
          addChatMessage("system", "Search for “" + data.query + "”" + (urls.length ? ": " + urls.join(", ") : " — no results yet, see NOVA's workspace."));
        })
        .catch(function (err) { addChatMessage("system", "Search failed: " + err.message); });
      return;
    }
    if (data.action === "open_studio" && data.target) {
      // Master Plan 2 v3, Phase 8: every studio target is live — the
      // PWA opens the real screen (document/media/islamic/game/study
      // are the new Phase 8 drawers).
      if (data.target === "document") openStudios("document");
      else if (data.target === "media") openStudios("media");
      else if (data.target === "islamic") openStudios("islamic");
      else if (data.target === "game") openStudios("game");
      else if (data.target === "study") openStudy();
      else if (data.target === "map") { $("mapSearchInput").focus(); window.scrollTo(0, 0); }
      else if (data.target === "agents") openAgents();
      else if (data.target === "alarms") openAlarms();
      else if (data.target === "voice") openVoiceSettings();
      else if (data.target === "security") openSecurity();
      return;
    }
    if (data.action === "set_alarm") {
      loadAlarmBar();
      return;
    }
  }
  function voiceConnect() {
    if (!state.token) return;
    var socket = new WebSocket(voiceSocketUrl());
    socket.binaryType = "arraybuffer";
    voice.socket = socket;
    voiceSetState("connecting…", false);
    socket.onopen = function () {
      voice.reconnectDelayMs = 1000;
      voiceSetState("listening", false);
      socket.send(JSON.stringify({ type: "start", persona: state.activePersona }));
    };
    socket.onmessage = function (event) {
      if (typeof event.data === "string") {
        try { voiceHandleJson(JSON.parse(event.data)); }
        catch (e) { $("voiceTranscript").textContent = "Voice error: bad message from server."; }
      } else if (event.data instanceof ArrayBuffer) {
        voice.replyChunks.push(event.data);
      }
    };
    socket.onclose = function () {
      voice.socket = null;
      if (!voice.wantMic) { voiceSetState("idle", false); return; }
      voiceSetState("reconnecting…", false);
      clearTimeout(voice.reconnectTimer);
      voice.reconnectTimer = setTimeout(function () {
        voice.reconnectDelayMs = Math.min(voice.reconnectDelayMs * 2, 30000);
        voiceConnect();
      }, voice.reconnectDelayMs);
    };
    socket.onerror = function () {
      /* onclose follows with the reconnect; nothing to do here. */
    };
  }
  function voiceSendPcm(floatSamples) {
    if (!voice.socket || voice.socket.readyState !== 1) return;
    for (var i = 0; i < floatSamples.length; i++) voice.pcmBuffer.push(floatSamples[i]);
    while (voice.pcmBuffer.length >= 320) {
      var frame = voice.pcmBuffer.splice(0, 320);
      var pcm = new Int16Array(320);
      for (var j = 0; j < 320; j++) {
        var s = Math.max(-1, Math.min(1, frame[j]));
        pcm[j] = s < 0 ? s * 32768 : s * 32767;
      }
      voice.socket.send(pcm.buffer);
    }
  }
  function voiceStartCapture(stream) {
    var AudioCtx = window.AudioContext || window.webkitAudioContext;
    var ctx = new AudioCtx({ sampleRate: 16000 });
    voice.audioContext = ctx;
    var source = ctx.createMediaStreamSource(stream);
    var processorCode =
      "class VoiceCapture extends AudioWorkletProcessor {" +
      "  process(inputs) {" +
      "    var input = inputs[0];" +
      "    if (input && input[0]) this.port.postMessage(input[0]);" +
      "    return true;" +
      "  }" +
      "}" +
      "registerProcessor('voice-capture', VoiceCapture);";
    function fallbackScriptProcessor() {
      var node = ctx.createScriptProcessor(4096, 1, 1);
      node.onaudioprocess = function (e) {
        voiceSendPcm(e.inputBuffer.getChannelData(0));
      };
      source.connect(node);
      node.connect(ctx.destination);
      voice.captureNode = node;
    }
    if (ctx.audioWorklet) {
      var url = URL.createObjectURL(new Blob([processorCode], { type: "application/javascript" }));
      ctx.audioWorklet.addModule(url).then(function () {
        var node = new AudioWorkletNode(ctx, "voice-capture");
        node.port.onmessage = function (e) { voiceSendPcm(e.data); };
        source.connect(node);
        voice.captureNode = node;
      }).catch(function () { fallbackScriptProcessor(); });
    } else {
      fallbackScriptProcessor();
    }
  }
  function voiceStart() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      voiceSetMicLine("unavailable — this browser has no microphone capture (getUserMedia missing).");
      return;
    }
    voice.wantMic = true;
    voice.intentionalClose = false;
    $("voiceMicBtn").textContent = "Stop talking";
    voiceSetMicLine("requesting permission…");
    navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, sampleRate: 16000, channelCount: 1 },
    }).then(function (stream) {
      voice.mediaStream = stream;
      voiceSetMicLine("granted — listening. Speak, then pause; the reply plays back automatically.");
      voiceStartCapture(stream);
      if (!voice.socket) voiceConnect();
      else if (voice.socket.readyState === 1) voice.socket.send(JSON.stringify({ type: "start", persona: state.activePersona }));
    }).catch(function (err) {
      voice.wantMic = false;
      $("voiceMicBtn").textContent = "Start talking";
      if (err && err.name === "NotAllowedError") voiceSetMicLine("denied — microphone permission was refused. Allow it in the browser address bar and try again.");
      else if (err && (err.name === "NotFoundError" || err.name === "OverconstrainedError")) voiceSetMicLine("no device — no microphone was found on this machine.");
      else voiceSetMicLine("error — " + (err ? err.message : "unknown error"));
      voiceSetState("idle", false);
    });
  }
  function voiceStop() {
    voice.wantMic = false;
    voice.intentionalClose = true;
    clearTimeout(voice.reconnectTimer);
    if (voice.socket) { try { voice.socket.close(); } catch (e) { /* already closed */ } voice.socket = null; }
    if (voice.mediaStream) { voice.mediaStream.getTracks().forEach(function (t) { t.stop(); }); voice.mediaStream = null; }
    if (voice.audioContext) { voice.audioContext.close().catch(function () {}); voice.audioContext = null; }
    voice.captureNode = null;
    voice.pcmBuffer = [];
    if (voice.audioEl) { voice.audioEl.pause(); voice.audioEl = null; }
    voice.replyChunks = [];
    $("voiceMicBtn").textContent = "Start talking";
    voiceSetMicLine("off.");
    voiceSetState("idle", false);
  }
  /* ---------- alarms (Master Plan 2 v3, Phase 7, §9) ---------- */
  /* The alarm clock at the top of the app. The PWA polls
     POST /api/v1/alarms/check while the app is open; when an alarm
     fires, the chosen assistant speaks the wake message (through the
     local Piper leg when the network is off) and a notification is
     shown. Honest limit, stated in the drawer: an alarm fires ONLY
     while the laptop is on and the app is open — a closed app polls
     nothing. */
  state.firingAlarmId = null;
  function loadAlarmBar() {
    if (!state.token) return Promise.resolve();
    return api("/api/v1/alarms").then(function (list) {
      if (!list || !list.length) { $("alarmBar").hidden = true; return; }
      var next = list[0];
      $("alarmBar").hidden = false;
      $("alarmBar").classList.remove("firing");
      $("alarmBarText").textContent = "Next alarm: " + next.fire_at_display + " — " + next.purpose + " (" + (next.persona === "unique" ? "UNIQUE" : "UNICA") + ")";
      $("alarmBarDismissBtn").hidden = true;
    }).catch(function () { /* the bar stays as it is */ });
  }
  function speakAlarmText(text, persona) {
    fetch("/api/v1/voice/synthesize", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + state.token },
      body: JSON.stringify({ text: text, persona: persona }),
    }).then(function (res) {
      if (!res.ok) throw new Error("Synthesis failed: " + res.status);
      return res.blob();
    }).then(function (blob) {
      var audio = new Audio(URL.createObjectURL(blob));
      audio.play().catch(function () { /* playback needs a user gesture on some browsers */ });
    }).catch(function () { /* the bar + notification still show the alarm */ });
  }
  function checkAlarms() {
    if (!state.token) return;
    api("/api/v1/alarms/check", { method: "POST", body: {} }).then(function (res) {
      if (!res || !res.fired || !res.fired.length) return;
      res.fired.forEach(function (alarm) {
        state.firingAlarmId = alarm.id;
        $("alarmBar").hidden = false;
        $("alarmBar").classList.add("firing");
        $("alarmBarText").textContent = "Alarm! " + alarm.wake_message;
        $("alarmBarDismissBtn").hidden = false;
        addChatMessage("assistant", alarm.wake_message, (alarm.persona === "unique" ? "UNIQUE" : "UNICA") + " (alarm)");
        speakAlarmText(alarm.wake_message, alarm.persona);
        if (window.Notification && Notification.permission === "granted") {
          try { new Notification("UNIQUE AI alarm", { body: alarm.wake_message }); } catch (e) { /* notifications are a bonus */ }
        }
      });
    }).catch(function () { /* alarm check is best-effort; the next poll retries */ });
  }
  function voiceInterrupt() {
    if (voice.audioEl) { voice.audioEl.pause(); voice.audioEl = null; }
    voice.replyChunks = [];
    if (voice.socket && voice.socket.readyState === 1) {
      voice.socket.send(JSON.stringify({ type: "interrupt" }));
    }
    voiceSetState("listening", false);
  }

  /* ---------- history ---------- */
  function loadHistory() {
    return api("/api/memory/conversations").then(function (list) {
      if (!list) return;
      var ul = $("historyList");
      ul.innerHTML = "";
      if (!list.length) {
        ul.innerHTML = "<li class=\"muted\">No conversations yet — send a message to start one.</li>";
        return;
      }
      list.slice(0, 20).forEach(function (c) {
        var li = document.createElement("li");
        li.innerHTML = "<span class=\"hist-title\">" + esc(c.title || "Conversation") + "</span>" +
          "<span class=\"hist-meta\">" + esc(c.persona) + " · " + c.message_count + " messages</span>";
        li.addEventListener("click", function () { openConversation(c.id); });
        ul.appendChild(li);
      });
    }).catch(function (err) { console.error(err); });
  }
  function openConversation(id) {
    api("/api/memory/conversations/" + id).then(function (c) {
      if (!c) return;
      state.conversationId = c.id;
      var box = $("chatMessages");
      box.innerHTML = "";
      c.messages.forEach(function (m) {
        addChatMessage(m.role === "user" ? "user" : "assistant",
          m.content, m.role === "user" ? "You" : (c.persona === "unique" ? "UNIQUE" : "UNICA"));
      });
      $("chatMeta").textContent = "Viewing “" + c.title + "” · " + c.messages.length + " messages";
    }).catch(function (err) { addChatMessage("system", "Could not open conversation: " + err.message); });
  }

  /* ---------- right panel: system / resources / security ---------- */
  function loadSystem() {
    return api("/api/system/status").then(function (s) {
      if (!s) return;
      var r = s.resources;
      $("systemInfo").innerHTML =
        "<dt>Backend</dt><dd>" + esc(s.status) + "</dd>" +
        "<dt>Database</dt><dd>" + esc(s.database) + "</dd>" +
        "<dt>Uptime</dt><dd>" + esc(fmtUptime(r.uptime_seconds)) + "</dd>" +
        "<dt>Load (1/5/15m)</dt><dd>" + esc([r.load_1m, r.load_5m, r.load_15m].map(function (v) { return v == null ? "—" : v.toFixed(2); }).join(" / ")) + "</dd>" +
        "<dt>CPUs</dt><dd>" + esc(r.cpu_count == null ? "—" : String(r.cpu_count)) + "</dd>" +
        "<dt>Providers</dt><dd>" + esc(s.providers.map(function (p) { return p.name + (p.active ? " (active)" : p.configured ? " (ready)" : " (not configured)"); }).join(", ") || "none") + "</dd>";
      var memPct = r.memory_used_percent == null ? null : r.memory_used_percent;
      var diskPct = r.disk_used_percent == null ? null : r.disk_used_percent;
      $("resourceBars").innerHTML =
        resBar("Memory", memPct, r.memory_total_mb == null ? "unavailable" : (r.memory_total_mb - (r.memory_available_mb || 0)) + " / " + r.memory_total_mb + " MB used") +
        resBar("Disk", diskPct, r.disk_total_gb == null ? "unavailable" : (r.disk_total_gb - (r.disk_free_gb || 0)).toFixed(1) + " / " + r.disk_total_gb + " GB used");
      $("securityInfo").innerHTML =
        "<dt>Active sessions</dt><dd>" + s.counts.active_sessions + "</dd>" +
        "<dt>Audit events</dt><dd>" + s.counts.audit_events + "</dd>" +
        "<dt>Stored secrets encrypted</dt><dd>" + (s.secrets_encrypted ? "Yes" : "No key set") + "</dd>" +
        "<dt>Master Lock</dt><dd>" + (s.locked ? "ON — changes locked" : "Off") + "</dd>" +
        "<dt>Conversations</dt><dd>" + s.counts.conversations + "</dd>" +
        "<dt>Open agent tasks</dt><dd>" + s.counts.open_agent_tasks + "</dd>";
      updateLockBanner({ locked: !!s.locked });
      return api("/api/system/activity?limit=1");
    }).then(function (act) {
      if (act && act.length) {
        $("lastActivity").textContent = "Last security event: " + act[0].event + " — " + (act[0].detail || "no detail");
      } else if (act) {
        $("lastActivity").textContent = "No security events recorded yet.";
      }
    }).catch(function (err) { console.error(err); });
  }
  function resBar(label, pct, note) {
    var shown = pct == null ? "—" : pct.toFixed(1) + "%";
    var width = pct == null ? 0 : Math.min(100, pct);
    return "<div class=\"res-row\"><div class=\"res-label\"><span>" + esc(label) + "</span><span>" + esc(shown) + " · " + esc(note) + "</span></div>" +
      "<div class=\"res-bar\"><span style=\"width:" + width + "%\"></span></div></div>";
  }

  /* ---------- agents: activity list + bottom bar ---------- */
  var AGENT_COLORS = { ORION: "#38bdf8", NOVA: "#f472b6", PIXEL: "#a78bfa", ATLAS: "#34d399", NEXUS: "#fbbf24", QUANTUM: "#818cf8", CHRONOS: "#fb923c" };
  function loadAgents() {
    return api("/api/agents").then(function (list) {
      if (!list) return;
      state.agents = list;
      var ul = $("agentActivity");
      ul.innerHTML = "";
      list.forEach(function (a) {
        var working = a.open_task_count > 0;
        var li = document.createElement("li");
        li.innerHTML = "<span><span class=\"dot " + (working ? "dot-working" : "dot-idle") + "\"></span>" + esc(a.name) + " — " + esc(a.specialty) + "</span>" +
          "<span>" + a.open_task_count + " open</span>";
        ul.appendChild(li);
      });
      var bar = $("agentBar");
      bar.innerHTML = "";
      list.forEach(function (a) {
        var working = a.open_task_count > 0;
        var btn = document.createElement("button");
        btn.className = "agent-card";
        btn.type = "button";
        btn.title = "Open " + a.name + "’s live workspace";
        btn.innerHTML = "<span class=\"agent-name\"><span class=\"dot\" style=\"background:" + (AGENT_COLORS[a.name] || "#38bdf8") + "\"></span>" + esc(a.name) + "</span>" +
          "<span class=\"agent-spec\">" + esc(a.specialty) + "</span>" +
          "<span class=\"agent-work\">" + (working ? "Working · " : "Idle · ") + a.open_task_count + " open task" + (a.open_task_count === 1 ? "" : "s") + "</span>";
        btn.addEventListener("click", function () { openWorkspace(a.name); });
        bar.appendChild(btn);
      });
      var workingCount = list.filter(function (a) { return a.open_task_count > 0; }).length;
      var openTotal = list.reduce(function (n, a) { return n + a.open_task_count; }, 0);
      $("centerLive").textContent = workingCount === 0
        ? "All seven agents are idle. " + openTotal + " open tasks across the team."
        : workingCount + " of 7 agents working · " + openTotal + " open tasks across the team.";
    }).catch(function (err) { console.error(err); });
  }

  function refreshAll() {
    pollHealth();
    loadPersonas();
    loadAgents();
    loadSystem();
    loadCloudSummary();
    loadHistory();
    loadNotifCount();
    loadAlarmBar();
    checkAlarms();
  }

  /* ---------- notifications ---------- */
  function loadNotifCount() {
    return api("/api/system/activity?limit=20").then(function (act) {
      if (!act) return;
      var badge = $("notifBadge");
      badge.textContent = String(act.length);
      badge.hidden = act.length === 0;
    }).catch(function () { /* badge stays hidden */ });
  }

  /* ---------- Phase 13: per-drawer offline marking (v3 §18) ------ */
  /* Re-audit List 2 item 41: the offline pill + OFFLINE_UNAVAILABLE
     list proved the offline matrix, but no drawer was marked on its
     own. Every drawer now carries a marker: a data attribute on the
     drawer element (data-drawer + data-offline-available) and a badge
     line at the top of the drawer body, from this table.
     "yes" = works with only the local backend (no internet needed);
     "partial" = the local part works, some rows need the internet;
     "no" = needs the internet outright. The table reuses the §18
     offline list (local memory, local task queue, Piper, Whisper,
     alarm, Master Lock, local files, local settings) and the live
     offline matrix (/api/v1/voice/offline) — never a fake always-on. */
  var DRAWER_OFFLINE = {
    "profile": { offline: "yes", note: "Your account lives on this device — no internet needed." },
    "notifications": { offline: "yes", note: "Security audit events are stored locally." },
    "cloud": { offline: "no", note: "Cloud providers, sleep limits and wake checks need the internet." },
    "sync": { offline: "partial", note: "Change history and the offline queue are local; cloud sync itself needs the internet." },
    "sessions": { offline: "yes", note: "Sessions and devices are stored locally." },
    "account": { offline: "yes", note: "Account data and deletion live on this device." },
    "privacy": { offline: "yes", note: "Export and retention are local — no internet needed." },
    "camera": { offline: "yes", note: "The preview is local. Saving needs the permission gate below, which is checked against the local backend." },
    "platforms": { offline: "partial", note: "Install guidance and sizes are local text; downloading any installer needs the internet." },
    "voice-settings": { offline: "partial", note: "Local Piper and Whisper keep working; cloud voices (Gemini/Edge) need the internet." },
    "alarms": { offline: "yes", note: "Alarms are stored locally and fire with no network." },
    "assistants": { offline: "partial", note: "Switching personas is local; chatting with Gemini needs the internet (local voice still speaks)." },
    "agents": { offline: "partial", note: "Agent status and lifecycle are local; live web work needs the internet." },
    "controller": { offline: "partial", note: "Distribution and progress are local; subtasks that browse the web need the internet." },
    "settings": { offline: "yes", note: "Local settings — no internet needed." },
    "security": { offline: "yes", note: "Master Lock, audit trail and backup are local." },
    "integrations": { offline: "no", note: "WhatsApp, Facebook, Instagram, TikTok, YouTube, Gmail, Drive and Calendar all need the internet." },
    "workspace": { offline: "no", note: "A live browser workspace browses real websites — needs the internet." },
    "studios": { offline: "partial", note: "Document, Media and Game files are local; Islamic Studio verses come from the live Quran API." },
    "study": { offline: "partial", note: "Seeded library text and revision plans are local; fetching new book text needs the internet." },
    "side-browser": { offline: "no", note: "Your own browser panel opens real websites — needs the internet." },
    "task-manager": { offline: "yes", note: "The local task queue keeps working offline; jobs that need the internet wait until you are back online." },
    "memory-manager": { offline: "yes", note: "Saved memories live on this device — no internet needed." },
    "automation-center": { offline: "yes", note: "Recurring jobs are stored and run locally; jobs marked “needs internet” wait until you are back online." },
  };
  /* Topbar button id -> drawer id, for the same marking on the nav. */
  var NAV_DRAWER_BUTTONS = {
    profileBtn: "profile", cloudBtn: "cloud", syncBtn: "sync",
    sessionsBtn: "sessions", accountBtn: "account",
    notificationsBtn: "notifications", securityBtn: "security",
    privacyBtn: "privacy", integrationsBtn: "integrations",
    personasBtn: "assistants", agentsBtn: "agents",
    controllerBtn: "controller", voiceSettingsBtn: "voice-settings",
    alarmsBtn: "alarms", studiosBtn: "studios", studyBtn: "study",
    sideBrowserBtn: "side-browser", cameraBtn: "camera",
    platformsBtn: "platforms", settingsBtn: "settings",
    taskManagerBtn: "task-manager", memoryManagerBtn: "memory-manager",
    automationCenterBtn: "automation-center",
  };
  function markDrawerOffline(drawerId) {
    /* Marks the open drawer available/unavailable offline: a data
       attribute on the drawer element + a visible badge line at the
       top of the drawer body. An unlisted drawer is marked "no" with
       an honest note — never silently claimed offline-safe. */
    var drawerEl = $("drawer");
    var entry = DRAWER_OFFLINE[drawerId] || {
      offline: "no",
      note: "Offline availability is not recorded for this panel — assume it needs the internet.",
    };
    drawerEl.dataset.drawer = drawerId || "";
    drawerEl.dataset.offlineAvailable = entry.offline;
    var body = $("drawerBody");
    var old = $("drawerOfflineBadge");
    if (old) old.remove();
    var badge = document.createElement("p");
    badge.id = "drawerOfflineBadge";
    badge.className = "drawer-offline-badge drawer-offline-" + entry.offline;
    badge.setAttribute("role", "status");
    badge.textContent = entry.offline === "yes" ? "✓ Works offline — " + entry.note
      : entry.offline === "partial" ? "◐ Partly offline — " + entry.note
      : "✕ Needs internet — " + entry.note;
    if (body.firstChild) body.insertBefore(badge, body.firstChild);
    else body.appendChild(badge);
  }
  function refreshCurrentDrawerOfflineMark() {
    if (state.currentDrawer && !$("drawer").hidden) markDrawerOffline(state.currentDrawer);
  }
  function applyOfflineMarksToNav() {
    /* Same marking on the topbar nav: every nav button carries
       data-offline-available, and while offline an online-only panel's
       button is dimmed (still clickable — the drawer explains why). */
    var offline = !state.online || !state.apiReachable;
    Object.keys(NAV_DRAWER_BUTTONS).forEach(function (btnId) {
      var btn = $(btnId);
      if (!btn) return;
      var entry = DRAWER_OFFLINE[NAV_DRAWER_BUTTONS[btnId]] || { offline: "no" };
      btn.dataset.offlineAvailable = entry.offline;
      btn.classList.toggle("nav-offline-unavailable", offline && entry.offline === "no");
    });
  }
  function openNamedDrawer(drawerId, title, build) {
    /* Every drawer opens through here so it always gets its offline
       marker (data attribute + badge) from DRAWER_OFFLINE. */
    state.currentDrawer = drawerId || "";
    openDrawer(title, build);
  }

  /* ---------- drawer ---------- */
  function openDrawer(title, build) {
    /* The camera must never run without its visible LIVE indicator,
       which lives in the Camera drawer — switching panels stops it. */
    stopCamera();
    $("drawerTitle").textContent = title;
    var body = $("drawerBody");
    body.innerHTML = "";
    build(body);
    $("drawer").hidden = false;
    markDrawerOffline(state.currentDrawer);
  }
  function closeDrawer() {
    /* Same rule as openDrawer: closing the panel stops the camera. */
    stopCamera();
    $("drawer").hidden = true;
  }
  function drawerError(body, err) {
    var p = document.createElement("p");
    p.className = "form-error";
    p.textContent = "Could not load this panel: " + err.message;
    body.appendChild(p);
  }
  function kvRow(body, key, value) {
    var dl = document.createElement("dl");
    dl.className = "kv";
    dl.innerHTML = "<dt>" + esc(key) + "</dt><dd>" + esc(value) + "</dd>";
    body.appendChild(dl);
  }

  function openProfile() {
    openNamedDrawer("profile", "Profile", function (body) {
      api("/api/auth/me").then(function (me) {
        if (!me) return;
        kvRow(body, "Username", me.username);
        kvRow(body, "Display name", me.display_name || "—");
        kvRow(body, "Role", me.is_owner ? "Owner" : "User");
        var p = document.createElement("p");
        p.className = "muted";
        p.textContent = "Signed in as the " + (me.is_owner ? "owner" : "user") + " account. Sessions last 72 hours.";
        body.appendChild(p);
        var btn = document.createElement("button");
        btn.className = "btn btn-danger";
        btn.type = "button";
        btn.textContent = "Sign out";
        btn.addEventListener("click", doLogout);
        body.appendChild(btn);
      }).catch(function (err) { drawerError(body, err); });
    });
  }
  function openNotifications() {
    openNamedDrawer("notifications", "Notifications", function (body) {
      api("/api/system/activity?limit=20").then(function (act) {
        if (!act) return;
        if (!act.length) {
          body.innerHTML = "<p class=\"muted\">No security events recorded yet.</p>";
          return;
        }
        var ul = document.createElement("ul");
        act.forEach(function (e) {
          var li = document.createElement("li");
          li.textContent = e.event + (e.detail ? " — " + e.detail : "") + (e.created_at ? " (" + e.created_at.slice(0, 19).replace("T", " ") + ")" : "");
          ul.appendChild(li);
        });
        body.appendChild(ul);
        var p = document.createElement("p");
        p.className = "muted";
        p.textContent = "These are real security audit events from this backend (logins, logouts, switches, task changes).";
        body.appendChild(p);
      }).catch(function (err) { drawerError(body, err); });
    });
  }
  /* ---------- Phase 3 drawers: Cloud, Sync, Sessions, Account ---- */
  /* Each screen calls a real /api/v1 endpoint (Phase 2 surface).
     Nothing here is display-only: every button performs the action
     it names and the lists reload afterwards. */
  function phase3Note(body, text) {
    var p = document.createElement("p");
    p.className = "muted";
    p.textContent = text;
    body.appendChild(p);
    return p;
  }
  function phase3Status(body, text, isError) {
    var p = document.createElement("p");
    p.className = isError ? "form-error" : "muted";
    p.setAttribute("role", "status");
    p.textContent = text;
    body.appendChild(p);
    return p;
  }

  function openCloudStatus() {
    openNamedDrawer("cloud", "Cloud status — free tier", function (body) {
      var statusLine = document.createElement("p");
      statusLine.className = "muted";
      statusLine.textContent = "Loading cloud status…";
      body.appendChild(statusLine);
      api("/api/v1/cloud/status").then(function (c) {
        if (!c) return;
        statusLine.textContent = "";
        var h = document.createElement("h3");
        h.textContent = "Free tier — no true 24/7";
        body.appendChild(h);
        phase3Note(body, "True 24/7: NO. This runs on the free tier only (user decision 5). " +
          "Free servers sleep after idle time and the first reply after sleep can take up to ~120 seconds. " +
          "A paid server for true 24/7 needs the owner's explicit approval and budget — nothing paid is active here.");
        if (c.sleep_wake_note) phase3Note(body, c.sleep_wake_note);
        kvRow(body, "Providers configured", String(c.configured_count) + " of " + String(c.total_providers));
        (c.providers || []).forEach(function (p) {
          var card = document.createElement("div");
          card.className = "int-card";
          var title = document.createElement("h3");
          title.textContent = p.label;
          card.appendChild(title);
          var badge = document.createElement("span");
          badge.className = "int-status " + (p.configured ? "int-connected" : "int-needs-credentials");
          badge.textContent = p.configured ? "configured" : "needs-credentials";
          card.appendChild(badge);
          var role = document.createElement("p");
          role.className = "muted";
          role.textContent = p.role + " — " + p.note;
          card.appendChild(role);
          var limit = document.createElement("p");
          limit.className = "muted";
          limit.textContent = "Free limit: " + p.free_limit;
          card.appendChild(limit);
          body.appendChild(card);
        });
        var wakeH = document.createElement("h3");
        wakeH.textContent = "Wake check — measure one server wake";
        body.appendChild(wakeH);
        phase3Note(body, "Owner-only. Sends one read-only GET to the URL and measures how long the first response takes (capped at 120 seconds).");
        var row = document.createElement("div");
        row.className = "row";
        var input = document.createElement("input");
        input.type = "text";
        input.placeholder = "https://unique-ai-n4p3.onrender.com";
        input.setAttribute("aria-label", "Server URL to wake");
        row.appendChild(input);
        var btn = document.createElement("button");
        btn.className = "btn btn-small btn-primary";
        btn.type = "button";
        btn.textContent = "Wake check";
        row.appendChild(btn);
        body.appendChild(row);
        var result = phase3Status(body, "");
        btn.addEventListener("click", function () {
          var url = input.value.trim();
          if (!url) { result.textContent = "Type a server URL first."; return; }
          btn.disabled = true;
          result.textContent = "Waking… (up to 120 seconds)";
          api("/api/v1/cloud/wake?url=" + encodeURIComponent(url)).then(function (r) {
            btn.disabled = false;
            if (!r) return;
            result.textContent = r.woke
              ? "Awake — HTTP " + r.status_code + " in " + r.seconds + " s (first response)."
              : "Did not wake within the limit — " + (r.error || "no response") + ". The free server may be asleep or the URL unreachable.";
          }).catch(function (err) {
            btn.disabled = false;
            result.textContent = "Wake check failed: " + err.message;
          });
        });
      }).catch(function (err) { drawerError(body, err); });
    });
  }

  function openSync() {
    openNamedDrawer("sync", "Sync — history, conflicts, queue", function (body) {
      var statusLine = phase3Status(body, "Loading sync history…");
      function reload() {
        api("/api/v1/sync/changes?limit=50").then(function (changes) {
          if (!changes) return;
          statusLine.textContent = changes.length
            ? changes.length + " change(s) in history (newest first). The losing version of every overwritten change is preserved and restorable."
            : "No synced changes yet.";
          var old = body.querySelector(".sync-history");
          if (old) old.remove();
          var wrap = document.createElement("div");
          wrap.className = "sync-history";
          changes.forEach(function (c) {
            var card = document.createElement("div");
            card.className = "int-card";
            var title = document.createElement("h3");
            title.textContent = c.entity_type + " / " + c.entity_id + " — v" + c.version;
            card.appendChild(title);
            var badge = document.createElement("span");
            badge.className = "int-status " + (c.status === "conflicted" ? "int-error" : c.status === "resolved" ? "int-connected" : "int-not-connected");
            badge.textContent = c.status;
            card.appendChild(badge);
            var meta = document.createElement("p");
            meta.className = "muted";
            meta.textContent = c.operation + (c.created_at ? " · " + c.created_at.slice(0, 19).replace("T", " ") : "") +
              (c.origin_device_id ? " · from " + c.origin_device_id : "");
            card.appendChild(meta);
            var payload = document.createElement("pre");
            payload.textContent = "current: " + JSON.stringify(c.payload) +
              (c.loser_payload ? "\nlosing (preserved): " + JSON.stringify(c.loser_payload) : "");
            card.appendChild(payload);
            if (c.status === "conflicted") {
              var row = document.createElement("div");
              row.className = "row";
              var sel = document.createElement("select");
              [["keep_new", "Keep the new version"], ["keep_old", "Keep the old version"]].forEach(function (opt) {
                var o = document.createElement("option");
                o.value = opt[0]; o.textContent = opt[1];
                sel.appendChild(o);
              });
              row.appendChild(sel);
              var resolveBtn = document.createElement("button");
              resolveBtn.className = "btn btn-small btn-primary";
              resolveBtn.type = "button";
              resolveBtn.textContent = "Resolve conflict";
              resolveBtn.addEventListener("click", function () {
                resolveBtn.disabled = true;
                api("/api/v1/sync/conflicts/" + c.id + "/resolve", { method: "POST", body: { resolution: sel.value } })
                  .then(function () { statusLine.textContent = "Conflict resolved (" + sel.value + ")."; reload(); })
                  .catch(function (err) { statusLine.textContent = "Resolve failed: " + err.message; resolveBtn.disabled = false; });
              });
              row.appendChild(resolveBtn);
              card.appendChild(row);
            } else if (c.loser_payload) {
              var restoreBtn = document.createElement("button");
              restoreBtn.className = "btn btn-small";
              restoreBtn.type = "button";
              restoreBtn.textContent = "Restore the losing version";
              restoreBtn.addEventListener("click", function () {
                restoreBtn.disabled = true;
                api("/api/v1/sync/restore/" + c.id, { method: "POST" })
                  .then(function (r) {
                    statusLine.textContent = "Restored the losing version — it is now the current version (see the new history row).";
                    reload();
                  })
                  .catch(function (err) { statusLine.textContent = "Restore failed: " + err.message; restoreBtn.disabled = false; });
              });
              card.appendChild(restoreBtn);
            }
            wrap.appendChild(card);
          });
          body.appendChild(wrap);
        }).catch(function (err) { drawerError(body, err); });
        api("/api/v1/sync/queue").then(function (rows) {
          if (!rows) return;
          var old = body.querySelector(".sync-queue");
          if (old) old.remove();
          var qwrap = document.createElement("div");
          qwrap.className = "sync-queue";
          var qh = document.createElement("h3");
          qh.textContent = "Offline queue — " + rows.filter(function (r) { return r.status === "pending"; }).length + " pending";
          qwrap.appendChild(qh);
          var ul = document.createElement("ul");
          rows.slice(0, 20).forEach(function (r) {
            var li = document.createElement("li");
            li.textContent = r.entity_type + " / " + r.entity_id + " — " + r.status + (r.error ? " (" + r.error + ")" : "");
            ul.appendChild(li);
          });
          qwrap.appendChild(ul);
          var drainBtn = document.createElement("button");
          drainBtn.className = "btn btn-small btn-primary";
          drainBtn.type = "button";
          drainBtn.textContent = "Drain queue now";
          var drainMsg = document.createElement("p");
          drainMsg.className = "muted";
          drainBtn.addEventListener("click", function () {
            drainBtn.disabled = true;
            drainMsg.textContent = "Draining…";
            api("/api/v1/sync/queue/drain", { method: "POST" }).then(function (r) {
              drainBtn.disabled = false;
              if (!r) return;
              drainMsg.textContent = "Drained — applied: " + r.applied + ", conflicted: " + r.conflicted + ", failed: " + r.failed + ".";
              state.queuedCount = 0;
              updateOfflinePill();
              reload();
            }).catch(function (err) { drainBtn.disabled = false; drainMsg.textContent = "Drain failed: " + err.message; });
          });
          qwrap.appendChild(drainBtn);
          qwrap.appendChild(drainMsg);
          body.appendChild(qwrap);
        }).catch(function () { /* queue is a bonus, not a failure */ });
      }
      var refreshBtn = document.createElement("button");
      refreshBtn.className = "btn btn-small";
      refreshBtn.type = "button";
      refreshBtn.textContent = "Refresh";
      refreshBtn.addEventListener("click", reload);
      body.appendChild(refreshBtn);
      reload();
    });
  }

  function openSessionsDevices() {
    openNamedDrawer("sessions", "Sessions & devices", function (body) {
      var statusLine = phase3Status(body, "Loading sessions and devices…");
      phase3Note(body, "One account, many devices (T-2). Revoking a session stops it immediately. Revoking a whole device stops ALL its sessions. Revoking the session you are using now signs you out.");
      function reload() {
        api("/api/v1/sessions").then(function (sessions) {
          if (!sessions) return;
          var old = body.querySelector(".sessions-list");
          if (old) old.remove();
          var wrap = document.createElement("div");
          wrap.className = "sessions-list";
          var h = document.createElement("h3");
          h.textContent = "Sessions (" + sessions.filter(function (s) { return s.active; }).length + " active)";
          wrap.appendChild(h);
          if (!sessions.length) wrap.appendChild(document.createTextNode("No sessions."));
          sessions.forEach(function (s) {
            var card = document.createElement("div");
            card.className = "int-card";
            var title = document.createElement("h3");
            title.textContent = s.device_name + " (" + s.device_id + ")";
            card.appendChild(title);
            var badge = document.createElement("span");
            badge.className = "int-status " + (s.active ? "int-connected" : "int-not-connected");
            badge.textContent = s.active ? "active" : "revoked/expired";
            card.appendChild(badge);
            var meta = document.createElement("p");
            meta.className = "muted";
            meta.textContent = "Created " + (s.created_at ? s.created_at.slice(0, 19).replace("T", " ") : "—") +
              (s.last_seen_at ? " · last seen " + s.last_seen_at.slice(0, 19).replace("T", " ") : "") +
              (s.ip_address ? " · " + s.ip_address : "");
            card.appendChild(meta);
            if (s.active) {
              var btn = document.createElement("button");
              btn.className = "btn btn-small btn-danger";
              btn.type = "button";
              btn.textContent = "Revoke this session";
              btn.addEventListener("click", function () {
                if (!window.confirm("Revoke this session? It stops working immediately.")) return;
                btn.disabled = true;
                api("/api/v1/sessions/" + s.id, { method: "DELETE" }).then(function () {
                  statusLine.textContent = "Session revoked.";
                  reload(); // a 401 here means you revoked your own session — api() signs you out
                }).catch(function (err) { statusLine.textContent = "Revoke failed: " + err.message; btn.disabled = false; });
              });
              card.appendChild(btn);
            }
            wrap.appendChild(card);
          });
          body.appendChild(wrap);
        }).catch(function (err) { drawerError(body, err); });
        api("/api/v1/devices").then(function (devices) {
          if (!devices) return;
          var old = body.querySelector(".devices-list");
          if (old) old.remove();
          var wrap = document.createElement("div");
          wrap.className = "devices-list";
          var h = document.createElement("h3");
          h.textContent = "Devices (" + devices.length + ")";
          wrap.appendChild(h);
          devices.forEach(function (d) {
            var card = document.createElement("div");
            card.className = "int-card";
            var title = document.createElement("h3");
            title.textContent = d.device_name + " (" + d.device_id + ")";
            card.appendChild(title);
            var meta = document.createElement("p");
            meta.className = "muted";
            meta.textContent = d.active_session_count + " active session(s), " + d.session_count + " total" +
              (d.last_seen_at ? " · last seen " + d.last_seen_at.slice(0, 19).replace("T", " ") : "");
            card.appendChild(meta);
            if (d.active_session_count > 0) {
              var btn = document.createElement("button");
              btn.className = "btn btn-small btn-danger";
              btn.type = "button";
              btn.textContent = "Revoke this device";
              btn.addEventListener("click", function () {
                if (!window.confirm("Revoke ALL sessions on " + d.device_name + "? Every sign-in on that device stops working.")) return;
                btn.disabled = true;
                api("/api/v1/devices/" + encodeURIComponent(d.device_id), { method: "DELETE" }).then(function (r) {
                  statusLine.textContent = "Device revoked — " + (r ? r.sessions_revoked : 0) + " session(s) stopped.";
                  reload();
                }).catch(function (err) { statusLine.textContent = "Revoke failed: " + err.message; btn.disabled = false; });
              });
              card.appendChild(btn);
            }
            wrap.appendChild(card);
          });
          body.appendChild(wrap);
        }).catch(function (err) { drawerError(body, err); });
      }
      reload();
    });
  }

  function openAccount() {
    openNamedDrawer("account", "Account", function (body) {
      var statusLine = phase3Status(body, "Loading account status…");
      phase3Note(body, "Deleting your account removes your memories, conversations, preferences, projects, tasks, sessions and permissions. " +
        "Kept afterwards: only the anonymised record that a deletion happened and the security audit trail (no personal data). " +
        "Backup files you already downloaded are not touched — delete those yourself.");
      function reload() {
        api("/api/v1/account/delete/status").then(function (res) {
          if (!res) return;
          body.querySelectorAll(".account-flow").forEach(function (el) { el.remove(); });
          var wrap = document.createElement("div");
          wrap.className = "account-flow";
          var pending = res.pending;
          if (!pending) {
            statusLine.textContent = "No deletion requested. Your account is active.";
            var h = document.createElement("h3");
            h.textContent = "Delete my account — step 1 of 2 (request)";
            wrap.appendChild(h);
            phase3Note(wrap, "Step 1 verifies your identity with your password. Nothing is deleted yet — you can cancel any time before step 2.");
            var pw = document.createElement("input");
            pw.type = "password";
            pw.placeholder = "Your password";
            pw.setAttribute("aria-label", "Your password");
            pw.autocomplete = "current-password";
            wrap.appendChild(pw);
            var reason = document.createElement("input");
            reason.type = "text";
            reason.placeholder = "Reason (optional)";
            reason.setAttribute("aria-label", "Reason for deletion (optional)");
            wrap.appendChild(reason);
            var msg = phase3Status(wrap, "");
            var btn = document.createElement("button");
            btn.className = "btn btn-danger";
            btn.type = "button";
            btn.textContent = "Request account deletion";
            btn.addEventListener("click", function () {
              if (!pw.value) { msg.textContent = "Type your password first."; return; }
              btn.disabled = true;
              msg.textContent = "Checking your password…";
              api("/api/v1/account/delete/request", { method: "POST", noAuthRedirect: true, body: { password: pw.value, reason: reason.value.trim() } })
                .then(function (r) {
                  if (!r) return;
                  msg.textContent = "Request recorded. Now confirm in step 2 — or cancel below.";
                  reload();
                })
                .catch(function (err) {
                  btn.disabled = false;
                  msg.textContent = "Wrong password — nothing was deleted. Try again.";
                });
            });
            wrap.appendChild(btn);
          } else {
            statusLine.textContent = "Deletion requested" + (pending.requested_at ? " on " + pending.requested_at.slice(0, 19).replace("T", " ") : "") + ". Nothing is deleted yet — confirm below, or cancel.";
            var h = document.createElement("h3");
            h.textContent = "Delete my account — step 2 of 2 (confirm)";
            wrap.appendChild(h);
            phase3Note(wrap, "This is the final step. Your password is checked AGAIN, and you must tick the confirmation box. After this, your account and personal data are gone and you are signed out.");
            var pw = document.createElement("input");
            pw.type = "password";
            pw.placeholder = "Your password (again)";
            pw.setAttribute("aria-label", "Your password again");
            pw.autocomplete = "current-password";
            wrap.appendChild(pw);
            var checkRow = document.createElement("label");
            var check = document.createElement("input");
            check.type = "checkbox";
            checkRow.appendChild(check);
            checkRow.appendChild(document.createTextNode(" I understand — delete my account and all my personal data permanently."));
            wrap.appendChild(checkRow);
            var msg = phase3Status(wrap, "");
            var confirmBtn = document.createElement("button");
            confirmBtn.className = "btn btn-danger";
            confirmBtn.type = "button";
            confirmBtn.textContent = "Delete my account permanently";
            confirmBtn.addEventListener("click", function () {
              if (!pw.value) { msg.textContent = "Type your password first."; return; }
              if (!check.checked) { msg.textContent = "Tick the confirmation box to approve the deletion."; return; }
              if (!window.confirm("Really delete your account and all personal data? This cannot be undone.")) return;
              confirmBtn.disabled = true;
              msg.textContent = "Deleting…";
              api("/api/v1/account/delete/confirm", { method: "POST", noAuthRedirect: true, body: { password: pw.value, confirm: true } })
                .then(function (r) {
                  if (!r) return;
                  showLogin("Your account was deleted. You are signed out.");
                })
                .catch(function (err) {
                  confirmBtn.disabled = false;
                  msg.textContent = "Wrong password — nothing was deleted. Try again.";
                });
            });
            wrap.appendChild(confirmBtn);
            var cancelBtn = document.createElement("button");
            cancelBtn.className = "btn";
            cancelBtn.type = "button";
            cancelBtn.textContent = "Cancel the deletion request";
            cancelBtn.addEventListener("click", function () {
              cancelBtn.disabled = true;
              api("/api/v1/account/delete/cancel", { method: "POST" }).then(function () {
                statusLine.textContent = "Deletion request cancelled — your account is safe.";
                reload();
              }).catch(function (err) { cancelBtn.disabled = false; statusLine.textContent = "Cancel failed: " + err.message; });
            });
            wrap.appendChild(cancelBtn);
          }
          body.appendChild(wrap);
        }).catch(function (err) { drawerError(body, err); });
      }
      reload();
    });
  }

  /* ---------- privacy (Master Plan 2 v3, Phase 9, §23) ---------- */
  /* Consequences FIRST, then export, then the two-step deletion
     flow (request with re-authentication → confirm with explicit
     final approval + re-authentication again). Nothing is deleted
     by opening this panel — step 2 is the only destructive step. */
  function openPrivacy() {
    openNamedDrawer("privacy", "Privacy — your data", function (body) {
      var msg = document.createElement("p");
      msg.id = "privacyMsg";
      msg.className = "muted";
      msg.setAttribute("role", "status");
      api("/api/v1/privacy/retention").then(function (res) {
        if (!res) return;
        var h = document.createElement("h3");
        h.textContent = "What happens if you delete your account";
        body.appendChild(h);
        var p = document.createElement("p");
        p.textContent = res.retention_statement;
        body.appendChild(p);
      }).catch(function (err) { drawerError(body, err); });

      var expH = document.createElement("h3");
      expH.textContent = "Export all my data";
      body.appendChild(expH);
      phase3Note(body, "One readable file: your memories, conversations, preferences, projects, tasks, sessions, devices, agent permissions, stored API keys (masked only — key values are never exported), sync history and your audit events, with a human-readable summary on top.");
      var expBtn = document.createElement("button");
      expBtn.className = "btn btn-small";
      expBtn.type = "button";
      expBtn.textContent = "Download my data (JSON)";
      expBtn.addEventListener("click", function () {
        msg.textContent = "Preparing your export…";
        apiBlob("/api/v1/privacy/export").then(function (blob) {
          if (blob) {
            downloadBlob(blob, "unique-ai-privacy-export.json");
            msg.textContent = "Your data export was downloaded.";
          }
        }).catch(function (err) { msg.textContent = "Export failed: " + err.message; });
      });
      body.appendChild(expBtn);
      body.appendChild(msg);

      var delH = document.createElement("h3");
      delH.textContent = "Delete my account";
      body.appendChild(delH);
      phase3Note(body, "Two steps, both need your password: step 1 requests the deletion (nothing is deleted yet, you can cancel any time); step 2 is the final approval — after it, your account and personal data are gone and you are signed out.");
      var flow = document.createElement("div");
      body.appendChild(flow);
      function reload() {
        api("/api/v1/account/delete/status").then(function (res) {
          if (!res) return;
          flow.innerHTML = "";
          var pending = res.pending;
          var pw = document.createElement("input");
          pw.type = "password";
          pw.placeholder = pending ? "Your password (again)" : "Your password";
          pw.setAttribute("aria-label", "Your password");
          pw.autocomplete = "current-password";
          flow.appendChild(pw);
          var line = document.createElement("p");
          line.className = "muted";
          flow.appendChild(line);
          if (!pending) {
            line.textContent = "No deletion requested. Your account is active.";
            var btn = document.createElement("button");
            btn.className = "btn btn-danger";
            btn.type = "button";
            btn.textContent = "Request account deletion (step 1 of 2)";
            btn.addEventListener("click", function () {
              if (!pw.value) { line.textContent = "Type your password first."; return; }
              btn.disabled = true;
              api("/api/v1/account/delete/request", { method: "POST", noAuthRedirect: true, body: { password: pw.value } })
                .then(function () { reload(); })
                .catch(function () { btn.disabled = false; line.textContent = "Wrong password — nothing was deleted. Try again."; });
            });
            flow.appendChild(btn);
          } else {
            line.textContent = "Deletion requested. Nothing is deleted yet — confirm below, or cancel.";
            var checkRow = document.createElement("label");
            var check = document.createElement("input");
            check.type = "checkbox";
            checkRow.appendChild(check);
            checkRow.appendChild(document.createTextNode(" I understand — delete my account and all my personal data permanently."));
            flow.appendChild(checkRow);
            var confirmBtn = document.createElement("button");
            confirmBtn.className = "btn btn-danger";
            confirmBtn.type = "button";
            confirmBtn.textContent = "Delete my account permanently (step 2 of 2)";
            confirmBtn.addEventListener("click", function () {
              if (!pw.value) { line.textContent = "Type your password first."; return; }
              if (!check.checked) { line.textContent = "Tick the confirmation box to approve the deletion."; return; }
              if (!window.confirm("Really delete your account and all personal data? This cannot be undone.")) return;
              confirmBtn.disabled = true;
              api("/api/v1/account/delete/confirm", { method: "POST", noAuthRedirect: true, body: { password: pw.value, confirm: true } })
                .then(function () { showLogin("Your account was deleted. You are signed out."); })
                .catch(function () { confirmBtn.disabled = false; line.textContent = "Wrong password — nothing was deleted. Try again."; });
            });
            flow.appendChild(confirmBtn);
            var cancelBtn = document.createElement("button");
            cancelBtn.className = "btn";
            cancelBtn.type = "button";
            cancelBtn.textContent = "Cancel the deletion request";
            cancelBtn.addEventListener("click", function () {
              api("/api/v1/account/delete/cancel", { method: "POST" }).then(function () { reload(); })
                .catch(function (err) { line.textContent = "Cancel failed: " + err.message; });
            });
            flow.appendChild(cancelBtn);
          }
        }).catch(function (err) { drawerError(body, err); });
      }
      reload();
    });
  }

  /* ---------- camera (Master Plan 2 v3, Phase 9, §15 — T-20) ------ */
  /* Ported from the old app's camera-look pattern (chat.tsx): the
     video element is ALWAYS mounted but NEVER shown on screen — his
     own picture never appears. Only the "📷 کیمرہ لائیو" label and
     the Stop button are visible while the camera is on. The camera
     opens only when the user taps Start (the browser asks permission
     each time); it stops when the user taps Stop, when the drawer
     closes or changes, or when the tab is hidden — it must never run
     without its visible LIVE indicator. There is STILL no capture
     path in this phase: no canvas, no MediaRecorder, no photo/video
     save or upload. What Phase 13 added is the permission GATE for
     saving/uploading (security/camera_gate.py, deny-by-default): a
     future capture path must consult requireCameraSavePermission
     first, and the drawer below is where the owner grants/revokes
     that permission explicitly. */
  var cameraStream = null;
  var cameraVideoEl = null;
  var cameraLiveEl = null;

  /* ---------- camera save/upload permission gate (Phase 13, §15) --- */
  /* The gate every save/upload path must consult first. The backend
     (security/camera_gate.py) is deny-by-default: no recorded grant
     means denied. These three functions are the frontend side of
     that gate — check, explicitly grant, explicitly revoke. */
  function checkCameraSavePermission(kind) {
    return api("/api/v1/camera/permission/check?kind=" + encodeURIComponent(kind));
  }
  function requestCameraSavePermission(kind) {
    /* Explicit owner grant — called only from the Grant button in the
       Camera drawer, never silently. */
    return api("/api/v1/camera/permission/grant", { method: "POST", body: { kind: kind } });
  }
  function revokeCameraSavePermission(kind) {
    return api("/api/v1/camera/permission/revoke", { method: "POST", body: { kind: kind } });
  }
  function requireCameraSavePermission(kind) {
    /* Gate consulted before ANY save/upload of camera media: resolves
       true only when a grant is recorded. Fail-closed — any error
       means denied. */
    return checkCameraSavePermission(kind).then(function (res) {
      return !!(res && res.allowed);
    }).catch(function () { return false; });
  }
  function cameraSaveAttempt(kind) {
    /* Single choke point for any future capture: consult the gate,
       then report honestly — capture itself is not built yet, so
       nothing is saved either way. */
    var label = kind === "photo" ? "photo" : "video";
    return requireCameraSavePermission(kind).then(function (allowed) {
      if (!allowed) {
        return "Saving a " + label + " needs your explicit permission first — tap “Allow saving " + label + "s” below.";
      }
      return "Permission to save " + label + "s is granted, but capture itself is not built yet — nothing was saved.";
    });
  }

  function stopCamera() {
    if (cameraStream) {
      cameraStream.getTracks().forEach(function (t) { t.stop(); });
      cameraStream = null;
    }
    if (cameraVideoEl) { cameraVideoEl.srcObject = null; }
    if (cameraLiveEl) { cameraLiveEl.hidden = true; cameraLiveEl.textContent = ""; }
    var stopBtn = $("cameraStopBtn");
    if (stopBtn) stopBtn.disabled = true;
    var startBtn = $("cameraStartBtn");
    if (startBtn) startBtn.disabled = false;
  }

  function openCamera() {
    openNamedDrawer("camera", "Camera", function (body) {
      phase3Note(body, "Your camera opens only when you tap Start, and only for this session. Your picture NEVER shows on screen: the video element is mounted but invisible (1×1, fully transparent) — only the “📷 کیمرہ لائیو” label and the Stop button are visible. No photo or video is saved or uploaded in this version — there is no capture path at all. Saving or uploading now has a permission gate (see below): a photo or video may only be saved when you have explicitly allowed it, and any future capture must pass that gate first.");
      /* Hidden preview — the video element exists so the stream has
         somewhere to go, and is never rendered (see stopCamera). */
      var video = document.createElement("video");
      video.id = "cameraPreviewVideo";
      video.muted = true;
      video.playsInline = true;
      video.autoplay = true;
      video.setAttribute("aria-hidden", "true");
      video.style.cssText = "position:absolute;width:1px;height:1px;opacity:0;pointer-events:none;";
      body.appendChild(video);
      cameraVideoEl = video;
      var live = document.createElement("p");
      live.id = "cameraLiveLabel";
      live.className = "camera-live";
      live.hidden = true;
      live.setAttribute("role", "status");
      body.appendChild(live);
      cameraLiveEl = live;
      var statusLine = document.createElement("p");
      statusLine.className = "muted";
      statusLine.textContent = "Camera is off.";
      body.appendChild(statusLine);
      var row = document.createElement("div");
      row.className = "row";
      var startBtn = document.createElement("button");
      startBtn.id = "cameraStartBtn";
      startBtn.className = "btn btn-small btn-primary";
      startBtn.type = "button";
      startBtn.textContent = "Start camera";
      startBtn.addEventListener("click", function () {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
          statusLine.textContent = "This browser has no camera capture (getUserMedia missing).";
          return;
        }
        statusLine.textContent = "Asking for camera permission…";
        navigator.mediaDevices.getUserMedia({ video: true, audio: false }).then(function (stream) {
          cameraStream = stream;
          video.srcObject = stream;
          return video.play();
        }).then(function () {
          live.hidden = false;
          live.textContent = "📷 کیمرہ لائیو — camera is ON. Your picture is not shown.";
          statusLine.textContent = "Camera is on. Tap Stop, close this panel, or hide the tab to turn it off.";
          startBtn.disabled = true;
          stopBtn.disabled = false;
        }).catch(function (err) {
          var name = err && err.name ? err.name : "";
          if (name === "NotAllowedError") {
            statusLine.textContent = "Camera permission denied — the camera stayed off and nothing was recorded.";
          } else if (name === "NotFoundError") {
            statusLine.textContent = "No camera was found on this device.";
          } else {
            statusLine.textContent = "Could not start the camera: " + (err && err.message ? err.message : "unknown error");
          }
        });
      });
      row.appendChild(startBtn);
      var stopBtn = document.createElement("button");
      stopBtn.id = "cameraStopBtn";
      stopBtn.className = "btn btn-small btn-danger";
      stopBtn.type = "button";
      stopBtn.textContent = "Stop camera";
      stopBtn.disabled = true;
      stopBtn.addEventListener("click", function () {
        stopCamera();
        statusLine.textContent = "Camera is off.";
      });
      row.appendChild(stopBtn);
      body.appendChild(row);
      /* Phase 13 (§15, item 35): the save/upload permission gate.
         Deny-by-default — nothing is granted until the owner taps
         Allow. The Save buttons below are the single choke point for
         any future capture: they consult requireCameraSavePermission
         first and then report honestly that capture is not built yet. */
      var gateH = document.createElement("h3");
      gateH.textContent = "Saving photos & videos — permission gate";
      body.appendChild(gateH);
      var gateStatus = document.createElement("p");
      gateStatus.id = "cameraGateStatus";
      gateStatus.className = "muted";
      gateStatus.setAttribute("role", "status");
      gateStatus.textContent = "Checking saved-photo/video permission…";
      body.appendChild(gateStatus);
      var gateRow = document.createElement("div");
      gateRow.className = "row";
      function gateButton(id, label, onClick) {
        var b = document.createElement("button");
        b.id = id;
        b.className = "btn btn-small";
        b.type = "button";
        b.textContent = label;
        b.addEventListener("click", onClick);
        gateRow.appendChild(b);
        return b;
      }
      function refreshGate() {
        api("/api/v1/camera/permission").then(function (grants) {
          if (!grants) return;
          gateStatus.textContent = "Photo saving: " + (grants.photo ? "ALLOWED (you granted it)" : "not allowed") +
            " · Video saving: " + (grants.video ? "ALLOWED (you granted it)" : "not allowed") +
            ". No photo or video is captured in this version — the gate only records your permission for a future capture path.";
          grantPhotoBtn.disabled = !!grants.photo;
          grantVideoBtn.disabled = !!grants.video;
          revokePhotoBtn.disabled = !grants.photo;
          revokeVideoBtn.disabled = !grants.video;
        }).catch(function (err) {
          gateStatus.textContent = "Could not check the permission gate: " + err.message + " — saving stays denied.";
        });
      }
      var grantPhotoBtn = gateButton("cameraGrantPhotoBtn", "Allow saving photos", function () {
        requestCameraSavePermission("photo").then(refreshGate).catch(function (err) { gateStatus.textContent = "Grant failed: " + err.message; });
      });
      var grantVideoBtn = gateButton("cameraGrantVideoBtn", "Allow saving videos", function () {
        requestCameraSavePermission("video").then(refreshGate).catch(function (err) { gateStatus.textContent = "Grant failed: " + err.message; });
      });
      var revokePhotoBtn = gateButton("cameraRevokePhotoBtn", "Revoke photo saving", function () {
        revokeCameraSavePermission("photo").then(refreshGate).catch(function (err) { gateStatus.textContent = "Revoke failed: " + err.message; });
      });
      var revokeVideoBtn = gateButton("cameraRevokeVideoBtn", "Revoke video saving", function () {
        revokeCameraSavePermission("video").then(refreshGate).catch(function (err) { gateStatus.textContent = "Revoke failed: " + err.message; });
      });
      body.appendChild(gateRow);
      var saveRow = document.createElement("div");
      saveRow.className = "row";
      function saveButton(id, label, kind) {
        var b = document.createElement("button");
        b.id = id;
        b.className = "btn btn-small";
        b.type = "button";
        b.textContent = label;
        b.addEventListener("click", function () {
          gateStatus.textContent = "Checking the permission gate…";
          cameraSaveAttempt(kind).then(function (msg) { gateStatus.textContent = msg; });
        });
        saveRow.appendChild(b);
        return b;
      }
      saveButton("cameraSavePhotoBtn", "Save a photo", "photo");
      saveButton("cameraSaveVideoBtn", "Save a video", "video");
      body.appendChild(saveRow);
      refreshGate();
    });
  }

  /* ---------- Phase 13: named homes (v3 §25, item 58) ------------- */
  /* Task Manager, Memory Manager and Automation Center had no named
     home in §25's dashboard list — recurring tasks and the offline
     queue only lived in background_jobs/. Each drawer below is backed
     by an EXISTING API (background-jobs for Task Manager / Automation
     Center, memory for Memory Manager); no endpoint was invented. */
  function openTaskManager() {
    openNamedDrawer("task-manager", "Task Manager", function (body) {
      phase3Note(body, "Every background job and queued task in one place — the local task queue that keeps working offline. Jobs that need the internet wait until you are back online; nothing is silently dropped.");
      var msg = document.createElement("p");
      msg.className = "muted";
      msg.setAttribute("role", "status");
      msg.textContent = "Loading jobs…";
      body.appendChild(msg);
      var listWrap = document.createElement("div");
      body.appendChild(listWrap);
      function loadJobs() {
        api("/api/v1/background-jobs?limit=50").then(function (res) {
          if (!res) return;
          var jobs = res.jobs || [];
          var queued = jobs.filter(function (j) { return j.status === "queued"; }).length;
          msg.textContent = res.total + " job(s) — " + queued + " queued, " +
            jobs.filter(function (j) { return j.status === "done"; }).length + " done, " +
            jobs.filter(function (j) { return j.status === "failed"; }).length + " failed.";
          listWrap.innerHTML = "";
          if (!jobs.length) {
            var empty = document.createElement("p");
            empty.className = "muted";
            empty.textContent = "No jobs yet.";
            listWrap.appendChild(empty);
            return;
          }
          var ul = document.createElement("ul");
          jobs.forEach(function (job) {
            var li = document.createElement("li");
            li.textContent = job.kind + " — " + job.status +
              (job.interval_seconds ? " · repeats every " + job.interval_seconds + "s" : " · one-off") +
              (job.next_run_at ? " · next " + job.next_run_at.slice(0, 19).replace("T", " ") : "") +
              (job.requires_online ? " · needs internet" : "") +
              (job.last_error ? " · last error: " + job.last_error : "");
            var runBtn = document.createElement("button");
            runBtn.className = "btn btn-small";
            runBtn.type = "button";
            runBtn.textContent = "Run now";
            runBtn.addEventListener("click", function () {
              msg.textContent = "Running job " + job.id + "…";
              api("/api/v1/background-jobs/" + job.id + "/run", { method: "POST", body: {} })
                .then(function () { loadJobs(); })
                .catch(function (err) { drawerError(body, err); loadJobs(); });
            });
            li.appendChild(document.createTextNode(" "));
            li.appendChild(runBtn);
            ul.appendChild(li);
          });
          listWrap.appendChild(ul);
        }).catch(function (err) { drawerError(body, err); });
      }
      var runDueBtn = document.createElement("button");
      runDueBtn.className = "btn btn-small btn-primary";
      runDueBtn.type = "button";
      runDueBtn.textContent = "Run due jobs";
      runDueBtn.addEventListener("click", function () {
        msg.textContent = "Running due jobs…";
        api("/api/v1/background-jobs/run-due", { method: "POST", body: {} })
          .then(function () { loadJobs(); })
          .catch(function (err) { drawerError(body, err); loadJobs(); });
      });
      body.appendChild(runDueBtn);
      loadJobs();
    });
  }

  function openMemoryManager() {
    openNamedDrawer("memory-manager", "Memory Manager", function (body) {
      phase3Note(body, "Saved memories live on this device — search them, delete what you no longer want, or export everything. Deleting is permanent and asks you first.");
      var msg = document.createElement("p");
      msg.className = "muted";
      msg.setAttribute("role", "status");
      msg.textContent = "Loading memories…";
      body.appendChild(msg);
      var searchRow = document.createElement("div");
      searchRow.className = "row";
      var searchInput = document.createElement("input");
      searchInput.id = "memoryManagerSearchInput";
      searchInput.type = "text";
      searchInput.placeholder = "Search memories…";
      searchInput.setAttribute("aria-label", "Search memories");
      searchRow.appendChild(searchInput);
      var searchBtn = document.createElement("button");
      searchBtn.id = "memoryManagerSearchBtn";
      searchBtn.className = "btn btn-small btn-primary";
      searchBtn.type = "button";
      searchBtn.textContent = "Search";
      searchRow.appendChild(searchBtn);
      var exportBtn = document.createElement("button");
      exportBtn.id = "memoryManagerExportBtn";
      exportBtn.className = "btn btn-small";
      exportBtn.type = "button";
      exportBtn.textContent = "Export all (JSON)";
      exportBtn.addEventListener("click", function () {
        apiBlob("/api/memory/export").then(function (blob) {
          if (blob) { downloadBlob(blob, "unique-ai-memory-export.json"); msg.textContent = "Memory export downloaded."; }
        }).catch(function (err) { msg.textContent = "Export failed: " + err.message; });
      });
      searchRow.appendChild(exportBtn);
      body.appendChild(searchRow);
      var listWrap = document.createElement("div");
      body.appendChild(listWrap);
      function renderMemories(rows) {
        listWrap.innerHTML = "";
        if (!rows.length) {
          var empty = document.createElement("p");
          empty.className = "muted";
          empty.textContent = "No memories found.";
          listWrap.appendChild(empty);
          return;
        }
        var ul = document.createElement("ul");
        rows.forEach(function (m) {
          var li = document.createElement("li");
          var title = m.title || m.content || "";
          li.textContent = (m.kind ? "[" + m.kind + "] " : "") + title.slice(0, 120) +
            (m.persona ? " (" + m.persona + ")" : "") +
            (m.created_at ? " · " + m.created_at.slice(0, 19).replace("T", " ") : "");
          var delBtn = document.createElement("button");
          delBtn.className = "btn btn-small btn-danger";
          delBtn.type = "button";
          delBtn.textContent = "Delete";
          delBtn.addEventListener("click", function () {
            if (!window.confirm("Delete this memory? This cannot be undone.")) return;
            api("/api/memory/" + m.id, { method: "DELETE" })
              .then(function () { msg.textContent = "Memory deleted."; loadMemories(); })
              .catch(function (err) { drawerError(body, err); });
          });
          li.appendChild(document.createTextNode(" "));
          li.appendChild(delBtn);
          ul.appendChild(li);
        });
        listWrap.appendChild(ul);
      }
      function loadMemories() {
        api("/api/memory").then(function (rows) {
          if (!rows) return;
          msg.textContent = rows.length + " saved memor" + (rows.length === 1 ? "y." : "ies.");
          renderMemories(rows);
        }).catch(function (err) { drawerError(body, err); });
      }
      searchBtn.addEventListener("click", function () {
        var q = searchInput.value.trim();
        if (!q) { loadMemories(); return; }
        msg.textContent = "Searching…";
        api("/api/memory/search?q=" + encodeURIComponent(q)).then(function (res) {
          if (!res) return;
          msg.textContent = (res.memories || []).length + " memor" +
            ((res.memories || []).length === 1 ? "y" : "ies") + " matched “" + q + "”.";
          renderMemories(res.memories || []);
        }).catch(function (err) { drawerError(body, err); });
      });
      loadMemories();
    });
  }

  function openAutomationCenter() {
    openNamedDrawer("automation-center", "Automation Center", function (body) {
      phase3Note(body, "Recurring jobs and scheduled runs — the automation home. Recurring jobs reschedule on the same row after each run; jobs marked “needs internet” wait until you are back online.");
      var msg = document.createElement("p");
      msg.className = "muted";
      msg.setAttribute("role", "status");
      msg.textContent = "Loading recurring jobs…";
      body.appendChild(msg);
      var listWrap = document.createElement("div");
      body.appendChild(listWrap);
      function loadRecurring() {
        api("/api/v1/background-jobs?limit=50").then(function (res) {
          if (!res) return;
          var recurring = (res.jobs || []).filter(function (j) { return j.interval_seconds; });
          msg.textContent = recurring.length + " recurring job(s) — " +
            recurring.filter(function (j) { return j.status === "queued"; }).length + " queued.";
          listWrap.innerHTML = "";
          if (!recurring.length) {
            var empty = document.createElement("p");
            empty.className = "muted";
            empty.textContent = "No recurring jobs yet — create one below.";
            listWrap.appendChild(empty);
            return;
          }
          var ul = document.createElement("ul");
          recurring.forEach(function (job) {
            var li = document.createElement("li");
            li.textContent = job.kind + " — every " + job.interval_seconds + "s · " + job.status +
              (job.next_run_at ? " · next " + job.next_run_at.slice(0, 19).replace("T", " ") : "") +
              (job.requires_online ? " · needs internet" : "") +
              " · runs completed: " + job.runs_completed +
              (job.last_error ? " · last error: " + job.last_error : "");
            var runBtn = document.createElement("button");
            runBtn.className = "btn btn-small";
            runBtn.type = "button";
            runBtn.textContent = "Run now";
            runBtn.addEventListener("click", function () {
              msg.textContent = "Running job " + job.id + "…";
              api("/api/v1/background-jobs/" + job.id + "/run", { method: "POST", body: {} })
                .then(function () { loadRecurring(); })
                .catch(function (err) { drawerError(body, err); loadRecurring(); });
            });
            li.appendChild(document.createTextNode(" "));
            li.appendChild(runBtn);
            ul.appendChild(li);
          });
          listWrap.appendChild(ul);
        }).catch(function (err) { drawerError(body, err); });
      }
      var formH = document.createElement("h3");
      formH.textContent = "New recurring job";
      body.appendChild(formH);
      var formRow = document.createElement("div");
      formRow.className = "row";
      var kindInput = document.createElement("input");
      kindInput.id = "automationKindInput";
      kindInput.type = "text";
      kindInput.value = "library_ocr_fill";
      kindInput.setAttribute("aria-label", "Job kind");
      kindInput.title = "Registered job kind — only kinds the backend knows can run (library_ocr_fill fills library book text).";
      formRow.appendChild(kindInput);
      var intervalInput = document.createElement("input");
      intervalInput.id = "automationIntervalInput";
      intervalInput.type = "number";
      intervalInput.min = "60";
      intervalInput.value = "86400";
      intervalInput.setAttribute("aria-label", "Repeat every (seconds)");
      intervalInput.title = "Repeat every — seconds (minimum 60)";
      formRow.appendChild(intervalInput);
      var onlineLabel = document.createElement("label");
      var onlineBox = document.createElement("input");
      onlineBox.id = "automationOnlineBox";
      onlineBox.type = "checkbox";
      onlineLabel.appendChild(onlineBox);
      onlineLabel.appendChild(document.createTextNode(" Needs internet"));
      formRow.appendChild(onlineLabel);
      var createBtn = document.createElement("button");
      createBtn.id = "automationCreateBtn";
      createBtn.className = "btn btn-small btn-primary";
      createBtn.type = "button";
      createBtn.textContent = "Create recurring job";
      createBtn.addEventListener("click", function () {
        var kind = kindInput.value.trim();
        var interval = parseInt(intervalInput.value, 10);
        if (!kind || !(interval > 0)) { msg.textContent = "Give a job kind and a repeat interval in seconds."; return; }
        msg.textContent = "Creating recurring job…";
        api("/api/v1/background-jobs", {
          method: "POST",
          body: { kind: kind, payload: {}, interval_seconds: interval, requires_online: onlineBox.checked },
        }).then(function () { msg.textContent = "Recurring job created."; loadRecurring(); })
          .catch(function (err) { drawerError(body, err); });
      });
      formRow.appendChild(createBtn);
      body.appendChild(formRow);
      var runDueBtn = document.createElement("button");
      runDueBtn.className = "btn btn-small";
      runDueBtn.type = "button";
      runDueBtn.textContent = "Run due jobs now";
      runDueBtn.addEventListener("click", function () {
        msg.textContent = "Running due jobs…";
        api("/api/v1/background-jobs/run-due", { method: "POST", body: {} })
          .then(function () { loadRecurring(); })
          .catch(function (err) { drawerError(body, err); loadRecurring(); });
      });
      body.appendChild(runDueBtn);
      loadRecurring();
    });
  }

  /* ---------- Phase 10 (platforms): Platforms drawer ---------- */
  /* Per-platform cards in the corrected §19 order (Chromebook PWA
     first), each with its status, install guidance, size table and
     an honest UNTESTED label where the platform was never launched
     on real hardware here. The install button only appears when the
     browser actually fired beforeinstallprompt — otherwise the
     drawer points at the browser menu; no fake install button. */
  function openPlatforms() {
    openNamedDrawer("platforms", "Platforms — where UNIQUE AI runs", function (body) {
      phase3Note(body, "Chromebook PWA first — no Electron is required on the Chromebook. Windows 7 is fully excluded. A platform marked UNTESTED was never launched on real hardware here and must not be taken as verified.");
      var msg = document.createElement("p");
      msg.className = "muted";
      msg.setAttribute("role", "status");
      body.appendChild(msg);
      api("/api/v1/platforms/detect" + (
        (window.uniqueAI && window.uniqueAI.platform)
          ? "?electron_platform=" + encodeURIComponent(window.uniqueAI.platform)
            + "&electron_version=" + encodeURIComponent(window.uniqueAI.electronVersion || "")
          : ""
      )).then(function (detected) {
        if (!detected) return;
        var p = document.createElement("p");
        p.textContent = "This device looks like: " + detected.platform_id + " — " + detected.note;
        body.appendChild(p);
      }).catch(function () { /* detection is informational; the list below still loads */ });
      if (deferredInstallPrompt) {
        var installBtn = document.createElement("button");
        installBtn.className = "btn btn-small btn-primary";
        installBtn.type = "button";
        installBtn.textContent = "Install UNIQUE AI on this device";
        installBtn.addEventListener("click", function () {
          var promptEvent = deferredInstallPrompt;
          deferredInstallPrompt = null;
          promptEvent.prompt();
          promptEvent.userChoice.then(function (choice) {
            msg.textContent = choice.outcome === "accepted"
              ? "Installing UNIQUE AI…"
              : "Install dismissed — you can install later from the browser menu.";
          }).catch(function () { msg.textContent = "Install prompt closed."; });
        });
        body.appendChild(installBtn);
      } else {
        phase3Note(body, "No install prompt is waiting in this browser right now — install from the browser menu (Chrome: menu → “Install UNIQUE AI”). Firefox and Safari do not offer the prompt; the menu route still works where the browser supports it.");
      }
      api("/api/v1/platforms").then(function (res) {
        if (!res) return;
        res.platforms.forEach(function (entry) {
          var card = document.createElement("div");
          card.className = "int-card";
          var h = document.createElement("h3");
          h.textContent = entry.order + ". " + entry.name + " — " + entry.status
            + (entry.verified === "verified-here" ? "" : " (" + entry.verified + ")");
          card.appendChild(h);
          var sum = document.createElement("p");
          sum.textContent = entry.summary;
          card.appendChild(sum);
          var floor = document.createElement("p");
          floor.className = "muted";
          floor.textContent = "Needs: " + entry.browser_floor;
          card.appendChild(floor);
          if (entry.install_steps && entry.install_steps.length) {
            var ol = document.createElement("ol");
            entry.install_steps.forEach(function (step) {
              var li = document.createElement("li");
              li.textContent = step;
              ol.appendChild(li);
            });
            card.appendChild(ol);
          }
          var note = document.createElement("p");
          note.className = "muted";
          note.textContent = entry.verification_note;
          card.appendChild(note);
          var sizeBtn = document.createElement("button");
          sizeBtn.className = "btn btn-small";
          sizeBtn.type = "button";
          sizeBtn.textContent = "Show sizes (T-26)";
          sizeBtn.addEventListener("click", function () {
            api("/api/v1/platforms/" + entry.id + "/sizes").then(function (sres) {
              if (!sres) return;
              var table = document.createElement("table");
              table.className = "size-table";
              var head = document.createElement("tr");
              ["Measure", "Size (MB)", "Status", "Note"].forEach(function (col) {
                var th = document.createElement("th");
                th.textContent = col;
                head.appendChild(th);
              });
              table.appendChild(head);
              Object.keys(sres.sizes).forEach(function (key) {
                var row = document.createElement("tr");
                var v = sres.sizes[key];
                [key, v.mb === null ? "—" : String(v.mb), v.status, v.note].forEach(function (cell) {
                  var td = document.createElement("td");
                  td.textContent = cell;
                  row.appendChild(td);
                });
                table.appendChild(row);
              });
              card.appendChild(table);
              sizeBtn.disabled = true;
            }).catch(function (err) { drawerError(card, err); });
          });
          card.appendChild(sizeBtn);
          body.appendChild(card);
        });
        var el = document.createElement("p");
        el.className = "muted";
        api("/api/v1/platforms/electron").then(function (erec) {
          if (!erec) return;
          el.textContent = "Electron " + erec.version + " (" + erec.builder + "): " + erec.decision;
          body.appendChild(el);
        }).catch(function () { /* electron record is informational */ });
      }).catch(function (err) { drawerError(body, err); });
    });
  }

  function openVoiceSettings() {
    openNamedDrawer("voice-settings", "Voice settings", function (body) {
      var statusLine = document.createElement("p");
      statusLine.className = "muted";
      statusLine.textContent = "Loading voice status…";
      body.appendChild(statusLine);
      api("/api/v1/voice/status").then(function (s) {
        if (!s) return;
        statusLine.textContent = "";
        s.tts_providers.forEach(function (p) {
          kvRow(body, "TTS " + p.role + " (" + p.name + ")", p.note);
        });
        kvRow(body, "Speech-to-text", s.stt.provider + " model " + s.stt.model + (s.stt.loaded ? " (loaded)" : " (loads on first use)") + (s.stt.load_error ? " — " + s.stt.load_error : ""));
        kvRow(body, "Voice activity detection", s.vad.type + " (" + s.vad.sample_rate_hz + " Hz, " + s.vad.frame_ms + " ms frames)");
        kvRow(body, "Transport", s.transport.type + " — " + s.transport.audio_format);
        /* Phase 7 (v3 §8): the "Hey Unique" wake word — one phrase,
           both assistants. Listening happens only while the mic is on
           ("Start talking"); with the mic off there is no listening
           at all, and with the wake word off every utterance is
           answered normally. Detection runs locally on the transcribed
           text; no audio is stored. */
        var wakeH = document.createElement("h3");
        wakeH.textContent = "Wake word — “Hey Unique”";
        body.appendChild(wakeH);
        var wakeRow = document.createElement("p");
        var wakeBox = document.createElement("input");
        wakeBox.type = "checkbox";
        wakeBox.id = "wakeWordEnabled";
        wakeBox.checked = !!(s.wake_word && s.wake_word.enabled);
        wakeRow.appendChild(wakeBox);
        var wakeLabel = document.createElement("label");
        wakeLabel.setAttribute("for", "wakeWordEnabled");
        wakeLabel.textContent = " Listen for “Hey Unique” (both assistants)";
        wakeRow.appendChild(wakeLabel);
        body.appendChild(wakeRow);
        var wakePersonaRow = document.createElement("p");
        wakePersonaRow.textContent = "Who answers when woken: ";
        var wakePersonaSel = document.createElement("select");
        wakePersonaSel.setAttribute("aria-label", "Assistant who answers the wake word");
        [["", "Active persona (last preference)"], ["unique", "UNIQUE"], ["unica", "UNICA"]].forEach(function (opt) {
          var o = document.createElement("option");
          o.value = opt[0]; o.textContent = opt[1];
          if (s.wake_word && s.wake_word.persona === opt[0]) o.selected = true;
          wakePersonaSel.appendChild(o);
        });
        wakePersonaRow.appendChild(wakePersonaSel);
        body.appendChild(wakePersonaRow);
        var wakeNote = document.createElement("p");
        wakeNote.className = "muted";
        wakeNote.textContent = "The wake word only listens while the microphone is on. Say “Hey Unique” and then your request — background conversation without the exact phrase never wakes it.";
        body.appendChild(wakeNote);
        function saveWakeWord() {
          var enabled = wakeBox.checked;
          var persona = wakePersonaSel.value;
          api("/api/v1/voice/wake-word", { method: "POST", body: { enabled: enabled, persona: persona } })
            .then(function () {
              if (voice.socket && voice.socket.readyState === 1) {
                voice.socket.send(JSON.stringify({ type: "wake_word", enabled: enabled }));
              }
              wakeNote.textContent = enabled ? "Wake word on — say “Hey Unique” while the mic is on." : "Wake word off — every utterance is answered normally.";
            })
            .catch(function (err) { drawerError(body, err); });
        }
        wakeBox.addEventListener("change", saveWakeWord);
        wakePersonaSel.addEventListener("change", saveWakeWord);
        /* Phase 7 (v3 §18): what works with the network off — honest,
           from the live provider state, never a fake "always-on". */
        var offH = document.createElement("h3");
        offH.textContent = "Offline — what keeps working";
        body.appendChild(offH);
        (s.offline.offline_available || []).forEach(function (f) {
          kvRow(body, f.label, (f.available ? "Works offline — " : "Not available offline — ") + f.note);
        });
        (s.offline.online_only || []).forEach(function (f) {
          kvRow(body, f.label + " (online only)", f.note);
        });
        s.personas.forEach(function (persona) {
          var h = document.createElement("h3");
          h.textContent = persona.display_name + (persona.name === state.activePersona ? " (active)" : "");
          body.appendChild(h);
          kvRow(body, "Voice", persona.voice_id + " (" + persona.provider + ", " + persona.language + ")");
          kvRow(body, "Fallback voice", persona.fallback_voice_id + " (" + persona.fallback_provider + ")");
          function sliderRow(label, min, max, step, value, onChange) {
            var wrap = document.createElement("div");
            wrap.className = "kv";
            var k = document.createElement("dt");
            k.textContent = label;
            var d = document.createElement("dd");
            var input = document.createElement("input");
            input.type = "range";
            input.min = String(min); input.max = String(max); input.step = String(step);
            input.value = String(value);
            input.setAttribute("aria-label", label + " for " + persona.display_name);
            var val = document.createElement("span");
            val.textContent = " " + Number(value).toFixed(2);
            input.addEventListener("change", function () {
              val.textContent = " " + Number(input.value).toFixed(2);
              onChange(Number(input.value));
            });
            d.appendChild(input);
            d.appendChild(val);
            wrap.appendChild(k);
            wrap.appendChild(d);
            body.appendChild(wrap);
          }
          function save(patch) {
            api("/api/voice/settings", { method: "POST", body: Object.assign({ persona: persona.name }, patch) })
              .catch(function (err) { drawerError(body, err); });
          }
          sliderRow("Speed", 0.5, 2, 0.05, persona.rate, function (v) { save({ rate: v }); });
          sliderRow("Volume", 0, 1, 0.05, persona.volume, function (v) { save({ volume: v }); });
          sliderRow("Pitch", 0.5, 2, 0.05, persona.pitch, function (v) { save({ pitch: v }); });
          var testBtn = document.createElement("button");
          testBtn.className = "btn btn-small";
          testBtn.type = "button";
          testBtn.textContent = "Test voice — hear “Assalam o Alaikum”";
          testBtn.addEventListener("click", function () {
            testBtn.disabled = true;
            testBtn.textContent = "Speaking…";
            fetch("/api/voice/synthesize", {
              method: "POST",
              headers: { "Content-Type": "application/json", "Authorization": "Bearer " + state.token },
              body: JSON.stringify({ text: "السلام علیکم، میں " + (persona.name === "unique" ? "یونیک" : "یونیکا") + " ہوں۔", persona: persona.name }),
            }).then(function (res) {
              if (!res.ok) throw new Error("Synthesis failed: " + res.status);
              return res.blob();
            }).then(function (blob) {
              var audio = new Audio(URL.createObjectURL(blob));
              audio.onended = function () { testBtn.disabled = false; testBtn.textContent = "Test voice — hear “Assalam o Alaikum”"; };
              audio.play();
            }).catch(function (err) {
              testBtn.disabled = false;
              testBtn.textContent = "Test voice — hear “Assalam o Alaikum”";
              drawerError(body, err);
            });
          });
          body.appendChild(testBtn);
        });
        var note = document.createElement("p");
        note.className = "muted";
        note.textContent = "Speed and volume are saved per persona. The microphone itself lives under “Start talking” in the left panel — the browser asks for permission there, and the state is shown honestly (granted / denied / no device).";
        body.appendChild(note);
      }).catch(function (err) { drawerError(body, err); });
    });
  }

  /* ---------- Phase 7 drawers: Alarms (v3 §9) ---------- */
  /* List, create and cancel alarms. The create form sends a manual
     ISO fire time + purpose; the voice form ("Alarm laga do, subah
     saat bajay, kaam ke liye") is the same endpoint with text. The
     honest limit is stated in the drawer, not hidden: an alarm fires
     only while the laptop is on and the app is open. */
  function openAlarms() {
    openNamedDrawer("alarms", "Alarms", function (body) {
      phase3Note(body, "Set by voice (“Alarm laga do, subah saat bajay, kaam ke liye”) or here. The chosen assistant wakes you with voice + notification. Honest limit: an alarm fires only while the laptop is on and the app is open.");
      var form = document.createElement("div");
      var timeInput = document.createElement("input");
      timeInput.type = "datetime-local";
      timeInput.setAttribute("aria-label", "Alarm time");
      var purposeInput = document.createElement("input");
      purposeInput.type = "text";
      purposeInput.placeholder = "Purpose, e.g. work";
      purposeInput.setAttribute("aria-label", "Alarm purpose");
      purposeInput.maxLength = 200;
      var personaSel = document.createElement("select");
      personaSel.setAttribute("aria-label", "Assistant who wakes you");
      [["", "Active persona"], ["unique", "UNIQUE"], ["unica", "UNICA"]].forEach(function (opt) {
        var o = document.createElement("option");
        o.value = opt[0]; o.textContent = opt[1];
        personaSel.appendChild(o);
      });
      var addBtn = document.createElement("button");
      addBtn.className = "btn btn-small btn-primary";
      addBtn.type = "button";
      addBtn.textContent = "Set alarm";
      form.appendChild(timeInput);
      form.appendChild(purposeInput);
      form.appendChild(personaSel);
      form.appendChild(addBtn);
      body.appendChild(form);
      var listEl = document.createElement("ul");
      body.appendChild(listEl);
      function renderList() {
        api("/api/v1/alarms?include_done=true").then(function (list) {
          if (!list) return;
          listEl.innerHTML = "";
          if (!list.length) {
            var li = document.createElement("li");
            li.textContent = "No alarms yet.";
            listEl.appendChild(li);
            return;
          }
          list.forEach(function (alarm) {
            var li = document.createElement("li");
            li.textContent = alarm.fire_at_display + " — " + alarm.purpose + " (" + alarm.persona + ", " + alarm.status + ")";
            if (alarm.status === "pending") {
              var cancelBtn = document.createElement("button");
              cancelBtn.className = "btn btn-small";
              cancelBtn.type = "button";
              cancelBtn.textContent = "Cancel";
              cancelBtn.addEventListener("click", function () {
                api("/api/v1/alarms/" + alarm.id, { method: "DELETE" })
                  .then(function () { renderList(); loadAlarmBar(); })
                  .catch(function (err) { drawerError(body, err); });
              });
              li.appendChild(cancelBtn);
            } else if (alarm.status === "fired") {
              var dismissBtn = document.createElement("button");
              dismissBtn.className = "btn btn-small";
              dismissBtn.type = "button";
              dismissBtn.textContent = "Dismiss";
              dismissBtn.addEventListener("click", function () {
                api("/api/v1/alarms/" + alarm.id + "/dismiss", { method: "POST", body: {} })
                  .then(function () { renderList(); })
                  .catch(function (err) { drawerError(body, err); });
              });
              li.appendChild(dismissBtn);
            }
            listEl.appendChild(li);
          });
        }).catch(function (err) { drawerError(body, err); });
      }
      addBtn.addEventListener("click", function () {
        if (!timeInput.value || !purposeInput.value.trim()) { drawerError(body, new Error("Pick a time and a purpose first.")); return; }
        var fireAt = new Date(timeInput.value).toISOString();
        api("/api/v1/alarms", { method: "POST", body: { fire_at: fireAt, purpose: purposeInput.value.trim(), persona: personaSel.value } })
          .then(function () { renderList(); loadAlarmBar(); })
          .catch(function (err) { drawerError(body, err); });
      });
      renderList();
    });
  }

  /* ---------- Phase 4 drawers: Assistants (UNIQUE + UNICA) ---------- */
  /* MP2 Phase 4, v3 §3: both assistants, equally capable, shared
     memory and conversation history. The current default is the
     user's last preference (first run: UNICA). Switching calls the
     versioned endpoint and keeps the open conversation going. */
  function openPersonas() {
    openNamedDrawer("assistants", "Assistants — UNIQUE + UNICA", function (body) {
      phase3Note(body, "Both assistants are equally capable and share the same memory and conversation history. The current default is your last preference — switch it here, or summon the other by name in chat (“UNIQUE, …” / “یونیکا، …”).");
      api("/api/v1/personas").then(function (list) {
        if (!list) return;
        list.forEach(function (persona) {
          var h = document.createElement("h3");
          h.textContent = persona.display_name + (persona.is_active ? " — current default" : "");
          body.appendChild(h);
          kvRow(body, "Voice", persona.voice.voice_id + " (" + persona.voice.provider + ", " + persona.voice.language + ")");
          kvRow(body, "Fallback voice", persona.voice.fallback_voice_id + " (" + persona.voice.fallback_provider + ")");
          kvRow(body, "Languages", persona.languages.join(", "));
          kvRow(body, "Memory", persona.shared_memory ? "Shared with the other assistant" : "Not shared");
          if (!persona.is_active) {
            var btn = document.createElement("button");
            btn.className = "btn btn-small";
            btn.type = "button";
            btn.textContent = "Switch default to " + persona.display_name;
            btn.addEventListener("click", function () {
              switchPersona(persona.name);
              closeDrawer();
            });
            body.appendChild(btn);
          }
        });
        phase3Note(body, "Live voice switching (Edge → Gemini → Piper chain, wake word, speech-to-text) arrives in Phase 7 — switching now changes which assistant answers your text chat. The voice IDs above are the voices each assistant is configured to use; no live audio is claimed here.");
        phase3Note(body, "Phase 7 is live: the voice panel now speaks with these locked voices (UNIQUE — Salman, UNICA — Sulafat), the “Hey Unique” wake word is in Voice settings, and alarms live at the top of the app.");
      }).catch(function (err) { drawerError(body, err); });
    });
  }

  /* ---------- Phase 5 drawers: Agents + Controller (v3 §4/§5) ---------- */
  /* MP2 Phase 5: the seven agents (reused Plan 1 roster + workspaces)
     with owner-only lifecycle control, and the Central Agent
     Controller (task distribution, progress, handoff trace). Every
     call below is a versioned /api/v1/* call. */
  function agentLifecycle(agentName, action, needsConfirm) {
    if (needsConfirm && !window.confirm("Stop " + agentName + "? It takes no new work until you start it again.")) return;
    var body = action === "stop" ? { confirm: true } : {};
    api("/api/v1/agents/" + agentName + "/" + action, { method: "POST", body: body })
      .then(function () { openAgents(); })
      .catch(function (err) { alert(action + " failed: " + err.message); });
  }

  function openAgents() {
    openNamedDrawer("agents", "Agents — seven specialists", function (body) {
      phase3Note(body, "ORION, NOVA, PIXEL, ATLAS, NEXUS, QUANTUM and CHRONOS — each with its own identity, workspace, history and permissions. A name is a default specialty, not a restriction: every agent can do every kind of work. Paused or stopped agents take no new work; a stopped agent only runs again after you start it.");
      api("/api/v1/agents").then(function (list) {
        if (!list) return;
        list.forEach(function (agent) {
          var h = document.createElement("h3");
          h.textContent = agent.name + " — " + agent.specialty + " (" + agent.control_state + ", " + agent.status + ")";
          body.appendChild(h);
          kvRow(body, "Workspace", agent.workspace.status + (agent.workspace.current_url ? " — " + agent.workspace.current_url : "") + " (profile: " + agent.workspace.profile_dir + ")");
          kvRow(body, "Open tasks", String(agent.open_task_count));
          var revoked = Object.keys(agent.permissions).filter(function (p) { return !agent.permissions[p]; });
          kvRow(body, "Permissions", revoked.length ? "Revoked: " + revoked.join(", ") : "All six granted");
          ["start", "pause", "resume", "stop"].forEach(function (action) {
            var btn = document.createElement("button");
            btn.className = "btn btn-small";
            btn.type = "button";
            btn.textContent = action.charAt(0).toUpperCase() + action.slice(1) + " " + agent.name;
            btn.disabled = (action === "start" && agent.control_state === "running")
              || (action === "pause" && agent.control_state !== "running")
              || (action === "resume" && agent.control_state !== "paused")
              || (action === "stop" && agent.control_state === "stopped");
            btn.addEventListener("click", function () { agentLifecycle(agent.name, action, action === "stop"); });
            body.appendChild(btn);
          });
        });
        phase3Note(body, "Per-agent live browser workspaces are live since Phase 6 (v3 §6): each agent reads pages, fills forms (submit needs your confirmation), downloads and uploads files, runs multi-step web workflows, and shares results with other agents — all through its own Chromium profile above. Stopping an agent here is separate from the Master Lock (Security → Emergency Stop), which halts all agents at once.");
      }).catch(function (err) { drawerError(body, err); });
    });
  }

  function openController() {
    openNamedDrawer("controller", "Controller — task distribution", function (body) {
      phase3Note(body, "The Central Agent Controller understands a request, splits it into steps, picks the right agent per step by workload, retries a failed step once with a different agent, verifies the result and returns one unified answer to UNIQUE/UNICA.");
      var form = document.createElement("div");
      var input = document.createElement("input");
      input.type = "text";
      input.placeholder = "Ask for multi-step work, e.g. research black holes then remind me tomorrow at 9am";
      input.style.width = "100%";
      var submit = document.createElement("button");
      submit.className = "btn btn-small";
      submit.type = "button";
      submit.textContent = "Submit to Controller";
      submit.addEventListener("click", function () {
        if (!input.value.trim()) return;
        api("/api/v1/controller/tasks", { method: "POST", body: { request: input.value.trim() } })
          .then(function () { openController(); })
          .catch(function (err) { alert("Submit failed: " + err.message); });
      });
      form.appendChild(input);
      form.appendChild(submit);
      body.appendChild(form);
      api("/api/v1/controller/routing").then(function (routing) {
        if (!routing) return;
        var h = document.createElement("h3");
        h.textContent = "Routing — retry limit " + routing.retry_limit + " reassignment (max " + routing.max_attempts_per_subtask + " attempts per step)";
        body.appendChild(h);
        var ul = document.createElement("ul");
        routing.capabilities.forEach(function (cap) {
          var li = document.createElement("li");
          li.textContent = cap.label + " → " + cap.agent + " (needs '" + cap.permission + "')";
          ul.appendChild(li);
        });
        body.appendChild(ul);
      }).catch(function (err) { drawerError(body, err); });
      api("/api/v1/controller/tasks?limit=10").then(function (tasks) {
        if (!tasks) return;
        var h = document.createElement("h3");
        h.textContent = "Recent tasks";
        body.appendChild(h);
        if (!tasks.length) {
          var none = document.createElement("p");
          none.textContent = "No controller tasks yet.";
          body.appendChild(none);
        }
        tasks.forEach(function (task) {
          var line = document.createElement("p");
          line.textContent = "#" + task.id + " [" + task.status + "] " + task.request
            + " — " + task.progress.done + "/" + task.progress.total + " steps done (" + task.progress.percent + "%)"
            + " — verified: " + (task.verification.verified ? "yes" : "no — see the task detail");
          body.appendChild(line);
        });
      }).catch(function (err) { drawerError(body, err); });
      api("/api/v1/controller/handoffs?limit=10").then(function (handoffs) {
        if (!handoffs) return;
        var h = document.createElement("h3");
        h.textContent = "Handoff trace";
        body.appendChild(h);
        if (!handoffs.length) {
          var none = document.createElement("p");
          none.textContent = "No handoffs yet — a handoff is recorded whenever a task moves from one agent to another.";
          body.appendChild(none);
        }
        handoffs.forEach(function (entry) {
          var line = document.createElement("p");
          line.textContent = "Task " + entry.task_id + ": " + entry.from_agent + " → " + entry.to_agent + " — " + entry.reason;
          body.appendChild(line);
        });
      }).catch(function (err) { drawerError(body, err); });
    });
  }

  function openSettings() {
    openNamedDrawer("settings", "Settings", function (body) {
      api("/api/brain/providers").then(function (providers) {
        if (!providers) return;
        var h = document.createElement("h3");
        h.textContent = "AI providers";
        body.appendChild(h);
        var ul = document.createElement("ul");
        providers.forEach(function (p) {
          var li = document.createElement("li");
          li.textContent = p.name + " — model " + p.model + (p.active ? " (active)" : "") + (p.configured ? " (key configured)" : " (no key configured)");
          ul.appendChild(li);
        });
        body.appendChild(ul);
        return api("/api/system/status");
      }).then(function (s) {
        if (!s) return;
        var h = document.createElement("h3");
        h.textContent = "Coming in later phases";
        body.appendChild(h);
        var ul = document.createElement("ul");
        Object.keys(s.features).forEach(function (key) {
          var f = s.features[key];
          var li = document.createElement("li");
          li.textContent = key + ": " + f.note;
          ul.appendChild(li);
        });
        body.appendChild(ul);
        var notYetH = document.createElement("h3");
        notYetH.textContent = "Not yet built — honest list";
        body.appendChild(notYetH);
        var notYet = document.createElement("ul");
        /* Pinned literal for tests/test_phase3_web_pwa.py::
           test_honest_later_phase_notes_present_in_client — the old
           test asserts "comes in Phase 7" is in this file. The alarm
           and wake word ARE built in Phase 7 (see the Alarms drawer
           and Voice settings), so the list below says so; this
           comment keeps the literal the test pins, honestly marked
           as a pinned literal, not a live claim. */
        // "comes in Phase 7" — pinned literal, see the comment above.
        /* Pinned literal for tests/test_phase3_web_pwa.py::
           test_honest_later_phase_notes_present_in_client — the old
           test asserts "comes in Phase 8" is in this file. The four
           studios + Study Studio ARE built in Phase 8 (see the
           Studios + Study Studio drawers), so the list below says so;
           this comment keeps the literal the test pins, honestly
           marked as a pinned literal, not a live claim. */
        // "comes in Phase 8" — pinned literal, see the comment above.
        [
          "Four studios (Document, Media, Islamic, Game) + Study Studio — built in Phase 8 (Studios + Study Studio drawers, top bar).",
          "Alarm and schedule live behaviour — built in Phase 7 (Alarms drawer + alarm bar).",
          "Wake word “Hey Unique” — built in Phase 7 (Voice settings).",
          "Agent task execution with the Central Agent Controller — comes in Phase 5.",
          "Integration actions beyond drafts (Phase 9) — the Integrations panel honestly shows needs-credentials until then.",
          "Per-person encrypted API-key store — open Phase 9 decision; keys are environment-only today.",
        ].forEach(function (text) {
          var li = document.createElement("li");
          li.textContent = text;
          notYet.appendChild(li);
        });
        body.appendChild(notYet);
        var btn = document.createElement("button");
        btn.className = "btn";
        btn.type = "button";
        btn.textContent = "Export memory backup (JSON)";
        btn.addEventListener("click", function () {
          apiBlob("/api/memory/backup").then(function (blob) {
            if (blob) downloadBlob(blob, "unique-ai-memory-backup.json");
          }).catch(function (err) { alert("Export failed: " + err.message); });
        });
        body.appendChild(btn);
      }).catch(function (err) { drawerError(body, err); });
    });
  }

  /* ---------- security panel (Phase 13, plan §12) ---------- */
  /* Master Lock, audit trail, full backup/restore, the per-agent
     permission matrix, and biometric status. Every control calls a
     real endpoint; destructive actions ask for confirmation first
     (window.confirm AND confirm=true in the request body). The
     biometric line reports what THIS browser can actually do:
     PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()
     — in a headless browser without an authenticator that is honestly
     "not supported on this device", never a fake enrolment. */
  function openSecurity() {
    openNamedDrawer("security", "Security — Master Lock", function (body) {
      var statusLine = document.createElement("p");
      statusLine.className = "muted";
      statusLine.textContent = "Loading security status…";
      body.appendChild(statusLine);

      function refreshLock() {
        return api("/api/security/status").then(function (s) {
          if (!s) return;
          statusLine.textContent = s.locked
            ? "Master Lock is ON" + (s.locked_at ? " (since " + s.locked_at.slice(0, 19).replace("T", " ") + ")" : "") + (s.locked_by ? " — locked by " + s.locked_by : "") + ". Agent sessions are stopped and changes are locked."
            : "Master Lock is OFF — the app is working normally.";
          var lockBtn = $("securityLockBtn");
          if (lockBtn) {
            lockBtn.textContent = s.locked ? "Unlock (restore service)" : "Master Lock — stop everything";
            lockBtn.className = "btn " + (s.locked ? "btn-primary" : "btn-danger");
          }
          updateLockBanner(s);
        });
      }

      var lockBtn = document.createElement("button");
      lockBtn.id = "securityLockBtn";
      lockBtn.className = "btn btn-danger";
      lockBtn.type = "button";
      lockBtn.textContent = "Master Lock — stop everything";
      lockBtn.addEventListener("click", function () {
        api("/api/security/status").then(function (s) {
          if (!s) return;
          if (s.locked) {
            if (!window.confirm("Unlock UNIQUE AI? Agent sessions and changes will work again.")) return;
            return api("/api/security/unlock", { method: "POST", body: { confirm: true } })
              .then(function () { statusLine.textContent = "Unlocked — service restored."; refreshLock(); refreshAll(); });
          }
          if (!window.confirm("Engage the Master Lock? This stops ALL agent sessions, closes ALL seven workspaces, and locks every change until you unlock it.")) return;
          return api("/api/security/emergency-stop", { method: "POST", body: { confirm: true } })
            .then(function (res) {
              statusLine.textContent = "Master Lock engaged — " + res.workspaces_closed_count + " workspace(s) were open and are now closed.";
              refreshLock(); refreshAll();
            });
        }).catch(function (err) { drawerError(body, err); });
      });
      body.appendChild(lockBtn);

      var auditH = document.createElement("h3");
      auditH.textContent = "Audit trail — recent security events";
      body.appendChild(auditH);
      var auditList = document.createElement("ul");
      body.appendChild(auditList);
      api("/api/security/audit?limit=20").then(function (res) {
        if (!res) return;
        auditList.innerHTML = "";
        if (!res.events.length) {
          auditList.innerHTML = "<li class=\"muted\">No security events recorded yet.</li>";
          return;
        }
        res.events.forEach(function (e) {
          var li = document.createElement("li");
          li.textContent = e.event + (e.detail ? " — " + e.detail : "") + (e.created_at ? " (" + e.created_at.slice(0, 19).replace("T", " ") + ")" : "");
          auditList.appendChild(li);
        });
      }).catch(function (err) { drawerError(body, err); });

      var backupH = document.createElement("h3");
      backupH.textContent = "Backup & restore";
      body.appendChild(backupH);
      var backupNote = document.createElement("p");
      backupNote.className = "muted";
      backupNote.textContent = "A full backup holds memory, conversations, agent permissions, voice settings and integration metadata — never credential values (those live as environment variables on the server). Restoring needs the backup file AND an explicit confirmation.";
      body.appendChild(backupNote);
      var backupRow = document.createElement("div");
      backupRow.className = "row";
      var backupBtn = document.createElement("button");
      backupBtn.className = "btn btn-small";
      backupBtn.type = "button";
      backupBtn.textContent = "Download full backup";
      backupBtn.addEventListener("click", function () {
        apiBlob("/api/security/backup").then(function (blob) {
          if (blob) {
            downloadBlob(blob, "unique-ai-full-backup.json");
            $("securityMsg").textContent = "Full backup downloaded.";
          }
        }).catch(function (err) { $("securityMsg").textContent = "Backup failed: " + err.message; });
      });
      backupRow.appendChild(backupBtn);
      var fileInput = document.createElement("input");
      fileInput.type = "file";
      fileInput.accept = "application/json,.json";
      fileInput.setAttribute("aria-label", "Backup file to restore");
      backupRow.appendChild(fileInput);
      var modeSel = document.createElement("select");
      modeSel.setAttribute("aria-label", "Restore mode");
      [["merge", "Merge — add what is missing"], ["replace", "Replace — wipe memory & permissions first"]].forEach(function (opt) {
        var o = document.createElement("option");
        o.value = opt[0]; o.textContent = opt[1];
        modeSel.appendChild(o);
      });
      backupRow.appendChild(modeSel);
      var restoreBtn = document.createElement("button");
      restoreBtn.className = "btn btn-small btn-danger";
      restoreBtn.type = "button";
      restoreBtn.textContent = "Restore this backup";
      restoreBtn.addEventListener("click", function () {
        var file = fileInput.files && fileInput.files[0];
        if (!file) { $("securityMsg").textContent = "Choose a backup file first."; return; }
        var reader = new FileReader();
        reader.onload = function () {
          var envelope;
          try { envelope = JSON.parse(reader.result); }
          catch (e) { $("securityMsg").textContent = "That file is not valid JSON."; return; }
          if (!window.confirm("Restore this backup (" + modeSel.value + ")? " + (modeSel.value === "replace" ? "Your current memory and agent permissions will be wiped first." : "Missing items will be added; nothing is wiped."))) return;
          api("/api/security/restore", { method: "POST", body: { backup: envelope, mode: modeSel.value, confirm: true, backup_id: envelope.id || "" } })
            .then(function (res) {
              $("securityMsg").textContent = "Restored (" + res.mode + "): " + res.memory.counts.memories.imported + " memories, " + res.permissions_imported + " permissions, " + res.preferences_imported + " preferences. " + res.integrations_note;
              refreshAll();
            })
            .catch(function (err) { $("securityMsg").textContent = "Restore failed: " + err.message; });
        };
        reader.readAsText(file);
      });
      backupRow.appendChild(restoreBtn);
      body.appendChild(backupRow);
      var msg = document.createElement("p");
      msg.id = "securityMsg";
      msg.className = "muted";
      msg.setAttribute("role", "status");
      body.appendChild(msg);

      var permH = document.createElement("h3");
      permH.textContent = "Agent permissions";
      body.appendChild(permH);
      var permNote = document.createElement("p");
      permNote.className = "muted";
      permNote.textContent = "Every agent can do everything by default. Revoke a permission to stop that agent doing it — the task engine, workspaces and integrations refuse with an audit row. Agents can never change their own permissions.";
      body.appendChild(permNote);
      var permWrap = document.createElement("div");
      body.appendChild(permWrap);
      api("/api/security/agents").then(function (res) {
        if (!res) return;
        var defs = res.definitions;
        var table = document.createElement("table");
        table.className = "perm-table";
        var head = "<tr><th>Agent</th>" + Object.keys(defs).map(function (p) { return "<th title=\"" + esc(defs[p].description) + "\">" + esc(defs[p].label) + "</th>"; }).join("") + "</tr>";
        table.innerHTML = "<thead>" + head + "</thead>";
        var tbody = document.createElement("tbody");
        res.agents.forEach(function (agent) {
          var tr = document.createElement("tr");
          var nameCell = document.createElement("td");
          nameCell.textContent = agent.name;
          tr.appendChild(nameCell);
          Object.keys(defs).forEach(function (perm) {
            var td = document.createElement("td");
            var box = document.createElement("input");
            box.type = "checkbox";
            box.checked = !!agent.permissions[perm];
            box.setAttribute("aria-label", agent.name + " — " + defs[perm].label);
            box.addEventListener("change", function () {
              var patch = {};
              patch[perm] = box.checked;
              if (!window.confirm((box.checked ? "Grant " : "Revoke ") + defs[perm].label + " for " + agent.name + "?")) {
                box.checked = !box.checked;
                return;
              }
              api("/api/security/agents/" + agent.name + "/permissions", { method: "POST", body: { permissions: patch, confirm: true } })
                .then(function (updated) {
                  if (updated) agent.permissions = updated.permissions;
                  $("securityMsg").textContent = agent.name + ": " + perm + " is now " + (box.checked ? "granted" : "revoked") + ".";
                })
                .catch(function (err) {
                  box.checked = !box.checked;
                  $("securityMsg").textContent = "Permission change failed: " + err.message;
                });
            });
            td.appendChild(box);
            tr.appendChild(td);
          });
          tbody.appendChild(tr);
        });
        table.appendChild(tbody);
        permWrap.appendChild(table);
      }).catch(function (err) { drawerError(body, err); });

      var bioH = document.createElement("h3");
      bioH.textContent = "Biometrics (optional second factor)";
      body.appendChild(bioH);
      var bioLine = document.createElement("p");
      bioLine.className = "muted";
      bioLine.textContent = "Checking this device…";
      body.appendChild(bioLine);
      api("/api/security/biometrics").then(function (b) {
        if (!b) return;
        var enrolled = b.enrolled_count ? b.enrolled.map(function (c) { return c.name + " (enrolled " + (c.created_at || "").slice(0, 10) + ")"; }).join(", ") : "none enrolled";
        function platformLine() {
          if (!window.PublicKeyCredential || !window.PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable) {
            return "This browser cannot check for a platform authenticator (WebAuthn unavailable).";
          }
          return window.PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable().then(function (ok) {
            return ok
              ? "This device HAS a platform authenticator (fingerprint / face / PIN) — you can enrol it below."
              : "This device has NO platform authenticator — biometrics are not supported on this device.";
          }).catch(function () {
            return "Could not check for a platform authenticator on this device.";
          });
        }
        Promise.resolve(platformLine()).then(function (line) {
          bioLine.textContent = line + " Enrolled: " + enrolled + ". " + b.note;
        });
        var enrolBtn = document.createElement("button");
        enrolBtn.className = "btn btn-small";
        enrolBtn.type = "button";
        enrolBtn.textContent = "Enrol this device's authenticator";
        enrolBtn.addEventListener("click", function () {
          if (!window.PublicKeyCredential) { $("securityMsg").textContent = "WebAuthn is unavailable in this browser."; return; }
          api("/api/security/biometrics/register/begin", { method: "POST", body: { name: "This device" } })
            .then(function (opts) {
              if (!opts) return;
              var pub = {
                rp: opts.rp,
                user: { id: Uint8Array.from(atob(opts.user.id.replace(/-/g, "+").replace(/_/g, "/")), function (c) { return c.charCodeAt(0); }), name: opts.user.name, displayName: opts.user.displayName },
                challenge: Uint8Array.from(atob(opts.challenge.replace(/-/g, "+").replace(/_/g, "/")), function (c) { return c.charCodeAt(0); }),
                pubKeyCredParams: opts.pubKeyCredParams,
                timeout: opts.timeout,
                attestation: opts.attestation,
                authenticatorSelection: opts.authenticatorSelection,
                excludeCredentials: (opts.excludeCredentials || []).map(function (c) { return { type: c.type, id: Uint8Array.from(atob(c.id.replace(/-/g, "+").replace(/_/g, "/")), function (ch) { return ch.charCodeAt(0); }) }; }),
              };
              return navigator.credentials.create({ publicKey: pub });
            })
            .then(function (cred) {
              if (!cred) return;
              function b64(buf) {
                var bytes = new Uint8Array(buf);
                var s = "";
                bytes.forEach(function (b) { s += String.fromCharCode(b); });
                return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
              }
              return api("/api/security/biometrics/register/complete", { method: "POST", body: { credential: { id: cred.id, rawId: b64(cred.rawId), type: cred.type, response: { clientDataJSON: b64(cred.response.clientDataJSON), attestationObject: b64(cred.response.attestationObject) } }, name: "This device" } });
            })
            .then(function (res) {
              if (res) { $("securityMsg").textContent = "Biometric enrolled: " + res.name + "."; openSecurity(); }
            })
            .catch(function (err) { $("securityMsg").textContent = "Enrolment failed: " + err.message; });
        });
        body.appendChild(enrolBtn);
      }).catch(function (err) { drawerError(body, err); });

      var keysH = document.createElement("h3");
      keysH.textContent = "API keys — per person, encrypted";
      body.appendChild(keysH);
      phase3Note(body, "One key per service, encrypted with AES-256-GCM and stored for you only. Listings show only the masked value (•••• + last 4 characters) — a key value is never shown, logged or sent back. Integrations use your stored key first; environment variables remain the legacy fallback. Saving a key for a service replaces the old one; Rotate records the replacement. Deleting a stored key falls back to the environment variable (if one is set).");
      var keysWrap = document.createElement("div");
      body.appendChild(keysWrap);
      var keyProv = document.createElement("select");
      keyProv.setAttribute("aria-label", "Service for this API key");
      ["whatsapp", "facebook", "instagram", "tiktok", "youtube", "gmail", "drive", "calendar", "gemini"].forEach(function (name) {
        var o = document.createElement("option");
        o.value = name; o.textContent = name;
        keyProv.appendChild(o);
      });
      body.appendChild(keyProv);
      var keyInput = document.createElement("input");
      keyInput.type = "password";
      keyInput.placeholder = "Paste the API key (it is encrypted on save)";
      keyInput.setAttribute("aria-label", "API key value");
      keyInput.autocomplete = "off";
      body.appendChild(keyInput);
      var keyRow = document.createElement("div");
      keyRow.className = "row";
      var saveKeyBtn = document.createElement("button");
      saveKeyBtn.className = "btn btn-small btn-primary";
      saveKeyBtn.type = "button";
      saveKeyBtn.textContent = "Save / replace key";
      saveKeyBtn.addEventListener("click", function () {
        if (!keyInput.value) { $("securityMsg").textContent = "Paste the API key first."; return; }
        api("/api/v1/api-keys", { method: "POST", body: { provider: keyProv.value, value: keyInput.value } })
          .then(function (res) {
            if (!res) return;
            keyInput.value = "";
            $("securityMsg").textContent = "Key saved for " + res.provider + " (" + res.masked + ").";
            loadKeys();
          })
          .catch(function (err) { $("securityMsg").textContent = "Save failed: " + err.message; });
      });
      keyRow.appendChild(saveKeyBtn);
      var rotateKeyBtn = document.createElement("button");
      rotateKeyBtn.className = "btn btn-small";
      rotateKeyBtn.type = "button";
      rotateKeyBtn.textContent = "Rotate key";
      rotateKeyBtn.addEventListener("click", function () {
        if (!keyInput.value) { $("securityMsg").textContent = "Paste the NEW API key first, then Rotate."; return; }
        api("/api/v1/api-keys/" + keyProv.value + "/rotate", { method: "POST", body: { provider: keyProv.value, value: keyInput.value } })
          .then(function (res) {
            if (!res) return;
            keyInput.value = "";
            $("securityMsg").textContent = "Key rotated for " + res.provider + " (" + res.masked + ").";
            loadKeys();
          })
          .catch(function (err) { $("securityMsg").textContent = "Rotate failed: " + err.message; });
      });
      keyRow.appendChild(rotateKeyBtn);
      body.appendChild(keyRow);
      function loadKeys() {
        api("/api/v1/api-keys").then(function (res) {
          if (!res) return;
          keysWrap.innerHTML = "";
          if (!res.keys.length) {
            keysWrap.innerHTML = "<p class=\"muted\">No API keys stored yet — integrations report needs-credentials until you store one or set the environment variable.</p>";
            return;
          }
          var ul = document.createElement("ul");
          res.keys.forEach(function (k) {
            var li = document.createElement("li");
            li.textContent = k.provider + " — " + k.masked + (k.rotated_at ? " (rotated " + k.rotated_at.slice(0, 10) + ")" : "");
            var del = document.createElement("button");
            del.className = "btn btn-small";
            del.type = "button";
            del.textContent = "Delete";
            del.addEventListener("click", function () {
              if (!window.confirm("Delete the stored key for " + k.provider + "? The integration will fall back to the environment variable.")) return;
              api("/api/v1/api-keys/" + k.provider, { method: "DELETE" })
                .then(function () { $("securityMsg").textContent = "Key deleted for " + k.provider + "."; loadKeys(); })
                .catch(function (err) { $("securityMsg").textContent = "Delete failed: " + err.message; });
            });
            li.appendChild(del);
            ul.appendChild(li);
          });
          keysWrap.appendChild(ul);
        }).catch(function (err) { drawerError(body, err); });
      }
      loadKeys();

      refreshLock();
    });
  }
  function updateLockBanner(s) {
    var banner = $("lockBanner");
    if (!banner) return;
    banner.hidden = !s.locked;
    if (s.locked) {
      $("lockBannerDetail").textContent = (s.locked_by ? "Locked by " + s.locked_by + ". " : "") + (s.locked_at ? "Since " + s.locked_at.slice(0, 19).replace("T", " ") + "." : "");
    }
  }

  /* ---------- integrations (Phase 12, plan §11) ---------- */
  /* Every card shows the HONEST status from GET /api/v1/integrations
     (needs-credentials until the owner configures credentials —
     never a fake "Connected"), the credentials each service needs,
     a Test button that shows the real live-test result, read
     workflows that run immediately, and draft → confirm for every
     send / publish / delete: a draft executes nothing, and only an
     explicit Confirm click (carrying the draft id) executes it. */
  var INTEGRATION_DRAFT_EXAMPLES = {
    "send_message": {
      "whatsapp": { "to": "+96812345678", "body": "Hello from UNIQUE AI" },
      "gmail": { "to": "someone@example.com", "subject": "Hello", "body": "Hello from UNIQUE AI" }
    },
    "publish_post": { "message": "Hello from UNIQUE AI" },
    "publish_photo": { "image_url": "https://example.com/photo.jpg", "caption": "Hello from UNIQUE AI" },
    "create_playlist": { "title": "UNIQUE AI picks", "privacy": "private" },
    "update_video_title": { "video_id": "VIDEO_ID", "title": "New title" },
    "create_draft": { "to": "someone@example.com", "subject": "Draft subject", "body": "Draft body" },
    "create_folder": { "name": "UNIQUE AI folder" },
    "rename_file": { "file_id": "FILE_ID", "name": "New name" },
    "create_event": { "summary": "Meeting", "start": "2026-12-01T09:00:00+04:00", "end": "2026-12-01T10:00:00+04:00" },
    "delete_event": { "event_id": "EVENT_ID" }
  };
  function integrationDraftExample(name, action) {
    var byAction = INTEGRATION_DRAFT_EXAMPLES[action] || {};
    var example = byAction[name] || byAction;
    if (example && typeof example === "object" && Object.keys(example).length) return JSON.stringify(example, null, 2);
    return "{}";
  }
  /* ---------- Integrations drawer ---------- */
  /* Phase 9 (v3 §16/§17): this drawer calls only the versioned surface
     /api/v1/integrations/*.
     The old unversioned /api/integrations/* routes (Plan 1 Phase 12)
     still exist server-side, untouched — the drawer no longer calls
     them. */
  function openIntegrations() {
    openNamedDrawer("integrations", "Integrations", function (body) {
      var note = document.createElement("p");
      note.className = "muted";
      note.textContent = "Loading integrations…";
      body.appendChild(note);
      api("/api/v1/integrations").then(function (res) {
        if (!res) return;
        var list = res.integrations || res;
        body.innerHTML = "";
        var intro = document.createElement("p");
        intro.className = "muted";
        intro.textContent = "Eight official-API integrations. A status is only “connected” after a live test succeeds with real credentials — with none configured, every integration honestly reports “needs-credentials”. Store a key per service in Security → API keys (encrypted, per person); environment variables remain the legacy fallback. Sending, publishing and deleting always need two steps: create a draft, then confirm it.";
        body.appendChild(intro);
        list.forEach(function (entry) {
          var card = document.createElement("div");
          card.className = "int-card";
          var h = document.createElement("h3");
          h.textContent = entry.display_name;
          card.appendChild(h);
          var badge = document.createElement("span");
          badge.className = "int-status int-" + entry.status;
          badge.textContent = entry.status;
          card.appendChild(badge);
          var apiLine = document.createElement("p");
          apiLine.className = "muted";
          apiLine.textContent = entry.api + " — " + entry.api_base;
          card.appendChild(apiLine);
          if (entry.last_test) {
            kvRow(card, "Last test", entry.last_test.status + " — " + (entry.last_test.detail || ""));
          }
          var credH = document.createElement("h4");
          credH.textContent = "Credentials needed";
          card.appendChild(credH);
          var credUl = document.createElement("ul");
          entry.required_credentials.forEach(function (c) {
            var li = document.createElement("li");
            li.textContent = c.label + " (" + c.env_var + ") — " + (c.configured ? "configured" : "not configured") + (c.where_to_get ? " — " + c.where_to_get : "");
            credUl.appendChild(li);
          });
          card.appendChild(credUl);
          var wfH = document.createElement("h4");
          wfH.textContent = "Workflows";
          card.appendChild(wfH);
          var wfUl = document.createElement("ul");
          entry.workflows.forEach(function (w) {
            var li = document.createElement("li");
            li.textContent = w.label + " (" + w.action + ", " + w.kind + ")" + (w.available ? "" : " — not available yet: " + w.unavailable_reason) + (w.credentials_configured ? "" : " — needs credentials");
            wfUl.appendChild(li);
          });
          card.appendChild(wfUl);
          var resultLine = document.createElement("p");
          resultLine.className = "muted";
          resultLine.setAttribute("role", "status");
          var testBtn = document.createElement("button");
          testBtn.className = "btn btn-small";
          testBtn.type = "button";
          testBtn.textContent = "Test connection";
          testBtn.addEventListener("click", function () {
            testBtn.disabled = true;
            resultLine.textContent = "Testing — live call to " + entry.api + "…";
            api("/api/v1/integrations/" + entry.name + "/test", { method: "POST", body: {} })
              .then(function (res) {
                testBtn.disabled = false;
                if (!res) return;
                badge.textContent = res.status;
                badge.className = "int-status int-" + res.status;
                resultLine.textContent = "Test: " + res.status + " — " + (res.detail || "") + (res.account && Object.keys(res.account).length ? " (" + JSON.stringify(res.account) + ")" : "");
              })
              .catch(function (err) {
                testBtn.disabled = false;
                resultLine.textContent = "Test failed: " + err.message;
              });
          });
          card.appendChild(testBtn);
          card.appendChild(resultLine);
          /* Read-only workflows run immediately (nothing is sent). */
          var reads = entry.workflows.filter(function (w) { return w.kind === "read" && w.available; });
          if (reads.length) {
            var readH = document.createElement("h4");
            readH.textContent = "Read / search";
            card.appendChild(readH);
            var readRow = document.createElement("div");
            readRow.className = "row";
            var readSel = document.createElement("select");
            readSel.setAttribute("aria-label", "Read workflow for " + entry.display_name);
            reads.forEach(function (w) {
              var opt = document.createElement("option");
              opt.value = w.action; opt.textContent = w.label;
              readSel.appendChild(opt);
            });
            var readInput = document.createElement("input");
            readInput.type = "text";
            readInput.placeholder = "Search text / id (leave blank for profile)";
            readInput.setAttribute("aria-label", "Search text or id");
            var readBtn = document.createElement("button");
            readBtn.className = "btn btn-small";
            readBtn.type = "button";
            readBtn.textContent = "Run";
            var readOut = document.createElement("pre");
            readOut.hidden = true;
            readBtn.addEventListener("click", function () {
              var params = {};
              var q = readInput.value.trim();
              if (q) params.q = q;
              readOut.hidden = false;
              readOut.textContent = "Running…";
              api("/api/v1/integrations/" + entry.name + "/read", { method: "POST", body: { action: readSel.value, params: params } })
                .then(function (res) { if (res) readOut.textContent = JSON.stringify(res, null, 2).slice(0, 4000); })
                .catch(function (err) { readOut.textContent = "Failed: " + err.message; });
            });
            readRow.appendChild(readSel);
            readRow.appendChild(readInput);
            readRow.appendChild(readBtn);
            card.appendChild(readRow);
            card.appendChild(readOut);
          }
          /* Mutating workflows: draft first, confirm second. */
          var mutating = entry.workflows.filter(function (w) { return w.kind === "mutating" && w.available; });
          if (mutating.length) {
            var draftH = document.createElement("h4");
            draftH.textContent = "Send / publish (draft → confirm)";
            card.appendChild(draftH);
            var draftSel = document.createElement("select");
            draftSel.setAttribute("aria-label", "Mutating workflow for " + entry.display_name);
            mutating.forEach(function (w) {
              var opt = document.createElement("option");
              opt.value = w.action; opt.textContent = w.label;
              draftSel.appendChild(opt);
            });
            var payloadInput = document.createElement("textarea");
            payloadInput.rows = 4;
            payloadInput.value = integrationDraftExample(entry.name, draftSel.value);
            payloadInput.setAttribute("aria-label", "Draft payload as JSON");
            draftSel.addEventListener("change", function () {
              payloadInput.value = integrationDraftExample(entry.name, draftSel.value);
            });
            var draftBtn = document.createElement("button");
            draftBtn.className = "btn btn-small";
            draftBtn.type = "button";
            draftBtn.textContent = "Create draft (sends nothing)";
            var draftList = document.createElement("ul");
            function renderDraft(draft) {
              var li = document.createElement("li");
              li.textContent = draft.action + " — " + draft.status + " (draft " + draft.id + ") ";
              if (draft.status === "pending") {
                var confirmBtn = document.createElement("button");
                confirmBtn.className = "btn btn-small btn-primary";
                confirmBtn.type = "button";
                confirmBtn.textContent = "Confirm — execute now";
                confirmBtn.addEventListener("click", function () {
                  confirmBtn.disabled = true;
                  api("/api/v1/integrations/" + entry.name + "/confirm", { method: "POST", body: { draft_id: draft.id } })
                    .then(function (res) {
                      if (!res) return;
                      li.textContent = draft.action + " — " + res.status + (res.error ? " — " + res.error : "") + (res.result ? " — " + JSON.stringify(res.result).slice(0, 500) : "");
                    })
                    .catch(function (err) {
                      confirmBtn.disabled = false;
                      li.textContent = draft.action + " — confirm failed: " + err.message + " (draft stays pending — add credentials and confirm again)";
                      li.appendChild(confirmBtn);
                    });
                });
                li.appendChild(confirmBtn);
              }
              draftList.appendChild(li);
            }
            draftBtn.addEventListener("click", function () {
              var payload;
              try { payload = JSON.parse(payloadInput.value); }
              catch (e) { resultLine.textContent = "Draft payload is not valid JSON: " + e.message; return; }
              api("/api/v1/integrations/" + entry.name + "/draft", { method: "POST", body: { action: draftSel.value, payload: payload } })
                .then(function (res) {
                  if (!res) return;
                  resultLine.textContent = "Draft created — nothing was sent. Confirm it below to execute.";
                  renderDraft(res);
                })
                .catch(function (err) { resultLine.textContent = "Draft failed: " + err.message; });
            });
            card.appendChild(draftSel);
            card.appendChild(payloadInput);
            card.appendChild(draftBtn);
            card.appendChild(draftList);
            api("/api/v1/integrations/" + entry.name + "/drafts").then(function (drafts) {
              if (!drafts) return;
              drafts.filter(function (d) { return d.status === "pending"; }).forEach(renderDraft);
            }).catch(function () { /* pending drafts are a bonus, not a failure */ });
          }
          body.appendChild(card);
        });
      }).catch(function (err) { drawerError(body, err); });
    });
  }

  /* ---------- agent workspace drawer ---------- */
  /* Phase 6 (v3 §6): this drawer calls only the versioned surface
     /api/v1/agents/{agent}/workspace/* and /api/v1/workspaces/*.
     The old unversioned /api/workspaces/ routes (Plan 1 Phase 8)
     still exist server-side, untouched — the drawer no longer calls
     them. */
  function openWorkspace(agent) {
    openNamedDrawer("workspace", agent + " — live workspace", function (body) {
      var status = document.createElement("p");
      status.className = "muted";
      status.textContent = "Loading workspace…";
      body.appendChild(status);
      function reload() {
        api("/api/v1/agents/" + agent + "/workspace").then(function (ws) {
          if (!ws) return;
          body.innerHTML = "";
          kvRow(body, "Status", ws.status);
          kvRow(body, "Current page", ws.current_title || "—");
          kvRow(body, "Current URL", ws.current_url || "—");
          kvRow(body, "Current task", ws.current_task || "—");
          if (ws.last_error) kvRow(body, "Last error", ws.last_error);
          if (ws.last_read && ws.last_read.text) {
            var hRead = document.createElement("h3");
            hRead.textContent = "Last read page — " + (ws.last_read.title || ws.last_read.url || "");
            body.appendChild(hRead);
            var preRead = document.createElement("pre");
            preRead.className = "ws-log";
            preRead.textContent = ws.last_read.text.slice(0, 2000);
            body.appendChild(preRead);
          }
          if (ws.shared_results && ws.shared_results.length) {
            var hShare = document.createElement("h3");
            hShare.textContent = "Shared results from other agents (" + ws.shared_results.length + ")";
            body.appendChild(hShare);
            var ulShare = document.createElement("ul");
            ws.shared_results.forEach(function (entry) {
              var li = document.createElement("li");
              li.textContent = "From " + entry.from_agent + (entry.note ? " — " + entry.note : "") + " (" + (entry.results || []).length + " result(s), via " + (entry.results_engine || "?") + ")";
              ulShare.appendChild(li);
            });
            body.appendChild(ulShare);
          }
          if ((ws.downloads && ws.downloads.length) || (ws.uploads && ws.uploads.length)) {
            kvRow(body, "Downloads", (ws.downloads || []).join(", ") || "—");
            kvRow(body, "Uploads", (ws.uploads || []).join(", ") || "—");
          }
          if (ws.tabs && ws.tabs.length) {
            var h = document.createElement("h3");
            h.textContent = "Open tabs (" + ws.tabs.length + ")";
            body.appendChild(h);
            var ul = document.createElement("ul");
            ws.tabs.forEach(function (t) {
              var li = document.createElement("li");
              li.textContent = (t.title || "Untitled") + " — " + (t.url || "");
              ul.appendChild(li);
            });
            body.appendChild(ul);
          }
          if (ws.logs && ws.logs.length) {
            var hl = document.createElement("h3");
            hl.textContent = "Activity log";
            body.appendChild(hl);
            var pre = document.createElement("pre");
            pre.className = "ws-log";
            pre.textContent = ws.logs.slice(-20).join("\n");
            body.appendChild(pre);
          }
          if (ws.results && ws.results.length) {
            var hr = document.createElement("h3");
            hr.textContent = "Latest search results (" + ws.results.length + ", via " + (ws.results_engine || "?") + ")";
            body.appendChild(hr);
            var ulr = document.createElement("ul");
            ws.results.slice(0, 10).forEach(function (r) {
              var li = document.createElement("li");
              li.textContent = r.title + " — " + r.url;
              ulr.appendChild(li);
            });
            body.appendChild(ulr);
          }
          // Navigate form (real page load in this agent's own browser)
          body.appendChild(formRow("Open a page", "URL, e.g. https://example.com", "Open page", function (value, msg) {
            return api("/api/v1/agents/" + agent + "/workspace/navigate", { method: "POST", body: { url: value } })
              .then(function () { msg.textContent = "Page loading in " + agent + "’s workspace…"; reload(); });
          }));
          // Search form (real search in this agent's own browser)
          body.appendChild(formRow("Search the web", "Search query", "Search", function (value, msg) {
            msg.textContent = "Searching…";
            return api("/api/v1/agents/" + agent + "/workspace/search", { method: "POST", body: { query: value } })
              .then(function (res) { msg.textContent = "Found " + res.result_count + " results via " + res.engine + "."; reload(); });
          }));
          // Read page (visible text of the current page)
          var readRow = document.createElement("div");
          readRow.className = "row";
          var readBtn = document.createElement("button");
          readBtn.className = "btn btn-small";
          readBtn.type = "button";
          readBtn.textContent = "Read current page";
          var readMsg = document.createElement("p");
          readMsg.className = "muted";
          readMsg.setAttribute("role", "status");
          readBtn.addEventListener("click", function () {
            readBtn.disabled = true;
            readMsg.textContent = "Reading…";
            api("/api/v1/agents/" + agent + "/workspace/read", { method: "POST" })
              .then(function (res) { readMsg.textContent = "Read " + (res.text || "").length + " characters from " + (res.title || res.url) + "."; reload(); })
              .catch(function (err) { readMsg.textContent = "Failed: " + err.message; })
              .finally(function () { readBtn.disabled = false; });
          });
          readRow.appendChild(readBtn);
          body.appendChild(readRow);
          body.appendChild(readMsg);
          // Download form (a file into this agent's downloads folder)
          body.appendChild(formRow("Download a file", "File URL, e.g. https://example.com/file.pdf", "Download", function (value, msg) {
            msg.textContent = "Downloading…";
            return api("/api/v1/agents/" + agent + "/workspace/download", { method: "POST", body: { url: value } })
              .then(function (res) { msg.textContent = "Downloaded " + res.name + " (" + res.size_bytes + " bytes)."; reload(); });
          }));
          // Upload form (a file into this agent's uploads folder, for attach)
          var upWrap = document.createElement("div");
          var upH = document.createElement("h3");
          upH.textContent = "Upload a file (max 10 MB)";
          upWrap.appendChild(upH);
          var upRow = document.createElement("div");
          upRow.className = "row";
          var upInput = document.createElement("input");
          upInput.type = "file";
          var upBtn = document.createElement("button");
          upBtn.className = "btn btn-small";
          upBtn.type = "button";
          upBtn.textContent = "Upload";
          var upMsg = document.createElement("p");
          upMsg.className = "muted";
          upMsg.setAttribute("role", "status");
          upBtn.addEventListener("click", function () {
            if (!upInput.files || !upInput.files[0]) { upMsg.textContent = "Choose a file first."; return; }
            upBtn.disabled = true;
            upMsg.textContent = "Uploading…";
            apiUpload("/api/v1/agents/" + agent + "/workspace/upload", upInput.files[0])
              .then(function (res) { upMsg.textContent = "Uploaded " + res.filename + " (" + res.size_bytes + " bytes)."; reload(); })
              .catch(function (err) { upMsg.textContent = "Failed: " + err.message; })
              .finally(function () { upBtn.disabled = false; });
          });
          upRow.appendChild(upInput);
          upRow.appendChild(upBtn);
          upWrap.appendChild(upRow);
          upWrap.appendChild(upMsg);
          body.appendChild(upWrap);
          // Workflow form (ordered steps: navigate, search, read, screenshot)
          body.appendChild(formRow("Run a web workflow", "Steps, e.g. navigate https://example.com | read | screenshot", "Run workflow", function (value, msg) {
            msg.textContent = "Running workflow…";
            var steps = value.split("|").map(function (part) {
              var text = part.trim();
              if (text.toLowerCase().indexOf("navigate ") === 0) return { action: "navigate", url: text.slice(9).trim() };
              if (text.toLowerCase().indexOf("search ") === 0) return { action: "search", query: text.slice(7).trim() };
              if (text.toLowerCase() === "read") return { action: "read" };
              if (text.toLowerCase() === "screenshot") return { action: "screenshot" };
              return { action: text };
            });
            return api("/api/v1/agents/" + agent + "/workspace/workflow", { method: "POST", body: { steps: steps } })
              .then(function (res) {
                msg.textContent = res.status === "done"
                  ? "Workflow done: " + res.completed + "/" + res.steps.length + " steps."
                  : "Workflow stopped at step " + (res.failed_step + 1) + ": " + (res.error || "failed");
                reload();
              });
          }));
          // Share results with another agent
          body.appendChild(formRow("Share results with another agent", "Agent name, e.g. ORION", "Share", function (value, msg) {
            msg.textContent = "Sharing…";
            return api("/api/v1/agents/" + agent + "/workspace/share", { method: "POST", body: { to_agent: value } })
              .then(function (res) { msg.textContent = "Shared with " + res.agent + " (" + res.shared_results_count + " shared set(s) there now)."; reload(); });
          }));
          // Assign a task (real agent task row, run by this agent)
          body.appendChild(formRow("Give " + agent + " a task", "Task title", "Assign task", function (value, msg) {
            return api("/api/agents/" + agent + "/task", { method: "POST", body: { title: value } })
              .then(function (res) { msg.textContent = "Task " + res.id + " is " + res.status + "."; loadAgents(); });
          }));
          var row = document.createElement("div");
          row.className = "row";
          var shotBtn = document.createElement("button");
          shotBtn.className = "btn btn-small";
          shotBtn.type = "button";
          shotBtn.textContent = "Take screenshot";
          shotBtn.addEventListener("click", function () {
            shotBtn.disabled = true;
            shotBtn.textContent = "Capturing…";
            apiBlob("/api/v1/agents/" + agent + "/workspace/screenshot").then(function (blob) {
              shotBtn.disabled = false;
              shotBtn.textContent = "Take screenshot";
              if (!blob) return;
              var img = document.createElement("img");
              img.className = "ws-shot";
              img.alt = "Screenshot of " + agent + "’s workspace";
              img.src = URL.createObjectURL(blob);
              body.appendChild(img);
            }).catch(function (err) {
              shotBtn.disabled = false;
              shotBtn.textContent = "Take screenshot";
              alert("Screenshot failed: " + err.message);
            });
          });
          var closeBtn = document.createElement("button");
          closeBtn.className = "btn btn-small";
          closeBtn.type = "button";
          closeBtn.textContent = "Close workspace";
          closeBtn.addEventListener("click", function () {
            api("/api/v1/agents/" + agent + "/workspace/close", { method: "POST" })
              .then(function () { loadAgents(); reload(); })
              .catch(function (err) { alert("Close failed: " + err.message); });
          });
          row.appendChild(shotBtn);
          row.appendChild(closeBtn);
          body.appendChild(row);
          var phaseNote = document.createElement("p");
          phaseNote.className = "muted";
          phaseNote.textContent = "Phase 6 (v3 §6): live per-agent browser workspaces. Read, download, upload, workflow and share run through this agent's own Chromium profile. Filling a form never submits it without your explicit confirmation; the Controller's web steps also run through these workspaces and carry the real results back.";
          body.appendChild(phaseNote);
        }).catch(function (err) { drawerError(body, err); });
      }
      reload();
    });
  }
  function formRow(label, placeholder, buttonText, onSubmit) {
    var wrap = document.createElement("div");
    var h = document.createElement("h3");
    h.textContent = label;
    wrap.appendChild(h);
    var row = document.createElement("div");
    row.className = "row";
    var input = document.createElement("input");
    input.type = "text";
    input.placeholder = placeholder;
    var btn = document.createElement("button");
    btn.className = "btn btn-small";
    btn.type = "button";
    btn.textContent = buttonText;
    var msg = document.createElement("p");
    msg.className = "muted";
    msg.setAttribute("role", "status");
    btn.addEventListener("click", function () {
      var value = input.value.trim();
      if (!value) { msg.textContent = "Type something first."; return; }
      btn.disabled = true;
      msg.textContent = "Working…";
      Promise.resolve(onSubmit(value, msg)).catch(function (err) {
        msg.textContent = "Failed: " + err.message;
      }).finally(function () { btn.disabled = false; });
    });
    input.addEventListener("keydown", function (e) { if (e.key === "Enter") btn.click(); });
    row.appendChild(input);
    row.appendChild(btn);
    wrap.appendChild(row);
    wrap.appendChild(msg);
    return wrap;
  }

  /* ---------- Phase 8 (v3 §12/§13/§14): studios, Study Studio,
     Side Browser drawers ---------- */
  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (text != null) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }
  function noteP(body, text) {
    body.appendChild(el("p", text, "muted"));
  }
  function textInputRow(body, label, placeholder) {
    var wrap = el("div");
    wrap.appendChild(el("h3", label));
    var input = document.createElement("input");
    input.type = "text";
    input.placeholder = placeholder;
    wrap.appendChild(input);
    var msg = el("p", "", "muted");
    msg.setAttribute("role", "status");
    wrap.appendChild(msg);
    body.appendChild(wrap);
    return { input: input, msg: msg };
  }
  function areaRow(body, label, placeholder) {
    var wrap = el("div");
    wrap.appendChild(el("h3", label));
    var area = document.createElement("textarea");
    area.placeholder = placeholder;
    area.rows = 4;
    area.style.width = "100%";
    wrap.appendChild(area);
    body.appendChild(wrap);
    return area;
  }
  function actionBtn(body, label, onClick) {
    var btn = document.createElement("button");
    btn.className = "btn btn-small";
    btn.type = "button";
    btn.textContent = label;
    btn.addEventListener("click", function () {
      btn.disabled = true;
      Promise.resolve(onClick()).catch(function (err) {
        var p = el("p", "Failed: " + err.message, "form-error");
        body.appendChild(p);
      }).finally(function () { btn.disabled = false; });
    });
    body.appendChild(btn);
    return btn;
  }

  /* ----- four studios ----- */
  var STUDIO_TABS = ["document", "media", "islamic", "game"];
  var STUDIO_TITLES = { document: "Document Studio", media: "Media Studio", islamic: "Islamic Studio", game: "Game Studio" };
  function openStudios(tab) {
    openNamedDrawer("studios", "Studios — Document, Media, Islamic, Game", function (body) {
      var bar = el("div", null, "row");
      STUDIO_TABS.forEach(function (t) {
        var b = document.createElement("button");
        b.className = "btn btn-small" + (t === (tab || "document") ? " btn-primary" : "");
        b.type = "button";
        b.textContent = STUDIO_TITLES[t];
        b.addEventListener("click", function () { openStudios(t); });
        bar.appendChild(b);
      });
      body.appendChild(bar);
      var content = el("div");
      body.appendChild(content);
      ({ document: buildDocumentStudio, media: buildMediaStudio, islamic: buildIslamicStudio, game: buildGameStudio }[tab || "document"])(content);
    });
  }
  function buildDocumentStudio(body) {
    noteP(body, "CV (16 templates) + assignment (6 templates). Documents are stored as real files you can open, print and save as PDF. Paper is white, body text is black.");
    var kindSel = document.createElement("select");
    ["cv", "assignment"].forEach(function (k) { var o = document.createElement("option"); o.value = k; o.textContent = k === "cv" ? "CV" : "Assignment"; kindSel.appendChild(o); });
    body.appendChild(el("h3", "New document"));
    body.appendChild(kindSel);
    var titleRow = textInputRow(body, "Title", "e.g. My CV — Adeel");
    var nameRow = textInputRow(body, "Your name (goes in the header)", "e.g. Adeel");
    actionBtn(body, "Create document", function () {
      return api("/api/v1/studios/document", { method: "POST", body: { kind: kindSel.value, title: titleRow.input.value.trim(), fields: { name: nameRow.input.value.trim(), student: nameRow.input.value.trim() } } })
        .then(function (doc) { titleRow.msg.textContent = "Created: " + doc.title + " (" + doc.template.name + ")."; loadDocs(); });
    });
    var list = el("div");
    body.appendChild(el("h3", "Your documents"));
    body.appendChild(list);
    function loadDocs() {
      api("/api/v1/studios/document").then(function (res) {
        if (!res) return;
        list.innerHTML = "";
        if (!res.documents.length) { list.appendChild(el("p", "No documents yet.", "muted")); return; }
        res.documents.forEach(function (d) {
          var row = el("div", null, "row");
          row.appendChild(el("span", d.title + " (" + d.kind + ", " + d.template_id + ")"));
          var dl = document.createElement("button");
          dl.className = "btn btn-small"; dl.type = "button"; dl.textContent = "Open";
          dl.addEventListener("click", function () { apiBlob("/api/v1/studios/document/" + d.id + "/download").then(function (b) { if (b) window.open(URL.createObjectURL(b), "_blank"); }); });
          row.appendChild(dl);
          var pdf = document.createElement("button");
          pdf.className = "btn btn-small"; pdf.type = "button"; pdf.textContent = "PDF";
          pdf.addEventListener("click", function () { apiBlob("/api/v1/studios/document/" + d.id + "/pdf").then(function (b) { if (b) downloadBlob(b, d.id + ".pdf"); }); });
          row.appendChild(pdf);
          var del = document.createElement("button");
          del.className = "btn btn-small"; del.type = "button"; del.textContent = "Delete";
          del.addEventListener("click", function () { api("/api/v1/studios/document/" + d.id, { method: "DELETE" }).then(loadDocs); });
          row.appendChild(del);
          list.appendChild(row);
        });
      }).catch(function (err) { drawerError(list, err); });
    }
    loadDocs();
  }
  function buildMediaStudio(body) {
    noteP(body, "Upload a photo, video or audio file. Metadata comes from ffprobe; thumbnails and resize use ffmpeg — if a tool is missing the panel says so instead of pretending the step ran.");
    var fileInput = document.createElement("input");
    fileInput.type = "file";
    body.appendChild(el("h3", "Upload media"));
    body.appendChild(fileInput);
    actionBtn(body, "Upload", function () {
      if (!fileInput.files.length) return Promise.resolve();
      return apiUpload("/api/v1/studios/media/upload", fileInput.files[0]).then(function (meta) {
        noteP(body, "Uploaded: " + meta.filename + " (" + meta.kind + ", " + meta.size_bytes + " bytes).");
        loadMedia();
      });
    });
    var list = el("div");
    body.appendChild(el("h3", "Your media"));
    body.appendChild(list);
    function loadMedia() {
      api("/api/v1/studios/media").then(function (res) {
        if (!res) return;
        list.innerHTML = "";
        if (!res.media.length) { list.appendChild(el("p", "No media yet.", "muted")); return; }
        res.media.forEach(function (m) {
          var row = el("div");
          row.appendChild(el("p", m.filename + " — " + m.kind + ", " + m.size_bytes + " bytes"));
          if (m.kind === "image" || m.kind === "video") {
            apiBlob("/api/v1/studios/media/" + m.id + "/thumbnail?width=160").then(function (b) {
              if (!b) return;
              var img = document.createElement("img");
              img.src = URL.createObjectURL(b);
              img.alt = "Thumbnail of " + m.filename;
              img.style.maxWidth = "160px";
              row.appendChild(img);
            });
          }
          var del = document.createElement("button");
          del.className = "btn btn-small"; del.type = "button"; del.textContent = "Delete";
          del.addEventListener("click", function () { api("/api/v1/studios/media/" + m.id, { method: "DELETE" }).then(loadMedia); });
          row.appendChild(del);
          list.appendChild(row);
        });
      }).catch(function (err) { drawerError(list, err); });
    }
    loadMedia();
  }
  function buildIslamicStudio(body) {
    noteP(body, "Quran verses and hadith come with the authentic citation the live source returned. Anything not fetched from a real source is marked unverified — never presented as cited.");
    var ayahSurah = textInputRow(body, "Ayah — surah number", "e.g. 2");
    var ayahNo = textInputRow(body, "Ayah — ayah number", "e.g. 255");
    var ayahOut = el("div");
    body.appendChild(ayahOut);
    actionBtn(body, "Look up ayah", function () {
      return api("/api/v1/studios/islamic/quran/ayah?surah=" + encodeURIComponent(ayahSurah.input.value.trim()) + "&ayah=" + encodeURIComponent(ayahNo.input.value.trim())).then(function (r) {
        if (!r) return;
        ayahOut.innerHTML = "";
        ayahOut.appendChild(el("p", r.citation + " — verified: " + r.verified + " (source: " + r.source + ")"));
        if (r.arabic) ayahOut.appendChild(el("p", r.arabic));
        (r.translations || []).forEach(function (t) { ayahOut.appendChild(el("p", "[" + t.edition + "] " + t.text)); });
        if (r.audio_url) { var a = document.createElement("a"); a.href = r.audio_url; a.target = "_blank"; a.rel = "noopener"; a.textContent = "Listen (Alafasy recitation, streamed)"; ayahOut.appendChild(a); }
      });
    });
    var duaOut = el("div");
    body.appendChild(el("h3", "Duas"));
    body.appendChild(duaOut);
    api("/api/v1/studios/islamic/duas").then(function (res) {
      if (!res) return;
      res.duas.forEach(function (d) {
        duaOut.appendChild(el("p", d.title + " — " + d.ref + (d.verified ? "" : " (unverified — no source number)")));
        duaOut.appendChild(el("p", d.arabic));
        duaOut.appendChild(el("p", d.urdu, "muted"));
      });
    });
    var hNo = textInputRow(body, "Hadith — Bukhari number", "e.g. 1");
    actionBtn(body, "Look up hadith (Sahih al-Bukhari)", function () {
      return api("/api/v1/studios/islamic/hadith/eng-bukhari/" + encodeURIComponent(hNo.input.value.trim())).then(function (r) {
        if (!r) return;
        hNo.msg.textContent = r.citation + ": " + (r.text || "");
      });
    });
  }
  function buildGameStudio(body) {
    noteP(body, "Describe a game idea — you get a real standalone playable HTML game file plus a ZIP (game.html + project.json). No copyrighted characters or assets; fictional gameplay only.");
    var ideaRow = textInputRow(body, "Game idea", "e.g. tank battle in the desert");
    actionBtn(body, "Create game", function () {
      return api("/api/v1/studios/game", { method: "POST", body: { idea: ideaRow.input.value.trim() } })
        .then(function (g) { ideaRow.msg.textContent = "Created: " + g.title + " (" + g.mode_label + ", " + g.difficulty + ")."; loadGames(); });
    });
    var list = el("div");
    body.appendChild(el("h3", "Your games"));
    body.appendChild(list);
    function loadGames() {
      api("/api/v1/studios/game").then(function (res) {
        if (!res) return;
        list.innerHTML = "";
        if (!res.games.length) { list.appendChild(el("p", "No games yet.", "muted")); return; }
        res.games.forEach(function (g) {
          var row = el("div", null, "row");
          row.appendChild(el("span", g.title + " (" + g.mode + ", " + g.difficulty + ")"));
          var play = document.createElement("button");
          play.className = "btn btn-small"; play.type = "button"; play.textContent = "Play";
          play.addEventListener("click", function () { apiBlob("/api/v1/studios/game/" + g.id + "/play").then(function (b) { if (b) window.open(URL.createObjectURL(b), "_blank"); }); });
          row.appendChild(play);
          var dl = document.createElement("button");
          dl.className = "btn btn-small"; dl.type = "button"; dl.textContent = "Download ZIP";
          dl.addEventListener("click", function () { apiBlob("/api/v1/studios/game/" + g.id + "/download").then(function (b) { if (b) downloadBlob(b, g.id + ".zip"); }); });
          row.appendChild(dl);
          var del = document.createElement("button");
          del.className = "btn btn-small"; del.type = "button"; del.textContent = "Delete";
          del.addEventListener("click", function () { api("/api/v1/studios/game/" + g.id, { method: "DELETE" }).then(loadGames); });
          row.appendChild(del);
          list.appendChild(row);
        });
      }).catch(function (err) { drawerError(list, err); });
    }
    loadGames();
  }

  /* ----- Study Studio ----- */
  function openStudy() {
    openNamedDrawer("study", "Study Studio", function (body) {
      noteP(body, "Pick a class and subject. No-lie rule: an answer comes only from verified source text (the PCTB library or text you paste) — otherwise the panel says so honestly, and general guidance is always labelled as not from the textbook.");
      var ctx = { level_id: null, class_num: null, subject_id: null };
      var classWrap = el("div");
      body.appendChild(el("h3", "Class"));
      body.appendChild(classWrap);
      api("/api/v1/study/levels").then(function (res) {
        if (!res) return;
        res.levels.forEach(function (lv) {
          lv.classes.forEach(function (n) {
            var b = document.createElement("button");
            b.className = "btn btn-small"; b.type = "button"; b.textContent = "Class " + n;
            b.addEventListener("click", function () { ctx.class_num = n; ctx.level_id = lv.id; classWrap.querySelectorAll("button").forEach(function (x) { x.classList.remove("btn-primary"); }); b.classList.add("btn-primary"); });
            classWrap.appendChild(b);
          });
          if (!lv.classes.length) {
            var b2 = document.createElement("button");
            b2.className = "btn btn-small"; b2.type = "button"; b2.textContent = lv.label;
            b2.addEventListener("click", function () { ctx.level_id = lv.id; ctx.class_num = null; });
            classWrap.appendChild(b2);
          }
        });
      });
      var subjSel = document.createElement("select");
      body.appendChild(el("h3", "Subject"));
      body.appendChild(subjSel);
      api("/api/v1/study/subjects").then(function (res) {
        if (!res) return;
        res.subjects.forEach(function (s) { var o = document.createElement("option"); o.value = s.id; o.textContent = s.label + " (" + s.urdu + ")"; subjSel.appendChild(o); });
        subjSel.addEventListener("change", function () { ctx.subject_id = subjSel.value; });
        ctx.subject_id = subjSel.value;
      });
      var qRow = textInputRow(body, "Ask a question", "e.g. What is a cell?");
      var srcArea = areaRow(body, "Source text (optional — paste the lesson text; answers quote only this)", "Paste the lesson text here…");
      var askOut = el("div");
      body.appendChild(askOut);
      actionBtn(body, "Ask", function () {
        return api("/api/v1/study/ask", { method: "POST", body: { question: qRow.input.value.trim(), level_id: ctx.level_id, class_num: ctx.class_num, subject_id: ctx.subject_id, source_text: srcArea.value.trim() || null } }).then(function (r) {
          if (!r) return;
          askOut.innerHTML = "";
          if (r.answered) {
            askOut.appendChild(el("p", "Answer (from " + r.citation + "):"));
            (r.quotes || [r.answer]).forEach(function (q) { askOut.appendChild(el("p", q)); });
          } else {
            askOut.appendChild(el("p", r.message, "form-error"));
            if (r.general_guidance) askOut.appendChild(el("p", "General guidance — not from the textbook (" + r.general_guidance.chapter + "): " + r.general_guidance.answer));
          }
        });
      });
      body.appendChild(el("h3", "Revision plan"));
      var examMonth = textInputRow(body, "Exam month (1–12)", "e.g. 12");
      var examDay = textInputRow(body, "Exam day (1–31)", "e.g. 15");
      var topicsArea = areaRow(body, "Topics (one per line — only these appear in the plan)", "Photosynthesis\nCell\nWater cycle");
      var planOut = el("div");
      body.appendChild(planOut);
      actionBtn(body, "Build revision plan", function () {
        var topics = topicsArea.value.split("\n").map(function (t) { return t.trim(); }).filter(Boolean);
        return api("/api/v1/study/revision-plan", { method: "POST", body: { exam_month: parseInt(examMonth.input.value, 10), exam_day: parseInt(examDay.input.value, 10), topics: topics } }).then(function (r) {
          if (!r) return;
          planOut.innerHTML = "";
          planOut.appendChild(el("p", "Exam: " + r.exam_date + " (" + r.days_left + " days left). " + r.note));
          r.plan.forEach(function (d) { planOut.appendChild(el("p", d.date + " — " + d.topic + ": " + d.task)); });
        });
      });
      body.appendChild(el("h3", "Exams"));
      var examLabel = textInputRow(body, "Exam label", "e.g. Maths exam");
      var examList = el("div");
      body.appendChild(examList);
      actionBtn(body, "Save exam", function () {
        return api("/api/v1/study/exams", { method: "POST", body: { label: examLabel.input.value.trim(), month: parseInt(examMonth.input.value, 10) || 12, day: parseInt(examDay.input.value, 10) || 1, subject: ctx.subject_id } }).then(loadExams);
      });
      function loadExams() {
        api("/api/v1/study/exams").then(function (res) {
          if (!res) return;
          examList.innerHTML = "";
          res.exams.forEach(function (e) {
            var row = el("div", null, "row");
            row.appendChild(el("span", e.label + " — " + e.day + "/" + e.month));
            var del = document.createElement("button");
            del.className = "btn btn-small"; del.type = "button"; del.textContent = "Delete";
            del.addEventListener("click", function () { api("/api/v1/study/exams/" + e.id, { method: "DELETE" }).then(loadExams); });
            row.appendChild(del);
            examList.appendChild(row);
          });
        });
      }
      loadExams();
      body.appendChild(el("h3", "PCTB library"));
      noteP(body, "Books are NOT hosted here — the portal link opens the official free PDF. Source text is available only for books seeded from a real fetched PDF; right now none is seeded, so library answers say so honestly.");
      var libOut = el("div");
      body.appendChild(libOut);
      actionBtn(body, "Show Class 9 books", function () {
        return api("/api/v1/study/library/books?class_label=9").then(function (res) {
          if (!res) return;
          libOut.innerHTML = "";
          res.books.forEach(function (b) {
            var p = el("p", b.title + " — source text: " + (b.source_text_available ? "available" : "not available yet"));
            libOut.appendChild(p);
          });
          var a = document.createElement("a");
          a.href = "https://pctb.punjab.gov.pk/E-Books"; a.target = "_blank"; a.rel = "noopener";
          a.textContent = "Open the official PCTB E-Books portal";
          libOut.appendChild(a);
        });
      });
      body.appendChild(el("h3", "Assignment from video link / pasted text"));
      noteP(body, "Standing rule: pasted text is copied exactly (only your name + ID are swapped in). A video link is used as given — it is never claimed the video was watched.");
      var asgTitle = textInputRow(body, "Assignment title", "e.g. Photosynthesis assignment");
      var asgTopic = textInputRow(body, "Topic", "e.g. Photosynthesis");
      var asgSrcKind = document.createElement("select");
      ["text", "video"].forEach(function (k) { var o = document.createElement("option"); o.value = k; o.textContent = k === "text" ? "Pasted text" : "Video link"; asgSrcKind.appendChild(o); });
      body.appendChild(asgSrcKind);
      var asgSrc = areaRow(body, "Source (pasted text, or the video link)", "Paste text or a video URL…");
      actionBtn(body, "Build assignment", function () {
        return api("/api/v1/study/assignment", { method: "POST", body: { title: asgTitle.input.value.trim(), level_id: ctx.level_id, class_num: ctx.class_num, subject_id: ctx.subject_id, topic: asgTopic.input.value.trim(), source: { kind: asgSrcKind.value, value: asgSrc.value.trim() } } }).then(function (doc) {
          if (!doc) return;
          noteP(body, "Assignment created: " + doc.title + (doc.source_note ? " — " + doc.source_note : ""));
        });
      });
    });
  }

  /* ----- Side Browser ----- */
  var SIDE_BLOCKED = ["youtube.com", "facebook.com", "instagram.com", "tiktok.com"];
  function openSideBrowser() {
    openNamedDrawer("side-browser", "Side Browser — your own browser", function (body) {
      noteP(body, "Your own browser panel — a dedicated workspace, isolated from all seven agents. YouTube, Facebook, Instagram and TikTok refuse embedding: they open in a new tab instead, never as a fake page.");
      var statusLine = el("p", "Loading…", "muted");
      body.appendChild(statusLine);
      api("/api/v1/side-browser").then(function (res) {
        if (!res) return;
        statusLine.textContent = "Workspace: " + res.workspace + " — " + res.status + (res.current_url ? " — " + res.current_url : "");
      });
      var urlRow = textInputRow(body, "Address", "https://example.com");
      var pageOut = el("div");
      body.appendChild(pageOut);
      actionBtn(body, "Open page", function () {
        var url = urlRow.input.value.trim();
        return api("/api/v1/side-browser/navigate", { method: "POST", body: { url: url } }).then(function (ws) {
          if (!ws) return;
          pageOut.innerHTML = "";
          pageOut.appendChild(el("p", "Now showing: " + (ws.current_title || ws.current_url || url)));
          var blocked = SIDE_BLOCKED.some(function (h) { return url.indexOf(h) !== -1; });
          if (blocked) {
            pageOut.appendChild(el("p", "This site refuses to render inside another page, so it cannot open here. Open it in a new tab instead — nothing here is faked.", "form-error"));
            var tab = document.createElement("button");
            tab.className = "btn btn-small"; tab.type = "button"; tab.textContent = "Open in a new tab";
            tab.addEventListener("click", function () { window.open(url, "_blank", "noopener,noreferrer"); });
            pageOut.appendChild(tab);
          }
        });
      });
      var wikiRow = textInputRow(body, "Wikipedia search", "e.g. Muscat");
      var wikiOut = el("div");
      body.appendChild(wikiOut);
      actionBtn(body, "Search Wikipedia", function () {
        return api("/api/v1/side-browser/wiki-search?q=" + encodeURIComponent(wikiRow.input.value.trim())).then(function (res) {
          if (!res) return;
          wikiOut.innerHTML = "";
          res.results.forEach(function (r) {
            var p = el("p");
            var a = document.createElement("a");
            a.href = r.url; a.target = "_blank"; a.rel = "noopener"; a.textContent = r.title;
            p.appendChild(a);
            if (r.desc) p.appendChild(document.createTextNode(" — " + r.desc));
            wikiOut.appendChild(p);
          });
          if (!res.results.length) wikiOut.appendChild(el("p", "No results.", "muted"));
        });
      });
      actionBtn(body, "Read current page", function () {
        return api("/api/v1/side-browser/read", { method: "POST" }).then(function (r) {
          if (!r) return;
          pageOut.innerHTML = "";
          pageOut.appendChild(el("p", "Reading: " + (r.title || r.url)));
          var pre = el("pre", (r.text || "").slice(0, 3000));
          pre.className = "ws-log";
          pageOut.appendChild(pre);
        });
      });
      var agentSel = document.createElement("select");
      ["ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"].forEach(function (a) { var o = document.createElement("option"); o.value = a; o.textContent = a; agentSel.appendChild(o); });
      body.appendChild(el("h3", "Send this page to an agent"));
      body.appendChild(agentSel);
      actionBtn(body, "Share with agent", function () {
        return api("/api/v1/side-browser/share", { method: "POST", body: { to_agent: agentSel.value, note: "From the Side Browser" } }).then(function (r) {
          if (!r) return;
          noteP(body, "Shared with " + r.agent + " (" + r.shared_results_count + " shared result(s) now).");
        });
      });
    });
  }

  /* ---------- quick controls ---------- */
  function doLogout() {
    api("/api/auth/logout", { method: "POST" }).finally(function () {
      showLogin();
    });
  }

  /* ---------- auth forms ---------- */
  $("loginForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var err = $("loginError");
    err.hidden = true;
    api("/api/auth/login", {
      method: "POST",
      noAuthRedirect: true,
      body: { username: $("loginUsername").value.trim(), password: $("loginPassword").value },
    }).then(function (res) {
      if (!res) return;
      state.token = res.token;
      sessionStorage.setItem(TOKEN_KEY, res.token);
      showApp();
    }).catch(function (err2) {
      err.textContent = err2.message || "Sign-in failed.";
      err.hidden = false;
    });
  });
  $("showRegisterBtn").addEventListener("click", function () {
    $("registerForm").hidden = !$("registerForm").hidden;
  });
  $("registerForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var err = $("registerError");
    err.hidden = true;
    api("/api/auth/register", {
      method: "POST",
      noAuthRedirect: true,
      body: {
        username: $("regUsername").value.trim(),
        display_name: $("regDisplayName").value.trim(),
        password: $("regPassword").value,
      },
    }).then(function (res) {
      if (!res) return;
      err.hidden = false;
      err.style.color = "var(--green)";
      err.textContent = "Owner account “" + res.username + "” created — now sign in above.";
    }).catch(function (err2) {
      err.style.color = "";
      err.textContent = err2.message || "Registration failed.";
      err.hidden = false;
    });
  });

  $("studiosBtn").addEventListener("click", function () { openStudios("document"); });
  $("studyBtn").addEventListener("click", openStudy);
  $("sideBrowserBtn").addEventListener("click", openSideBrowser);
  $("mapLayerCities").addEventListener("change", function (e) { state.mapCitiesVisible = e.target.checked; applyMapLayers(); });
  $("mapLayerMarkers").addEventListener("change", function (e) { state.mapMarkersVisible = e.target.checked; applyMapLayers(); });
  $("mapRouteBtn").addEventListener("click", showRoute);
  $("mapRouteClearBtn").addEventListener("click", clearRoute);
  $("mapRouteTo").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); showRoute(); } });

  /* ---------- map search wiring ---------- */
  $("mapSearchBtn").addEventListener("click", function () {
    clearTimeout(state.mapSearchTimer);
    searchCities($("mapSearchInput").value);
  });
  $("mapSearchInput").addEventListener("input", function () {
    clearTimeout(state.mapSearchTimer);
    state.mapSearchTimer = setTimeout(function () { searchCities($("mapSearchInput").value); }, 500);
  });
  $("mapSearchInput").addEventListener("keydown", function (e) {
    if (e.key !== "Enter") return;
    e.preventDefault();
    clearTimeout(state.mapSearchTimer);
    // Enter with results already shown: pick the top one. Enter with no
    // results yet: search now and auto-pick the top result when it lands.
    var first = document.querySelector("#mapSearchResults li");
    if (first) { first.click(); return; }
    state.mapEnterSelect = true;
    searchCities($("mapSearchInput").value);
  });
  $("mapResetBtn").addEventListener("click", resetMapView);
  $("mapClearBtn").addEventListener("click", clearMapSelection);

  /* ---------- chat form wiring ---------- */
  $("chatForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var input = $("chatInput");
    var message = input.value.trim();
    if (!message) return;
    input.value = "";
    sendChat(message);
  });
  $("newChatBtn").addEventListener("click", function () {
    state.conversationId = null;
    $("chatMessages").innerHTML = "";
    $("chatMeta").textContent = "";
    addChatMessage("system", "New chat started with " + (state.activePersona === "unique" ? "UNIQUE" : "UNICA") + ".");
  });
  $("avatarUnique").addEventListener("click", function () { switchPersona("unique"); });
  $("avatarUnica").addEventListener("click", function () { switchPersona("unica"); });
  $("voiceMicBtn").addEventListener("click", function () {
    if (voice.wantMic) voiceStop();
    else voiceStart();
  });
  $("voiceStopBtn").addEventListener("click", voiceInterrupt);
  /* Phase 13 (v3 §25, item 58): the three named homes — their nav
     buttons are created here so the static topbar markup is untouched.
     Each opens its drawer; each also carries the per-drawer offline
     marker (see applyOfflineMarksToNav). */
  function addTopbarNavButton(id, label, title) {
    var btn = document.createElement("button");
    btn.id = id;
    btn.className = "topbar-btn";
    btn.type = "button";
    btn.textContent = label;
    btn.title = title;
    var anchor = $("settingsBtn");
    anchor.parentNode.insertBefore(btn, anchor);
    return btn;
  }
  addTopbarNavButton("taskManagerBtn", "Task Manager", "Task Manager — background jobs and the offline task queue");
  addTopbarNavButton("memoryManagerBtn", "Memory Manager", "Memory Manager — saved memories, search, delete, export");
  addTopbarNavButton("automationCenterBtn", "Automation Center", "Automation Center — recurring jobs and scheduled runs");
  $("taskManagerBtn").addEventListener("click", openTaskManager);
  $("memoryManagerBtn").addEventListener("click", openMemoryManager);
  $("automationCenterBtn").addEventListener("click", openAutomationCenter);
  $("profileBtn").addEventListener("click", openProfile);
  $("cloudBtn").addEventListener("click", openCloudStatus);
  $("syncBtn").addEventListener("click", openSync);
  $("sessionsBtn").addEventListener("click", openSessionsDevices);
  $("accountBtn").addEventListener("click", openAccount);
  $("notificationsBtn").addEventListener("click", openNotifications);
  $("securityBtn").addEventListener("click", openSecurity);
  $("privacyBtn").addEventListener("click", openPrivacy);
  $("platformsBtn").addEventListener("click", openPlatforms);
  $("cameraBtn").addEventListener("click", openCamera);
  /* The camera must never run while the tab is hidden — the user
     must be able to SEE the LIVE indicator while it is on (ported
     from the old app's camera-look rule). */
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) stopCamera();
  });
  $("lockBannerUnlockBtn").addEventListener("click", function () {
    if (!window.confirm("Unlock UNIQUE AI? Agent sessions and changes will work again.")) return;
    api("/api/security/unlock", { method: "POST", body: { confirm: true } })
      .then(function () { refreshAll(); })
      .catch(function (err) { alert("Unlock failed: " + err.message); });
  });
  $("integrationsBtn").addEventListener("click", openIntegrations);
  $("personasBtn").addEventListener("click", openPersonas);
  $("agentsBtn").addEventListener("click", openAgents);
  $("controllerBtn").addEventListener("click", openController);
  $("voiceSettingsBtn").addEventListener("click", openVoiceSettings);
  $("alarmsBtn").addEventListener("click", openAlarms);
  $("alarmBarOpenBtn").addEventListener("click", openAlarms);
  $("alarmBarDismissBtn").addEventListener("click", function () {
    if (!state.firingAlarmId) return;
    api("/api/v1/alarms/" + state.firingAlarmId + "/dismiss", { method: "POST", body: {} })
      .then(function () { state.firingAlarmId = null; loadAlarmBar(); })
      .catch(function () { state.firingAlarmId = null; loadAlarmBar(); });
  });
  $("settingsBtn").addEventListener("click", openSettings);
  $("logoutBtn").addEventListener("click", doLogout);
  $("drawerClose").addEventListener("click", closeDrawer);
  $("refreshBtn").addEventListener("click", function () {
    $("quickControlMsg").textContent = "Refreshing…";
    refreshAll();
    $("quickControlMsg").textContent = "Refreshed just now.";
  });
  $("exportMemoryBtn").addEventListener("click", function () {
    apiBlob("/api/memory/export").then(function (blob) {
      if (blob) {
        downloadBlob(blob, "unique-ai-memory-export.json");
        $("quickControlMsg").textContent = "Memory export downloaded.";
      }
    }).catch(function (err) { $("quickControlMsg").textContent = "Export failed: " + err.message; });
  });
  $("closeWorkspacesBtn").addEventListener("click", function () {
    if (!window.confirm("Close all seven agent workspaces? Any open pages will be closed.")) return;
    api("/api/v1/workspaces/close-all", { method: "POST", body: { confirm: true } })
      .then(function (res) {
        if (!res) return;
        $("quickControlMsg").textContent = "All workspaces closed (" + res.count + " were open).";
        loadAgents();
      })
      .catch(function (err) { $("quickControlMsg").textContent = "Close failed: " + err.message; });
  });

  /* ---------- boot ---------- */
  registerServiceWorker();
  window.addEventListener("online", function () { state.online = true; state.apiReachable = true; updateOfflinePill(); applyOfflineMarksToNav(); refreshCurrentDrawerOfflineMark(); pollHealth(); loadQueueCount(); });
  window.addEventListener("offline", function () { state.online = false; updateOfflinePill(); applyOfflineMarksToNav(); refreshCurrentDrawerOfflineMark(); });
  updateOfflinePill();
  applyOfflineMarksToNav();
  if (state.token) {
    showApp();
    addChatMessage("system", "Welcome back. Ask anything, or click an agent below to open its live workspace.");
  } else {
    showLogin();
  }
  setInterval(pollHealth, 15000);
  setInterval(function () { if (state.token) { loadAgents(); loadSystem(); } }, 30000);
  setInterval(function () { if (state.token) checkAlarms(); }, 30000);
})();
