// UNIQUE AI — Electron main process (Master Plan 1, Phase 14, plan §13).
//
// Starts the real Python/FastAPI backend (backend/main.py) as a child
// process, waits for /health, then opens the dashboard in an app
// window. When the window closes, the backend is stopped.
//
// How the backend is found (in order):
//   1. UNIQUE_AI_PYTHON — explicit python binary (e.g. a venv python).
//   2. <app-root>/.venv/bin/python — the repo venv (dev / laptop install).
//   3. python3 on PATH.
// The backend is expected at <app-root>/backend/main.py, where
// <app-root> is the repo root in dev, or the unpacked app resources
// in a packaged build (extraResources / files in package.json).
// Port: UNIQUE_AI_PORT if set, else a free port in 5000–5999.
// The backend binds 127.0.0.1 only — it is never exposed on the LAN.
//
// No secrets here: the backend reads UNIQUE_AI_SECRET_KEY /
// GEMINI_API_KEY from the environment (or the repo .env) itself.

const { app, BrowserWindow, dialog } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const net = require("net");
const path = require("path");

const APP_ROOT = (() => {
  // Packaged: main.js lives in <resources>/app/deployment/electron/.
  // Dev: <repo>/deployment/electron/.
  let dir = __dirname;
  for (let i = 0; i < 5; i++) {
    if (fs.existsSync(path.join(dir, "backend", "main.py"))) return dir;
    dir = path.dirname(dir);
  }
  return path.resolve(__dirname, "..", "..", "..");
})();

const BACKEND_DIR = path.join(APP_ROOT, "backend");
let backend = null;
let backendPort = 0;

function findPython() {
  if (process.env.UNIQUE_AI_PYTHON && fs.existsSync(process.env.UNIQUE_AI_PYTHON)) {
    return process.env.UNIQUE_AI_PYTHON;
  }
  // Walk up from the app root: in dev the venv is <app-root>/.venv;
  // in a packaged build (…/deployment/electron/dist/linux-unpacked/
  // resources/app) the checkout venv is several levels up.
  let dir = APP_ROOT;
  for (let i = 0; i < 10; i++) {
    const venvPython = path.join(dir, ".venv", "bin", "python");
    if (fs.existsSync(venvPython)) return venvPython;
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return "python3";
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, "127.0.0.1", () => {
      const port = srv.address().port;
      srv.close(() => resolve(port));
    });
    srv.on("error", reject);
  });
}

function waitForHealth(port, timeoutMs = 60000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve) => {
    const tick = () => {
      http
        .get({ host: "127.0.0.1", port, path: "/health", timeout: 2000 }, (res) => {
          res.resume();
          if (res.statusCode === 200) return resolve(true);
          if (Date.now() < deadline) return setTimeout(tick, 500);
          resolve(false);
        })
        .on("error", () => {
          if (Date.now() < deadline) return setTimeout(tick, 500);
          resolve(false);
        });
    };
    tick();
  });
}

function startBackend(port) {
  const python = findPython();
  const env = { ...process.env };
  env.UNIQUE_AI_HOST = "127.0.0.1";
  env.UNIQUE_AI_PORT = String(port);
  // Default provider is mock unless the owner configured Gemini.
  if (!env.UNIQUE_AI_PROVIDER) env.UNIQUE_AI_PROVIDER = "mock";
  backend = spawn(
    python,
    ["-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", String(port)],
    { cwd: APP_ROOT, env, stdio: ["ignore", "pipe", "pipe"] }
  );
  backend.stdout.on("data", (d) => process.stdout.write(`[backend] ${d}`));
  backend.stderr.on("data", (d) => process.stderr.write(`[backend] ${d}`));
  backend.on("exit", (code) => {
    if (!app.isQuitting) {
      console.error(`Backend exited with code ${code}`);
    }
  });
  return backend;
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    title: "UNIQUE AI",
    backgroundColor: "#0a1128",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  win.loadURL(`http://127.0.0.1:${backendPort}/`);
  win.webContents.on("did-finish-load", () => {
    console.log(`UNIQUE AI window loaded dashboard from http://127.0.0.1:${backendPort}/`);
  });
  win.on("closed", () => {
    if (backend) backend.kill("SIGTERM");
  });
  return win;
}

app.whenReady().then(async () => {
  if (!fs.existsSync(path.join(BACKEND_DIR, "main.py"))) {
    dialog.showErrorBox(
      "UNIQUE AI — backend not found",
      `Could not find backend/main.py under ${APP_ROOT}.\n` +
        "Install per documentation/installation.md and try again."
    );
    app.quit();
    return;
  }
  backendPort = Number(process.env.UNIQUE_AI_PORT || 0) || (await freePort());
  console.log(`UNIQUE AI backend starting on http://127.0.0.1:${backendPort} (app root ${APP_ROOT})`);
  startBackend(backendPort);
  const ok = await waitForHealth(backendPort);
  if (!ok) {
    dialog.showErrorBox(
      "UNIQUE AI — backend did not start",
      "The Python backend did not answer /health within 60 seconds.\n" +
        "Check that the virtual environment is installed " +
        "(.venv/bin/pip install -r backend/requirements.txt) and that " +
        "UNIQUE_AI_SECRET_KEY is set (see documentation/installation.md). " +
        "If the venv lives elsewhere, set UNIQUE_AI_PYTHON to its python binary."
    );
    if (backend) backend.kill("SIGTERM");
    app.quit();
    return;
  }
  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (backend) backend.kill("SIGTERM");
  if (process.platform !== "darwin") app.quit();
});

app.on("before-quit", () => {
  app.isQuitting = true;
  if (backend) backend.kill("SIGTERM");
});
