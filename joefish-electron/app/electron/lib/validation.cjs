'use strict';

const path = require('path');

// Canonical runtime class set: must match shared/rules-spec.json exactly
// (pinned by unit_tests.js). The old list carried 4 legacy labels the rules
// spec never defined; the daemon silently coerced those to `min`, so a
// misclassified high-odds fish was scored as a 1.1-2.6x target.
const VALID_CLASSES = new Set(['min', 'mid', 'big', 'dragon', 'toad']);

function clampNum(v, dflt, min, max) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : dflt;
}

function clampInt(v, dflt, min, max) {
  return Math.round(clampNum(v, dflt, min, max));
}

/** Sanitize a renderer-supplied tank array before it reaches the daemon. */
function sanitizeTank(tank, maxFish = 500) {
  if (!Array.isArray(tank)) return [];
  const out = [];
  for (const it of tank.slice(0, maxFish)) {
    if (!it || typeof it !== 'object') continue;
    const item = {
      fid: clampInt(it.fid, 0, 0, 1000000000),
      cls: VALID_CLASSES.has(it.cls) ? it.cls : 'min',
      odds: clampNum(it.odds, 1, 0.0001, 1000000),
      x: clampInt(it.x, 0, -100000, 100000),
      y: clampInt(it.y, 0, -100000, 100000),
    };
    if (Number.isFinite(Number(it.mu))) item.mu = clampNum(it.mu, 0, 0, 1000000);
    if (Number.isFinite(Number(it.sigma))) item.sigma = clampNum(it.sigma, 0, 0, 1000000);
    out.push(item);
  }
  return out;
}

/** Sanitize observed-damage deltas: {fid: [dmg, ...]} with hard caps. */
function sanitizeObservedDmg(obs, maxFids = 500, maxPerFid = 100) {
  if (!obs || typeof obs !== 'object' || Array.isArray(obs)) return {};
  const out = {};
  for (const [k, v] of Object.entries(obs).slice(0, maxFids)) {
    const fid = clampInt(k, -1, 0, 1000000000);
    if (fid < 0) continue;
    const vals = Array.isArray(v) ? v : [v];
    const clean = vals
      .slice(0, maxPerFid)
      .map((d) => clampNum(d, 0, 0, 1000000))
      .filter((d) => d > 0);
    if (clean.length) out[String(fid)] = clean;
  }
  return out;
}

function sanitizeFlashes(flashes, max = 500) {
  if (!Array.isArray(flashes)) return [];
  const out = [];
  for (const f of flashes.slice(0, max)) {
    if (!f || typeof f !== 'object') continue;
    out.push({
      tick: clampInt(f.tick, 0, 0, 1000000000),
      seat: clampInt(f.seat, 0, -1000, 1000),
      x: clampInt(f.x, 0, -100000, 100000),
      y: clampInt(f.y, 0, -100000, 100000),
    });
  }
  return out;
}

/**
 * Resolve a renderer-supplied report path, refusing anything outside the
 * engine state directory. Returns null for anything out of bounds.
 */
function resolveReportPath(stateDir, p) {
  if (typeof p !== 'string' || !p.trim() || !stateDir) return null;
  const root = path.resolve(stateDir);
  const resolved = path.resolve(p);
  const rel = path.relative(root, resolved);
  if (rel.startsWith('..') || path.isAbsolute(rel)) return null;
  return resolved;
}

class RateLimiter {
  constructor(maxPerWindow = 10, windowMs = 1000) {
    this._max = maxPerWindow;
    this._windowMs = windowMs;
    this._stamps = [];
  }
  tryAcquire(now = Date.now()) {
    const cut = now - this._windowMs;
    this._stamps = this._stamps.filter((t) => t > cut);
    if (this._stamps.length >= this._max) return false;
    this._stamps.push(now);
    return true;
  }
}

/** Per-weapon re-fire intervals (ms), mirroring S3 cooldown ticks at the 500 ms renderer tick. */
const WEAPON_COOLDOWN_MS = {
  STANDARD: 120,
  LASER: 6000,
  CHAIN_LIGHTNING: 10000,
  FREEZE_BOMB: 12000,
  DRILL: 6000,
};

/**
 * Per-(weapon,target) re-fire guard for the fire IPC path.
 * A bare global interval lets duplicate shots at the same fish through
 * within one tick, and a global per-weapon cap refuses legitimate fast
 * cadence on other targets. Attributed shots are keyed on the pair with
 * the weapon's own cooldown; unattributed shots fall back to the weapon key.
 */
class FireGuard {
  constructor(minIntervalMs = 120) {
    this._min = minIntervalMs;
    this._byPair = new Map();
    this._byWeapon = new Map();
  }
  _interval(weapon) {
    return WEAPON_COOLDOWN_MS[weapon] ?? this._min;
  }
  check({ targetId, weapon, weaponId } = {}, now = Date.now()) {
    const tid = targetId ?? null;
    // The renderer sends `weaponId` on the fire IPC; accept `weapon` too so
    // either wire format resolves the same per-weapon cooldown table. Without
    // this the table never applied and every shot fell back to the bare 120ms
    // minimum interval.
    const wpn = weapon || weaponId || 'default';
    const iv = this._interval(wpn);
    if (tid != null) {
      const prev = this._byPair.get(wpn + '|' + tid);
      if (prev !== undefined && now - prev < iv) return { ok: false, error: 'TARGET_REFIRE_COOLDOWN' };
    }
    // Per-weapon cooldown applies to every shot, attributed or not: a stream
    // of shots at distinct targets must not bypass a weapon's recharge window.
    const prevW = this._byWeapon.get(wpn);
    if (prevW !== undefined && now - prevW < iv) return { ok: false, error: 'WEAPON_COOLDOWN' };
    return { ok: true, now, tid, wpn };
  }
  record(verdict) {
    if (!verdict || !verdict.ok) return;
    if (verdict.tid != null) this._byPair.set(verdict.wpn + '|' + verdict.tid, verdict.now);
    this._byWeapon.set(verdict.wpn, verdict.now);
    // Prune on every record (cheap at this size), plus a hard cap so burst
    // traffic over many distinct targets cannot grow the maps unbounded.
    const cut = verdict.now - 60000;
    for (const [k, v] of this._byPair) if (v < cut) this._byPair.delete(k);
    for (const [k, v] of this._byWeapon) if (v < cut) this._byWeapon.delete(k);
    while (this._byPair.size > 512) this._byPair.delete(this._byPair.keys().next().value);
    while (this._byWeapon.size > 512) this._byWeapon.delete(this._byWeapon.keys().next().value);
  }
}

module.exports = {
  VALID_CLASSES,
  clampNum,
  clampInt,
  sanitizeTank,
  sanitizeObservedDmg,
  sanitizeFlashes,
  resolveReportPath,
  RateLimiter,
  FireGuard,
  WEAPON_COOLDOWN_MS,
};
