const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('joefishDesktop', {
  platform: process.platform,
  arch: process.arch,
  versions: {
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    node: process.versions.node,
  },
  isDesktopApp: true,
  sandboxed: process.sandboxed === true,
  getLastPickedWindowName: () => ipcRenderer.invoke('desktop:get-last-picked-window'),
  getLastPickedSource: () => ipcRenderer.invoke('desktop:get-last-picked-source'),
  testPickSource: (id) => ipcRenderer.invoke('__test:pick-source', id),
  testListSources: () => ipcRenderer.invoke('__test:list-sources'),
  getBridgeStatus: (title) => ipcRenderer.invoke('desktop:get-bridge-status', title),
  fireWin32Shot: (payload) => ipcRenderer.invoke('desktop:fire-shot', payload),
  testWin32Shot: (payload) => ipcRenderer.invoke('desktop:test-shot', payload),
  releaseWin32Input: () => ipcRenderer.invoke('desktop:release-input'),
  measureBridgeLatency: () => ipcRenderer.invoke('desktop:measure-bridge-latency'),
  scanRoiWithWindowsOcr: (pngBase64) => ipcRenderer.invoke('desktop:ocr-scan-roi', pngBase64),
  setVoiceTriggersEnabled: (enabled, confidence) =>
    ipcRenderer.invoke('desktop:set-voice-triggers', enabled, confidence),
  getDiagnostics: () => ipcRenderer.invoke('desktop:get-diagnostics'),
  exportSupportBundle: () => ipcRenderer.invoke('desktop:export-support-bundle'),
  getMediaAccessStatus: (media) => ipcRenderer.invoke('desktop:get-media-access-status', media),
  getHotkeyDiagnostics: () => ipcRenderer.invoke('desktop:get-hotkey-diagnostics'),
  exportHotkeyProfile: (hotkeys, options) => ipcRenderer.invoke('desktop:hotkeys-export-profile', hotkeys, options),
  importHotkeyProfile: (jsonText) => ipcRenderer.invoke('desktop:hotkeys-import-profile', jsonText),
  syncGlobalHotkeys: (hotkeys, options) => ipcRenderer.invoke('desktop:sync-hotkeys', hotkeys, options),
  setMiniHudMode: (enabled) => ipcRenderer.invoke('desktop:set-mini-hud', enabled),
  minimizeWindow: () => ipcRenderer.invoke('desktop:minimize-window'),
  onGlobalHotkey: (cb) => {
    const fn = (_event, action) => cb(action);
    ipcRenderer.on('desktop:global-hotkey', fn);
    return () => ipcRenderer.removeListener('desktop:global-hotkey', fn);
  },
  onVoiceStatus: (cb) => {
    const fn = (_event, status) => cb(status);
    ipcRenderer.on('desktop:voice-status', fn);
    return () => ipcRenderer.removeListener('desktop:voice-status', fn);
  },
  engineStatus: () => ipcRenderer.invoke('engine:status'),
  engineReset: (payload) => ipcRenderer.invoke('engine:reset', payload || {}),
  engineStep: (payload) => ipcRenderer.invoke('engine:step', payload || {}),
  engineEval: (payload) => ipcRenderer.invoke('engine:eval', payload || {}),
  enginePrune: (payload) => ipcRenderer.invoke('engine:prune', payload || {}),
  engineVerdict: (payload) => ipcRenderer.invoke('engine:verdict', payload || {}),
  engineSim: (payload) => ipcRenderer.invoke('engine:sim', payload || {}),
  engineSelftest: () => ipcRenderer.invoke('engine:selftest'),
  cancelEngineSim: () => ipcRenderer.invoke('engine:cancel-sim'),
  checkForUpdates: () => ipcRenderer.invoke('desktop:check-for-updates'),
  onUpdateAvailable: (cb) => {
    const fn = (_event, meta) => cb(meta);
    ipcRenderer.on('desktop:update-available', fn);
    return () => ipcRenderer.removeListener('desktop:update-available', fn);
  },
});
