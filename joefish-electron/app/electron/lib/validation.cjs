'use strict';

const path = require('path');

const VALID_CLASSES = new Set(['min', 'mid', 'big', 'dragon', 'toad', 'small', 'gold', 'crimson', 'boss']);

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
    if (Number.isFinite(Number(it.mu))) item.mu = Number(it.mu);
    if (Number.isFinite(Number(it.sigma))) item.sigma = Number(it.sigma);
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
  check({ targetId, weapon } = {}, now = Date.now()) {
    const tid = targetId ?? null;
    const wpn = weapon || 'default';
    const iv = this._interval(wpn);
    if (tid != null) {
      const prev = this._byPair.get(wpn + '|' + tid);
      if (prev !== undefined && now - prev < iv) return { ok: false, error: 'TARGET_REFIRE_COOLDOWN' };
    } else {
      const prevW = this._byWeapon.get(wpn);
      if (prevW !== undefined && now - prevW < iv) return { ok: false, error: 'WEAPON_COOLDOWN' };
    }
    return { ok: true, now, tid, wpn };
  }
  record(verdict) {
    if (!verdict || !verdict.ok) return;
    if (verdict.tid != null) this._byPair.set(verdict.wpn + '|' + verdict.tid, verdict.now);
    this._byWeapon.set(verdict.wpn, verdict.now);
    if (this._byPair.size > 512) {
      const cut = verdict.now - 60000;
      for (const [k, v] of this._byPair) if (v < cut) this._byPair.delete(k);
      for (const [k, v] of this._byWeapon) if (v < cut) this._byWeapon.delete(k);
    }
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
