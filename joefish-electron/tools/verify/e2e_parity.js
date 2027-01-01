'use strict';

/**
 * End-to-end parity smoke: real daemon ping/selftest/verdict/sim gates,
 * then a 200-tick Section 3 bridge drive with daemon step each tick,
 * checking cwd isolation and state-dir logging. No `fire` bridge commands.
 */

const fs = require('fs');
const path = require('path');
const {
  loadBridgeModule,
  resolveEngineExe,
  makeTempDir,
  rmSafe,
  delay,
  DaemonProcess,
} = require('./lib.cjs');

const dir = path.resolve(process.argv[2] || makeTempDir('joefish-e2e-out-'));
fs.mkdirSync(dir, { recursive: true });

const M = loadBridgeModule();
const exePath = resolveEngineExe();
const stateDir = makeTempDir('joefish-e2e-state-');
const cwdDir = makeTempDir('joefish-e2e-cwd-');
const daemon = new DaemonProcess({
  exePath,
  stateDir,
  cwd: cwdDir,
  env: { JOEFISH_ENGINE_STATE_DIR: stateDir },
});

let seed = 123456789;
function rnd() {
  seed = (seed * 1664525 + 1013904223) >>> 0;
  return seed / 4294967296;
}
function rint(a, b) {
  return a + Math.floor(rnd() * (b - a + 1));
}

let exitCode = 0;
let trace = [];

(async () => {
    // Ping & selftest
  const ping = await daemon.request({ cmd: 'ping' });
  if (!ping.ok || !ping.pong) throw new Error('ping failed: ' + JSON.stringify(ping));
  console.log('daemon ping ok, version:', ping.version);
  if (ping.version !== '2.0.7') throw new Error('Unexpected daemon version: ' + ping.version);

  const st = await daemon.request({ cmd: 'selftest' }, 120000);
  if (!st.ok) throw new Error('daemon selftest failed: ' + JSON.stringify(st));
  console.log('daemon selftest ok:', JSON.stringify(st.selftest).slice(0, 300));

  // Verdict/sim fail-closed on missing report
  const vMiss = await daemon.request({ cmd: 'verdict', reportPath: path.join(stateDir, 'missing.json') });
  if (vMiss.ok !== false) throw new Error('verdict gate failed open!');
  const sMiss = await daemon.request({ cmd: 'sim', reportPath: path.join(stateDir, 'missing.json'), ticks: 50 });
  if (sMiss.ok !== false) throw new Error('sim gate failed open on missing report!');
  const lowRep = path.join(stateDir, 'low-report.json');
  fs.writeFileSync(lowRep, JSON.stringify({ verdict: 'NUMERIC', confidence: 0.5 }));
  const vLow = await daemon.request({ cmd: 'verdict', reportPath: lowRep, force: false });
  if (vLow.ok !== false) throw new Error('verdict gate failed open on confidence 0.5!');
  const vForce = await daemon.request({ cmd: 'verdict', reportPath: lowRep, force: true });
  if (!vForce.ok || vForce.verdict !== 'NUMERIC') throw new Error('verdict gate failed with force=true!');
  const sForce = await daemon.request({ cmd: 'sim', reportPath: lowRep, force: true, ticks: 60, dryRun: true });
  if (!sForce.ok) throw new Error('sim with force=true failed: ' + JSON.stringify(sForce));

  global.window = {
    joefishDesktop: {
      engineReset: (p) => daemon.request({ ...p, cmd: 'reset' }),
      engineStep: (p) => daemon.request({ ...p, cmd: 'step' }),
      engineStatus: () => daemon.request({ cmd: 'ping' }),
      enginePrune: (p) => daemon.request({ ...p, cmd: 'prune' }),
    },
  };

  const b = new M.Section3Bridge();
  b.session.startChipsDollars = 200; // at betD=1: startChips = 20000 chip units, betChips=100

  const targets = [];
  let nextTargetId = 1;
  function spawnFish(forceLow) {
    const kinds = forceLow
      ? [{ name: 'Lucky Carp', payoutOdds: 1.05 }]
      : [
          { name: 'Lucky Carp', payoutOdds: 1.85 },
          { name: 'Jade Snapper', payoutOdds: 5.0 },
          { name: 'Golden Lotus Koi', payoutOdds: 15.5 },
          { name: 'Thunder Dragon', payoutOdds: 175 },
          { name: 'Imperial Golden Toad', payoutOdds: 300 },
        ];
    const k = kinds[rint(0, kinds.length - 1)];
    targets.push({
      id: nextTargetId++,
      name: k.name,
      payoutOdds: k.payoutOdds,
      hitPoints: 100,
      x: rint(60, 900),
      y: rint(120, 520),
      isBlocker: false,
    });
  }
  for (let i = 0; i < 8; i++) spawnFish(false);

  const seenEvents = new Set();
  const seenHolds = new Set();

  for (let stepIdx = 0; stepIdx < 200; stepIdx++) {
    for (const t of targets) {
      if (rnd() < 0.35) {
        const wid = ['STANDARD', 'LASER', 'CHAIN_LIGHTNING', 'FREEZE_BOMB', 'DRILL'][rint(0, 4)];
        const dmg = 0.75 * M.S3_WEAPONS[wid].mult;
        b.observeDamage(t.id, dmg);
      }
    }
    if (stepIdx % 6 === 3 || (stepIdx >= 20 && stepIdx <= 32) || (stepIdx >= 120 && stepIdx <= 135)) {
      const t = targets[rint(0, targets.length - 1)];
      if (t) {
        for (const seat of [1, 2, 3]) b.recordFlash(t.x + rint(-10, 10), t.y + rint(-10, 10), seat);
      }
    }
    if (rnd() < 0.5 && targets.length > 0) {
      const t = targets[rint(0, targets.length - 1)];
      b.recordFlash(t.x, t.y, 0);
    }
    const kInt = rint(0, 3);
    b.noteKills(kInt);

    if (stepIdx % 11 === 5 && targets.length > 5) targets.splice(rint(0, targets.length - 1), 1);
    if (targets.length < 4 || (targets.length < 7 && rnd() < 0.35)) {
      const nAdd = rint(1, 4);
      for (let j = 0; j < nAdd; j++) spawnFish(stepIdx >= 160);
    }

    // Force cold-disarm window: ticks 155..175 replace tank with low-odds fish.
    if (stepIdx === 150) {
      targets.splice(0, targets.length);
      spawnFish(true);
      for (let j = 0; j < 5; j++) spawnFish(true);
    }
    if (stepIdx >= 150 && stepIdx < 178) {
      for (const t of targets) {
        for (let k = 0; k < 12; k++) b.observeDamage(t.id, 2.0);
      }
    }

    let chipsD = 200;
    if (stepIdx >= 40 && stepIdx <= 45) chipsD = 78; // stop loss interval
    const betD = 1.0;
    if (stepIdx === 100) b.setSessionStart(200);

    const preMu = new Map();
    for (const [fid, p] of b.posteriors) preMu.set(fid, { mu: p.mu, sigma: p.sigma, hits: p.hitsCount });

    const res = b.tickStep({ targets: targets.map((t) => ({ ...t })), chips: chipsD, bet: betD, minBankroll: 10 });
    await b._syncChain;
    await delay(5);

    for (const e of res.events) seenEvents.add(e.name.split(':')[0]);
    if (res.holdReason) seenHolds.add(res.holdReason.split(':')[0]);
    trace.push({
      tick: res.tick,
      chipsChips: res.chipsChips,
      betChips: res.betChips,
      shot: res.shot
        ? {
            target_id: res.shot.target_id,
            weapon: res.shot.weapon,
            ratio: res.shot.ratio,
            ev: res.shot.ev,
            cost: res.shot.cost,
            bet: res.shot.bet,
            p_kill: res.shot.p_kill,
          }
        : null,
      events: res.events.map((e) => e.name),
      armed: res.armed,
      coldRun: res.coldRun,
      holdReason: res.holdReason,
      daemonHealthy: b.daemonHealthy,
      lastDaemonError: b.lastDaemonError,
    });
    if (b.daemonHealthy !== true) {
      throw new Error('Daemon unhealthy at tick ' + b.tick + ': ' + b.lastDaemonError);
    }
  }

  // cwd isolation + stateDir logging
  const stateFiles = fs.readdirSync(stateDir);
  const cwdFiles = fs.readdirSync(cwdDir);
  console.log('stateDir files:', stateFiles);
  console.log('cwdDir files (must be empty):', cwdFiles);
  if (cwdFiles.length !== 0) throw new Error('Daemon wrote files into CWD: ' + cwdFiles.join(','));
  if (!stateFiles.includes('pattern-log.jsonl')) throw new Error('pattern-log.jsonl missing in stateDir');

  // Test prune
  const pr = await b.prune(1);
  console.log('prune result:', JSON.stringify(pr).slice(0, 300));
  if (!pr.ok) throw new Error('prune failed: ' + JSON.stringify(pr));

  // Check no stray files still in cwdDir after sim
  if (fs.readdirSync(cwdDir).length !== 0) throw new Error('Files leaked into CWD after sim: ' + fs.readdirSync(cwdDir));

  fs.writeFileSync(path.join(dir, 'js_trace.json'), JSON.stringify(trace, null, 2));
  console.log(
    'Bridge events observed across 200 ticks:',
    Array.from(seenEvents).sort(),
    'Hold reasons observed:',
    Array.from(seenHolds).sort()
  );
  console.log('E2E PARITY OK');
})().catch((err) => {
  exitCode = 1;
  console.error('E2E FAILED:', err);
}).finally(() => {
  try { daemon.shutdown(); } catch { try { daemon.kill(); } catch { /* ignore */ } }
  rmSafe(stateDir);
  rmSafe(cwdDir);
  process.exit(exitCode);
});
