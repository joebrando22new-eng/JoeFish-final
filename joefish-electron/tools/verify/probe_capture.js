'use strict';

/**
 * Capture probe: acquires getDisplayMedia streams (window + screen) through
 * the real picker on a throwaway test instance and samples actual video
 * frames (canvas luminance) to distinguish healthy capture from black frames.
 * Usage: node tools/verify/probe_capture.js <exePath> <port> <freshUserDataDir>
 * Never fires the bridge; stops all acquired tracks when done.
 */

const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');

const exePath = path.resolve(process.argv[2]);
const port = Number(process.argv[3] || 9463);
const userDataDir = process.argv[4];
if (!exePath || !userDataDir) {
  console.error('Usage: node probe_capture.js <exePath> <port> <userDataDir>');
  process.exit(2);
}
fs.mkdirSync(userDataDir, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const child = spawn(exePath, [`--remote-debugging-port=${port}`, `--user-data-dir=${userDataDir}`], {
    cwd: path.dirname(exePath),
    windowsHide: false,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stderr = '';
  child.stderr.on('data', (d) => {
    stderr = (stderr + d.toString()).slice(-50000);
  });
  child.stdout.on('data', () => {});

  const killTestTree = () => {
    // Only our own spawned test tree (by root PID) - never other instances.
    try {
      if (child.pid) execSync(`taskkill /PID ${child.pid} /T /F`, { stdio: 'ignore' });
    } catch {}
  };

  try {
    let pageT = null;
    const t0 = Date.now();
    while (Date.now() - t0 < 45000) {
      if (child.exitCode !== null) throw new Error('exited early code=' + child.exitCode + ' ' + stderr.slice(-1000));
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

    const waitReady = `(async () => {
      const t0 = Date.now();
      while ((!window.joefishDesktop || !window.JoeFishS3) && Date.now() - t0 < 30000) await new Promise(r => setTimeout(r, 200));
      return !!window.joefishDesktop;
    })()`;
    await send('Runtime.evaluate', { expression: waitReady, awaitPromise: true, returnByValue: true });

    async function capturePhase(label, pickKind) {
      const startExpr = `(() => {
        window.__jfStream = null; window.__jfDone = false; window.__jfResult = null;
        navigator.mediaDevices.getDisplayMedia({ video: true })
          .then(s => { window.__jfStream = s; window.__jfResult = 'stream'; })
          .catch(e => { window.__jfResult = 'ERR:' + e.name; })
          .finally(() => { window.__jfDone = true; });
        return 'started';
      })()`;
      await send('Runtime.evaluate', { expression: startExpr });

      let pickerTarget = null;
      const pt0 = Date.now();
      while (Date.now() - pt0 < 20000) {
        try {
          const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
          pickerTarget = l.find((t) => t.type === 'page' && t.url.includes('dropdown-picker')) || null;
        } catch {}
        if (pickerTarget) break;
        await sleep(300);
      }
      if (!pickerTarget) throw new Error(label + ': picker did not open');

      const pws = new WebSocket(pickerTarget.webSocketDebuggerUrl);
      await new Promise((res, rej) => {
        pws.onopen = res;
        pws.onerror = rej;
      });
      let pid = 1;
      const pp = new Map();
      pws.onmessage = (ev) => {
        const m = JSON.parse(ev.data);
        if (m.id && pp.has(m.id)) {
          const p = pp.get(m.id);
          pp.delete(m.id);
          if (m.error) p.reject(new Error(JSON.stringify(m.error)));
          else p.resolve(m.result);
        }
      };
      const psend = (method, params = {}) =>
        new Promise((resolve, reject) => {
          const id = pid++;
          pp.set(id, { resolve, reject });
          pws.send(JSON.stringify({ id, method, params }));
        });
      await psend('Runtime.enable');
      const listExpr = `(async () => {
        const t0 = Date.now();
        while (!window.pickerApi && Date.now() - t0 < 10000) await new Promise(r => setTimeout(r, 150));
        const sources = await window.pickerApi.getSources();
        return sources.map(s => ({ id: s.id, name: s.name, kind: s.kind }));
      })()`;
      const listRes = await psend('Runtime.evaluate', { expression: listExpr, awaitPromise: true, returnByValue: true });
      const sources = (listRes.result && listRes.result.value) || [];
      console.log(`[${label}] sources (${sources.length}):`, JSON.stringify(sources.map((s) => s.kind + ':' + s.name.slice(0, 40))));

      let chosen = null;
      if (pickKind === 'window') {
        chosen =
          sources.find((s) => s.kind === 'window' && /orion/i.test(s.name)) ||
          sources.find((s) => s.kind === 'window' && /chrome/i.test(s.name)) ||
          sources.find((s) => s.kind === 'window' && !/JoeFi\$h/i.test(s.name)) ||
          sources.find((s) => s.kind === 'window') ||
          null;
      } else {
        chosen = sources.find((s) => s.kind === 'screen') || null;
      }
      if (!chosen) {
        await psend('Runtime.evaluate', { expression: 'window.pickerApi.cancel()' }).catch(() => {});
        pws.close();
        return { label, skipped: 'no ' + pickKind + ' source' };
      }
      console.log(`[${label}] choosing:`, chosen.kind, JSON.stringify(chosen.name));
      await psend('Runtime.evaluate', { expression: `window.pickerApi.selectSource(${JSON.stringify(chosen.id)})` });
      pws.close();

      const doneExpr = `(async () => {
        const t0 = Date.now();
        while (!window.__jfDone && Date.now() - t0 < 15000) await new Promise(r => setTimeout(r, 150));
        return { done: !!window.__jfDone, result: window.__jfResult };
      })()`;
      const doneRes = await send('Runtime.evaluate', { expression: doneExpr, awaitPromise: true, returnByValue: true });
      const doneVal = doneRes.result && doneRes.result.value;
      if (!doneVal || doneVal.result !== 'stream') return { label, chosen: chosen.name, settle: doneVal };

      const sampleExpr = `(async () => {
        const stream = window.__jfStream;
        const video = document.createElement('video');
        video.muted = true; video.playsInline = true;
        video.srcObject = stream;
        document.body.appendChild(video);
        await video.play().catch(() => {});
        await new Promise(r => setTimeout(r, 1800));
        const track = stream.getVideoTracks()[0] || null;
        let mean = -1;
        try {
          const c = document.createElement('canvas'); c.width = 64; c.height = 36;
          const ctx = c.getContext('2d');
          ctx.drawImage(video, 0, 0, 64, 36);
          const d = ctx.getImageData(0, 0, 64, 36).data;
          let sum = 0; for (let i = 0; i < d.length; i += 4) sum += (d[i] + d[i+1] + d[i+2]) / 3;
          mean = Math.round((sum / (d.length / 4)) * 10) / 10;
        } catch (e) { mean = 'ERR:' + e.name; }
        const settings = track ? track.getSettings() : null;
        const result = { meanLuminance: mean, videoW: video.videoWidth, videoH: video.videoHeight, readyState: video.readyState, muted: track ? track.muted : null, settings };
        stream.getTracks().forEach(t => t.stop());
        video.remove();
        return result;
      })()`;
      const sampleRes = await send('Runtime.evaluate', { expression: sampleExpr, awaitPromise: true, returnByValue: true });
      if (sampleRes.exceptionDetails) throw new Error(label + ' sample exception: ' + JSON.stringify(sampleRes.exceptionDetails).slice(0, 400));
      return { label, chosen: chosen.name, kind: chosen.kind, ...(sampleRes.result && sampleRes.result.value) };
    }

    async function bundlePhase() {
      // Replicate the bundle's own hook button flow (Cs): click
      // "Pick Live Window" / "[1] Hook", select the Chrome game window in the
      // picker, then sample every <video> the bundle created.
      const clickExpr = `(() => {
        const btns = [...document.querySelectorAll('button')];
        const b = btns.find(x => /Pick Live Window|\\[1\\]\\s*Hook/i.test(x.textContent || ''));
        if (!b) return { clicked: false, labels: btns.map(x => (x.textContent || '').trim().slice(0, 40)).filter(Boolean).slice(0, 25) };
        b.scrollIntoView();
        b.click();
        return { clicked: true, label: (b.textContent || '').trim().slice(0, 60) };
      })()`;
      const clickRes = await send('Runtime.evaluate', { expression: clickExpr, returnByValue: true });
      const clickVal = clickRes.result && clickRes.result.value;
      console.log('[BUNDLE] click:', JSON.stringify(clickVal));
      if (!clickVal || !clickVal.clicked) return { label: 'BUNDLE', clicked: false };

      let pickerTarget = null;
      const pt0 = Date.now();
      while (Date.now() - pt0 < 15000) {
        try {
          const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
          pickerTarget = l.find((t) => t.type === 'page' && t.url.includes('dropdown-picker')) || null;
        } catch {}
        if (pickerTarget) break;
        await sleep(300);
      }
      if (!pickerTarget) {
        const bodyRes = await send('Runtime.evaluate', {
          expression: `(document.body.innerText || '').slice(0, 600)`,
          returnByValue: true,
        });
        return { label: 'BUNDLE', clicked: true, pickerOpened: false, bodySnippet: bodyRes.result && bodyRes.result.value };
      }

      const pws = new WebSocket(pickerTarget.webSocketDebuggerUrl);
      await new Promise((res, rej) => {
        pws.onopen = res;
        pws.onerror = rej;
      });
      let pid = 1;
      const pp = new Map();
      pws.onmessage = (ev) => {
        const m = JSON.parse(ev.data);
        if (m.id && pp.has(m.id)) {
          const p = pp.get(m.id);
          pp.delete(m.id);
          if (m.error) p.reject(new Error(JSON.stringify(m.error)));
          else p.resolve(m.result);
        }
      };
      const psend = (method, params = {}) =>
        new Promise((resolve, reject) => {
          const id = pid++;
          pp.set(id, { resolve, reject });
          pws.send(JSON.stringify({ id, method, params }));
        });
      await psend('Runtime.enable');
      const listExpr = `(async () => {
        const t0 = Date.now();
        while (!window.pickerApi && Date.now() - t0 < 10000) await new Promise(r => setTimeout(r, 150));
        const sources = await window.pickerApi.getSources();
        return sources.map(s => ({ id: s.id, name: s.name, kind: s.kind }));
      })()`;
      const listRes = await psend('Runtime.evaluate', { expression: listExpr, awaitPromise: true, returnByValue: true });
      const sources = (listRes.result && listRes.result.value) || [];
      const chosen =
        sources.find((s) => s.kind === 'window' && /orion/i.test(s.name)) ||
        sources.find((s) => s.kind === 'window' && /chrome/i.test(s.name)) ||
        sources.find((s) => s.kind === 'window' && !/JoeFi\\$h/i.test(s.name)) ||
        null;
      if (!chosen) {
        await psend('Runtime.evaluate', { expression: 'window.pickerApi.cancel()' }).catch(() => {});
        pws.close();
        return { label: 'BUNDLE', pickerOpened: true, chosen: null };
      }
      console.log('[BUNDLE] choosing:', chosen.kind, JSON.stringify(chosen.name));
      await psend('Runtime.evaluate', { expression: `window.pickerApi.selectSource(${JSON.stringify(chosen.id)})` });
      pws.close();

      await sleep(4000);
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
          return { i: idx, w: v.videoWidth, h: v.videoHeight, readyState: v.readyState, paused: v.paused, mean, visible: !!(v.offsetWidth || v.offsetHeight) };
        });
        const body = document.body.innerText || '';
        const m = body.match(/Window hooked:[^\\n]*/);
        return { videos: sampled, hookedText: m ? m[0].slice(0, 120) : null };
      })()`;
      const sampleRes = await send('Runtime.evaluate', { expression: sampleExpr, returnByValue: true });
      if (sampleRes.exceptionDetails)
        throw new Error('bundle sample exception: ' + JSON.stringify(sampleRes.exceptionDetails).slice(0, 400));
      return { label: 'BUNDLE', chosen: chosen.name, ...(sampleRes.result && sampleRes.result.value) };
    }

    const winResult = await capturePhase('WINDOW', 'window');
    console.log('WINDOW RESULT:', JSON.stringify(winResult));
    const screenResult = await capturePhase('SCREEN', 'screen');
    console.log('SCREEN RESULT:', JSON.stringify(screenResult));
    const bundleResult = await bundlePhase();
    console.log('BUNDLE RESULT:', JSON.stringify(bundleResult));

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
    if (exitCode === 'TIMEOUT') throw new Error('test instance did not exit');
    console.log('PROBE DONE');
  } catch (err) {
    console.error('PROBE FAILED:', err && err.stack ? err.stack : err);
    killTestTree();
    process.exit(1);
  }
})();
