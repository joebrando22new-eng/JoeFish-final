'use strict';

const {
  app,
  BrowserWindow,
  protocol,
  session,
  shell,
  Menu,
  desktopCapturer,
  ipcMain,
  globalShortcut,
  screen,
  crashReporter,
  Tray,
  nativeImage,
  systemPreferences,
  dialog,
} = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const crypto = require('crypto');
const { spawn } = require('child_process');
const { pathToFileURL } = require('url');

const { EngineClient } = require('./lib/engine-client.cjs');
const { BridgeClient } = require('./lib/bridge-client.cjs');
const { scanRoiWithWindowsOcr } = require('./lib/ocr.cjs');
const { createVoiceController } = require('./lib/voice.cjs');
const { createHotkeyManager, exportProfile, importProfile } = require('./lib/hotkeys.cjs');
const { createLogger } = require('./lib/logger.cjs');
const validation = require('./lib/validation.cjs');
const diagnosticsLib = require('./lib/diagnostics.cjs');

// Register a privileged custom scheme so the bundled Vite app runs in a
// secure context (enabling camera access, screen/window capture, Web Audio,
// IndexedDB, and localStorage) without opening any local TCP port.
protocol.registerSchemesAsPrivileged([
  {
    scheme: 'app',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
    },
  },
]);

// Keep Chromium diagnostic logging out of the install dir (no debug.log) and
// log main-process failures instead of dying silently on stray rejections.
app.commandLine.appendSwitch('disable-logging');
app.commandLine.appendSwitch('log-level', '3');
if (process.env.JOEFISH_DISABLE_GPU === '1') app.commandLine.appendSwitch('disable-gpu');
let mainLogger = createLogger({ dir: null });
process.on('unhandledRejection', (err) =>
  mainLogger.error('unhandledRejection', { message: String((err && err.message) || err) })
);
process.on('uncaughtException', (err) =>
  mainLogger.error('uncaughtException', { message: String((err && err.message) || err) })
);

const APP_SCHEME = 'app';
const APP_HOST = 'joefish';
const APP_ORIGIN = `${APP_SCHEME}://${APP_HOST}`;
const DIST_DIR = path.join(__dirname, '..', 'dist');
const DIST_ROOT = path.resolve(DIST_DIR);
const PICKER_TITLE = 'Select Live Window or Screen — JoeFi$h';
// Locked-down CSP for the bundled app://joefish document. Only the local Vite
// bundle, local/data/blob media, Google Fonts, and the user-configured Gemini
// call are allowed; no remote scripts, frames, objects, or eval.
const APP_CSP = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "font-src 'self' data:",
  "img-src 'self' data: blob:",
  "media-src 'self' blob: mediastream:",
  "connect-src 'self' data: blob: https://generativelanguage.googleapis.com",
  "worker-src 'self' blob:",
  "object-src 'none'",
  "base-uri 'none'",
  "frame-src 'none'",
].join('; ');

let mainWindow = null;
let savedNormalBounds = null;
let isMiniHudActive = false;
let isQuitting = false;
let totalNativeShotsDispatched = 0;
let featureFlags = { ...diagnosticsLib.DEFAULT_FLAGS };
let tray = null;
let heartbeatTimer = null;
let bridgeKeepaliveTimer = null;
let lastFireAt = 0;
const fireGuard = new validation.FireGuard(120);
const engineStepLimiter = new validation.RateLimiter(10, 1000);

let lastPickedSource = {
  id: '',
  name: '',
  kind: 'window',
  hwnd: 0,
  screenIndex: 0,
};
let savedAutoSource = null;
let autoHookArmed = true;

function loadLastSource() {
  try {
    const s = JSON.parse(fs.readFileSync(path.join(app.getPath('userData'), 'last-source.json'), 'utf8'));
    if (s && typeof s.id === 'string' && s.id) return s;
  } catch {}
  return null;
}

function saveLastSource(src) {
  try {
    if (!src || !src.id) return;
    const rec = {
      id: src.id,
      name: src.name || '',
      kind: src.kind || 'window',
      hwnd: Number(src.hwnd) || 0,
      screenIndex: Number(src.screenIndex) || 0,
      savedAt: Date.now(),
    };
    fs.mkdirSync(app.getPath('userData'), { recursive: true });
    fs.writeFileSync(path.join(app.getPath('userData'), 'last-source.json'), JSON.stringify(rec));
    savedAutoSource = rec;
  } catch {}
}

async function tryAutoHookClick() {
  if (!mainWindow || mainWindow.isDestroyed() || !savedAutoSource) return false;
  try {
    const label = await mainWindow.webContents.executeJavaScript(`(() => {
      const btns = [...document.querySelectorAll('button')];
      const b =
        btns.find((x) => (x.textContent || '').trim() === '[1] Hook' && !x.disabled) ||
        btns.find((x) => /Pick Live Window/.test(x.textContent || '') && !x.disabled) ||
        btns.find((x) => {
          const t = x.textContent || '';
          return t.includes('Hook') && !t.includes('Simulated') && !x.disabled;
        });
      if (!b) return null;
      b.scrollIntoView();
      b.click();
      return (b.textContent || '').trim().slice(0, 60);
    })()`);
    if (label) {
      mainLogger.event('auto-hook-click', { label });
      return true;
    }
  } catch {}
  return false;
}

// Enforce single instance on Windows so desktop shortcut re-focuses existing window
const gotTheLock = app.requestSingleInstanceLock();
if (!gotTheLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
}

// ---------------------------------------------------------------------------
// Trust boundary helpers
// ---------------------------------------------------------------------------
function isTrustedAppUrl(rawUrl) {
  if (!rawUrl || typeof rawUrl !== 'string') return false;
  try {
    const u = new URL(rawUrl);
    return u.protocol === `${APP_SCHEME}:` && u.host === APP_HOST;
  } catch {
    return false;
  }
}

function isTrustedAppSender(event) {
  try {
    if (!event || !event.senderFrame || !event.sender) return false;
    if (event.senderFrame !== event.sender.mainFrame) return false;
    return isTrustedAppUrl(event.senderFrame.url);
  } catch {
    return false;
  }
}

/** Register an ipcMain.handle channel that only answers the bundled app://joefish main frame. */
function handleApp(channel, handler) {
  ipcMain.handle(channel, (event, ...args) => {
    if (!isTrustedAppSender(event)) {
      return { ok: false, error: 'UNTRUSTED_SENDER' };
    }
    return handler(event, ...args);
  });
}

function clampNum(v, dflt, min, max) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : dflt;
}

function validMode(m, dflt) {
  return typeof m === 'string' && /^[A-Z][A-Z_]{2,31}$/.test(m) ? m : dflt;
}

/** Clamp/validate renderer shot payloads before they reach the native bridge. */
function sanitizeShotPayload(payload, defaults) {
  const p = payload && typeof payload === 'object' ? payload : {};
  p.normX = clampNum(p.normX, defaults.normX, 0, 1);
  p.normY = clampNum(p.normY, defaults.normY, 0, 1);
  p.turretNormX = clampNum(p.turretNormX, 0.5, 0, 1);
  p.turretNormY = clampNum(p.turretNormY, 0.9, 0, 1);
  p.dwellMs = clampNum(p.dwellMs, defaults.dwellMs, 0, 500);
  p.jitterPx = clampNum(p.jitterPx, defaults.jitterPx, 0, 50);
  p.marginLeft = clampNum(p.marginLeft, 0.058, 0, 0.9);
  p.marginTop = clampNum(p.marginTop, 0.12, 0, 0.9);
  p.marginRight = clampNum(p.marginRight, 0.18, 0, 0.9);
  p.marginBottom = clampNum(p.marginBottom, 0.24, 0, 0.9);
  p.mode = validMode(p.mode, defaults.mode);
  p.customTitle = typeof p.customTitle === 'string' ? p.customTitle.slice(0, 256) : '';
  return p;
}

// ---------------------------------------------------------------------------
// Native process clients (Win32 bridge + Section 3 engine daemon)
// ---------------------------------------------------------------------------
function resolveBridgeExecutable() {
  const candidates = [
    path.join(process.resourcesPath || '', 'bin', 'joefish-win32-bridge.exe'),
    path.join(__dirname, '..', '..', 'resources-bin', 'joefish-win32-bridge.exe'),
    path.join(__dirname, '..', 'build', 'bin', 'joefish-win32-bridge.exe'),
  ];
  for (const p of candidates) {
    if (p && fs.existsSync(p)) return p;
  }
  return null;
}

function isBridgeSupported() {
  return process.platform === 'win32' || process.env.JOEFISH_FORCE_WINE_BRIDGE === '1';
}

function resolveEngineExecutable() {
  const candidates = [
    path.join(process.resourcesPath || '', 'bin', 'engine', 'joefish-engine.exe'),
    path.join(__dirname, '..', '..', 'resources-bin', 'engine', 'joefish-engine.exe'),
    path.join(__dirname, '..', 'build', 'bin', 'engine', 'joefish-engine.exe'),
  ];
  for (const p of candidates) {
    if (p && fs.existsSync(p)) return p;
  }
  return null;
}

function engineStateDir() {
  return path.join(app.getPath('userData'), 'engine');
}

function sha256FileSync(p) {
  try {
    return crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');
  } catch {
    return null;
  }
}

function countFilesInDir(dir) {
  try {
    let n = 0;
    const walk = (d) => {
      for (const e of fs.readdirSync(d, { withFileTypes: true })) {
        if (e.isDirectory()) walk(path.join(d, e.name));
        else n += 1;
      }
    };
    walk(dir);
    return n;
  } catch {
    return null;
  }
}

function loadWindowState() {
  try {
    const s = JSON.parse(fs.readFileSync(path.join(app.getPath('userData'), 'window-state.json'), 'utf8'));
    if (s && Number.isFinite(s.width) && s.width >= 1024 && Number.isFinite(s.height) && s.height >= 680) return s;
  } catch {}
  return null;
}

function saveWindowState() {
  try {
    if (!mainWindow || mainWindow.isDestroyed() || isMiniHudActive) return;
    fs.mkdirSync(app.getPath('userData'), { recursive: true });
    fs.writeFileSync(path.join(app.getPath('userData'), 'window-state.json'), JSON.stringify(mainWindow.getBounds()));
  } catch {}
}

function writeHeartbeat() {
  try {
    const dir = app.getPath('userData');
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(
      path.join(dir, 'status.json'),
      JSON.stringify({
        pid: process.pid,
        ts: Date.now(),
        version: app.getVersion(),
        engineRunning: engineClient.isRunning(),
        bridgeRunning: bridgeClient.isRunning(),
      })
    );
  } catch {}
}

function mediaAccessStatus(media) {
  try {
    if (systemPreferences && typeof systemPreferences.getMediaAccessStatus === 'function') {
      return systemPreferences.getMediaAccessStatus(media);
    }
  } catch {}
  return 'unknown';
}

function collectDiagnostics() {
  const engineExe = resolveEngineExecutable();
  const bridgeExe = resolveBridgeExecutable();
  let permissions = {};
  try {
    permissions = {
      camera: mediaAccessStatus('camera'),
      microphone: mediaAccessStatus('microphone'),
      screen: mediaAccessStatus('screen'),
    };
  } catch {}
  return diagnosticsLib.buildDiagnostics({
    appVersion: app.getVersion(),
    electronVersion: process.versions.electron,
    chromeVersion: process.versions.chrome,
    nodeVersion: process.versions.node,
    userDataDir: app.getPath('userData'),
    stateDir: engineStateDir(),
    logPath: mainLogger.getLogPath(),
    engineExe,
    engineSha256: engineExe ? sha256FileSync(engineExe) : null,
    engineFiles: engineExe ? countFilesInDir(path.dirname(engineExe)) : null,
    bridgeExe,
    bridgeSha256: bridgeExe ? sha256FileSync(bridgeExe) : null,
    bridgeVersion: bridgeClient.getVersion(),
    bridgeStats: bridgeClient.getStats(),
    bridgeStderrTail: bridgeClient.getStderrTail(),
    permissions,
    hotkeyConflicts: hotkeyManager.getConflicts(),
    hotkeyHistory: hotkeyManager.getHistory(),
    flags: featureFlags,
    updateFeedUrl: featureFlags.updateFeedUrl || '',
    homeDir: os.homedir(),
  });
}

function exportSupportBundle() {
  try {
    const bundle = collectDiagnostics();
    let logTail = '';
    try {
      const lp = mainLogger.getLogPath();
      if (lp && fs.existsSync(lp)) logTail = fs.readFileSync(lp, 'utf8').split('\n').slice(-200).join('\n');
    } catch {}
    bundle.logTail = diagnosticsLib.redactText(logTail, os.homedir());
    const dir = path.join(app.getPath('userData'), 'support');
    fs.mkdirSync(dir, { recursive: true });
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const file = path.join(dir, `support-${stamp}.json`);
    const text = JSON.stringify(bundle, null, 2);
    fs.writeFileSync(file, text);
    mainLogger.info('support-bundle-exported', { file, bytes: text.length });
    return { ok: true, path: file, bytes: text.length };
  } catch (err) {
    return { ok: false, error: String((err && err.message) || err) };
  }
}

let focusPollerProc = null;
let focusWasLost = false;

function ensureFocusPoller() {
  if (!featureFlags.autoReleaseOnFocusLoss || focusPollerProc) return;
  if (!lastPickedSource.hwnd) return;
  const psScript = [
    'Add-Type -Namespace Win32 -Name Native -MemberDefinition "[DllImport(\\"user32.dll\\")] public static extern System.IntPtr GetForegroundWindow();"',
    'while ($true) { try { [Console]::Out.WriteLine([Win32.Native]::GetForegroundWindow().ToInt64()) } catch {} Start-Sleep -Milliseconds 500 }',
  ].join('\n');
  try {
    focusPollerProc = spawn(
      'powershell.exe',
      ['-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', psScript],
      { windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] }
    );
  } catch {
    focusPollerProc = null;
    return;
  }
  let buf = '';
  focusPollerProc.stdout.on('data', (chunk) => {
    buf += chunk.toString();
    let idx;
    while ((idx = buf.indexOf('\n')) !== -1) {
      const line = buf.slice(0, idx).trim();
      buf = buf.slice(idx + 1);
      const fg = Number(line);
      if (!Number.isFinite(fg) || fg <= 0) continue;
      const picked = lastPickedSource.hwnd || 0;
      if (!picked) {
        focusWasLost = false;
        continue;
      }
      if (fg === picked) {
        focusWasLost = false;
      } else if (!focusWasLost) {
        focusWasLost = true;
        mainLogger.event('focus-lost-release', { picked, foreground: fg });
        bridgeClient.send({ cmd: 'release' }).catch(() => {});
        if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('desktop:global-hotkey', 'STOP');
      }
    }
  });
  focusPollerProc.on('exit', () => {
    focusPollerProc = null;
  });
  focusPollerProc.on('error', () => {
    focusPollerProc = null;
  });
}

function stopFocusPoller() {
  if (focusPollerProc) {
    try {
      focusPollerProc.kill();
    } catch {}
    focusPollerProc = null;
  }
}

async function checkForUpdates() {
  const feed = (featureFlags.updateFeedUrl || '').replace(/\/+$/, '');
  if (!feed) return { ok: true, checked: false, reason: 'no-feed', current: app.getVersion() };
  try {
    const resp = await fetch(`${feed}/update.json`);
    if (!resp.ok) return { ok: false, checked: true, error: 'HTTP ' + resp.status, current: app.getVersion() };
    const meta = await resp.json();
    const updateAvailable = diagnosticsLib.compareVersions(meta.version, app.getVersion()) > 0;
    if (updateAvailable && mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('desktop:update-available', meta);
    }
    return { ok: true, checked: true, updateAvailable, latest: meta.version || null, current: app.getVersion() };
  } catch (err) {
    return { ok: false, checked: true, error: String((err && err.message) || err), current: app.getVersion() };
  }
}

const bridgeClient = new BridgeClient({
  isSupported: isBridgeSupported,
  resolveExecutable: resolveBridgeExecutable,
});

const engineClient = new EngineClient({
  isSupported: () => process.platform === 'win32',
  resolveExecutable: resolveEngineExecutable,
  getStateDir: engineStateDir,
});

// ---------------------------------------------------------------------------
// Global OS-Wide Hotkeys, Voice Triggers, OCR
// ---------------------------------------------------------------------------
const hotkeyManager = createHotkeyManager({
  globalShortcut,
  getMainWindow: () => mainWindow,
  releaseInput: () => bridgeClient.send({ cmd: 'release' }),
});

const voiceController = createVoiceController({
  releaseInput: () => bridgeClient.send({ cmd: 'release' }),
  sendToRenderer: (channel, payload) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send(channel, payload);
    }
  },
});

// ---------------------------------------------------------------------------
// Bundled Vite Static Server (app://joefish)
// ---------------------------------------------------------------------------
function resolveDistFile(requestUrl) {
  const indexPath = path.join(DIST_ROOT, 'index.html');
  let pathname;
  try {
    const parsed = new URL(requestUrl);
    pathname = decodeURIComponent(parsed.pathname || '/');
    if (pathname === '/' || pathname === '') pathname = '/index.html';
    const normalized = path.normalize(pathname).replace(/^([/\\])+/, '');
    const candidate = path.resolve(DIST_ROOT, normalized);
    const rel = path.relative(DIST_ROOT, candidate);
    if (rel.startsWith('..') || path.isAbsolute(rel)) return indexPath;
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
    return indexPath;
  } catch {
    return indexPath;
  }
}

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.webp': 'image/webp',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.wav': 'audio/wav',
  '.mp3': 'audio/mpeg',
};

function getMimeType(filePath) {
  const ext = path.extname(filePath).toLowerCase();
  return MIME_TYPES[ext] || 'application/octet-stream';
}

function buildAppMenu() {
  const template = [
    {
      label: 'File',
      submenu: [
        { role: 'reload' },
        { role: 'forceReload' },
        { type: 'separator' },
        { role: 'quit' },
      ],
    },
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' },
        { role: 'redo' },
        { type: 'separator' },
        { role: 'cut' },
        { role: 'copy' },
        { role: 'paste' },
        { role: 'selectAll' },
      ],
    },
    {
      label: 'View',
      submenu: [
        { role: 'resetZoom' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { type: 'separator' },
        { role: 'togglefullscreen' },
        { type: 'separator' },
        ...(process.env.JOEFISH_ENABLE_DEVTOOLS === '1' || featureFlags.enableDevTools
          ? [{ role: 'toggleDevTools' }]
          : []),
      ],
    },
    {
      label: 'Window',
      submenu: [{ role: 'minimize' }, { role: 'close' }],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createMainWindow() {
  const iconPath = path.join(__dirname, '..', 'build', 'icon.png');
  const savedState = loadWindowState();

  mainWindow = new BrowserWindow({
    title: 'JoeFi$h 2.0 — Tactical Fish Table Command',
    x: savedState && Number.isFinite(savedState.x) ? savedState.x : undefined,
    y: savedState && Number.isFinite(savedState.y) ? savedState.y : undefined,
    width: savedState ? savedState.width : 1440,
    height: savedState ? savedState.height : 900,
    minWidth: 1024,
    minHeight: 680,
    backgroundColor: '#070B12',
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    show: false,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      backgroundThrottling: false,
    },
  });

  mainWindow.once('ready-to-show', () => {
    mainWindow.show();
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isTrustedAppUrl(url)) {
      return { action: 'allow' };
    }
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url).catch(() => {});
    }
    return { action: 'deny' };
  });

  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (isTrustedAppUrl(url)) return;
    event.preventDefault();
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url).catch(() => {});
    }
  });

  mainWindow.webContents.on('will-redirect', (event, url) => {
    if (isTrustedAppUrl(url)) return;
    event.preventDefault();
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url).catch(() => {});
    }
  });

  mainWindow.webContents.on('will-attach-webview', (event) => {
    event.preventDefault();
  });

  mainWindow.on('close', () => saveWindowState());

  // Renderer crash or main-window teardown must not leave the mouse button
  // down: release input immediately (Hard Rule #6 applies here too).
  mainWindow.webContents.on('render-process-gone', (_event, _details) => {
    try {
      bridgeClient.send({ cmd: 'release' }, 500).catch(() => {});
    } catch {}
  });

  mainWindow.on('closed', () => {
    try {
      bridgeClient.send({ cmd: 'release' }, 500).catch(() => {});
    } catch {}
    mainWindow = null;
  });

  mainWindow.webContents.on('did-finish-load', () => {
    try {
      mainWindow.webContents
        .executeJavaScript(
          featureFlags.offlineMode
            ? `localStorage.setItem('jf-offline-mode','1')`
            : `localStorage.removeItem('jf-offline-mode')`
        )
        .catch(() => {});
    } catch {}
    if (featureFlags.autoHookOnLaunch && savedAutoSource && autoHookArmed) {
      let attempts = 0;
      const tryClick = async () => {
        attempts += 1;
        if (await tryAutoHookClick()) return;
        if (attempts < 8) setTimeout(tryClick, 1500).unref?.();
        else mainLogger.event('auto-hook-click-exhausted', { attempts });
      };
      setTimeout(tryClick, 1500).unref?.();
    }
  });

  mainWindow.loadURL(`${APP_ORIGIN}/`);
}

function setMiniHud(enabled) {
  if (!mainWindow || mainWindow.isDestroyed()) return { ok: false, isMiniHud: false };
  if (enabled && !isMiniHudActive) {
    savedNormalBounds = mainWindow.getBounds();
    isMiniHudActive = true;
    const wa = screen.getPrimaryDisplay().workArea;
    const pillW = Math.min(860, Math.max(640, Math.round(wa.width * 0.56)));
    const pillH = 64;
    mainWindow.setAlwaysOnTop(true, 'screen-saver');
    mainWindow.setMinimumSize(520, 56);
    mainWindow.setBounds({
      width: pillW,
      height: pillH,
      x: Math.round(wa.x + (wa.width - pillW) / 2),
      y: Math.round(wa.y + wa.height - pillH - 8),
    });
  } else if (!enabled && isMiniHudActive) {
    isMiniHudActive = false;
    mainWindow.setAlwaysOnTop(false);
    mainWindow.setMinimumSize(1024, 680);
    if (savedNormalBounds) {
      mainWindow.setBounds(savedNormalBounds);
    } else {
      mainWindow.setBounds({ width: 1440, height: 900 });
      mainWindow.center();
    }
  }
  return { ok: true, isMiniHud: isMiniHudActive };
}

function focusMainWindow() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
  }
}

function createTray() {
  try {
    const iconPath = path.join(__dirname, '..', 'build', 'icon.png');
    const icon = nativeImage.createFromPath(iconPath);
    tray = new Tray(icon.resize({ width: 16, height: 16 }));
    tray.setToolTip('JoeFi$h 2.0');
    const menu = Menu.buildFromTemplate([
      { label: 'Show Window', click: () => focusMainWindow() },
      { label: 'Start Bot', click: () => mainWindow && !mainWindow.isDestroyed() && mainWindow.webContents.send('desktop:global-hotkey', 'START') },
      {
        label: 'Stop Bot',
        click: () => {
          bridgeClient.send({ cmd: 'release' }).catch(() => {});
          if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('desktop:global-hotkey', 'STOP');
        },
      },
      { label: 'Toggle Mini HUD', click: () => setMiniHud(!isMiniHudActive) },
      { type: 'separator' },
      { label: 'Quit', click: () => app.quit() },
    ]);
    tray.setContextMenu(menu);
    tray.on('click', () => focusMainWindow());
  } catch (err) {
    console.warn('[Tray] unavailable:', err && err.message ? err.message : err);
    tray = null;
  }
}

// ---------------------------------------------------------------------------
// Capture source enumeration (used by desktop picker + display media handler)
// ---------------------------------------------------------------------------
let latestSourcesCache = { at: 0, data: null };
let latestSourcesById = new Map();
let pendingPickerFinish = null;

function invalidateSources() {
  latestSourcesCache = { at: 0, data: null };
  latestSourcesById = new Map();
}

async function fetchCaptureSources() {
  if (latestSourcesCache.data && Date.now() - latestSourcesCache.at < 5000) return latestSourcesCache.data;
  const scaleFactor = Math.min(2, Math.max(1, screen.getPrimaryDisplay().scaleFactor || 1));
  const thumbW = Math.round(320 * scaleFactor);
  const sources = await desktopCapturer.getSources({
    types: ['window', 'screen'],
    thumbnailSize: { width: thumbW, height: Math.round((thumbW * 9) / 16) },
    fetchWindowIcons: true,
  });

  latestSourcesById = new Map();
  const serialized = [];

  for (const src of sources) {
    const name = (src.name || '').trim();
    if (!name || name === PICKER_TITLE) continue;
    latestSourcesById.set(src.id, src);

    const kind = src.id.startsWith('screen:') ? 'screen' : 'window';
    let thumbnail = '';
    try {
      if (src.thumbnail && !src.thumbnail.isEmpty()) {
        thumbnail = src.thumbnail.toDataURL();
      }
    } catch {
      thumbnail = '';
    }

    // Minimized/occluded windows capture as pure black on Windows; flag them
    // so the picker can warn before the user hooks a blank source.
    let appearsBlank = false;
    try {
      if (kind === 'window' && src.thumbnail && !src.thumbnail.isEmpty()) {
        const bmp = src.thumbnail.resize({ width: 8, height: 8 }).getBitmap();
        let sum = 0;
        const n = bmp.length / 4;
        for (let i = 0; i < bmp.length; i += 4) sum += (bmp[i] + bmp[i + 1] + bmp[i + 2]) / 3;
        appearsBlank = n > 0 && sum / n < 4;
      }
    } catch {
      appearsBlank = false;
    }

    let appIcon = '';
    try {
      if (src.appIcon && !src.appIcon.isEmpty()) {
        appIcon = src.appIcon.toDataURL();
      }
    } catch {
      appIcon = '';
    }

    serialized.push({
      id: src.id,
      name,
      kind,
      thumbnail,
      appIcon,
      appearsBlank,
    });
  }

  latestSourcesCache = { at: Date.now(), data: serialized };
  return serialized;
}

function parseElectronSourceId(sourceId, name) {
  const winMatch = /^window:(\d+):/i.exec(sourceId || '');
  if (winMatch) {
    return {
      id: sourceId,
      name: name || '',
      kind: 'window',
      hwnd: Number(winMatch[1]) || 0,
      screenIndex: 0,
    };
  }
  const scrMatch = /^screen:(\d+):/i.exec(sourceId || '');
  if (scrMatch) {
    return {
      id: sourceId,
      name: name || '',
      kind: 'screen',
      hwnd: 0,
      screenIndex: Number(scrMatch[1]) || 0,
    };
  }
  return {
    id: sourceId || '',
    name: name || '',
    kind: 'window',
    hwnd: 0,
    screenIndex: 0,
  };
}



function showFirstRunTutorial() {
  try {
    const flag = path.join(app.getPath('userData'), '.first-run-done');
    if (fs.existsSync(flag)) return;
    fs.mkdirSync(path.dirname(flag), { recursive: true });
    fs.writeFileSync(flag, '1', 'utf8');
    dialog.showMessageBox(mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined, {
      type: 'info',
      title: 'JoeFish Quick Setup',
      message: 'Quick setup (first run)',
      detail: [
        '1. Open your game in Chrome (keep it visible, not minimized).',
        '2. Click Hook / Capture in JoeFish.',
        '3. Pick the game window from the dropdown list.',
        '4. If preview is black, pick Screen instead.',
        '5. Check balance/bet boxes line up, then Start (dry/test first).',
        '',
        'Tip: Run JoeFish as Administrator if the game is elevated.',
      ].join('\n'),
      buttons: ['Got it'],
      noLink: true,
    }).catch(() => {});
  } catch {}
}
async function openDesktopSourcePicker() {
  invalidateSources();
  const sources = await fetchCaptureSources();
  mainLogger.event('display-media-picker-open', {
    sources: sources ? sources.length : 0,
    windows: sources ? sources.filter((s) => s.kind !== 'screen').length : 0,
    screens: sources ? sources.filter((s) => s.kind === 'screen').length : 0,
  });
  return new Promise((resolve) => {
    if (!sources || sources.length === 0) {
      dialog.showMessageBox(mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined, {
        type: 'warning',
        title: 'No Windows Found',
        message: 'No capturable windows or screens were found.',
        buttons: ['OK'],
      }).catch(() => {});
      resolve(null);
      return;
    }

    let settled = false;
    const finish = (v) => {
      if (settled) return;
      settled = true;
      pendingPickerFinish = null;
      resolve(v || null);
    };
    pendingPickerFinish = (id) => {
      const src = id ? latestSourcesById.get(id) : null;
      if (!src) return false;
      finish(src);
      return true;
    };

    const toItem = (src) => ({
      label: `${src.kind === 'screen' ? '[Screen]' : '[Window]'} ${src.name}${src.appearsBlank ? ' (blank/minimized)' : ''}`,
      click: () => finish(latestSourcesById.get(src.id) || null),
    });

    const windows = sources.filter((s) => s.kind !== 'screen').map(toItem);
    const screens = sources.filter((s) => s.kind === 'screen').map(toItem);

    const template = [];
    if (windows.length > 0) {
      template.push({ label: 'Windows', enabled: false });
      template.push(...windows);
    }
    if (screens.length > 0) {
      if (template.length > 0) template.push({ type: 'separator' });
      template.push({ label: 'Screens', enabled: false });
      template.push(...screens);
    }
    template.push({ type: 'separator' });
    template.push({ label: 'Cancel', click: () => finish(null) });

    const menu = Menu.buildFromTemplate(template);
    const win = mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined;
    menu.popup({
      window: win,
      positioningItem: 0,
      callback: () => { finish(null); },
    });
  });
}

// ---------------------------------------------------------------------------
// Application bootstrap
// ---------------------------------------------------------------------------
const ALLOWED_PERMISSIONS = new Set([
  'media',
  'camera',
  'microphone',
  'display-capture',
  'clipboard-read',
  'clipboard-sanitized-write',
  'fullscreen',
  'notifications',
  'window-management',
]);

function isMainWindowContents(webContents) {
  return Boolean(mainWindow && !mainWindow.isDestroyed() && webContents === mainWindow.webContents);
}

app.whenReady().then(() => {
  app.setAppUserModelId('com.joefish.tactical');
  featureFlags = diagnosticsLib.loadFeatureFlags(app.getPath('userData'), process.env, mainLogger);
  mainLogger = createLogger({
    dir: path.join(app.getPath('userData'), 'logs'),
    enabled: featureFlags.logLevel !== 'off',
  });
  try {
    crashReporter.start({ uploadToServer: false, compress: true });
  } catch {}
  mainLogger.info('app-ready', { version: app.getVersion(), flags: featureFlags });
  savedAutoSource = loadLastSource();
  if (savedAutoSource) {
    lastPickedSource = {
      id: savedAutoSource.id,
      name: savedAutoSource.name || '',
      kind: savedAutoSource.kind || 'window',
      hwnd: Number(savedAutoSource.hwnd) || 0,
      screenIndex: Number(savedAutoSource.screenIndex) || 0,
    };
    mainLogger.event('auto-hook-source-loaded', { id: savedAutoSource.id, name: savedAutoSource.name || '' });
  }

  // Picker IPC handlers (only the active picker's own main frame may call them)

  handleApp('desktop:get-last-picked-window', () => lastPickedSource.name);
  handleApp('desktop:get-last-picked-source', () => lastPickedSource);

  // Win32 Hardware Input Bridge IPC handlers
  handleApp('desktop:get-bridge-status', async (_event, customTitle) => {
    const hasSource = Boolean(lastPickedSource.hwnd || lastPickedSource.name || customTitle);
    if (lastPickedSource.hwnd) ensureFocusPoller();
    const resp = hasSource
      ? await bridgeClient.send({
          cmd: 'inspect',
          hwnd: lastPickedSource.hwnd || 0,
          title: lastPickedSource.name || customTitle || '',
          ownPid: process.pid,
        })
      : await bridgeClient.send({ cmd: 'ping' });

    return {
      ...resp,
      available: isBridgeSupported() && Boolean(resolveBridgeExecutable()),
      totalNativeShotsDispatched,
      source: lastPickedSource,
      bridgeVersion: bridgeClient.getVersion(),
      bridgeStats: bridgeClient.getStats(),
      ...(resp && resp.ok ? {} : { bridgeStderrTail: bridgeClient.getStderrTail() }),
    };
  });

  handleApp('desktop:fire-shot', async (_event, payload = {}) => {
    const rawPayload = payload && typeof payload === 'object' ? payload : {};
    payload = sanitizeShotPayload(rawPayload, { normX: 0.5, normY: 0.45, dwellMs: 28, jitterPx: 2.0, mode: 'CURSOR_PRESERVE' });
    const fireNow = Date.now();
    if (fireNow - lastFireAt < 25) return { ok: false, error: 'FIRE_RATE_LIMITED', totalNativeShotsDispatched };
    // The renderer sends `weaponId`; accept `weapon` too. Either resolves the
    // per-weapon cooldown table in FireGuard.
    const guard = fireGuard.check(
      { targetId: rawPayload.targetId ?? null, weapon: rawPayload.weapon ?? rawPayload.weaponId ?? null },
      fireNow
    );
    if (!guard.ok) return { ok: false, error: guard.error, totalNativeShotsDispatched };
    lastFireAt = fireNow;
    // Never let the automated path hold the button down: HOLD_TRACK is an
    // honoured-unsafe mode (see test-shot). H3-safe tap only.
    const safeTapMode =
      payload.mode === 'HOLD_TRACK' || payload.mode === 'CUSUM_RULES_AUTO'
        ? 'CURSOR_PRESERVE'
        : (payload.mode || 'CURSOR_PRESERVE');
    mainLogger.event('fire-attempt', { mode: safeTapMode, channel: 'fire-shot', targetId: rawPayload.targetId ?? null, weapon: rawPayload.weapon ?? rawPayload.weaponId ?? null });
    const res = await bridgeClient.send({
      cmd: 'fire',
      hwnd: lastPickedSource.hwnd || 0,
      sourceKind: lastPickedSource.kind || 'window',
      screenIndex: lastPickedSource.screenIndex || 0,
      title: lastPickedSource.name || payload.customTitle || '',
      ownPid: process.pid,
      normX: typeof payload.normX === 'number' ? payload.normX : 0.5,
      normY: typeof payload.normY === 'number' ? payload.normY : 0.45,
      turretNormX: typeof payload.turretNormX === 'number' ? payload.turretNormX : 0.5,
      turretNormY: typeof payload.turretNormY === 'number' ? payload.turretNormY : 0.9,
      mode: safeTapMode,
      dwellMs: typeof payload.dwellMs === 'number' ? payload.dwellMs : 28,
      jitterPx: typeof payload.jitterPx === 'number' ? payload.jitterPx : 2.0,
      safeDeckClip: payload.safeDeckClip !== false,
      bringToFront: payload.bringToFront !== false,
      marginLeft: typeof payload.marginLeft === 'number' ? payload.marginLeft : 0.058,
      marginTop: typeof payload.marginTop === 'number' ? payload.marginTop : 0.12,
      marginRight: typeof payload.marginRight === 'number' ? payload.marginRight : 0.18,
      marginBottom: typeof payload.marginBottom === 'number' ? payload.marginBottom : 0.24,
    });
    if (res && res.ok) {
      totalNativeShotsDispatched += 1;
      fireGuard.record(guard);
    }
    return { ...res, totalNativeShotsDispatched };
  });

  handleApp('desktop:test-shot', async (_event, payload = {}) => {
    payload = sanitizeShotPayload(payload, { normX: 0.5, normY: 0.44, dwellMs: 30, jitterPx: 0, mode: 'CURSOR_PRESERVE' });
    const testNow = Date.now();
    if (testNow - lastFireAt < 25) return { ok: false, error: 'FIRE_RATE_LIMITED', totalNativeShotsDispatched };
    // Test shots are real input injection: they honour the same per-target and
    // per-weapon cooldowns as desktop:fire-shot. The check happens BEFORE the
    // native shot; the verdict is recorded after a successful dispatch below.
    const guard = fireGuard.check(
      { targetId: payload.targetId ?? null, weapon: payload.weapon ?? payload.weaponId ?? null },
      testNow
    );
    if (!guard.ok) return { ok: false, error: guard.error, totalNativeShotsDispatched };
    lastFireAt = testNow;
    mainLogger.event('fire-attempt', { mode: payload.mode, channel: 'test-shot' });
    const safeTapMode =
      payload.mode === 'HOLD_TRACK' || payload.mode === 'CUSUM_RULES_AUTO'
        ? 'CURSOR_PRESERVE'
        : (payload.mode || 'CURSOR_PRESERVE');
    const res = await bridgeClient.send({
      cmd: 'fire',
      hwnd: lastPickedSource.hwnd || 0,
      sourceKind: lastPickedSource.kind || 'window',
      screenIndex: lastPickedSource.screenIndex || 0,
      title: lastPickedSource.name || payload.customTitle || '',
      ownPid: process.pid,
      normX: typeof payload.normX === 'number' ? payload.normX : 0.5,
      normY: typeof payload.normY === 'number' ? payload.normY : 0.44,
      turretNormX: typeof payload.turretNormX === 'number' ? payload.turretNormX : 0.5,
      turretNormY: typeof payload.turretNormY === 'number' ? payload.turretNormY : 0.9,
      mode: safeTapMode,
      dwellMs: typeof payload.dwellMs === 'number' ? payload.dwellMs : 30,
      jitterPx: typeof payload.jitterPx === 'number' ? payload.jitterPx : 0,
      safeDeckClip: payload.safeDeckClip !== false,
      bringToFront: payload.bringToFront !== false,
      marginLeft: typeof payload.marginLeft === 'number' ? payload.marginLeft : 0.058,
      marginTop: typeof payload.marginTop === 'number' ? payload.marginTop : 0.12,
      marginRight: typeof payload.marginRight === 'number' ? payload.marginRight : 0.18,
      marginBottom: typeof payload.marginBottom === 'number' ? payload.marginBottom : 0.24,
    });
    if (res && res.ok) {
      totalNativeShotsDispatched += 1;
      fireGuard.record(guard);
    }
    return { ...res, totalNativeShotsDispatched };
  });

  handleApp('desktop:release-input', async () => bridgeClient.send({ cmd: 'release' }));

  handleApp('desktop:measure-bridge-latency', async () => {
    const t0 = process.hrtime.bigint();
    const res = await bridgeClient.send({ cmd: 'ping' }, 1200);
    const t1 = process.hrtime.bigint();
    const rttMs = Number(t1 - t0) / 1e6;
    return {
      ok: Boolean(res && res.ok),
      rttMs: Number(rttMs.toFixed(1)),
      version: res?.version || '',
      error: res?.error || null,
    };
  });

  // Offline Windows 10/11 WinRT Windows.Media.Ocr.OcrEngine Balance ROI Scanner
  handleApp('desktop:ocr-scan-roi', async (_event, pngBase64) => scanRoiWithWindowsOcr(pngBase64));

  // Offline Windows SAPI5 Voice Triggers ("Joe Fish" = START, "Whoa"/"Whoa Joe" = INSTANT STOP)
  handleApp('desktop:set-voice-triggers', async (_event, enabled, confidence) =>
    voiceController.setEnabled(enabled, confidence)
  );

  // OS-Wide Global Hotkeys sync
  handleApp('desktop:sync-hotkeys', async (_event, hotkeys, options) =>
    hotkeyManager.register(hotkeys || {}, options || {})
  );

  // Razor-slim Always-On-Top Bottom Taskbar Pill toggle
  handleApp('desktop:set-mini-hud', async (_event, enabled) => setMiniHud(enabled));

  handleApp('desktop:minimize-window', async () => {

  // Test-only: let verify probes drive the native picker without synthetic input.
  handleApp('__test:pick-source', async (_event, id) => {
    if (!pendingPickerFinish) return { ok: false, error: 'NO_PICKER_OPEN' };
    return { ok: pendingPickerFinish(String(id || '')) };
  });
  handleApp('__test:list-sources', async () => {
    const sources = await fetchCaptureSources();
    return { ok: true, sources: (sources || []).map(({ id, name, kind, appearsBlank }) => ({ id, name, kind, appearsBlank })) };
  });
    if (!mainWindow || mainWindow.isDestroyed()) return { ok: false };
    mainWindow.minimize();
    return { ok: true };
  });

  // Section 3 Golden Toad Rules Engine IPC (all fail-closed; never synthesize ok:true).
  handleApp('engine:status', async () => {
    const exe = resolveEngineExecutable();
    if (!exe) {
      return { ok: false, available: false, error: 'Section 3 engine daemon unavailable', appVersion: app.getVersion() };
    }
    const r = await engineClient.send({ cmd: 'ping' }, 5000);
    const out = { ...r, available: true, appVersion: app.getVersion(), stateDir: engineStateDir() };
    if (r.ok && r.version && r.version !== app.getVersion()) {
      out.ok = false;
      out.error = `ENGINE_VERSION_MISMATCH daemon=${r.version} app=${app.getVersion()}`;
    }
    if (!r.ok) out.stderrTail = engineClient.getStderrTail();
    return out;
  });
  handleApp('engine:reset', async (_event, payload = {}) => {
    const p = payload && typeof payload === 'object' ? payload : {};
    const { cmd: _cmd, stateDir: _stateDir, ...rest } = p;
    return engineClient.send({ ...rest, cmd: 'reset' }, 15000);
  });
  handleApp('engine:step', async (_event, payload = {}) => {
    if (!engineStepLimiter.tryAcquire()) return { ok: false, error: 'ENGINE_STEP_RATE_LIMITED' };
    const p = payload && typeof payload === 'object' ? payload : {};
    const { cmd: _cmd, stateDir: _stateDir, ...rest } = p;
    return engineClient.send(
      {
        // Spread first so the forced command identity cannot be overridden by
        // the renderer payload (cmd/stateDir are pinned here and by the client).
        ...rest,
        cmd: 'step',
        tank: validation.sanitizeTank(p.tank),
        observedDmg: validation.sanitizeObservedDmg(p.observedDmg),
        flashes: validation.sanitizeFlashes(p.flashes),
      },
      p.timeoutMs ? validation.clampNum(p.timeoutMs, 10000, 100, 60000) : 10000
    );
  });
  handleApp('engine:eval', async (_event, payload = {}) => {
    const p = payload && typeof payload === 'object' ? payload : {};
    const { cmd: _cmd, stateDir: _stateDir, ...rest } = p;
    return engineClient.send({ ...rest, cmd: 'eval', tank: validation.sanitizeTank(p.tank) }, 15000);
  });
  handleApp('engine:prune', async (_event, payload = {}) => {
    const p = payload && typeof payload === 'object' ? payload : {};
    const { cmd: _cmd, stateDir: _stateDir, ...rest } = p;
    return engineClient.send({ ...rest, cmd: 'prune', nMin: validation.clampInt(p.nMin, 50, 1, 100000) }, 30000);
  });
  handleApp('engine:verdict', async (_event, payload = {}) => {
    const p = payload && typeof payload === 'object' ? payload : {};
    const reportPath = validation.resolveReportPath(engineStateDir(), p.reportPath);
    if (!reportPath) return { ok: false, error: 'REPORT_PATH_OUTSIDE_STATE_DIR' };
    const { cmd: _cmd, stateDir: _stateDir, ...rest } = p;
    return engineClient.send({ ...rest, cmd: 'verdict', reportPath }, 15000);
  });
  handleApp('engine:sim', async (_event, payload = {}) => {
    const p = payload && typeof payload === 'object' ? payload : {};
    const reportPath = validation.resolveReportPath(engineStateDir(), p.reportPath);
    if (!reportPath) return { ok: false, error: 'REPORT_PATH_OUTSIDE_STATE_DIR' };
    const { cmd: _cmd, stateDir: _stateDir, ...rest } = p;
    return engineClient.send(
      { ...rest, cmd: 'sim', reportPath, ticks: validation.clampInt(p.ticks, 4000, 1, 20000) },
      120000
    );
  });
  handleApp('engine:selftest', async () => engineClient.send({ cmd: 'selftest' }, 60000));

  // Diagnostics, support bundle, permission status, hotkey tooling
  handleApp('desktop:check-for-updates', async () => checkForUpdates());
  handleApp('engine:cancel-sim', async () => engineClient.cancelSim());
  handleApp('desktop:get-diagnostics', async () => collectDiagnostics());
  handleApp('desktop:export-support-bundle', async () => exportSupportBundle());
  handleApp('desktop:get-media-access-status', async (_event, media) => {
    const m = ['camera', 'microphone', 'screen'].includes(media) ? media : 'camera';
    return { ok: true, media: m, status: mediaAccessStatus(m) };
  });
  handleApp('desktop:get-hotkey-diagnostics', async () => ({
    conflicts: hotkeyManager.getConflicts(),
    history: hotkeyManager.getHistory(),
  }));
  handleApp('desktop:hotkeys-export-profile', async (_event, hotkeys, options) => ({
    ok: true,
    profile: exportProfile(hotkeys || {}, options || {}),
  }));
  handleApp('desktop:hotkeys-import-profile', async (_event, jsonText) => importProfile(jsonText));

  // Grant camera, display-capture, audio, clipboard, and fullscreen permissions
  // only to the bundled app://joefish main window.
  session.defaultSession.setPermissionCheckHandler((webContents, permission, requestingOrigin) => {
    if (!ALLOWED_PERMISSIONS.has(permission)) return false;
    if (webContents && isMainWindowContents(webContents)) return true;
    if (webContents) return false;
    return isTrustedAppUrl(requestingOrigin);
  });

  session.defaultSession.setPermissionRequestHandler((webContents, permission, callback) => {
    callback(ALLOWED_PERMISSIONS.has(permission) && isMainWindowContents(webContents));
  });

  async function matchSavedSource(saved) {
    const fresh = await desktopCapturer.getSources({
      types: ['window', 'screen'],
      thumbnailSize: { width: 1, height: 1 },
    });
    const byId = fresh.find((s) => s.id === saved.id);
    if (byId) return byId;
    if (saved.kind === 'window' && saved.hwnd) {
      const byHwnd = fresh.find(
        (s) => s.kind === 'window' && parseElectronSourceId(s.id, s.name).hwnd === Number(saved.hwnd)
      );
      if (byHwnd) return byHwnd;
    }
    return fresh.find((s) => s.kind === saved.kind && s.name && saved.name && s.name === saved.name) || null;
  }

  // Bring a chosen game window out of minimized/occluded state before capture:
  // Windows yields pure-black frames for such windows even on healthy tracks.
  async function activateWindow(hwnd) {
    if (!hwnd) return;
    const psScript = [
      'Add-Type -Namespace Win32 -Name Native2 -MemberDefinition "[DllImport(\\"user32.dll\\")] public static extern bool ShowWindowAsync(System.IntPtr hWnd, int nCmdShow); [DllImport(\\"user32.dll\\")] public static extern bool SetForegroundWindow(System.IntPtr hWnd); [DllImport(\\"user32.dll\\")] public static extern bool IsIconic(System.IntPtr hWnd);"',
      `$h = [IntPtr]${Number(hwnd)}`,
      'if ([Win32.Native2]::IsIconic($h)) { [void][Win32.Native2]::ShowWindowAsync($h, 9) }',
      '[void][Win32.Native2]::SetForegroundWindow($h)',
    ].join('\n');
    await new Promise((resolve) => {
      let done = false;
      const finish = () => {
        if (!done) {
          done = true;
          resolve();
        }
      };
      try {
        const proc = spawn(
          'powershell.exe',
          ['-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', psScript],
          { windowsHide: true, stdio: 'ignore' }
        );
        proc.on('exit', finish);
        proc.on('error', finish);
        setTimeout(finish, 1500).unref?.();
      } catch {
        finish();
      }
    });
  }

  // Handle navigator.mediaDevices.getDisplayMedia() with our live Window & Screen Picker
  session.defaultSession.setDisplayMediaRequestHandler(async (request, callback) => {
    let settled = false;
    const finish = (streams) => {
      if (settled) return;
      settled = true;
      callback(streams);
    };

    try {
      const origin = request.securityOrigin || '';
      const frameUrl = (request.frame && request.frame.url) || '';
      if ((origin && !isTrustedAppUrl(origin)) || (frameUrl && !isTrustedAppUrl(frameUrl))) {
        finish({});
        return;
      }

      if (featureFlags.autoHookOnLaunch && autoHookArmed && savedAutoSource) {
        const matched = await matchSavedSource(savedAutoSource).catch(() => null);
        if (matched) {
          const info = parseElectronSourceId(matched.id, matched.name || '');
          mainLogger.event('display-media-auto-hook', {
            kind: info.kind,
            name: matched.name || '',
            hwnd: info.hwnd || 0,
          });
          if (info.kind === 'window' && info.hwnd) await activateWindow(info.hwnd);
          lastPickedSource = info;
          saveLastSource(info);
          autoHookArmed = false;
          const autoResult = { video: matched };
          if (request.audioRequested && process.platform === 'win32') autoResult.audio = 'loopback';
          finish(autoResult);
          return;
        }
        mainLogger.event('display-media-auto-hook-miss', { savedId: savedAutoSource.id || '' });
      }

      const chosen = await openDesktopSourcePicker();
      if (!chosen) {
        autoHookArmed = false;
        finish({});
        return;
      }

      const chosenInfo = parseElectronSourceId(chosen.id, chosen.name || '');
      mainLogger.event('display-media-selected', {
        kind: chosenInfo.kind,
        name: chosen.name || '',
        hwnd: chosenInfo.hwnd || 0,
      });
      if (chosenInfo.kind === 'window' && chosenInfo.hwnd) await activateWindow(chosenInfo.hwnd);
      lastPickedSource = chosenInfo;
      saveLastSource(chosenInfo);
      autoHookArmed = false;
      const result = { video: chosen };
      if (request.audioRequested && process.platform === 'win32') {
        result.audio = 'loopback';
      }
      finish(result);
    } catch (err) {
      console.error('Display media request failed:', err);
      finish({});
    }
  });

  protocol.handle('app', async (request) => {
    if (request.method && request.method !== 'GET' && request.method !== 'HEAD') {
      return new Response('Method Not Allowed', { status: 405 });
    }
    try {
      const filePath = resolveDistFile(request.url);
      const headers = {
        'Content-Type': getMimeType(filePath),
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
      };
      if (getMimeType(filePath).startsWith('text/html')) {
        headers['Content-Security-Policy'] = APP_CSP;
        headers['Cache-Control'] = 'no-cache';
      } else if (/^index-[A-Za-z0-9_-]{8,}\./.test(path.basename(filePath)) || /^vendor-/.test(path.basename(filePath))) {
        headers['Cache-Control'] = 'public, max-age=31536000, immutable';
      }
      if (request.method === 'HEAD') {
        return new Response(null, { status: 200, headers });
      }
      const data = await fs.promises.readFile(filePath);
      return new Response(data, { status: 200, headers });
    } catch {
      return new Response('Not Found', { status: 404 });
    }
  });

  buildAppMenu();
  createMainWindow();
  setTimeout(showFirstRunTutorial, 1200);
  // First successful launch of an upgraded build: drop the staged rollback EXE.
  try {
    const prevExe = path.join(path.dirname(app.getPath('exe')), 'JoeFish-prev.exe');
    if (fs.existsSync(prevExe)) fs.unlinkSync(prevExe);
  } catch {}
  createTray();
  engineClient.startHealthChecks(15000);
  bridgeKeepaliveTimer = setInterval(() => {
    bridgeClient.send({ cmd: 'ping' }, 1200).catch(() => {});
  }, 30000);
  heartbeatTimer = setInterval(writeHeartbeat, 15000);
  writeHeartbeat();
  setTimeout(() => {
    checkForUpdates().catch(() => {});
  }, 30000);

  // Register default OS-wide hotkeys immediately on launch
  hotkeyManager.register({ startBot: 'F7', toggleBot: 'F8', stopBot: 'F9' });

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createMainWindow();
    }
  });

  app.on('before-quit', () => {
    isQuitting = true;
    saveWindowState();
    if (heartbeatTimer) clearInterval(heartbeatTimer);
    if (bridgeKeepaliveTimer) clearInterval(bridgeKeepaliveTimer);
    if (tray) {
      try {
        tray.destroy();
      } catch {}
      tray = null;
    }
    stopFocusPoller();
    voiceController.stop();
    bridgeClient.stopGracefully();
    engineClient.stopGracefully();
    mainLogger.close();
  });
});

app.on('will-quit', () => {
  hotkeyManager.unregisterAll();
  if (!isQuitting) {
    voiceController.stop();
    bridgeClient.stopGracefully();
    engineClient.stopGracefully();
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
