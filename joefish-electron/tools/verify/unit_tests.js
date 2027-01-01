'use strict';

/**
 * Unit tests for the extracted Electron main-process libraries and the
 * Section 3 live-CV target shaping. Runs without Electron or a display:
 * fake child processes stand in for the engine daemon and Win32 bridge.
 *
 * Covers:
 *  - EngineClient: stateDir pinning (renderer cannot redirect state),
 *    fail-closed when unavailable, spawn backoff after failures.
 *  - BridgeClient: FIFO timeout kills/restarts the helper (late replies can
 *    never be misattributed), queue-full fail-closed.
 *  - Hotkeys: accelerator allowlist tightening + quick-key mapping.
 *  - liveHitPointsFor / setLiveTargets: explicit HP preserved, class-scaled
 *    synthesis (min=100, capped at 1200), blocker flag from label.
 */

const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { EventEmitter } = require('events');
const { EngineClient } = require('../../app/electron/lib/engine-client.cjs');
const { BridgeClient } = require('../../app/electron/lib/bridge-client.cjs');
const {
  toElectronAccelerator,
  toQuickKeyAccelerators,
  createHotkeyManager,
  exportProfile,
  importProfile,
} = require('../../app/electron/lib/hotkeys.cjs');
const { loadBridgeModule, delay } = require('./lib.cjs');

class FakeProc extends EventEmitter {
  constructor() {
    super();
    const writes = [];
    this.stdin = {
      writes,
      write: (s) => {
        writes.push(s);
      },
      end: () => {},
    };
    this.stdout = new EventEmitter();
    this.stderr = new EventEmitter();
    this.killed = false;
    this.exitCode = null;
  }
  kill() {
    this.killed = true;
  }
  respond(obj) {
    this.stdout.emit('data', Buffer.from(JSON.stringify(obj) + '\n'));
  }
}

const silentLogger = { warn() {}, error() {} };

(async () => {
  // ---- EngineClient: stateDir pinning + id override
  {
    const procs = [];
    const client = new EngineClient({
      isSupported: () => true,
      resolveExecutable: () => 'fake-engine.exe',
      getStateDir: () => 'C:\\pinned\\state',
      spawnImpl: () => {
        const p = new FakeProc();
        procs.push(p);
        return p;
      },
      logger: silentLogger,
    });
    const promise = client.send({ cmd: 'reset', stateDir: 'C:\\evil', id: 999 });
    assert.strictEqual(procs.length, 1, 'engine spawn count');
    const sent = JSON.parse(procs[0].stdin.writes[0]);
    assert.strictEqual(sent.stateDir, 'C:\\pinned\\state', 'stateDir must be pinned by main');
    assert.strictEqual(sent.id, 1, 'id must be assigned by client');
    procs[0].respond({ id: sent.id, ok: true });
    const res = await promise;
    assert.strictEqual(res.ok, true);
    console.log('OK engine-client stateDir pinning');
  }

  // ---- EngineClient: fail-closed when unavailable (no spawn)
  {
    let spawns = 0;
    const client = new EngineClient({
      isSupported: () => true,
      resolveExecutable: () => null,
      getStateDir: () => 'C:\\state',
      spawnImpl: () => {
        spawns += 1;
        return new FakeProc();
      },
      logger: silentLogger,
    });
    const res = await client.send({ cmd: 'ping' });
    assert.strictEqual(res.ok, false);
    assert.strictEqual(spawns, 0);
    console.log('OK engine-client fail-closed unavailable');
  }

  // ---- EngineClient: spawn backoff (250ms, then 500ms...) prevents spawn storms
  {
    let spawns = 0;
    let shouldThrow = true;
    const procs = [];
    const client = new EngineClient({
      isSupported: () => true,
      resolveExecutable: () => 'fake-engine.exe',
      getStateDir: () => 'C:\\state',
      spawnImpl: () => {
        spawns += 1;
        if (shouldThrow) throw new Error('spawn boom');
        const p = new FakeProc();
        procs.push(p);
        return p;
      },
      logger: silentLogger,
    });
    let res = await client.send({ cmd: 'ping' });
    assert.strictEqual(res.ok, false);
    assert.strictEqual(spawns, 1);
    res = await client.send({ cmd: 'ping' });
    assert.strictEqual(res.ok, false);
    assert.strictEqual(spawns, 1, 'backoff must suppress immediate respawn');
    await delay(320);
    res = await client.send({ cmd: 'ping' });
    assert.strictEqual(res.ok, false);
    assert.strictEqual(spawns, 2, 'respawn allowed after first backoff');
    shouldThrow = false;
    await delay(620);
    const promise = client.send({ cmd: 'ping' });
    assert.strictEqual(spawns, 3, 'respawn allowed after second backoff');
    const sent = JSON.parse(procs[0].stdin.writes[0]);
    procs[0].respond({ id: sent.id, ok: true, pong: true });
    res = await promise;
    assert.strictEqual(res.ok, true);
    console.log('OK engine-client spawn backoff');
  }

  // ---- BridgeClient: timeout kills helper so late replies cannot be misattributed
  {
    const procs = [];
    const client = new BridgeClient({
      isSupported: () => true,
      resolveExecutable: () => 'fake-bridge.exe',
      platform: 'win32',
      spawnImpl: () => {
        const p = new FakeProc();
        procs.push(p);
        return p;
      },
      logger: silentLogger,
    });
    const timed = await client.send({ cmd: 'ping' }, 60);
    assert.strictEqual(timed.ok, false);
    assert.ok(/timed out/.test(timed.error), 'expected timeout error, got: ' + timed.error);
    assert.strictEqual(procs[0].killed, true, 'timed-out helper must be killed/restarted');
    // Spawn backoff (250ms) suppresses an immediate respawn storm.
    const blocked = await client.send({ cmd: 'ping' }, 1000);
    assert.strictEqual(blocked.ok, false);
    assert.strictEqual(procs.length, 1, 'backoff must suppress immediate respawn');
    await delay(300);
    const promise = client.send({ cmd: 'ping' }, 1000);
    assert.strictEqual(procs.length, 2, 'next command spawns a fresh helper after backoff');
    procs[1].respond({ ok: true, version: 'v9' });
    const res = await promise;
    assert.strictEqual(res.ok, true);
    assert.strictEqual(client.getVersion(), 'v9');
    assert.ok(client.getStats().count >= 1, 'rtt stats recorded');
    console.log('OK bridge-client timeout restart (FIFO safety)');
  }

  // ---- BridgeClient: queue-full fail-closed
  {
    const client = new BridgeClient({
      isSupported: () => true,
      resolveExecutable: () => 'fake-bridge.exe',
      platform: 'win32',
      spawnImpl: () => new FakeProc(),
      logger: silentLogger,
    });
    const pending = [];
    for (let i = 0; i < 64; i++) pending.push(client.send({ cmd: 'ping' }, 400));
    const overflow = await client.send({ cmd: 'ping' }, 400);
    assert.strictEqual(overflow.ok, false);
    assert.ok(/queue full/.test(overflow.error), 'expected queue-full error, got: ' + overflow.error);
    await delay(500); // let the 64 timers fire/clean up
    await Promise.all(pending);
    console.log('OK bridge-client queue-full fail-closed');
  }

  // ---- Hotkeys: accelerator allowlist
  {
    assert.strictEqual(toElectronAccelerator('F7'), 'F7');
    assert.strictEqual(toElectronAccelerator('F12'), 'F12');
    assert.strictEqual(toElectronAccelerator('F13'), null);
    assert.strictEqual(toElectronAccelerator('CommandOrControl+Shift+X'), 'CommandOrControl+Shift+X');
    assert.strictEqual(toElectronAccelerator('Control+Alt+Delete'), 'Control+Alt+Delete');
    assert.strictEqual(toElectronAccelerator(';;;'), null);
    assert.strictEqual(toElectronAccelerator('A'), null);
    assert.strictEqual(toElectronAccelerator(''), null);
    assert.strictEqual(toElectronAccelerator(null), null);
    assert.deepStrictEqual(toQuickKeyAccelerators('Digit3'), ['3']);
    assert.deepStrictEqual(toQuickKeyAccelerators('NumpadAdd'), ['=', 'Plus']);
    console.log('OK hotkeys accelerator allowlist');
  }

  // ---- Live CV HP shaping (section3-bridge)
  {
    const M = loadBridgeModule();
    const expected = (cls) =>
      Math.max(25, Math.min(1200, Math.round(100 * (M.PRIORS[cls][0] / M.PRIORS.min[0]))));

    const explicit = M.liveHitPointsFor({ hitPoints: 42, maxHitPoints: 50 }, 'big');
    assert.deepStrictEqual(explicit, { hitPoints: 42, maxHitPoints: 50 });
    const explicitNoMax = M.liveHitPointsFor({ hitPoints: 7 }, 'min');
    assert.deepStrictEqual(explicitNoMax, { hitPoints: 7, maxHitPoints: 7 });
    assert.strictEqual(M.liveHitPointsFor({}, 'min').hitPoints, 100);
    assert.strictEqual(M.liveHitPointsFor({}, 'mid').hitPoints, expected('mid'));
    assert.strictEqual(M.liveHitPointsFor({}, 'toad').hitPoints, 1200, 'toad HP capped at 1200');

    const b = new M.Section3Bridge();
    const out = b.setLiveTargets([
      { id: 1, x: 10, y: 20 },
      { id: 2, x: 30, y: 40, oddsEstimate: 5 },
      { id: 3, x: 50, y: 60, oddsEstimate: 300 },
      { id: 4, x: 70, y: 80, oddsEstimate: 16, hitPoints: 42, maxHitPoints: 50 },
      { id: 5, x: 90, y: 100, oddsEstimate: 10, colorLabel: 'Blocker fish' },
      null,
      { id: 6 },
    ]);
    assert.strictEqual(out.length, 5);
    assert.strictEqual(out[0].hitPoints, 100);
    assert.strictEqual(out[1].hitPoints, expected('mid'));
    assert.strictEqual(out[2].hitPoints, 1200);
    assert.strictEqual(out[3].hitPoints, 42);
    assert.strictEqual(out[3].maxHitPoints, 50);
    assert.strictEqual(out[4].isBlocker, true);
    assert.strictEqual(out[4].hitPoints, expected('big'));
    console.log('OK liveHitPointsFor/setLiveTargets class scaling');
  }

  // ---- Validation lib: tank caps, report-path confinement, rate limiter
  {
    const v = require('../../app/electron/lib/validation.cjs');
    // Class set must match the rules spec exactly; drift here means the
    // daemon coerces unknown labels to `min` with no diagnostic.
    const spec = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'shared', 'rules-spec.json'), 'utf8'));
    assert.deepStrictEqual(
      [...v.VALID_CLASSES].sort(),
      Object.keys(spec.classes).sort(),
      'VALID_CLASSES must match shared/rules-spec.json'
    );
    assert.deepStrictEqual(v.sanitizeTank('nope'), []);
    // mu/sigma must be clamped to safe ranges; a negative mu makes every fish
    // look killable in the daemon (p_kill ~ 1) and drives sustained firing.
    const nasty = v.sanitizeTank([{ fid: 1, cls: 'min', odds: 2, x: 0, y: 0, mu: -1e9, sigma: 1e300 }]);
    assert.strictEqual(nasty[0].mu, 0, 'negative mu clamped');
    assert.strictEqual(nasty[0].sigma, 1000000, 'enormous sigma clamped');
    assert.strictEqual(v.sanitizeTank([{ fid: 1, cls: 'bogus', odds: 'x', x: 1.6, y: 2 }])[0].cls, 'min');
    const many = Array.from({ length: 600 }, (_, i) => ({ fid: i, cls: 'min', odds: 2, x: 0, y: 0 }));
    assert.strictEqual(v.sanitizeTank(many).length, 500);
    assert.deepStrictEqual(v.sanitizeObservedDmg({ a: [1, -2, 'x'], 5: [3] }), { 5: [3] });
    const state = path.join(os.tmpdir(), 'jf-state');
    assert.strictEqual(v.resolveReportPath(state, path.join(state, 'r.json')), path.resolve(state, 'r.json'));
    assert.strictEqual(v.resolveReportPath(state, 'C:\\Windows\\evil.json'), null);
    assert.strictEqual(v.resolveReportPath(state, path.join(state, '..', 'escape.json')), null);
    const rl = new v.RateLimiter(2, 1000);
    assert.strictEqual(rl.tryAcquire(1000), true);
    assert.strictEqual(rl.tryAcquire(1001), true);
    assert.strictEqual(rl.tryAcquire(1002), false);
    assert.strictEqual(rl.tryAcquire(2001), true);
    const fg = new v.FireGuard(120);
    const v1 = fg.check({ targetId: 42, weapon: 'LASER' }, 1000);
    assert.strictEqual(v1.ok, true);
    fg.record(v1);
    // Same (weapon,target) pair inside the LASER cooldown (6000ms): refused.
    assert.strictEqual(fg.check({ targetId: 42, weapon: 'LASER' }, 2000).ok, false);
    // Different target, same weapon: the weapon recharge also binds, so a
    // stream of shots at distinct targets cannot bypass the LASER cooldown.
    const v2 = fg.check({ targetId: 43, weapon: 'LASER' }, 2000);
    assert.strictEqual(v2.ok, false);
    assert.strictEqual(v2.error, 'WEAPON_COOLDOWN');
    // Unattributed shots fall back to the weapon-level cooldown.
    assert.strictEqual(fg.check({ targetId: null, weapon: 'LASER' }, 2000).ok, false);
    assert.strictEqual(fg.check({ targetId: 42, weapon: 'LASER' }, 7000).ok, true);
    const fg2 = new v.FireGuard(120);
    const s1 = fg2.check({ targetId: 9, weapon: 'STANDARD' }, 8000);
    assert.strictEqual(s1.ok, true);
    fg2.record(s1);
    assert.strictEqual(fg2.check({ targetId: 9, weapon: 'STANDARD' }, 8119).ok, false);
    assert.strictEqual(fg2.check({ targetId: 9, weapon: 'STANDARD' }, 8120).ok, true);
    // The renderer wire format is `weaponId`; it must hit the same cooldown table.
    const fg3 = new v.FireGuard(120);
    const w1 = fg3.check({ targetId: 5, weaponId: 'CHAIN_LIGHTNING' }, 1000);
    assert.strictEqual(w1.ok, true);
    fg3.record(w1);
    // 20s CHAIN_LIGHTNING cooldown: 1.2s later both pair and weapon refuse.
    const w2 = fg3.check({ targetId: 5, weaponId: 'CHAIN_LIGHTNING' }, 2200);
    assert.strictEqual(w2.ok, false);
    assert.strictEqual(w2.error, 'TARGET_REFIRE_COOLDOWN');
    const w3 = fg3.check({ targetId: 99, weaponId: 'CHAIN_LIGHTNING' }, 2200);
    assert.strictEqual(w3.ok, false);
    assert.strictEqual(w3.error, 'WEAPON_COOLDOWN');
    // Unknown weapons fall back to the bare minimum interval.
    const fg4 = new v.FireGuard(120);
    const u1 = fg4.check({ targetId: 1, weaponId: 'MYSTERY' }, 1000);
    assert.strictEqual(u1.ok, true);
    fg4.record(u1);
    assert.strictEqual(fg4.check({ targetId: 2, weaponId: 'MYSTERY' }, 1119).ok, false);
    assert.strictEqual(fg4.check({ targetId: 2, weaponId: 'MYSTERY' }, 1120).ok, true);
    // Burst over many distinct targets cannot grow the maps unbounded.
    const fg5 = new v.FireGuard(0);
    for (let t = 0; t < 2000; t += 1) {
      const vv = fg5.check({ targetId: t, weapon: 'STANDARD' }, t);
      fg5.record(vv);
    }
    assert.ok(fg5._byPair.size <= 512, 'pair map must stay bounded');
    assert.ok(fg5._byWeapon.size <= 512, 'weapon map must stay bounded');
    console.log('OK validation lib');
  }

  // ---- Diagnostics: redaction + feature flags
  {
    const d = require('../../app/electron/lib/diagnostics.cjs');
    const red = d.redactText('key sk_abcdefgh12345678 path C:\\Users\\alice\\secret', 'C:\\Users\\alice');
    assert.ok(!red.includes('abcdefgh12345678'));
    assert.ok(red.includes('%USERPROFILE%'));
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jf-flags-'));
    fs.writeFileSync(
      path.join(dir, 'feature-flags.json'),
      JSON.stringify({ schemaVersion: 1, enableDevTools: true, logLevel: 'warn' })
    );
    const flags = d.loadFeatureFlags(dir, {});
    assert.strictEqual(flags.enableDevTools, true);
    assert.strictEqual(flags.logLevel, 'warn');
    const defFlags = d.loadFeatureFlags(path.join(os.tmpdir(), 'jf-no-such-dir-xyz'), {});
    assert.strictEqual(defFlags.enableDevTools, false);
    assert.strictEqual(defFlags.autoHookOnLaunch, true);
    fs.rmSync(dir, { recursive: true, force: true });
    assert.strictEqual(d.compareVersions('2.0.4', '2.0.3'), 1);
    assert.strictEqual(d.compareVersions('2.0.3', '2.0.3'), 0);
    assert.strictEqual(d.compareVersions('2.0.2', '2.0.3'), -1);
    assert.strictEqual(d.compareVersions('3', '2.9.9'), 1);
    console.log('OK diagnostics redact/flags');
  }

  // ---- Logger: JSONL file output
  {
    const { createLogger } = require('../../app/electron/lib/logger.cjs');
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jf-log-'));
    const logger = createLogger({ dir, maxBytes: 100000 });
    logger.info('test-event', { n: 1 });
    logger.warn('test-warn', { n: 2 });
    await logger._flushForTest();
    const file = path.join(dir, 'main.jsonl');
    assert.ok(fs.existsSync(file));
    const lines = fs
      .readFileSync(file, 'utf8')
      .trim()
      .split('\n')
      .map((l) => JSON.parse(l));
    assert.strictEqual(lines[0].event, 'test-event');
    assert.strictEqual(lines[1].level, 'warn');
    logger.close();
    fs.rmSync(dir, { recursive: true, force: true });
    console.log('OK logger');
  }

  // ---- Hotkey manager: conflicts, history, profiles
  {
    const cbs = {};
    const fakeShortcut = {
      unregisterAll() {},
      register(accel, cb) {
        cbs[accel] = cb;
        return accel !== 'F9';
      },
    };
    const hm = createHotkeyManager({
      globalShortcut: fakeShortcut,
      getMainWindow: () => null,
      releaseInput: () => Promise.resolve(),
      logger: silentLogger,
    });
    const reg = hm.register({ startBot: 'F7', stopBot: 'F9' });
    assert.strictEqual(reg.F7, 'START');
    assert.ok(hm.getConflicts().includes('F9'));
    assert.ok(typeof cbs.F7 === 'function');
    cbs.F7();
    assert.strictEqual(hm.getHistory()[0].action, 'START');
    const imported = importProfile(exportProfile({ startBot: 'F7' }, { enableQuickKeys: true }));
    assert.strictEqual(imported.ok, true);
    assert.strictEqual(imported.hotkeys.startBot, 'F7');
    assert.strictEqual(imported.options.enableQuickKeys, true);
    assert.strictEqual(importProfile('not json').ok, false);
    const bad = importProfile(JSON.stringify({ hotkeys: { startBot: ';;;' } }));
    assert.strictEqual(bad.ok, true);
    assert.strictEqual(bad.hotkeys.startBot, undefined);
    console.log('OK hotkey manager conflicts/history/profile');
  }

  // ---- EngineClient: health-check pings
  {
    const procs = [];
    const client = new EngineClient({
      isSupported: () => true,
      resolveExecutable: () => 'fake-engine.exe',
      getStateDir: () => 'C:\\state',
      spawnImpl: () => {
        const p = new FakeProc();
        procs.push(p);
        return p;
      },
      logger: silentLogger,
    });
    client.startHealthChecks(40);
    await delay(150);
    assert.ok(procs.length >= 1, 'health check spawns daemon');
    assert.ok(procs[0].stdin.writes.length >= 1, 'health ping written');
    client.stopHealthChecks();
    client.stopGracefully();
    console.log('OK engine-client health checks');
  }

  // ---- Live HP posterior scaling
  {
    const M = loadBridgeModule();
    const b = new M.Section3Bridge();
    const first = b.setLiveTargets([{ id: 7, x: 10, y: 10, oddsEstimate: 5 }]);
    assert.strictEqual(first[0].hitPoints, first[0].maxHitPoints);
    b.observeDamage(first[0], 2.0);
    b.observeDamage(first[0], 2.0);
    const second = b.setLiveTargets([{ id: 7, x: 10, y: 10, oddsEstimate: 5 }]);
    assert.ok(second[0].hitPoints < second[0].maxHitPoints, 'learned damage scales live HP down');
    assert.ok(second[0].hitPoints >= 1);
    console.log('OK live HP posterior scaling');
  }

  // ---- Posterior persistence (localStorage, 7-day TTL surface)
  {
    const store = {};
    global.window = {
      localStorage: {
        getItem: (k) => (k in store ? store[k] : null),
        setItem: (k, v) => {
          store[k] = String(v);
        },
      },
    };
    try {
      const M = loadBridgeModule();
      const target = { id: 99, payoutOdds: 5, x: 0, y: 0 };
      const b1 = new M.Section3Bridge();
      const p1 = b1.posteriorFor(target);
      p1.observe(1.5, 0);
      p1.observe(1.5, 0);
      b1._savePosteriors();
      const b2 = new M.Section3Bridge();
      const p2 = b2.posteriorFor(target);
      assert.ok(Math.abs(p2.mu - p1.mu) < 1e-9, 'persisted mu adopted');
      assert.strictEqual(p2.hitsCount, 2);
      console.log('OK posterior persistence');
    } finally {
      delete global.window;
    }
  }

  // ---- Seat-count-aware converge threshold
  {
    const M = loadBridgeModule();
    const b = new M.Section3Bridge();
    b.configure({ seatCount: 3 });
    assert.strictEqual(b.seatCount, 3);
    const dragon = { id: 4242, payoutOdds: 175, x: 100, y: 100, hitPoints: 100 };
    b.recordFlash(100, 100, 1);
    b.recordFlash(101, 100, 2);
    const evts = b.computeEvents(b.tankItemsFor([dragon]), b.tick, 0, false);
    assert.ok(evts.some((e) => e.name.startsWith('converge')), 'seatCount=3 converge threshold 2');
    console.log('OK seat-count converge threshold');
  }

  // ---- Refire window (mirror of daemon RulesEngine.refire_ticks)
  {
    const M = loadBridgeModule();
    const b = new M.Section3Bridge();
    const t1 = { id: 9101, name: 'Lucky Carp', payoutOdds: 1.85, hitPoints: 100, x: 100, y: 100 };
    const p = b.posteriorFor(t1);
    p.mu = 0.1;
    p.sigma = 0.05;
    // 4 filler fish keep the tank at DEPLETION_FISH so depletion doesn't hold fire.
    const fillers = [9102, 9103, 9104, 9105].map((id) => ({
      id,
      name: 'Filler',
      payoutOdds: 1.85,
      hitPoints: 100,
      x: id % 500,
      y: 200,
    }));
    const r1 = b.stepCore({ targets: [t1, ...fillers], chipsDollars: 200, betDollars: 1, commit: true });
    assert.ok(r1.shot && r1.shot.id === 9101, 'first step fires at the tuned fish');
    b.tick = 1;
    const r2 = b.stepCore({ targets: [t1, ...fillers], chipsDollars: 200, betDollars: 1, commit: true });
    assert.ok(!r2.shot || r2.shot.id !== 9101, 'same fish held inside refire window');
    b.tick = b.refireTicks;
    const r3 = b.stepCore({ targets: [t1, ...fillers], chipsDollars: 200, betDollars: 1, commit: true });
    assert.ok(r3.shot && r3.shot.id === 9101, 'fires again after refire window');
    console.log('OK refire window (mirror)');
  }

  // ---- Fuzz the bridge public API (seeded, deterministic)
  {
    const M = loadBridgeModule();
    const b = new M.Section3Bridge();
    let seed = 424242;
    const rnd = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296;
    };
    for (let i = 0; i < 200; i++) {
      const t = {
        id: 5000 + i,
        name: 'fish',
        payoutOdds: 1 + rnd() * 300,
        hitPoints: 100,
        x: rnd() * 900,
        y: rnd() * 500,
        isBlocker: rnd() < 0.1,
      };
      const r = b.evalTarget(t, 0.05 + rnd(), 1 + Math.floor(rnd() * 3), 200, 'STANDARD');
      assert.ok(Number.isFinite(r.ev) && Number.isFinite(r.ratio), 'finite eval at iter ' + i);
      const lf = b.canLiveFire({ id: 6000 + i, x: t.x, y: t.y, oddsEstimate: t.payoutOdds }, 200, 0.5, i % 2 === 0);
      assert.strictEqual(typeof lf, 'boolean');
      b.setLiveTargets([{ id: 7000 + i, x: t.x, y: t.y, oddsEstimate: t.payoutOdds }]);
    }
    console.log('OK bridge API fuzz (200 iters)');
  }

  // ---- BridgeClient: protocol-v2 id matching (out-of-order replies)
  {
    const procs = [];
    const client = new BridgeClient({
      isSupported: () => true,
      resolveExecutable: () => 'fake-bridge.exe',
      platform: 'win32',
      spawnImpl: () => {
        const p = new FakeProc();
        procs.push(p);
        return p;
      },
      logger: silentLogger,
    });
    const first = client.send({ cmd: 'ping' }, 1000);
    const second = client.send({ cmd: 'ping' }, 1000);
    assert.strictEqual(procs.length, 1);
    const w1 = JSON.parse(procs[0].stdin.writes[0]);
    const w2 = JSON.parse(procs[0].stdin.writes[1]);
    assert.ok(w1.id !== undefined && w2.id !== undefined && w1.id !== w2.id, 'request ids attached');
    let firstSettled = false;
    first.then(() => {
      firstSettled = true;
    });
    procs[0].respond({ id: w2.id, ok: true, marker: 'second' });
    const r2 = await second;
    assert.strictEqual(r2.marker, 'second');
    await delay(20);
    assert.strictEqual(firstSettled, false, 'first still pending after second reply');
    procs[0].respond({ id: w1.id, ok: true, marker: 'first' });
    const r1 = await first;
    assert.strictEqual(r1.marker, 'first');
    console.log('OK bridge-client protocol-v2 id matching');
  }

  // ---- Version drift guard: daemon/renderer/package must agree with VERSION
  {
    const version = fs.readFileSync(path.join(__dirname, '..', '..', 'VERSION'), 'utf8').trim();
    const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'app', 'package.json'), 'utf8'));
    assert.strictEqual(pkg.version, version, 'app/package.json must match VERSION');
    const daemonSrc = fs.readFileSync(
      path.join(__dirname, '..', '..', 'engine-daemon', 'src', 'daemon.py'),
      'utf8'
    );
    const m = daemonSrc.match(/DAEMON_VERSION\s*=\s*"([^"]+)"/);
    assert.strictEqual(m && m[1], version, 'daemon DAEMON_VERSION must match VERSION');
    const bridgeSrc = fs.readFileSync(
      path.join(__dirname, '..', '..', 'app', 'dist', 'assets', 'section3-bridge.js'),
      'utf8'
    );
    const mv = bridgeSrc.match(/this\.version\s*=\s*"([^"]+)"/);
    assert.strictEqual(mv && mv[1], version, 'section3-bridge.js version must match VERSION');
    console.log('OK version drift guard');
  }

  // ---- main.cjs fire-path guards: source pins for test-shot/fire-shot wiring
  {
    const mainSrc = fs.readFileSync(
      path.join(__dirname, '..', '..', 'app', 'electron', 'main.cjs'),
      'utf8'
    );
    const testShot = mainSrc.slice(mainSrc.indexOf("handleApp('desktop:test-shot'"));
    const fireShot = mainSrc.slice(mainSrc.indexOf("handleApp('desktop:fire-shot'"));
    // C1/H3: test-shot is real input injection - it must check BEFORE firing
    // and record the SAME verdict afterwards (no undefined `guard`).
    assert.ok(/const guard = fireGuard\.check\(/.test(testShot), 'test-shot must call fireGuard.check');
    assert.ok(/fireGuard\.record\(guard\)/.test(testShot), 'test-shot must record its own guard verdict');
    // H4: the automated path never holds the button down.
    assert.ok(
      !/sanitizeShotPayload\([^)]*mode:\s*'HOLD_TRACK'/.test(fireShot),
      'fire-shot must not default to hold mode'
    );
    assert.ok(fireShot.includes('safeTapMode'), 'fire-shot coerces unsafe hold modes to CURSOR_PRESERVE');
    assert.ok(
      /mode:\s*safeTapMode/.test(fireShot),
      'fire-shot must pass the coerced mode to the bridge'
    );
    // H2: forced command identity cannot be overridden by the renderer payload.
    for (const name of ['engine:step', 'engine:eval', 'engine:sim', 'engine:prune', 'engine:verdict', 'engine:reset']) {
      const h = mainSrc.slice(mainSrc.indexOf(`handleApp('${name}'`));
      const next = h.indexOf('handleApp(');
      const body = next > 0 ? h.slice(0, next) : h;
      assert.ok(!/cmd:\s*'[a-z-]+',\s*\.\.\./.test(body), `${name}: forced cmd must not be overridden by spread`);
    }
    console.log('OK main.cjs fire-path guard pins');
  }

  console.log('\nALL UNIT TESTS PASSED');
  process.exit(0);
})().catch((err) => {
  console.error('UNIT TESTS FAILED:', err && err.stack ? err.stack : err);
  process.exit(1);
});
