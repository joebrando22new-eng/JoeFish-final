'use strict';

const { spawn } = require('child_process');

/**
 * Stdio client for joefish-win32-bridge.exe (native Win32 input / capture inspection).
 * The bridge protocol has no request ids, so responses are matched in FIFO order.
 * A timed-out command therefore cannot be safely left behind: the helper is killed
 * and its queue flushed so a late reply can never be attributed to a later command.
 */
class BridgeClient {
  constructor({ isSupported, resolveExecutable, platform = process.platform, spawnImpl = spawn, logger = console }) {
    this._isSupported = isSupported;
    this._resolveExecutable = resolveExecutable;
    this._platform = platform;
    this._spawn = spawnImpl;
    this._logger = logger;

    this._proc = null;
    this._stdoutBuf = '';
    this._queue = [];
    this._stopping = false;
    this._stderrTail = '';
    this._lastVersion = '';
    this._rttSamples = [];
    this._spawnFailures = 0;
    this._nextSpawnAt = 0;
    this._nextReqId = 1;
  }

  _scheduleBackoff(child) {
    if (child && child._jfBackoffCounted) return;
    if (child) child._jfBackoffCounted = true;
    this._spawnFailures += 1;
    const delayMs = Math.min(5000, 250 * 2 ** (this._spawnFailures - 1));
    this._nextSpawnAt = Date.now() + delayMs;
  }

  getVersion() {
    return this._lastVersion;
  }

  getStderrTail() {
    return this._stderrTail;
  }

  getStats() {
    const samples = this._rttSamples.slice().sort((a, b) => a - b);
    if (!samples.length) return { count: 0, p50Ms: null, p95Ms: null, maxMs: null };
    const pick = (q) => samples[Math.min(samples.length - 1, Math.floor(q * samples.length))];
    return {
      count: samples.length,
      p50Ms: Math.round(pick(0.5) * 10) / 10,
      p95Ms: Math.round(pick(0.95) * 10) / 10,
      maxMs: Math.round(samples[samples.length - 1] * 10) / 10,
    };
  }

  isRunning() {
    return Boolean(this._proc && !this._proc.killed);
  }

  _flushQueue(errMsg) {
    while (this._queue.length > 0) {
      const item = this._queue.shift();
      clearTimeout(item.timer);
      item.resolve({ ok: false, error: errMsg || 'Win32 bridge terminated' });
    }
  }

  _discardProcess(errorForQueue) {
    const proc = this._proc;
    this._proc = null;
    this._stdoutBuf = '';
    this._scheduleBackoff(proc);
    if (proc) {
      try {
        // Best-effort input release before teardown: the helper may be killed
        // mid-press (command timeout), and a stuck button must never survive a
        // bridge restart. Same contract as stopGracefully().
        proc.stdin.write('{"cmd":"release"}\n');
      } catch {
        // ignore
      }
      try {
        proc.stdin.end();
      } catch {
        // ignore
      }
      try {
        if (!proc.killed) proc.kill();
      } catch {
        // ignore
      }
    }
    this._flushQueue(errorForQueue);
  }

  ensureRunning() {
    if (this._stopping) return false;
    if (this.isRunning()) return true;
    if (Date.now() < this._nextSpawnAt) return false;
    if (!this._isSupported()) return false;

    const exePath = this._resolveExecutable();
    if (!exePath) {
      this._logger.warn('[Win32Bridge] Helper executable not found');
      return false;
    }

    let child;
    try {
      if (this._platform === 'win32') {
        child = this._spawn(exePath, [], {
          windowsHide: true,
          stdio: ['pipe', 'pipe', 'pipe'],
        });
      } else {
        child = this._spawn('/usr/lib/wine/wine64', [exePath], {
          stdio: ['pipe', 'pipe', 'pipe'],
        });
      }
    } catch (err) {
      this._logger.error('[Win32Bridge] Failed to spawn helper:', err);
      this._proc = null;
      return false;
    }

    this._proc = child;
    this._stdoutBuf = '';

    child.stdout.on('data', (chunk) => {
      if (this._proc !== child) return;
      this._stdoutBuf += chunk.toString('utf8');
      let nlIdx;
      while ((nlIdx = this._stdoutBuf.indexOf('\n')) !== -1) {
        const line = this._stdoutBuf.slice(0, nlIdx).trim();
        this._stdoutBuf = this._stdoutBuf.slice(nlIdx + 1);
        if (!line) continue;
        if (!line.startsWith('{')) continue;
        let parsed = null;
        let malformed = false;
        try {
          parsed = JSON.parse(line);
        } catch {
          malformed = true;
        }
        // Protocol-v2 ready: if the bridge ever echoes ids, match by id;
        // otherwise fall back to strict FIFO (current bridge behaviour).
        let pending = null;
        if (!malformed && parsed && parsed.id !== undefined) {
          const idx = this._queue.findIndex((q) => q.id === parsed.id);
          if (idx !== -1) pending = this._queue.splice(idx, 1)[0];
        }
        if (!pending) pending = this._queue.shift();
        if (pending) {
          clearTimeout(pending.timer);
          if (pending.t0) {
            this._rttSamples.push(Date.now() - pending.t0);
            if (this._rttSamples.length > 100) this._rttSamples = this._rttSamples.slice(-100);
            this._spawnFailures = 0;
          }
          if (malformed) {
            pending.resolve({ ok: false, error: 'Malformed JSON from Win32 bridge' });
          } else {
            if (parsed && typeof parsed.version === 'string' && parsed.version) this._lastVersion = parsed.version;
            pending.resolve(parsed);
          }
        }
      }
    });

    child.stderr.on('data', (chunk) => {
      // Keep a diagnostic tail separate from the JSON stdout protocol.
      this._stderrTail = (this._stderrTail + chunk.toString('utf8')).slice(-4000);
    });

    child.on('exit', () => {
      if (this._proc === child) {
        this._proc = null;
        this._scheduleBackoff(child);
      }
      this._flushQueue('Win32 bridge exited unexpectedly');
    });

    child.on('error', (err) => {
      this._logger.error('[Win32Bridge] Process error:', err);
      if (this._proc === child) {
        this._proc = null;
        this._scheduleBackoff(child);
      }
      this._flushQueue(err && err.message ? err.message : 'Win32 bridge process error');
    });

    return true;
  }

  send(payload, timeoutMs = 1500) {
    return new Promise((resolve) => {
      if (!this.ensureRunning() || !this._proc || !this._proc.stdin) {
        resolve({
          ok: false,
          error: this._isSupported()
            ? 'Native Win32 bridge executable unavailable'
            : 'Native Win32 input injection runs on Windows 10/11',
        });
        return;
      }
      if (this._queue.length >= 64) {
        resolve({ ok: false, error: 'Win32 bridge queue full' });
        return;
      }

      const timer = setTimeout(() => {
        const idx = this._queue.findIndex((q) => q.timer === timer);
        if (idx === -1) return;
        this._queue.splice(idx, 1);
        resolve({ ok: false, error: 'Win32 bridge command timed out' });
        // Without request ids a late reply is indistinguishable from the next
        // command's reply, so discard the helper and fail every queued caller.
        this._discardProcess('Win32 bridge restarted after command timeout');
      }, timeoutMs);

      const reqId = this._nextReqId++;
      this._queue.push({ resolve, timer, t0: Date.now(), id: reqId });
      try {
        this._proc.stdin.write(JSON.stringify({ ...(payload || {}), id: reqId }) + '\n');
      } catch (err) {
        clearTimeout(timer);
        const idx = this._queue.findIndex((q) => q.timer === timer);
        if (idx !== -1) this._queue.splice(idx, 1);
        resolve({ ok: false, error: err instanceof Error ? err.message : 'Write failed' });
      }
    });
  }

  stopGracefully() {
    this._stopping = true;
    if (!this._proc) return;
    const proc = this._proc;
    this._proc = null;
    try {
      proc.stdin.write('{"cmd":"release"}\n');
      proc.stdin.end();
    } catch {
      // ignore
    }
    setTimeout(() => {
      try {
        if (!proc.killed) proc.kill();
      } catch {
        // ignore
      }
    }, 150);
  }
}

module.exports = { BridgeClient };
