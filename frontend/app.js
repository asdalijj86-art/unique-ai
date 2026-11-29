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
  }

  /* ---------- health / status pill ---------- */
  function pollHealth() {
    fetch("/health").then(function (res) {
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
    }).catch(function () {
      var pill = $("statusPill");
      pill.textContent = "Offline";
      pill.className = "status-pill status-offline";
      pill.title = "Backend unreachable";
    });
  }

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
    return api("/api/personas").then(function (list) {
      if (!list) return;
      state.personas = list;
      var active = list.find(function (p) { return p.is_active; });
      if (active) state.activePersona = active.name;
      markActivePersona();
    }).catch(function (err) { console.error(err); });
  }
  function switchPersona(name) {
    if (name === state.activePersona) return;
    api("/api/personas/switch", { method: "POST", body: { persona: name } })
      .then(function (res) {
        if (!res) return;
        state.activePersona = res.active_persona;
        state.conversationId = null;
        markActivePersona();
        addChatMessage("system", "Now talking with " + res.display_name + ". Conversation memory is shared — nothing was lost.");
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
        "<dt>Conversations</dt><dd>" + s.counts.conversations + "</dd>" +
        "<dt>Open agent tasks</dt><dd>" + s.counts.open_agent_tasks + "</dd>";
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
    loadHistory();
    loadNotifCount();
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

  /* ---------- drawer ---------- */
  function openDrawer(title, build) {
    $("drawerTitle").textContent = title;
    var body = $("drawerBody");
    body.innerHTML = "";
    build(body);
    $("drawer").hidden = false;
  }
  function closeDrawer() { $("drawer").hidden = true; }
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
    openDrawer("Profile", function (body) {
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
    openDrawer("Notifications", function (body) {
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
  function openVoiceSettings() {
    openDrawer("Voice settings", function (body) {
      api("/api/personas").then(function (list) {
        if (!list) return;
        list.forEach(function (p) {
          var h = document.createElement("h3");
          h.textContent = p.display_name + (p.is_active ? " (active)" : "");
          body.appendChild(h);
          kvRow(body, "Voice", p.voice.voice_id);
          kvRow(body, "Provider", p.voice.provider);
          kvRow(body, "Language", p.voice.language);
          kvRow(body, "Gender", p.voice.gender);
        });
        var p = document.createElement("p");
        p.className = "muted";
        p.textContent = "These are the configured voices. Streaming speech-to-text, text-to-speech, speed and volume controls arrive with the voice system in Phase 11 — there is no voice conversation button yet because the audio pipeline does not exist.";
        body.appendChild(p);
      }).catch(function (err) { drawerError(body, err); });
    });
  }
  function openSettings() {
    openDrawer("Settings", function (body) {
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

  /* ---------- agent workspace drawer ---------- */
  function openWorkspace(agent) {
    openDrawer(agent + " — live workspace", function (body) {
      var status = document.createElement("p");
      status.className = "muted";
      status.textContent = "Loading workspace…";
      body.appendChild(status);
      function reload() {
        api("/api/workspaces/" + agent).then(function (ws) {
          if (!ws) return;
          body.innerHTML = "";
          kvRow(body, "Status", ws.status);
          kvRow(body, "Current page", ws.current_title || "—");
          kvRow(body, "Current URL", ws.current_url || "—");
          kvRow(body, "Current task", ws.current_task || "—");
          if (ws.last_error) kvRow(body, "Last error", ws.last_error);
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
            return api("/api/workspaces/" + agent + "/navigate", { method: "POST", body: { url: value } })
              .then(function () { msg.textContent = "Page loading in " + agent + "’s workspace…"; reload(); });
          }));
          // Search form (real search in this agent's own browser)
          body.appendChild(formRow("Search the web", "Search query", "Search", function (value, msg) {
            msg.textContent = "Searching…";
            return api("/api/workspaces/" + agent + "/search", { method: "POST", body: { query: value } })
              .then(function (res) { msg.textContent = "Found " + res.result_count + " results via " + res.engine + "."; reload(); });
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
            apiBlob("/api/workspaces/" + agent + "/screenshot").then(function (blob) {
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
            api("/api/workspaces/" + agent + "/close", { method: "POST" })
              .then(function () { loadAgents(); reload(); })
              .catch(function (err) { alert("Close failed: " + err.message); });
          });
          row.appendChild(shotBtn);
          row.appendChild(closeBtn);
          body.appendChild(row);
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

  /* ---------- wiring ---------- */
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
  $("profileBtn").addEventListener("click", openProfile);
  $("notificationsBtn").addEventListener("click", openNotifications);
  $("voiceSettingsBtn").addEventListener("click", openVoiceSettings);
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
    var names = ["ORION", "NOVA", "PIXEL", "ATLAS", "NEXUS", "QUANTUM", "CHRONOS"];
    Promise.all(names.map(function (n) {
      return api("/api/workspaces/" + n + "/close", { method: "POST" }).catch(function () { return null; });
    })).then(function () {
      $("quickControlMsg").textContent = "All workspaces closed.";
      loadAgents();
    });
  });

  /* ---------- boot ---------- */
  if (state.token) {
    showApp();
    addChatMessage("system", "Welcome back. Ask anything, or click an agent below to open its live workspace.");
  } else {
    showLogin();
  }
  setInterval(pollHealth, 15000);
  setInterval(function () { if (state.token) { loadAgents(); loadSystem(); } }, 30000);
})();
