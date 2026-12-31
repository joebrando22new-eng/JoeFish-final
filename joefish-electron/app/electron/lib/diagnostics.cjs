'use strict';

const fs = require('fs');
const path = require('path');

const DEFAULT_FLAGS = {
  schemaVersion: 1,
  enableDevTools: false,
  telemetry: false,
  logLevel: 'info',
  updateFeedUrl: '',
  offlineMode: false,
  autoReleaseOnFocusLoss: true,
  autoHookOnLaunch: true,
};

/** Strip secrets and user-identifying paths from text bound for support files. */
function redactText(text, homeDir) {
  if (typeof text !== 'string') return text;
  let out = text;
  out = out.replace(/sk_[A-Za-z0-9_\-]{8,}/g, 'sk_[REDACTED]');
  out = out.replace(/AIza[0-9A-Za-z_\-]{10,}/g, '[REDACTED_API_KEY]');
  out = out.replace(/x-goog-api-key["':\s=]+[A-Za-z0-9_\-]{8,}/gi, 'x-goog-api-key: [REDACTED]');
  if (homeDir) out = out.split(homeDir).join('%USERPROFILE%');
  out = out.replace(/[A-Za-z]:\\Users\\[^\\/\s]+/g, '%USERPROFILE%');
  return out;
}

/**
 * Load feature flags from `<userDataDir>/feature-flags.json`.
 * Unknown/newer schema versions fall back to defaults (with a warning);
 * the JOEFISH_ENABLE_DEVTOOLS env var always wins for DevTools.
 */
function loadFeatureFlags(userDataDir, env = process.env, logger = null) {
  const flags = { ...DEFAULT_FLAGS };
  if (userDataDir) {
    try {
      const raw = fs.readFileSync(path.join(userDataDir, 'feature-flags.json'), 'utf8');
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        if (Number(parsed.schemaVersion) > DEFAULT_FLAGS.schemaVersion) {
          if (logger) logger.warn('feature-flags-newer-schema', { found: parsed.schemaVersion });
        } else {
          if (typeof parsed.enableDevTools === 'boolean') flags.enableDevTools = parsed.enableDevTools;
          if (typeof parsed.telemetry === 'boolean') flags.telemetry = parsed.telemetry;
          if (typeof parsed.logLevel === 'string') flags.logLevel = parsed.logLevel;
          if (typeof parsed.updateFeedUrl === 'string') flags.updateFeedUrl = parsed.updateFeedUrl;
          if (typeof parsed.offlineMode === 'boolean') flags.offlineMode = parsed.offlineMode;
          if (typeof parsed.autoReleaseOnFocusLoss === 'boolean')
            flags.autoReleaseOnFocusLoss = parsed.autoReleaseOnFocusLoss;
          if (typeof parsed.autoHookOnLaunch === 'boolean') flags.autoHookOnLaunch = parsed.autoHookOnLaunch;
          if (Number.isFinite(Number(parsed.schemaVersion))) flags.schemaVersion = Number(parsed.schemaVersion);
        }
      }
    } catch {
      // missing/unreadable flags file -> defaults
    }
  }
  if (env && env.JOEFISH_ENABLE_DEVTOOLS === '1') flags.enableDevTools = true;
  return flags;
}

/** Semver-ish compare: 1 if a>b, -1 if a<b, 0 if equal (missing parts = 0). */
function compareVersions(a, b) {
  const pa = String(a || '0').split('.').map((n) => Number.parseInt(n, 10) || 0);
  const pb = String(b || '0').split('.').map((n) => Number.parseInt(n, 10) || 0);
  const len = Math.max(pa.length, pb.length);
  for (let i = 0; i < len; i++) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d !== 0) return d > 0 ? 1 : -1;
  }
  return 0;
}

/** Assemble the diagnostics snapshot returned by desktop:get-diagnostics. */
function buildDiagnostics(input) {
  const homeDir = input.homeDir || null;
  const redact = (v) => (typeof v === 'string' ? redactText(v, homeDir) : v);
  return {
    generatedAt: new Date().toISOString(),
    app: {
      version: input.appVersion || null,
      electron: input.electronVersion || null,
      chrome: input.chromeVersion || null,
      node: input.nodeVersion || null,
      platform: input.platform || process.platform,
      arch: input.arch || process.arch,
      uptimeSec: Math.round(process.uptime()),
    },
    paths: {
      userData: redact(input.userDataDir || null),
      stateDir: redact(input.stateDir || null),
      logPath: redact(input.logPath || null),
    },
    engine: {
      executable: redact(input.engineExe || null),
      exists: Boolean(input.engineExe),
      sha256: input.engineSha256 || null,
      files: input.engineFiles || null,
    },
    bridge: {
      executable: redact(input.bridgeExe || null),
      exists: Boolean(input.bridgeExe),
      sha256: input.bridgeSha256 || null,
      version: input.bridgeVersion || null,
      stats: input.bridgeStats || null,
      stderrTail: input.bridgeStderrTail ? redact(String(input.bridgeStderrTail).slice(-1000)) : null,
    },
    permissions: input.permissions || {},
    hotkeys: {
      conflicts: input.hotkeyConflicts || [],
      historyTail: (input.hotkeyHistory || []).slice(-20),
    },
    flags: input.flags || { ...DEFAULT_FLAGS },
    shots: { totalNativeShotsDispatched: input.totalNativeShotsDispatched || 0 },
    update: {
      channel: input.updateFeedUrl ? 'custom' : 'none',
      feedUrl: input.updateFeedUrl || null,
      updatesEnabled: Boolean(input.updateFeedUrl),
    },
  };
}

module.exports = { DEFAULT_FLAGS, redactText, loadFeatureFlags, compareVersions, buildDiagnostics };
