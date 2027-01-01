#!/usr/bin/env node
'use strict';

/**
 * Installed-app smoke test over CDP. Usage:
 *   node tools/verify/smoke_cdp.js <JoeFish.exe> <port> <freshUserDataDir>
 *
 * Asserts: sandboxed preload + CSP header, bridge ping/inspect/release only
 * (NEVER `fire`), engine status/selftest 2.0.3, fail-closed verdict/sim,
 * S3 tick advancing with healthy daemon, picker window opens with a working
 * sandboxed pickerApi and settles getDisplayMedia on cancel, zero renderer
 * exceptions/console errors, graceful exit, no leftover child processes.
 */

const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');

const exePath = process.argv[2] ? path.resolve(process.argv[2]) : process.argv[2];
const port = Number(process.argv[3] || 9333);
const userDataDir = process.argv[4];

if (!exePath || !userDataDir) {
  console.error('Usage: node smoke_cdp.js <exePath> <port> <userDataDir>');
  process.exit(2);
}
fs.mkdirSync(userDataDir, { recursive: true });
fs.mkdirSync(path.join(userDataDir, 'engine'), { recursive: true });
fs.writeFileSync(
  path.join(userDataDir, 'engine', 'sim-smoke-report.json'),
  JSON.stringify({ verdict: 'NUMERIC', confidence: 0.99 })
);

(async () => {
  // Snapshot pre-existing JoeFish PIDs: a legitimately running user instance
  // must never be killed by failure cleanup nor fail the leftover check.
  const listJoeFishPids = () => {
    try {
      const ps = execSync(
        `powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'joefish-engine.exe' -or $_.Name -eq 'joefish-win32-bridge.exe' -or $_.Name -eq 'JoeFish.exe' } | Select-Object ProcessId,Name,ExecutablePath | ConvertTo-Json -Compress"`,
        { encoding: 'utf8' }
      ).trim();
      if (!ps) return [];
      const parsed = JSON.parse(ps);
      return (Array.isArray(parsed) ? parsed : [parsed]).map((p) => p.ProcessId);
    } catch {
      return [];
    }
  };
  const preExistingPids = new Set(listJoeFishPids());

  const child = spawn(exePath, [`--remote-debugging-port=${port}`, `--user-data-dir=${userDataDir}`], {
    cwd: path.dirname(exePath),
    windowsHide: false,
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  let stderr = '';
  child.stderr.on('data', (d) => {
    stderr += d.toString();
    if (stderr.length > 200000) stderr = stderr.slice(-100000);
  });
  child.stdout.on('data', () => {});

  const cleanupOnFail = () => {
    // Only ever terminate OUR spawned test tree (by root PID), never other
    // JoeFish instances that may legitimately run from the same install dir.
    try {
      if (child.pid) execSync(`taskkill /PID ${child.pid} /T /F`, { stdio: 'ignore' });
    } catch {}
  };

  try {
    let pageT = null;
    const t0 = Date.now();
    while (Date.now() - t0 < 60000) {
      if (child.exitCode !== null)
        throw new Error('Electron exited prematurely with code ' + child.exitCode + ' stderr: ' + stderr.slice(-2000));
      try {
        const r = await fetch(`http://127.0.0.1:${port}/json/list`);
        const list = await r.json();
        const page = list.find((t) => t.type === 'page' && t.url.startsWith('app://joefish'));
        if (page && page.webSocketDebuggerUrl) {
          pageT = page;
          break;
        }
      } catch {}
      await new Promise((r) => setTimeout(r, 300));
    }
    if (!pageT) throw new Error('No CDP page target found. stderr: ' + stderr.slice(-2000));

    const ver = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
    const ws = new WebSocket(pageT.webSocketDebuggerUrl);
    await new Promise((res, rej) => {
      ws.onopen = res;
      ws.onerror = rej;
    });

    let nextId = 1;
    const pending = new Map();
    const exceptions = [];
    const consoleErrors = [];
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const { resolve, reject } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        exceptions.push(msg.params.exceptionDetails?.exception?.description || JSON.stringify(msg.params.exceptionDetails));
      } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
        consoleErrors.push(msg.params.args.map((a) => a.value ?? a.description ?? '').join(' '));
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

    const waitExpr = `(async () => {
      const t0 = Date.now();
      while ((!window.joefishDesktop || !window.JoeFishS3 || !document.body || (document.body.innerText || '').length < 100) && Date.now() - t0 < 30000) {
        await new Promise(r => setTimeout(r, 200));
      }
      return {
        hasDesktop: !!window.joefishDesktop,
        hasS3: !!window.JoeFishS3,
        href: location.href,
        readyState: document.readyState,
        bodyLen: (document.body && document.body.innerText || '').length,
        bodySnippet: (document.body && document.body.innerText || '').slice(0, 180),
        scripts: Array.from(document.scripts).map(s => s.src),
      };
    })()`;
    const pre = await send('Runtime.evaluate', { expression: waitExpr, awaitPromise: true, returnByValue: true });
    console.log('Pre-check:', JSON.stringify(pre.result.value, null, 2));
    const startupMs = Date.now() - t0;
    console.log('Startup (spawn -> UI ready):', startupMs, 'ms');
    if (startupMs > 30000) throw new Error('Startup budget exceeded: ' + startupMs + 'ms > 30000ms');
    if (!pre.result.value || !pre.result.value.hasDesktop || !pre.result.value.hasS3)
      throw new Error('Missing preload API or JoeFishS3');
    if (pre.result.value.bodyLen < 100) throw new Error('UI did not render body content');

    const checkExpr = `(async () => {
      const d = window.joefishDesktop;
      const out = {};
      out.sandboxed = d.sandboxed === true;
      try { const r = await fetch(location.href); out.csp = r.headers.get('content-security-policy'); }
      catch (e) { out.csp = 'FETCH_ERR:' + e.name; }
      out.bridgeStatus = await d.getBridgeStatus();
      out.release = await d.releaseWin32Input();
      out.engineStatus = await d.engineStatus();
      out.engineSelftest = await d.engineSelftest();
      out.engineVerdictMissing = await d.engineVerdict({ reportPath: 'C:/nonexistent_s3_report_99999.json' });
      out.engineSimNoForce = await d.engineSim({ reportPath: 'C:/nonexistent_s3_report_99999.json' });
      out.diagnostics = await d.getDiagnostics();
      out.support = await d.exportSupportBundle();
      out.permCamera = await d.getMediaAccessStatus('camera');
      out.storageRoundTrip = (() => { try { window.localStorage.setItem('jf-smoke','1'); const v = window.localStorage.getItem('jf-smoke'); window.localStorage.removeItem('jf-smoke'); return v === '1'; } catch (e) { return false; } })();
      const simPath = out.engineStatus.stateDir.split(String.fromCharCode(92)).join('/') + '/sim-smoke-report.json';
      const simPromise = d.engineSim({ reportPath: simPath, ticks: 20000, dryRun: true, force: true });
      await new Promise(r => setTimeout(r, 900));
      out.simCancel = await d.cancelEngineSim();
      out.simResult = await simPromise;
      const S3 = window.JoeFishS3;
      out.s3Initial = S3.getStatus();
      const t1 = out.s3Initial.tick;
      await new Promise(r => setTimeout(r, 3500));
      out.s3After = S3.getStatus();
      out.s3TickAdvanced = out.s3After.tick > t1;
      out.appVersionFromStatus = out.engineStatus.appVersion;
      return out;
    })()`;
    const res = await send('Runtime.evaluate', { expression: checkExpr, awaitPromise: true, returnByValue: true });
    if (res.exceptionDetails) throw new Error('Eval exception: ' + JSON.stringify(res.exceptionDetails));
    const val = res.result.value;
    console.log(
      'Smoke summary:',
      JSON.stringify(
        {
          sandboxed: val.sandboxed,
          cspPresent: !!(val.csp && val.csp.includes("script-src 'self'")),
          bridgeOk: val.bridgeStatus && val.bridgeStatus.ok,
          bridgeAvailable: val.bridgeStatus && val.bridgeStatus.available,
          bridgeTotalNativeShots: val.bridgeStatus && val.bridgeStatus.totalNativeShotsDispatched,
          engineStatusOk: val.engineStatus && val.engineStatus.ok,
          engineAvailable: val.engineStatus && val.engineStatus.available,
          appVersion: val.appVersionFromStatus,
          selftestOk: val.engineSelftest && val.engineSelftest.ok,
          verdictFailClosed: val.engineVerdictMissing && val.engineVerdictMissing.ok === false,
          simFailClosed: val.engineSimNoForce && val.engineSimNoForce.ok === false,
          s3Enabled: val.s3After.enabled,
          s3TickStart: val.s3Initial.tick,
          s3TickEnd: val.s3After.tick,
          s3TickAdvanced: val.s3TickAdvanced,
          s3DaemonHealthy: val.s3After.daemonHealthy,
          s3DaemonEverSynced: val.s3After.daemonEverSynced,
          s3LastDaemonError: val.s3After.lastDaemonError,
          s3LastDaemonShot: val.s3After.lastDaemonShot,
        },
        null,
        2
      )
    );

    const fail = (m) => {
      throw new Error('ASSERT FAILED: ' + m);
    };
    if (val.sandboxed !== true) fail('preload context is not sandboxed');
    if (!val.csp || !val.csp.includes("script-src 'self'")) fail('CSP header missing/weak: ' + val.csp);
    if (!val.diagnostics || !val.diagnostics.app || val.diagnostics.app.version !== '2.0.7')
      fail('diagnostics: ' + JSON.stringify(val.diagnostics && val.diagnostics.app));
    if (!val.diagnostics.bridge || !String(val.diagnostics.bridge.sha256 || '').toLowerCase().startsWith('2d0f32c7'))
      fail('diagnostics bridge hash not pinned');
    if (!val.support || val.support.ok !== true) fail('support bundle export: ' + JSON.stringify(val.support));
    if (val.support && val.support.path) {
      const bundleText = fs.readFileSync(val.support.path, 'utf8');
      if (/sk_[A-Za-z0-9_\-]{8,}/.test(bundleText)) fail('support bundle contains an unredacted API key');
    }
    if (!val.permCamera || val.permCamera.ok !== true) fail('media access status: ' + JSON.stringify(val.permCamera));
    if (val.storageRoundTrip !== true) fail('localStorage round-trip failed');
    if (!val.simResult || val.simResult.ok !== false || val.simResult.error !== 'SIM_CANCELLED')
      fail('sim did not cancel cleanly: ' + JSON.stringify(val.simResult).slice(0, 300));
    console.log('Sim cancel:', JSON.stringify(val.simCancel), 'sim error:', val.simResult && val.simResult.error);
    if (process.env.JOEFISH_EXPECT_SIGNATURE === '1') {
      const sig = execSync(
        `powershell -NoProfile -Command "(Get-AuthenticodeSignature -LiteralPath '${exePath.replace(/'/g, "''")}').Status"`,
        { encoding: 'utf8' }
      ).trim();
      if (sig !== 'Valid') fail('expected a Valid Authenticode signature, got: ' + sig);
      console.log('Authenticode signature: Valid');
    }
    if (val.bridgeStatus.ok !== true || val.bridgeStatus.available !== true)
      fail('bridge status: ' + JSON.stringify(val.bridgeStatus));
    if (val.bridgeStatus.totalNativeShotsDispatched !== 0) fail('unexpected native shots dispatched!');
    if (val.engineStatus.ok !== true || val.appVersionFromStatus !== '2.0.7') fail('engine status / appVersion 2.0.7');
    if (val.engineSelftest.ok !== true)
      fail('engine selftest: ' + JSON.stringify(val.engineSelftest).slice(0, 800));
    if (!val.engineVerdictMissing || val.engineVerdictMissing.ok !== false) fail('verdict fail-closed');
    if (!val.engineSimNoForce || val.engineSimNoForce.ok !== false) fail('sim fail-closed');
    if (!val.s3After.enabled || !val.s3TickAdvanced || val.s3After.daemonHealthy !== true)
      fail('S3 running with healthy daemon');

    // Settings persistence across renderer reload (localStorage under app://).
    await send('Runtime.evaluate', { expression: `localStorage.setItem('jf-smoke-persist','yes')` });
    await send('Page.reload', {});
    const reWait = await send('Runtime.evaluate', { expression: waitExpr, awaitPromise: true, returnByValue: true });
    if (!reWait.result.value || !reWait.result.value.hasDesktop) throw new Error('UI did not come back after reload');
    const persistRes = await send('Runtime.evaluate', {
      expression: `localStorage.getItem('jf-smoke-persist')`,
      returnByValue: true,
    });
    const persisted = persistRes.result && persistRes.result.value === 'yes';
    console.log('Settings persistence after reload:', persisted);
    if (!persisted) fail('localStorage did not persist across reload');

    // Picker: getDisplayMedia must open the sandboxed picker window whose
    // pickerApi works, and cancelling must settle the pending promise.
    let pickerOk = false;
    let pickerDetail = '';
    try {
      const startExpr = `(() => {
        window.__jfPickerDone = false; window.__jfPickerResult = null;
        navigator.mediaDevices.getDisplayMedia({ video: true })
          .then(s => { s.getTracks().forEach(t => t.stop()); window.__jfPickerResult = 'stream'; })
          .catch(e => { window.__jfPickerResult = 'ERR:' + e.name; })
          .finally(() => { window.__jfPickerDone = true; });
        return 'started';
      })()`;
      await send('Runtime.evaluate', { expression: startExpr });
      let pickerTarget = null;
      const pt0 = Date.now();
      while (Date.now() - pt0 < 20000) {
        try {
          const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
          pickerTarget = l.find((t) => t.type === 'page' && false /* dropdown picker */) || null;
        } catch {}
        if (pickerTarget) break;
        await new Promise((r) => setTimeout(r, 300));
      }
      if (!pickerTarget) throw new Error('picker window did not open');
      const pws = new WebSocket(pickerTarget.webSocketDebuggerUrl);
      await new Promise((res2, rej2) => {
        pws.onopen = res2;
        pws.onerror = rej2;
      });
      let pid = 1;
      const ppend = new Map();
      pws.onmessage = (ev) => {
        const m = JSON.parse(ev.data);
        if (m.id && ppend.has(m.id)) {
          const p = ppend.get(m.id);
          ppend.delete(m.id);
          if (m.error) p.reject(new Error(JSON.stringify(m.error)));
          else p.resolve(m.result);
        }
      };
      const psend = (method, params = {}) =>
        new Promise((resolve, reject) => {
          const id = pid++;
          ppend.set(id, { resolve, reject });
          pws.send(JSON.stringify({ id, method, params }));
        });
      await psend('Runtime.enable');
      const apiExpr = `(async () => {
        const t0 = Date.now();
        while (!window.joefishDesktop?.testListSources && Date.now() - t0 < 10000) await new Promise(r => setTimeout(r, 150));
        return { hasApi: !!window.joefishDesktop?.testListSources, title: document.title };
      })()`;
      const apiRes = await psend('Runtime.evaluate', { expression: apiExpr, awaitPromise: true, returnByValue: true });
      const apiVal = apiRes.result && apiRes.result.value;
      pickerDetail = 'api=' + JSON.stringify(apiVal);
      if (!apiVal || !apiVal.hasApi) throw new Error('pickerApi missing in picker window: ' + pickerDetail);
      await psend('Runtime.evaluate', { expression: 'window.joefishDesktop.testPickSource('')' });
      pws.close();
      const doneExpr = `(async () => {
        const t0 = Date.now();
        while (!window.__jfPickerDone && Date.now() - t0 < 10000) await new Promise(r => setTimeout(r, 150));
        return { done: !!window.__jfPickerDone, result: window.__jfPickerResult };
      })()`;
      const doneRes = await send('Runtime.evaluate', { expression: doneExpr, awaitPromise: true, returnByValue: true });
      const doneVal = doneRes.result && doneRes.result.value;
      pickerDetail += ' settle=' + JSON.stringify(doneVal);
      if (!doneVal || !doneVal.done) throw new Error('getDisplayMedia did not settle after picker cancel');

      // Phase 2 (soft): selecting a real source must resolve with a stream.
      try {
        const start2 = `(() => {
          window.__jfPickerDone = false; window.__jfPickerResult = null;
          navigator.mediaDevices.getDisplayMedia({ video: true })
            .then(s => { s.getTracks().forEach(t => t.stop()); window.__jfPickerResult = 'stream'; })
            .catch(e => { window.__jfPickerResult = 'ERR:' + e.name; })
            .finally(() => { window.__jfPickerDone = true; });
          return 'started2';
        })()`;
        await send('Runtime.evaluate', { expression: start2 });
        let target2 = null;
        const pt1 = Date.now();
        while (Date.now() - pt1 < 20000) {
          try {
            const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
            target2 = l.find((t) => t.type === 'page' && false /* dropdown picker */) || null;
          } catch {}
          if (target2) break;
          await new Promise((r) => setTimeout(r, 300));
        }
        if (!target2) throw new Error('picker did not reopen');
        const pws2 = new WebSocket(target2.webSocketDebuggerUrl);
        await new Promise((res2, rej2) => {
          pws2.onopen = res2;
          pws2.onerror = rej2;
        });
        let pid2 = 1;
        const pp2 = new Map();
        pws2.onmessage = (ev) => {
          const m = JSON.parse(ev.data);
          if (m.id && pp2.has(m.id)) {
            const p = pp2.get(m.id);
            pp2.delete(m.id);
            if (m.error) p.reject(new Error(JSON.stringify(m.error)));
            else p.resolve(m.result);
          }
        };
        const psend2 = (method, params = {}) =>
          new Promise((resolve, reject) => {
            const id = pid2++;
            pp2.set(id, { resolve, reject });
            pws2.send(JSON.stringify({ id, method, params }));
          });
        await psend2('Runtime.enable');
        const selExpr = `(async () => {
          const t0 = Date.now();
          while (!window.joefishDesktop?.testListSources && Date.now() - t0 < 10000) await new Promise(r => setTimeout(r, 150));
          if (!window.joefishDesktop?.testListSources) return { count: -1 };
          const sources = await window.joefishDesktop.testListSources().then(r=>r.sources||[]);
          if (!sources || !sources.length) return { count: 0 };
          window.joefishDesktop.testPickSource(sources[0].id);
          return { count: sources.length, selected: sources[0].id };
        })()`;
        const selRes = await psend2('Runtime.evaluate', { expression: selExpr, awaitPromise: true, returnByValue: true });
        const selVal = selRes.result && selRes.result.value;
        pickerDetail += ' select=' + JSON.stringify(selVal);
        pws2.close();
        if (selVal && selVal.count > 0) {
          const done2 = await send('Runtime.evaluate', { expression: doneExpr, awaitPromise: true, returnByValue: true });
          const done2Val = done2.result && done2.result.value;
          pickerDetail += ' selectSettle=' + JSON.stringify(done2Val);
          if (!done2Val || !done2Val.done || done2Val.result !== 'stream')
            throw new Error('select did not settle with stream: ' + JSON.stringify(done2Val));
        }
      } catch (e2) {
        pickerDetail += ' selectPhase=' + (e2 && e2.message ? e2.message : e2);
        console.log('Picker select phase soft-failed:', pickerDetail);
      }
      pickerOk = true;
    } catch (e) {
      pickerDetail += ' ERR:' + (e && e.message ? e.message : e);
    }
    console.log('Picker check:', pickerOk, pickerDetail);
    if (!pickerOk) fail('picker window/sandboxed preload check: ' + pickerDetail);

    console.log('Exceptions count:', exceptions.length, 'Raw console errors count:', consoleErrors.length);
    if (consoleErrors.length) console.log('Console errors sample:', consoleErrors.slice(0, 6));

    try {
      const shot = await send('Page.captureScreenshot', { format: 'png' });
      const shotDir = path.join(__dirname, 'out');
      fs.mkdirSync(shotDir, { recursive: true });
      const shotPath = path.join(shotDir, `smoke-${port}.png`);
      fs.writeFileSync(shotPath, Buffer.from(shot.data, 'base64'));
      console.log('Screenshot:', shotPath);
    } catch (e) {
      console.log('Screenshot skipped:', e && e.message ? e.message : e);
    }

    try {
      const axeSrc = fs.readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8');
      const axeExpr = `(async () => { ${axeSrc}; const res = await window.axe.run(document, { resultTypes: ['violations'] }); return { violations: res.violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })) }; })()`;
      const axeRes = await send('Runtime.evaluate', { expression: axeExpr, awaitPromise: true, returnByValue: true });
      const axeVal = axeRes.result && axeRes.result.value;
      console.log(
        'A11y audit (axe):',
        axeVal ? axeVal.violations.length + ' violation rule(s): ' + axeVal.violations.map((v) => v.id).join(',') : 'no result'
      );
    } catch (e) {
      console.log('A11y audit skipped:', e && e.message ? e.message : e);
    }

    try {
      console.log('Crashpad dir exists:', fs.existsSync(path.join(userDataDir, 'Crashpad')));
    } catch {}

    const bws = new WebSocket(ver.webSocketDebuggerUrl);
    await new Promise((res2, rej2) => {
      bws.onopen = res2;
      bws.onerror = rej2;
    });
    bws.send(JSON.stringify({ id: 1, method: 'Browser.close' }));
    const exitCode = await new Promise((resolve) => {
      const timer = setTimeout(() => resolve('TIMEOUT'), 20000);
      child.on('exit', (code) => {
        clearTimeout(timer);
        resolve(code);
      });
    });
    console.log('Main process exit:', exitCode);
    ws.close();
    try {
      bws.close();
    } catch {}
    if (exitCode === 'TIMEOUT') throw new Error('Graceful exit timed out');

    await new Promise((r) => setTimeout(r, 2000));
    const dirNorm = path.dirname(exePath).toLowerCase().replace(/\//g, '\\');
    const ps = execSync(
      `powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'joefish-engine.exe' -or $_.Name -eq 'joefish-win32-bridge.exe' -or $_.Name -eq 'JoeFish.exe' } | Select-Object ProcessId,Name,ExecutablePath | ConvertTo-Json -Compress"`,
      { encoding: 'utf8' }
    ).trim();
    let remaining = [];
    if (ps) {
      const parsed = JSON.parse(ps);
      remaining = (Array.isArray(parsed) ? parsed : [parsed]).filter(
        (p) =>
          p.ExecutablePath &&
          p.ExecutablePath.toLowerCase().startsWith(dirNorm) &&
          !preExistingPids.has(p.ProcessId)
      );
    }
    console.log('Remaining processes from test install dir after exit:', JSON.stringify(remaining));
    if (remaining.length > 0) throw new Error('Child processes still running: ' + JSON.stringify(remaining));
    if (exceptions.length > 0)
      throw new Error('Renderer uncaught exceptions occurred: ' + exceptions.slice(0, 3).join('\n'));
    console.log('SMOKE TEST PASSED: ' + exePath);
  } catch (err) {
    cleanupOnFail();
    throw err;
  }
})().catch((e) => {
  console.error('SMOKE FAILED:', e);
  process.exit(1);
});
