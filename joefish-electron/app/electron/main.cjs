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
} = require('electron');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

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

const APP_ORIGIN = 'app://joefish';
const DIST_DIR = path.join(__dirname, '..', 'dist');
const PICKER_TITLE = 'Select Live Window or Screen — JoeFi$h';

let mainWindow = null;
let savedNormalBounds = null;
let isMiniHudActive = false;
let isQuitting = false;
let totalNativeShotsDispatched = 0;

let lastPickedSource = {
  id: '',
  name: '',
  kind: 'window',
  hwnd: 0,
  screenIndex: 0,
};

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
// Persistent Native Win32 Hardware Input Bridge Daemon
// ---------------------------------------------------------------------------
let bridgeProc = null;
let bridgeStdoutBuf = '';
const bridgeQueue = [];

function resolveBridgeExecutable() {
  const candidates = [
    path.join(process.resourcesPath || '', 'bin', 'joefish-win32-bridge.exe'),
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

function flushBridgeQueue(errMsg) {
  while (bridgeQueue.length > 0) {
    const item = bridgeQueue.shift();
    clearTimeout(item.timer);
    item.resolve({ ok: false, error: errMsg || 'Win32 bridge terminated' });
  }
}

function ensureBridgeRunning() {
  if (bridgeProc && !bridgeProc.killed) return true;
  if (!isBridgeSupported()) return false;

  const exePath = resolveBridgeExecutable();
  if (!exePath) {
    console.warn('[Win32Bridge] Helper executable not found');
    return false;
  }

  try {
    if (process.platform === 'win32') {
      bridgeProc = spawn(exePath, [], {
        windowsHide: true,
        stdio: ['pipe', 'pipe', 'pipe'],
      });
    } else {
      bridgeProc = spawn('/usr/lib/wine/wine64', [exePath], {
        stdio: ['pipe', 'pipe', 'pipe'],
      });
    }
  } catch (err) {
    console.error('[Win32Bridge] Failed to spawn helper:', err);
    bridgeProc = null;
    return false;
  }

  bridgeStdoutBuf = '';
  bridgeProc.stdout.on('data', (chunk) => {
    bridgeStdoutBuf += chunk.toString('utf8');
    let nlIdx;
    while ((nlIdx = bridgeStdoutBuf.indexOf('\n')) !== -1) {
      const line = bridgeStdoutBuf.slice(0, nlIdx).trim();
      bridgeStdoutBuf = bridgeStdoutBuf.slice(nlIdx + 1);
      if (!line) continue;
      if (!line.startsWith('{')) continue;
      const pending = bridgeQueue.shift();
      if (pending) {
        clearTimeout(pending.timer);
        try {
          pending.resolve(JSON.parse(line));
        } catch {
          pending.resolve({ ok: false, error: 'Malformed JSON from Win32 bridge' });
        }
      }
    }
  });

  bridgeProc.stderr.on('data', () => {
    // Discard Wine/Windows stderr chatter to keep stdio clean
  });

  bridgeProc.on('exit', () => {
    bridgeProc = null;
    flushBridgeQueue('Win32 bridge exited unexpectedly');
  });

  bridgeProc.on('error', (err) => {
    console.error('[Win32Bridge] Process error:', err);
    bridgeProc = null;
    flushBridgeQueue(err.message);
  });

  return true;
}

function sendBridgeCommand(payload, timeoutMs = 1500) {
  return new Promise((resolve) => {
    if (!ensureBridgeRunning() || !bridgeProc || !bridgeProc.stdin) {
      resolve({
        ok: false,
        error: isBridgeSupported()
          ? 'Native Win32 bridge executable unavailable'
          : 'Native Win32 input injection runs on Windows 10/11',
      });
      return;
    }

    const timer = setTimeout(() => {
      const idx = bridgeQueue.findIndex((q) => q.timer === timer);
      if (idx !== -1) bridgeQueue.splice(idx, 1);
      resolve({ ok: false, error: 'Win32 bridge command timed out' });
    }, timeoutMs);

    bridgeQueue.push({ resolve, timer });
    try {
      bridgeProc.stdin.write(JSON.stringify(payload) + '\n');
    } catch (err) {
      clearTimeout(timer);
      const idx = bridgeQueue.findIndex((q) => q.timer === timer);
      if (idx !== -1) bridgeQueue.splice(idx, 1);
      resolve({ ok: false, error: err instanceof Error ? err.message : 'Write failed' });
    }
  });
}

function stopBridgeGracefully() {
  if (!bridgeProc) return;
  try {
    bridgeProc.stdin.write('{"cmd":"release"}\n');
    bridgeProc.stdin.end();
  } catch {
    // ignore
  }
  const proc = bridgeProc;
  bridgeProc = null;
  setTimeout(() => {
    try {
      if (!proc.killed) proc.kill();
    } catch {
      // ignore
    }
  }, 150);
}

// ---------------------------------------------------------------------------
// Global OS-Wide Hotkey Registration (Safe F-keys & Modifier Combos Only)
// ---------------------------------------------------------------------------
function toElectronAccelerator(code) {
  if (!code || typeof code !== 'string') return null;
  if (/^F([1-9]|1[0-2])$/.test(code)) return code;
  if (code.includes('+')) return code;
  return null;
}

function toQuickKeyAccelerators(code) {
  if (!code || typeof code !== 'string') return [];
  if (/^Digit([0-9])$/.test(code)) return [code.slice(5)];
  if (/^Numpad([0-9])$/.test(code)) return [`num${code.slice(6)}`];
  if (code === 'Equal' || code === 'NumpadAdd') return ['=', 'Plus'];
  if (code === 'Minus' || code === 'NumpadSubtract') return ['-'];
  if (code === 'BracketLeft') return ['['];
  if (code === 'BracketRight') return [']'];
  if (code === 'Escape') return ['Escape'];
  if (/^Key([A-Z])$/.test(code)) return [code.slice(3)];
  if (code === 'Space') return ['Space'];
  return [];
}

function registerGlobalBotHotkeys(hotkeys = {}, options = {}) {
  globalShortcut.unregisterAll();
  const registered = {};

  const tryReg = (accel, action) => {
    if (!accel || registered[accel]) return;
    try {
      const ok = globalShortcut.register(accel, () => {
        if (action === 'STOP') {
          sendBridgeCommand({ cmd: 'release' }).catch(() => {});
        }
        if ((action === 'HOOK' || action === 'GOAL') && mainWindow && !mainWindow.isDestroyed()) {
          if (mainWindow.isMinimized()) mainWindow.restore();
          mainWindow.show();
          mainWindow.focus();
        }
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send('desktop:global-hotkey', action);
        }
      });
      if (ok) registered[accel] = action;
    } catch (err) {
      console.warn(`[Hotkeys] Failed to register ${accel}:`, err.message);
    }
  };

  // Always-safe F-keys & emergency stop chord
  tryReg(toElectronAccelerator(hotkeys?.stopBot) || 'F9', 'STOP');
  tryReg(toElectronAccelerator(hotkeys?.startBot) || 'F7', 'START');
  tryReg(toElectronAccelerator(hotkeys?.toggleBot), 'TOGGLE');
  tryReg('F7', 'START');
  tryReg('F9', 'STOP');
  tryReg('CommandOrControl+Shift+X', 'STOP');

  // Always register dedicated Numpad quick keys globally (zero typing interference)
  tryReg('num1', 'HOOK');
  tryReg('num2', 'SEAT');
  tryReg('num3', 'FIRE');
  tryReg('numadd', 'BET_UP');
  tryReg('numsub', 'BET_DOWN');
  tryReg('num4', 'WEAPON');
  tryReg('num5', 'GOAL');
  tryReg('num6', 'MODE');
  tryReg('num7', 'VOICE');
  tryReg('num8', 'MEASURE_LAG');
  tryReg('num9', 'STOP');
  tryReg('num0', 'TOGGLE');

  // Register top-row quick keys globally when a live window is hooked and quick keys are enabled
  if (options?.enableQuickKeys === true) {
    const quickBindings = [
      [hotkeys?.toggleWindowHook ?? 'Digit1', 'HOOK'],
      [hotkeys?.cycleSeat ?? 'Digit2', 'SEAT'],
      [hotkeys?.singleShot ?? 'Digit3', 'FIRE'],
      [hotkeys?.betIncrease ?? 'Equal', 'BET_UP'],
      [hotkeys?.betDecrease ?? 'Minus', 'BET_DOWN'],
      [hotkeys?.cycleWeapon ?? 'Digit4', 'WEAPON'],
      [hotkeys?.setGoal ?? 'Digit5', 'GOAL'],
      [hotkeys?.cycleFiringMode ?? 'Digit6', 'MODE'],
      [hotkeys?.toggleVoiceTriggers ?? 'Digit7', 'VOICE'],
      [hotkeys?.measureLag ?? 'Digit8', 'MEASURE_LAG'],
      [hotkeys?.stopQuickKey ?? 'Digit9', 'STOP'],
      [hotkeys?.stopEscape ?? 'Escape', 'STOP'],
      [hotkeys?.rpsIncrease ?? 'BracketRight', 'RPS_UP'],
      [hotkeys?.rpsDecrease ?? 'BracketLeft', 'RPS_DOWN'],
      [hotkeys?.toggleBot ?? 'Digit0', 'TOGGLE'],
    ];
    for (const [code, action] of quickBindings) {
      for (const accel of toQuickKeyAccelerators(code)) {
        tryReg(accel, action);
      }
    }
  }

  return registered;
}

// ---------------------------------------------------------------------------
// Bundled Vite Static Server (app://joefish)
// ---------------------------------------------------------------------------
function resolveDistFile(requestUrl) {
  const parsed = new URL(requestUrl);
  let pathname = decodeURIComponent(parsed.pathname || '/');
  if (pathname === '/' || pathname === '') {
    pathname = '/index.html';
  }
  const normalized = path.normalize(pathname).replace(/^([/\\])+/, '');
  const candidate = path.resolve(DIST_DIR, normalized);

  if (!candidate.startsWith(path.resolve(DIST_DIR))) {
    return path.join(DIST_DIR, 'index.html');
  }

  if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
    return candidate;
  }

  return path.join(DIST_DIR, 'index.html');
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
        { role: 'toggleDevTools' },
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

  mainWindow = new BrowserWindow({
    title: 'JoeFi$h 2.0 — Tactical Fish Table Command',
    width: 1440,
    height: 900,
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
      sandbox: false,
      backgroundThrottling: false,
    },
  });

  mainWindow.once('ready-to-show', () => {
    mainWindow.show();
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url);
      return { action: 'deny' };
    }
    return { action: 'allow' };
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  mainWindow.loadURL(`${APP_ORIGIN}/`);
}

// ---------------------------------------------------------------------------
// Interactive Live Window & Screen Picker Modal
// ---------------------------------------------------------------------------
let activePickerWindow = null;
let activePickerResolve = null;
let latestSourcesById = new Map();

async function fetchCaptureSources() {
  const sources = await desktopCapturer.getSources({
    types: ['window', 'screen'],
    thumbnailSize: { width: 320, height: 180 },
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
    });
  }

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

function closeActivePicker(resultSource) {
  const resolve = activePickerResolve;
  const win = activePickerWindow;
  activePickerResolve = null;
  activePickerWindow = null;

  if (win && !win.isDestroyed()) {
    win.close();
  }
  if (resolve) {
    resolve(resultSource || null);
  }
}

function openDesktopSourcePicker() {
  if (activePickerWindow && !activePickerWindow.isDestroyed()) {
    closeActivePicker(null);
  }

  return new Promise((resolve) => {
    activePickerResolve = resolve;
    const iconPath = path.join(__dirname, '..', 'build', 'icon.png');

    const picker = new BrowserWindow({
      parent: mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined,
      modal: Boolean(mainWindow && !mainWindow.isDestroyed()),
      title: PICKER_TITLE,
      width: 820,
      height: 580,
      minWidth: 640,
      minHeight: 440,
      backgroundColor: '#070B12',
      icon: fs.existsSync(iconPath) ? iconPath : undefined,
      autoHideMenuBar: true,
      resizable: true,
      minimizable: false,
      maximizable: false,
      show: false,
      webPreferences: {
        preload: path.join(__dirname, 'picker-preload.cjs'),
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: false,
      },
    });

    activePickerWindow = picker;
    picker.setMenuBarVisibility(false);

    picker.once('ready-to-show', () => {
      if (!picker.isDestroyed()) {
        picker.show();
        picker.focus();
      }
    });

    picker.on('closed', () => {
      if (activePickerWindow === picker) {
        activePickerWindow = null;
      }
      if (activePickerResolve) {
        const finish = activePickerResolve;
        activePickerResolve = null;
        finish(null);
      }
    });

    picker.loadFile(path.join(__dirname, 'picker.html'));
  });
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

app.whenReady().then(() => {
  app.setAppUserModelId('com.joefish.tactical');

  // Picker IPC handlers
  ipcMain.handle('picker:get-sources', async () => {
    return fetchCaptureSources();
  });

  ipcMain.on('picker:select', (_event, sourceId) => {
    const chosen = latestSourcesById.get(sourceId) || null;
    if (chosen) {
      lastPickedSource = parseElectronSourceId(chosen.id, chosen.name || '');
    }
    closeActivePicker(chosen);
  });

  ipcMain.on('picker:cancel', () => {
    closeActivePicker(null);
  });

  ipcMain.handle('desktop:get-last-picked-window', () => {
    return lastPickedSource.name;
  });

  ipcMain.handle('desktop:get-last-picked-source', () => {
    return lastPickedSource;
  });

  // Win32 Hardware Input Bridge IPC handlers
  ipcMain.handle('desktop:get-bridge-status', async (_event, customTitle) => {
    const hasSource = Boolean(lastPickedSource.hwnd || lastPickedSource.name || customTitle);
    const resp = hasSource
      ? await sendBridgeCommand({
          cmd: 'inspect',
          hwnd: lastPickedSource.hwnd || 0,
          title: lastPickedSource.name || customTitle || '',
          ownPid: process.pid,
        })
      : await sendBridgeCommand({ cmd: 'ping' });

    return {
      ...resp,
      available: isBridgeSupported() && Boolean(resolveBridgeExecutable()),
      totalNativeShotsDispatched,
      source: lastPickedSource,
    };
  });

  ipcMain.handle('desktop:fire-shot', async (_event, payload = {}) => {
    const res = await sendBridgeCommand({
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
      mode: payload.mode === 'CUSUM_RULES_AUTO' ? 'CURSOR_PRESERVE' : (payload.mode || 'HOLD_TRACK'),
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
    }
    return { ...res, totalNativeShotsDispatched };
  });

  ipcMain.handle('desktop:test-shot', async (_event, payload = {}) => {
    const safeTapMode =
      payload.mode === 'HOLD_TRACK' || payload.mode === 'CUSUM_RULES_AUTO'
        ? 'CURSOR_PRESERVE'
        : (payload.mode || 'CURSOR_PRESERVE');
    const res = await sendBridgeCommand({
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
    }
    return { ...res, totalNativeShotsDispatched };
  });

  ipcMain.handle('desktop:release-input', async () => {
    return sendBridgeCommand({ cmd: 'release' });
  });

  ipcMain.handle('desktop:measure-bridge-latency', async () => {
    const t0 = process.hrtime.bigint();
    const res = await sendBridgeCommand({ cmd: 'ping' }, 1200);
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
  ipcMain.handle('desktop:ocr-scan-roi', async (_event, pngBase64) => {
    if (process.platform !== 'win32' || typeof pngBase64 !== 'string' || !pngBase64.trim()) {
      return { ok: false, error: 'WINDOWS_OCR_UNAVAILABLE' };
    }
    const os = require('os');
    const tmpPng = path.join(os.tmpdir(), `joefish_roi_${Date.now()}_${Math.random().toString(36).slice(2)}.png`);
    try {
      const buf = Buffer.from(pngBase64.replace(/^data:image\/png;base64,/, ''), 'base64');
      await fs.promises.writeFile(tmpPng, buf);
      const safePath = tmpPng.replace(/'/g, "''");
      const psScript = [
        "$ErrorActionPreference='Stop'",
        'Add-Type -AssemblyName System.Runtime.WindowsRuntime',
        '[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]',
        '[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]',
        '[void][Windows.Media.Ocr.OcrEngine,Windows.Media.Ocr,ContentType=WindowsRuntime]',
        "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]",
        'function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(); return $t.Result }',
        `$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('${safePath}')) ([Windows.Storage.StorageFile])`,
        '$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])',
        '$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])',
        '$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])',
        '$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()',
        'if (-not $eng) { $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new("en-US")) }',
        '$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])',
        'Write-Output $res.Text',
      ].join('; ');

      const rawText = await new Promise((resolve) => {
        const proc = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', psScript], { windowsHide: true });
        let out = '';
        const timer = setTimeout(() => { try { proc.kill(); } catch {} resolve(''); }, 4000);
        proc.stdout.on('data', (d) => { out += d.toString('utf8'); });
        proc.on('close', () => { clearTimeout(timer); resolve(out.trim()); });
        proc.on('error', () => { clearTimeout(timer); resolve(''); });
      });

      if (!rawText) return { ok: false, error: 'EMPTY_OCR' };
      const cleaned = rawText.toUpperCase().replace(/O/g, '0').replace(/[IL|]/g, '1').replace(/,/g, '').replace(/[^0-9.]/g, '');
      const m = /(\d+(?:\.\d{1,2})?)/.exec(cleaned);
      const parsedAmount = m ? Number(parseFloat(m[1]).toFixed(2)) : null;
      return {
        ok: parsedAmount !== null,
        rawText,
        parsedAmount,
        engine: 'WINDOWS_OCR',
      };
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : 'OCR_FAILED' };
    } finally {
      fs.promises.unlink(tmpPng).catch(() => {});
    }
  });

  // Offline Windows SAPI5 Voice Triggers ("Joe Fish" = START, "Whoa"/"Whoa Joe" = INSTANT STOP)
  let voiceProc = null;
  const stopWindowsVoiceProcess = () => {
    if (!voiceProc) return;
    try { voiceProc.kill(); } catch {}
    voiceProc = null;
  };

  ipcMain.handle('desktop:set-voice-triggers', (_event, enabled) => {
    if (!enabled) {
      stopWindowsVoiceProcess();
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send('desktop:voice-status', 'OFF');
      }
      return { ok: true, engine: 'OFF' };
    }
    if (process.platform !== 'win32') {
      return { ok: false, engine: 'WEB_SPEECH_FALLBACK' };
    }
    stopWindowsVoiceProcess();
    try {
      const psVoice = [
        'Add-Type -AssemblyName System.Speech',
        '$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine',
        '$choices = New-Object System.Speech.Recognition.Choices',
        '$choices.Add(@("joe fish","whoa","whoa joe","stop joe"))',
        '$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices)',
        '$rec.LoadGrammar((New-Object System.Speech.Recognition.Grammar($gb)))',
        '$rec.SetInputToDefaultAudioDevice()',
        'Write-Output \'{"status":"LISTENING_WIN32"}\'',
        'while ($true) {',
        '  $res = $rec.Recognize()',
        '  if ($res -and $res.Confidence -ge 0.55) {',
        '    $t = $res.Text.ToLower()',
        '    if ($t -match "whoa|stop") { Write-Output (\'{"action":"STOP","phrase":"\' + $t + \'"}\') }',
        '    elseif ($t -match "joe fish") { Write-Output (\'{"action":"START","phrase":"\' + $t + \'"}\') }',
        '  }',
        '}',
      ].join('\n');

      voiceProc = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', psVoice], {
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'ignore'],
      });

      let buf = '';
      voiceProc.stdout.on('data', (chunk) => {
        buf += chunk.toString('utf8');
        let idx;
        while ((idx = buf.indexOf('\n')) !== -1) {
          const line = buf.slice(0, idx).trim();
          buf = buf.slice(idx + 1);
          if (!line.startsWith('{')) continue;
          try {
            const msg = JSON.parse(line);
            if (msg.status && mainWindow && !mainWindow.isDestroyed()) {
              mainWindow.webContents.send('desktop:voice-status', msg.status);
            }
            if (msg.action === 'STOP') {
              sendBridgeCommand({ cmd: 'release' }).catch(() => {});
              if (mainWindow && !mainWindow.isDestroyed()) {
                mainWindow.webContents.send('desktop:global-hotkey', 'STOP');
              }
            } else if (msg.action === 'START' && mainWindow && !mainWindow.isDestroyed()) {
              mainWindow.webContents.send('desktop:global-hotkey', 'START');
            }
          } catch {}
        }
      });

      voiceProc.on('exit', () => {
        voiceProc = null;
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send('desktop:voice-status', 'OFF');
        }
      });
      voiceProc.on('error', () => {
        voiceProc = null;
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send('desktop:voice-status', 'ERROR');
        }
      });

      return { ok: true, engine: 'WINDOWS_SAPI5' };
    } catch {
      voiceProc = null;
      return { ok: false, engine: 'WEB_SPEECH_FALLBACK' };
    }
  });

  // OS-Wide Global Hotkeys sync
  ipcMain.handle('desktop:sync-hotkeys', (_event, hotkeys, options) => {
    return registerGlobalBotHotkeys(hotkeys || {}, options || {});
  });

  // Razor-slim Always-On-Top Bottom Taskbar Pill toggle
  ipcMain.handle('desktop:set-mini-hud', (_event, enabled) => {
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
  });

  ipcMain.handle('desktop:minimize-window', () => {
    if (!mainWindow || mainWindow.isDestroyed()) return { ok: false };
    mainWindow.minimize();
    return { ok: true };
  });

  // Grant camera, display-capture, audio, clipboard, and fullscreen permissions
  session.defaultSession.setPermissionCheckHandler((_webContents, permission) => {
    return ALLOWED_PERMISSIONS.has(permission);
  });

  session.defaultSession.setPermissionRequestHandler((_webContents, permission, callback) => {
    callback(ALLOWED_PERMISSIONS.has(permission));
  });

  // Handle navigator.mediaDevices.getDisplayMedia() with our live Window & Screen Picker
  session.defaultSession.setDisplayMediaRequestHandler(async (request, callback) => {
    let settled = false;
    const finish = (streams) => {
      if (settled) return;
      settled = true;
      callback(streams);
    };

    try {
      const chosen = await openDesktopSourcePicker();
      if (!chosen) {
        finish({});
        return;
      }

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
    const filePath = resolveDistFile(request.url);
    const data = await fs.promises.readFile(filePath);
    return new Response(data, {
      status: 200,
      headers: {
        'Content-Type': getMimeType(filePath),
      },
    });
  });

  buildAppMenu();
  createMainWindow();

  // Register default OS-wide hotkeys immediately on launch
  registerGlobalBotHotkeys({ startBot: 'F7', toggleBot: 'F8', stopBot: 'F9' });

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createMainWindow();
    }
  });

  app.on('before-quit', () => {
    isQuitting = true;
    stopWindowsVoiceProcess();
    stopBridgeGracefully();
  });
});

app.on('will-quit', () => {
  globalShortcut.unregisterAll();
  if (!isQuitting) stopBridgeGracefully();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
