'use strict';

/**
 * Auto-hook probe: launches a test instance against a userData dir that
 * already has last-source.json (written by a prior manual hook), then
 * verifies — without ANY click from the probe — that the app auto-hooks:
 * picker never opens, display-media-auto-hook is logged, and the bundle's
 * own <video> is playing non-black frames.
 * Usage: node tools/verify/probe_autohook.js <exePath> <port> <userDataDir>
 */

const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');

const exePath = path.resolve(process.argv[2]);
const port = Number(process.argv[3] || 9470);
const userDataDir = process.argv[4];
if (!exePath || !userDataDir) {
  console.error('Usage: node probe_autohook.js <exePath> <port> <userDataDir>');
  process.exit(2);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const savedPath = path.join(userDataDir, 'last-source.json');
  if (!fs.existsSync(savedPath)) throw new Error('precondition: last-source.json missing in ' + userDataDir);
  console.log('saved source:', fs.readFileSync(savedPath, 'utf8').trim());

  const child = spawn(exePath, [`--remote-debugging-port=${port}`, `--user-data-dir=${userDataDir}`], {
    cwd: path.dirname(exePath),
    windowsHide: false,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  child.stdout.on('data', () => {});
  child.stderr.on('data', () => {});

  const killTree = () => {
    try {
      if (child.pid) execSync(`taskkill /PID ${child.pid} /T /F`, { stdio: 'ignore' });
    } catch {}
  };

  try {
    let pageT = null;
    const t0 = Date.now();
    while (Date.now() - t0 < 45000) {
      try {
        const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
        pageT = list.find((t) => t.type === 'page' && t.url.startsWith('app://joefish'));
        if (pageT) break;
      } catch {}
      await sleep(300);
    }
    if (!pageT) throw new Error('no CDP page');

    const ws = new WebSocket(pageT.webSocketDebuggerUrl);
    await new Promise((res, rej) => {
      ws.onopen = res;
      ws.onerror = rej;
    });
    let nextId = 1;
    const pending = new Map();
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const p = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
        else p.resolve(msg.result);
      }
    };
    const send = (method, params = {}) =>
      new Promise((resolve, reject) => {
        const id = nextId++;
        pending.set(id, { resolve, reject });
        ws.send(JSON.stringify({ id, method, params }));
      });
    await send('Runtime.enable');
    await send('Page.enable');

    // Auto-hook must NOT open the native picker (no display-media-picker-open marker).
    let pickerOpened = false;
    const watchDeadline = Date.now() + 9000;
    while (Date.now() < watchDeadline) {
      try {
        const lp = path.join(userDataDir, 'logs', 'main.jsonl');
        if (fs.existsSync(lp) && fs.readFileSync(lp, 'utf8').includes('display-media-picker-open')) pickerOpened = true;
      } catch {}
      await sleep(400);
    }

    const sampleExpr = `(() => {
      const videos = [...document.querySelectorAll('video')];
      const sampled = videos.map((v, idx) => {
        let mean = -1;
        try {
          const c = document.createElement('canvas'); c.width = 32; c.height = 18;
          const ctx = c.getContext('2d');
          ctx.drawImage(v, 0, 0, 32, 18);
          const d = ctx.getImageData(0, 0, 32, 18).data;
          let s = 0; for (let i = 0; i < d.length; i += 4) s += (d[i] + d[i+1] + d[i+2]) / 3;
          mean = Math.round((s / (d.length / 4)) * 10) / 10;
        } catch (e) { mean = 'ERR:' + e.name; }
        return { i: idx, w: v.videoWidth, h: v.videoHeight, readyState: v.readyState, paused: v.paused, mean };
      });
      const hookButtons = [...document.querySelectorAll('button')]
        .map((x) => (x.textContent || '').trim().slice(0, 40))
        .filter((t) => /hook|unhook|live/i.test(t));
      return { videos: sampled, hookButtons, bodyHasHooked: /Window hooked/i.test(document.body.innerText || '') };
    })()`;
    // Poll until the bundle attaches its <video> (auto-hook may land just
    // before React commits the stream to the DOM).
    let sample = null;
    const sampleDeadline = Date.now() + 20000;
    while (Date.now() < sampleDeadline) {
      const sampleRes = await send('Runtime.evaluate', { expression: sampleExpr, returnByValue: true });
      sample = sampleRes.result && sampleRes.result.value;
      if (sample && sample.videos && sample.videos.length > 0) break;
      await sleep(1000);
    }
    console.log('pickerOpened:', pickerOpened);
    console.log('videos after auto-hook window:', JSON.stringify(sample));

    const logPath = path.join(userDataDir, 'logs', 'main.jsonl');
    const logText = fs.existsSync(logPath) ? fs.readFileSync(logPath, 'utf8') : '';
    const autoLines = logText.split('\n').filter((l) => l.includes('auto-hook') || l.includes('display-media'));
    console.log('auto-hook log lines:', JSON.stringify(autoLines, null, 1).slice(0, 1200));

    const ver = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
    const bws = new WebSocket(ver.webSocketDebuggerUrl);
    await new Promise((res, rej) => {
      bws.onopen = res;
      bws.onerror = rej;
    });
    bws.send(JSON.stringify({ id: 1, method: 'Browser.close' }));
    const exitCode = await new Promise((resolve) => {
      const timer = setTimeout(() => resolve('TIMEOUT'), 15000);
      child.on('exit', (c) => {
        clearTimeout(timer);
        resolve(c);
      });
    });
    console.log('test instance exit:', exitCode);
    ws.close();
    try {
      bws.close();
    } catch {}

    const liveVideo = sample && sample.videos && sample.videos.find((v) => v.readyState >= 2 && typeof v.mean === 'number' && v.mean > 2);
    const autoLogged = autoLines.some((l) => l.includes('display-media-auto-hook'));
    console.log('AUTO-HOOK RESULT:', JSON.stringify({ pickerOpened, autoLogged, liveVideo: !!liveVideo }));
    if (pickerOpened) throw new Error('picker opened during auto-hook window (should have been bypassed)');
    if (!autoLogged) throw new Error('no display-media-auto-hook log line');
    if (!liveVideo) throw new Error('no live non-black video after auto-hook');
    console.log('PROBE AUTOHOOK PASSED');
  } catch (err) {
    console.error('PROBE AUTOHOOK FAILED:', err && err.stack ? err.stack : err);
    killTree();
    process.exit(1);
  }
})();
