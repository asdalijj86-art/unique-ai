// UNIQUE AI — Electron preload (Master Plan 1, Phase 14; Phase 10
// of Master Plan 2 adds one read-only value).
//
// The dashboard needs no Node APIs — it talks to the backend only
// over HTTP on 127.0.0.1, exactly like the browser version. The one
// exception is the platform identity the dashboard reports to
// GET /api/v1/platforms/detect: `window.uniqueAI.platform`
// (Node `process.platform`: "win32" / "darwin" / "linux") and the
// Electron version. Those two strings are the only thing exposed;
// no file, shell or Node access is bridged. contextIsolation +
// sandbox stay on.

const { contextBridge } = require("electron");

// Read-only platform identity for /api/v1/platforms/detect (Phase 10).
contextBridge.exposeInMainWorld("uniqueAI", {
  platform: process.platform,
  electronVersion: process.versions.electron || null,
});
