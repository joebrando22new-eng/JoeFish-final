/* JoeFish Section 3 Rules Engine — renderer synchronous mirror + daemon reconciler.
 *
 * Loaded as a classic script before the Vite bundle so window.JoeFishS3 is available
 * synchronously during React render. Mirrors engine/rules_engine.py 1:1:
 *  - Fish priors from CLASSES (DMG_CUT = 0.75), sigma floor 0.03, NormalDist CDF.
 *  - _eval budget/cost/ev/ratio with Python banker's rounding and integer cap/volley.
 *  - Base-bet payout only: p * (bet * odds); never multiplies payout by weapon mult/frenzy.
 *  - score_patterns (lull, depletion, overkill, converge) with TTL _held and disabled set.
 *  - step() session gates, hard lull/depletion stop, overkill exclusion, weapon shadow
 *    discount, converge ratio adjustment, cold-run disarm/rearm, theta ratio gate.
 *  - Async reconciliation with joefish-engine.exe via window.joefishDesktop.engine*.
 * Also exports via module.exports when required in Node for parity tests.
 */
(function (root) {
  "use strict";

  // <rules-spec:begin> (generated from shared/rules-spec.json by tools/build/sync_rules_spec.py; do not edit by hand)
  const DMG_CUT = 0.75;
  const BOSS_BUDGET_MULT = 3.0;
  const SQRT_PI = Math.sqrt(Math.PI);
  const SQRT2 = Math.SQRT2;

  const CLASSES = {
    min: [[1.1, 2.6], 0.78],
    mid: [[3.0, 7.0], 0.74],
    big: [[9.0, 22.0], 0.68],
    dragon: [[150.0, 200.0], 0.55],
    toad: [[300.0, 300.0], 0.42],
  };

  const PRIORS = {};
  for (const k of Object.keys(CLASSES)) {
    const [[lo, hi], r] = CLASSES[k];
    PRIORS[k] = [(lo + hi) / 2 * DMG_CUT / r, Math.max(1e-6, (hi - lo) / 4 * DMG_CUT / r)];
  }

  const LULL_WINDOW = 100;
  const LULL_MIN_KILLS = 2;
  const DEPLETION_FISH = 5;
  const OVERKILL_SHOOTERS = 2;
  const CONVERGE_SEATS = 3;
  const CONVERGE_WINDOW = 5;
  const CONVERGE_RADIUS = 60;

  const TTL = {
    lull: 30,
    depletion: 20,
    overkill: 10,
    converge: 15,
    refill: 25,
    cluster: 15,
    downgrade: 120,
    rebuy: 120,
  };

  // Section 3 weapon specs in Electron renderer (costMultiplier == _eval mult).
  const S3_WEAPONS = {
    STANDARD: { id: "STANDARD", name: null, mult: 1.0, count: 1, cooldown: 0 },
    LASER: { id: "LASER", name: "LASER", mult: 2.5, count: 1, cooldown: 12 },
    CHAIN_LIGHTNING: { id: "CHAIN_LIGHTNING", name: "CHAIN_LIGHTNING", mult: 2.0, count: 3, cooldown: 20 },
    FREEZE_BOMB: { id: "FREEZE_BOMB", name: "FREEZE_BOMB", mult: 3.0, count: 1, cooldown: 24 },
    DRILL: { id: "DRILL", name: "DRILL", mult: 2.0, count: 1, cooldown: 12 },
  };
  // <rules-spec:end>

  function erfTaylor(x) {
    const x2 = x * x;
    let term = x;
    let sum = x;
    for (let n = 1; n < 200; n++) {
      term = (-term * x2) / n;
      const add = term / (2 * n + 1);
      sum += add;
      if (Math.abs(add) < 1e-18) break;
    }
    return (2 / SQRT_PI) * sum;
  }

  function erfcCont(x) {
    const tiny = 1e-300;
    const b = x;
    let c = 1 / tiny;
    let d = 1 / b;
    let h = d;
    for (let i = 1; i < 1000; i++) {
      const a = i * 0.5;
      d = b + a * d;
      if (Math.abs(d) < tiny) d = tiny;
      c = b + a / c;
      if (Math.abs(c) < tiny) c = tiny;
      d = 1 / d;
      const del = c * d;
      h *= del;
      if (Math.abs(del - 1) < 1e-16) break;
    }
    return (Math.exp(-x * x) / SQRT_PI) * h;
  }

  function erf(x) {
    if (x < 0) return -erf(-x);
    if (x <= 1.5) return erfTaylor(x);
    return 1 - erfcCont(x);
  }

  // Matches statistics.NormalDist().cdf: 0.5 * (1.0 + erf(z / sqrt(2))).
  function normalCdf(z) {
    return 0.5 * (1.0 + erf(z / SQRT2));
  }

  // Python round(x) banker's rounding (half to even).
  function roundHalfEven(x) {
    const fl = Math.floor(x);
    const diff = x - fl;
    if (diff > 0.5) return fl + 1;
    if (diff < 0.5) return fl;
    return fl % 2 === 0 ? fl : fl + 1;
  }

  function weaponSpec(weaponId) {
    return S3_WEAPONS[weaponId] || S3_WEAPONS.STANDARD;
  }

  function volleyCost(betChips, wSpec, nT) {
    const mult = wSpec ? wSpec.mult : 1.0;
    return Math.max(1, roundHalfEven(betChips * mult * nT));
  }

  function classifyTarget(t) {
    const oddsRaw = t && (t.payoutOdds !== undefined ? t.payoutOdds : t.oddsEstimate !== undefined ? t.oddsEstimate : t.odds);
    const odds = Number.isFinite(Number(oddsRaw)) ? Number(oddsRaw) : 1.85;
    const name = String((t && t.name) || "").toLowerCase();
    let cls;
    // Geometric-mean boundaries between CLASSES prior odds midpoints.
    if (odds >= 230) cls = "toad";
    else if (odds >= 50) cls = "dragon";
    else if (odds >= 8) cls = "big";
    else if (odds >= 2.8) cls = "mid";
    else cls = "min";
    // Fallback when odds missing/zero: species hints.
    if (!(odds > 0)) {
      if (name.includes("toad") || name.includes("frog")) cls = "toad";
      else if (name.includes("dragon")) cls = "dragon";
      else cls = "min";
    }
    return { cls, odds };
  }

  // Live CV entities carry no server-side HP. Preserve explicit HP when a caller has it;
  // otherwise synthesize a stable class-scaled placeholder from the Section 3 priors
  // (min class = 100 HP, capped at 1200) so local shot/animation state stays coherent.
  function liveHitPointsFor(entity, cls) {
    const explicit = Number(entity && entity.hitPoints);
    if (Number.isFinite(explicit) && explicit > 0) {
      const hp = Math.max(1, Math.round(explicit));
      const maxExplicit = Number(entity && entity.maxHitPoints);
      const maxHp = Number.isFinite(maxExplicit) && maxExplicit > 0 ? Math.max(hp, Math.round(maxExplicit)) : hp;
      return { hitPoints: hp, maxHitPoints: maxHp };
    }
    const base = (PRIORS[cls] || PRIORS.min)[0];
    const scaled = Math.max(25, Math.min(1200, Math.round(100 * (base / PRIORS.min[0]))));
    return { hitPoints: scaled, maxHitPoints: scaled };
  }

  class FishPosterior {
    constructor(fid, cls, odds, x = 0, y = 0) {
      this.fid = fid;
      this.cls = PRIORS[cls] ? cls : "min";
      this.odds = odds;
      this.x = x;
      this.y = y;
      this.mu = PRIORS[this.cls][0];
      this.sigma = PRIORS[this.cls][1];
      this._s0 = this.sigma;
      this.hitsCount = 0;
      this.lastHit = -10000;
    }

    observe(dmg, tick) {
      const d = Math.max(0, Number(dmg) || 0);
      this.hitsCount += 1;
      this.lastHit = tick;
      this.mu = Math.max(0, this.mu - d);
      this.sigma = Math.max(0.03, this._s0 / Math.sqrt(this.hitsCount + 1));
    }

    pKill(budget) {
      if (this.sigma <= 1e-9) return budget >= this.mu ? 1.0 : 0.0;
      return Math.min(1.0, Math.max(0.0, normalCdf((budget - this.mu) / this.sigma)));
    }
  }

  // Pure _eval in integer chip units. Returns {ev, cost, pKill, ratio} in chip units.
  function evalChips(fPost, betChips, chipsChips, wSpec, nT, costCapFrac = 0.05, commitHorizon = 6) {
    const mult = wSpec ? wSpec.mult : 1.0;
    const nt = nT == null ? (wSpec && wSpec.count ? wSpec.count : 1) : nT;
    const dps = DMG_CUT * mult;
    const ct = Math.max(1e-9, betChips * mult);
    const volley = volleyCost(betChips, wSpec, nt);
    const cap = Math.max(volley, Math.trunc(chipsChips * costCapFrac));
    const shots = Math.max(1, Math.min(commitHorizon, Math.floor(cap / volley)));
    const p = fPost.pKill(dps * shots);
    let expBullets = 0.0;
    for (let k = 0; k < shots; k++) {
      expBullets += 1.0 - fPost.pKill(dps * k);
    }
    const cost = Math.max(ct * expBullets, 1e-9);
    const ev = p * (betChips * fPost.odds) - cost;
    return { ev, cost, pKill: p, ratio: ev / cost, volleyCost: volley, shots, dps };
  }

  class Section3Bridge {
    constructor() {
      this.enabled = true;
      this.version = "2.0.007.89";
      this.theta = 0.15;
      this.coldTicks = 25;
      this.rearm = 1.6;
      this.sigmaD = 0.18;
      this.commitHorizon = 6;
      this.shadowDiscount = 0.55;
      this.costCapFrac = 0.05;
      this.convergeBonus = 0.25;
      this.convergePenalty = 0.30;
      this.freshPk = 0.35;
      this.seatCount = 6;
      this.refireTicks = 6;
      this._lastShotTick = new Map();
      this.stopLossFrac = 0.60;

      this.tick = 0;
      this.armed = true;
      this.coldRun = 0;
      this._ratios = [];
      this._kills = [];
      this._flashes = [];
      this._pendingFlashes = [];
      this._held = {};
      this.disabled = new Set();
      this.activeEvents = [];
      this.weaponReady = {};

      // Currency-denominated session fields (dollars), converted to chip units per step.
      this.session = {
        startChipsDollars: 20,
        targetChipsDollars: null,
        maxTicks: 4000,
        stopLossFrac: 0.60,
        started: 0,
      };

      this.posteriors = new Map(); // fid -> FishPosterior (mu/sigma in Python engine HP units)
      this.idToFid = new Map(); // String(target.id) -> integer fid
      this.nextFid = 1;

      this.lastTargets = [];
      this.liveTargets = [];
      this.liveUpdatedAt = 0;
      this.lastChipsDollars = 20;
      this.lastBetDollars = 0.05;
      this.activeWeaponId = "STANDARD";
      this.minBankroll = 0;
      this.isHooked = false;

      this.killsThisInterval = 0;
      this.killsSinceDaemon = 0;
      this.newFlashesSinceDaemon = [];
      this.obsDeltaSinceDaemon = {}; // fid (string) -> [dmgEngine, ...]

      this.daemonHealthy = null; // null = unverified, true = healthy, false = failed
      this.daemonEverSynced = false;
      this.lastDaemonError = null;
      this.lastDaemonShot = null;
      this.lastDaemonCandidates = [];
      this.lastStepResult = null;
      this.lastSyncAt = 0;

      this._syncChain = Promise.resolve();
      this._initPromise = null;

      // Shadow parity counters (local stepCore shot vs daemon shot, per tick).
      this._shadowAgree = 0;
      this._shadowDisagree = 0;
      this._pendingLocalShots = new Map();

      // Opt-in posterior persistence via localStorage (7-day TTL, see methods).
      this._ticksSinceSave = 0;
      this._savedPosteriors = this._loadSavedPosteriors();
    }

    configure(opts = {}) {
      const numKeys = ["theta", "coldTicks", "rearm", "sigmaD", "commitHorizon", "shadowDiscount", "costCapFrac", "convergeBonus", "convergePenalty", "freshPk", "stopLossFrac", "seatCount", "refireTicks"];
      for (const k of numKeys) {
        if (opts[k] !== undefined && opts[k] !== null && Number.isFinite(Number(opts[k]))) {
          this[k] = Number(opts[k]);
        }
      }
      this.seatCount = Math.min(12, Math.max(2, Math.round(this.seatCount) || 6));
      if (opts.commitHorizon !== undefined && opts.refireTicks === undefined) this.refireTicks = this.commitHorizon;
      this.refireTicks = Math.max(0, Math.round(this.refireTicks) || 0);
      if (opts.startChips !== undefined && opts.startChips !== null) {
        const v = Number(opts.startChips);
        if (Number.isFinite(v) && v > 0) {
          this.session.startChipsDollars = v;
          this.session.started = this.tick;
        }
      }
      if (opts.targetChips !== undefined) {
        this.session.targetChipsDollars = opts.targetChips && Number(opts.targetChips) > 0 ? Number(opts.targetChips) : null;
      }
      if (opts.maxTicks !== undefined && Number(opts.maxTicks) > 0) {
        this.session.maxTicks = Number(opts.maxTicks);
      }
      if (opts.stopLossFrac !== undefined && opts.stopLossFrac !== null) {
        this.session.stopLossFrac = Number(opts.stopLossFrac);
      }
      if (opts.resetSession) {
        this.armed = true;
        this.coldRun = 0;
        this._ratios = [];
        this._kills = [];
        this._held = {};
        this.session.started = this.tick;
      }
      return this.getStatus();
    }

    setEnabled(flag) {
      this.enabled = !!flag;
      return this.enabled;
    }

    updateContext(ctx = {}) {
      if (ctx.chips !== undefined && Number.isFinite(Number(ctx.chips))) this.lastChipsDollars = Number(ctx.chips);
      if (ctx.bet !== undefined && Number(ctx.bet) > 0) this.lastBetDollars = Number(ctx.bet);
      if (ctx.weaponId) this.activeWeaponId = ctx.weaponId;
      if (ctx.minBankroll !== undefined) this.minBankroll = Number(ctx.minBankroll) || 0;
      if (ctx.hooked !== undefined) this.isHooked = !!ctx.hooked;
      if (ctx.startChipsDollars !== undefined && ctx.startChipsDollars !== null) {
        const sc = Number(ctx.startChipsDollars);
        if (Number.isFinite(sc) && sc > 0 && Math.abs(sc - this.session.startChipsDollars) > 1e-9) {
          this.session.startChipsDollars = sc;
          this.session.started = this.tick;
        }
      }
    }

    setSessionStart(chipsDollars) {
      const sc = Number(chipsDollars);
      if (Number.isFinite(sc) && sc > 0) {
        this.session.startChipsDollars = sc;
        this.session.started = this.tick;
      }
    }

    fidFor(targetOrId) {
      const id = targetOrId && typeof targetOrId === "object" ? targetOrId.id : targetOrId;
      const key = String(id !== undefined && id !== null ? id : ("anon_" + this.nextFid));
      let fid = this.idToFid.get(key);
      if (!fid) {
        fid = this.nextFid++;
        this.idToFid.set(key, fid);
      }
      return fid;
    }

    posteriorFor(targetOrItem) {
      const t = targetOrItem;
      const idVal = t.id !== undefined ? t.id : t.fid;
      const key = String(idVal);
      let fid = this.idToFid.get(key);
      if (!fid) fid = this.fidFor(key);
      const { cls, odds } = classifyTarget(t.payoutOdds !== undefined || t.oddsEstimate !== undefined ? t : { payoutOdds: t.odds, name: t.name });
      let p = this.posteriors.get(fid);
      if (!p || p.cls !== cls || Math.abs(p.odds - odds) > 1e-9) {
        p = new FishPosterior(fid, cls, odds, Math.round(t.x || 0), Math.round(t.y || 0));
        this.posteriors.set(fid, p);
        if (this._savedPosteriors) {
          const saved = this._savedPosteriors[cls + "|" + Number(odds).toFixed(4)];
          if (saved && Number.isFinite(Number(saved.mu))) {
            p.mu = Math.max(0, Number(saved.mu));
            if (Number.isFinite(Number(saved.sigma))) p.sigma = Math.max(0.03, Number(saved.sigma));
            if (Number.isFinite(Number(saved.hits))) p.hitsCount = Math.max(0, Math.round(Number(saved.hits)));
          }
        }
      } else {
        p.x = Math.round(t.x || 0);
        p.y = Math.round(t.y || 0);
      }
      return p;
    }

    // Engine-unit HP damage observation (DMG_CUT * mult per Section 3 hit).
    observeDamage(targetOrId, dmgEngine) {
      const d = Number(dmgEngine);
      if (!(d > 0)) return false;
      let fid;
      if (targetOrId && typeof targetOrId === "object") {
        const p = this.posteriorFor(targetOrId);
        fid = p.fid;
      } else {
        fid = this.idToFid.get(String(targetOrId));
        if (!fid) {
          const pool = (this.lastTargets || []).concat(this.liveTargets || []);
          const found = pool.find((t) => t && String(t.id) === String(targetOrId));
          if (!found) return false;
          fid = this.posteriorFor(found).fid;
        }
      }
      const p = this.posteriors.get(fid);
      if (!p) return false;
      p.observe(d, this.tick);
      const k = String(fid);
      if (!this.obsDeltaSinceDaemon[k]) this.obsDeltaSinceDaemon[k] = [];
      this.obsDeltaSinceDaemon[k].push(d);
      return true;
    }

    recordFlash(x, y, seat = 0, tick = null) {
      const fl = {
        tick: tick == null ? this.tick : Math.round(tick),
        seat: Math.round(seat) || 0,
        x: Math.round(Number(x) || 0),
        y: Math.round(Number(y) || 0),
      };
      this._pendingFlashes.push(fl);
      this.newFlashesSinceDaemon.push(fl);
      return fl;
    }

    noteKills(n) {
      const k = Math.max(0, Math.round(Number(n) || 0));
      this.killsThisInterval += k;
      this.killsSinceDaemon += k;
    }

    // Called inside q() when an actual Section 3 weapon shot executes.
    onOwnShot(info) {
      const opts = typeof info === "string" ? { weaponId: info } : (info || {});
      const weaponId = opts.weaponId || "STANDARD";
      const w = weaponSpec(weaponId);
      if (w && w.cooldown > 0 && w.id !== "STANDARD") {
        this.weaponReady[w.id] = this.tick + w.cooldown;
      }
      if (opts.primary && Number.isFinite(Number(opts.primary.x))) {
        this.recordFlash(Number(opts.primary.x), Number(opts.primary.y), 0, this.tick);
      }
      const mult = typeof opts.mult === "number" && opts.mult > 0 ? opts.mult : w.mult;
      const upd = Array.isArray(opts.updatedTargets) ? opts.updatedTargets : [];
      if (opts.hitResult !== "BLOCKED") {
        if (opts.primary && !opts.primary.isBlocker) {
          const survP = upd.find((t) => t && t.id === opts.primary.id && t.hitPoints > 0 && !t.isBlocker);
          if (survP) this.observeDamage(survP, DMG_CUT * mult);
        }
        for (const cid of opts.chainIds || []) {
          const survC = upd.find((t) => t && t.id === cid && t.hitPoints > 0 && !t.isBlocker);
          if (survC) this.observeDamage(survC, DMG_CUT * mult);
        }
      }
      const pk = opts.primary && !opts.primary.isBlocker && opts.primaryKilled ? 1 : 0;
      const ck = Math.max(0, Math.round(Number(opts.chainKills) || 0));
      if (pk + ck > 0) this.noteKills(pk + ck);
    }

    // Called from rival simulation interval when a rival shot fires (Section 3 active).
    onRivalShot(y) {
      if (!y || !y.fired || !y.target) return;
      this._rivalSeatCounter = (this._rivalSeatCounter || 0) + 1;
      const seat = 1 + (this._rivalSeatCounter % 5);
      this.recordFlash(Number(y.target.x) || 0, Number(y.target.y) || 0, seat, this.tick);
      const upd = Array.isArray(y.updatedTargets) ? y.updatedTargets : [];
      const surv = upd.find((t) => t && t.id === y.target.id && t.hitPoints > 0 && !t.isBlocker);
      if (surv) this.observeDamage(surv, DMG_CUT);
      if (y.stoleKill && !y.target.isBlocker) this.noteKills(1);
    }

    noteLiveShot(x, weaponId, chipsDollars, betDollars, aimX, aimY) {
      this.updateContext({ chips: chipsDollars, bet: betDollars, weaponId });
      const wSpec = weaponSpec(weaponId || this.activeWeaponId);
      if (wSpec && wSpec.cooldown > 0 && wSpec.id !== "STANDARD") {
        this.weaponReady[wSpec.id] = this.tick + wSpec.cooldown;
      }
      const fx = Number.isFinite(Number(aimX)) ? Number(aimX) : Number(x && x.x) || 0;
      const fy = Number.isFinite(Number(aimY)) ? Number(aimY) : Number(x && x.y) || 0;
      this.recordFlash(fx, fy, 0, this.tick);
      // Record own Section 3 bullet damage on the target posterior we fired at.
      const mult = (weaponSpec(weaponId || this.activeWeaponId).mult) || 1;
      const pool = (this.liveTargets && Date.now() - this.liveUpdatedAt < 2000 && this.liveTargets.length)
        ? this.liveTargets
        : (this.lastTargets || []);
      let bestT = null;
      let bestD = Infinity;
      for (const t of pool) {
        if (!t || t.isBlocker || !(t.hitPoints > 0)) continue;
        const d = Math.hypot((Number(t.x) || 0) - fx, (Number(t.y) || 0) - fy);
        if (d < bestD) { bestD = d; bestT = t; }
      }
      if (bestT && bestD <= 80) this.observeDamage(bestT, DMG_CUT * mult);
    }

    activeTankTargets() {
      if (this.isHooked && Array.isArray(this.liveTargets) && Date.now() - this.liveUpdatedAt < 2000) {
        return this.liveTargets;
      }
      return this.lastTargets || [];
    }

    // Feed live CV screen entities (from Vc tracker) into Section 3's live tank.
    setLiveTargets(list) {
      const arr = Array.isArray(list) ? list : [];
      const out = [];
      for (const e of arr) {
        if (!e || !Number.isFinite(Number(e.x)) || !Number.isFinite(Number(e.y))) continue;
        const label = String(e.colorLabel || e.name || "");
        const odds = Number(e.oddsEstimate) > 0 ? Number(e.oddsEstimate) : 1.85;
        const cls = classifyTarget({ payoutOdds: odds, name: label }).cls;
        const hp = liveHitPointsFor(e, cls);
        // Scale synthesized HP by damage already learned on this entity's posterior.
        if (!(Number(e.hitPoints) > 0)) {
          const existingFid = this.idToFid.get(String("cv_" + String(e.id)));
          const existingPost = existingFid ? this.posteriors.get(existingFid) : null;
          if (existingPost && existingPost.hitsCount > 0 && PRIORS[cls]) {
            const scale = Math.min(1, Math.max(0.05, existingPost.mu / PRIORS[cls][0]));
            hp.hitPoints = Math.max(1, Math.round(hp.maxHitPoints * scale));
          }
        }
        const isBlocker = e.isBlocker === true || (/blocker/i.test(label) && odds <= 15);
        out.push({
          id: "cv_" + String(e.id),
          name: label || String(e.name || ""),
          payoutOdds: odds,
          hitPoints: hp.hitPoints,
          maxHitPoints: hp.maxHitPoints,
          x: Number(e.x),
          y: Number(e.y),
          isBlocker,
          isOccluded: !!e.isOccluded,
        });
      }
      this.liveTargets = out;
      this.liveUpdatedAt = Date.now();
      for (const t of out) this.posteriorFor(t);
      return out;
    }

    tankItemsFor(targets) {
      const out = [];
      const seen = new Set();
      for (const t of targets || []) {
        if (!t || !(t.hitPoints > 0) || t.isBlocker || t.isOccluded) continue;
        const fid = this.fidFor(t);
        if (seen.has(fid)) continue;
        seen.add(fid);
        const post = this.posteriorFor(t);
        out.push({
          fid,
          id: t.id,
          cls: post.cls,
          odds: post.odds,
          x: Math.round(Number(t.x) || 0),
          y: Math.round(Number(t.y) || 0),
          post,
          target: t,
        });
      }
      return out;
    }

    _pruneFlashesLeft(list, tick) {
      // Exact Python: while self._flashes and self._flashes[0].tick < tick - CONVERGE_WINDOW: popleft()
      const cut = tick - CONVERGE_WINDOW;
      let i = 0;
      while (i < list.length && list[i].tick < cut) i++;
      return i > 0 ? list.slice(i) : list.slice();
    }

    _mergePendingFlashes(tick, commit) {
      if (commit) {
        if (this._pendingFlashes.length) {
          this._flashes = this._flashes.concat(this._pendingFlashes);
          this._pendingFlashes = [];
        }
        if (this._flashes.length > 200) this._flashes = this._flashes.slice(this._flashes.length - 200);
        this._flashes = this._pruneFlashesLeft(this._flashes, tick);
        return this._flashes;
      }
      const merged = this._flashes.concat(this._pendingFlashes);
      const capped = merged.length > 200 ? merged.slice(merged.length - 200) : merged;
      return this._pruneFlashesLeft(capped, tick);
    }

    computeEvents(tankItems, tick, killsForThisTick, commit) {
      const out = [];
      let flashesWindow;
      if (commit) {
        this._kills.push(killsForThisTick);
        if (this._kills.length > LULL_WINDOW) this._kills.splice(0, this._kills.length - LULL_WINDOW);
        flashesWindow = this._mergePendingFlashes(tick, true);
      } else {
        flashesWindow = this._mergePendingFlashes(tick, false);
      }

      const fire = (name, strength, redirect, hard) => {
        const base = name.split(":")[0];
        if (this.disabled.has(base)) return;
        const ttl = TTL[base] !== undefined ? TTL[base] : 15;
        out.push({ name, strength, redirect, ttl, hard: !!hard });
        if (commit && (this._held[base] || 0) <= 0) {
          this._held[base] = ttl;
        }
      };

      const kSum = this._kills.reduce((a, b) => a + b, 0) + (commit ? 0 : killsForThisTick);
      if (tick >= LULL_WINDOW && kSum < LULL_MIN_KILLS) {
        fire("lull", 1.0, "pass", true);
      }
      if (tankItems.length > 0 && tankItems.length < DEPLETION_FISH) {
        fire("depletion", 1 - tankItems.length / DEPLETION_FISH, "cheapest", true);
      }
      for (const it of tankItems) {
        let n = 0;
        for (const fl of flashesWindow) {
          if (Math.abs(fl.x - it.x) < 40 && Math.abs(fl.y - it.y) < 40) n += 1;
        }
        if (n >= OVERKILL_SHOOTERS) {
          fire("overkill:" + it.fid, Math.min(1.0, n / 4), "drop", true);
        }
      }
      for (const it of tankItems) {
        if (it.cls !== "toad" && it.cls !== "dragon") continue;
        const seats = new Set();
        for (const fl of flashesWindow) {
          if (Math.abs(fl.x - it.x) < CONVERGE_RADIUS && Math.abs(fl.y - it.y) < CONVERGE_RADIUS) {
            seats.add(fl.seat);
          }
        }
        if (seats.size >= Math.min(CONVERGE_SEATS, Math.max(2, (this.seatCount || 6) - 1))) {
          fire("converge:" + it.fid, Math.min(1.0, seats.size / 6), "band check", false);
        }
      }
      if (commit) {
        for (const k of Object.keys(this._held)) {
          this._held[k] -= 1;
          if (this._held[k] <= 0) delete this._held[k];
        }
      }
      return out;
    }

    _bossInBand(tankItems) {
      for (const it of tankItems) {
        if (it.cls !== "toad" && it.cls !== "dragon") continue;
        if (it.post.pKill(DMG_CUT * BOSS_BUDGET_MULT) >= this.freshPk) return true;
      }
      return false;
    }

    _weaponsParam() {
      const list = [];
      for (const id of ["LASER", "CHAIN_LIGHTNING", "FREEZE_BOMB", "DRILL"]) {
        const w = S3_WEAPONS[id];
        list.push({
          name: w.name,
          cooldown: w.cooldown,
          mult: w.mult,
          count: w.count,
          readyAt: this.weaponReady[id] || 0,
        });
      }
      return list;
    }

    _chipScale(betDollars) {
      const b = betDollars && Number(betDollars) > 0 ? Number(betDollars) : 0.05;
      return { b, betChips: 100, dollarsPerChip: b / 100, chipsPerDollar: 100 / b };
    }

    _sessionChips(sess, cs) {
      return {
        startChips: Math.round(sess.startChipsDollars * cs.chipsPerDollar),
        targetChips: sess.targetChipsDollars && sess.targetChipsDollars > 0 ? Math.round(sess.targetChipsDollars * cs.chipsPerDollar) : null,
        maxTicks: sess.maxTicks,
        stopLossFrac: sess.stopLossFrac,
        started: sess.started,
      };
    }

    _sessionStopReason(sessChips, tick, chipsChips) {
      if (chipsChips < 1) return "chips<1";
      if (tick - sessChips.started > sessChips.maxTicks) return "max_ticks";
      if (sessChips.targetChips !== null && chipsChips >= sessChips.targetChips) return "target_chips";
      if (chipsChips <= sessChips.startChips * (1 - sessChips.stopLossFrac)) return "stop_loss";
      return null;
    }

    // Exact mirror of RulesEngine.step in chip units (betChips = 100, payout = bet*odds).
    stepCore(opts = {}) {
      const targets = opts.targets || this.lastTargets || [];
      const chipsDollars = opts.chipsDollars !== undefined ? Number(opts.chipsDollars) : this.lastChipsDollars;
      const betDollars = opts.betDollars !== undefined ? Number(opts.betDollars) : this.lastBetDollars;
      const commit = opts.commit !== false;
      this.lastTargets = targets;
      this.lastChipsDollars = chipsDollars;
      this.lastBetDollars = betDollars;
      this.updateContext({ minBankroll: opts.minBankroll, hooked: opts.hooked });

      const cs = this._chipScale(betDollars);
      const chipsChips = Math.max(0, Math.floor(chipsDollars * cs.chipsPerDollar));
      const sessChips = this._sessionChips(this.session, cs);
      const tankItems = this.tankItemsFor(targets);
      const tick = this.tick;
      const kills = this.killsThisInterval;
      if (commit) this.killsThisInterval = 0;

      const baseRet = {
        armed: this.armed,
        coldRun: this.coldRun,
        tick,
        betDollars: cs.b,
        chipsChips,
        betChips: cs.betChips,
        dollarsPerChip: cs.dollarsPerChip,
      };

      const stopReason = this._sessionStopReason(sessChips, tick, chipsChips);
      if (stopReason !== null) {
        return Object.assign({}, baseRet, {
          shot: null,
          topCandidate: null,
          candidates: [],
          events: [],
          bossInBand: this._bossInBand(tankItems),
          sessionHalted: true,
          sessionReason: stopReason,
          holdReason: "session:" + stopReason,
        });
      }

      const events = this.computeEvents(tankItems, tick, kills, commit);
      if (commit) this.activeEvents = events;
      const bossInBand = this._bossInBand(tankItems);

      if ((events.some((e) => e.name === "lull" || e.name === "depletion")) && !bossInBand) {
        if (commit) {
          this._ratios.push(0.0);
          if (this._ratios.length > this.coldTicks) this._ratios.splice(0, this._ratios.length - this.coldTicks);
        }
        return Object.assign({}, baseRet, {
          shot: null,
          topCandidate: null,
          candidates: [],
          events,
          bossInBand,
          sessionHalted: false,
          holdReason: "lull_or_depletion",
          armed: this.armed,
          coldRun: this.coldRun,
        });
      }

      const exclude = new Set();
      for (const e of events) {
        if (e.name.startsWith("overkill:")) exclude.add(parseInt(e.name.split(":")[1], 10));
      }
      let cand = tankItems.filter((it) => !exclude.has(it.fid));
      if (this.refireTicks > 0) {
        cand = cand.filter((it) => tick - (this._lastShotTick.get(it.fid) ?? -1e9) >= this.refireTicks);
      }
      if (cand.length === 0) {
        const live = new Set(tankItems.map((it) => it.fid));
        for (const fid of Array.from(this._lastShotTick.keys())) {
          if (!live.has(fid)) this._lastShotTick.delete(fid);
        }
        return Object.assign({}, baseRet, {
          shot: null,
          topCandidate: null,
          candidates: [],
          events,
          bossInBand,
          sessionHalted: false,
          holdReason: tankItems.length ? "refire_window" : "no_targets",
          armed: this.armed,
          coldRun: this.coldRun,
        });
      }

      let best = 0.0;
      const scored = [];
      for (const it of cand) {
        const r = evalChips(it.post, cs.betChips, chipsChips, null, 1, this.costCapFrac, this.commitHorizon);
        best = Math.max(best, r.ratio);
        scored.push({
          target_id: it.fid,
          id: it.id,
          item: it,
          weapon: null,
          weaponId: "STANDARD",
          bet: cs.betChips,
          ev: r.ev,
          ratio: r.ratio,
          p_kill: r.pKill,
          evalCost: r.cost,
          cost: r.volleyCost,
          mult: 1.0,
          targets: 1,
          cooldown: 0,
        });
      }

      const wp = this._weaponsParam();
      for (const w of wp) {
        if (w.readyAt > tick) continue;
        const rem = Math.max(0, w.readyAt - tick);
        const shadow = rem > 0 && best > 0 ? best * cs.betChips * rem * this.shadowDiscount : 0.0;
        const nT = w.count ? Math.min(w.count, cand.length) : 1;
        const wSpec = { name: w.name, mult: w.mult, count: w.count };
        const volley = volleyCost(cs.betChips, wSpec, nT);
        if (volley > chipsChips) continue;
        for (const it of cand) {
          const r = evalChips(it.post, cs.betChips, chipsChips, wSpec, nT, this.costCapFrac, this.commitHorizon);
          if (r.ev > shadow) {
            scored.push({
              target_id: it.fid,
              id: it.id,
              item: it,
              weapon: w.name,
              weaponId: w.name,
              bet: cs.betChips,
              ev: r.ev,
              ratio: r.ratio,
              p_kill: r.pKill,
              evalCost: r.cost,
              cost: volley,
              mult: w.mult,
              targets: nT,
              cooldown: w.cooldown,
            });
          }
        }
      }

      for (const e of events) {
        if (!e.name.startsWith("converge:")) continue;
        const fid = parseInt(e.name.split(":")[1], 10);
        for (const s of scored) {
          if (s.target_id !== fid) continue;
          s.ratio *= s.p_kill >= this.freshPk ? 1 + this.convergeBonus : 1 - this.convergePenalty;
        }
      }

      scored.sort((a, b) => (b.ratio - a.ratio) || (b.p_kill - a.p_kill));
      const top = scored[0];
      best = Math.max(best, top.ratio);

      if (commit) {
        this._ratios.push(best);
        if (this._ratios.length > this.coldTicks) this._ratios.splice(0, this._ratios.length - this.coldTicks);
        this.coldRun = best < this.theta ? this.coldRun + 1 : 0;
        if (this.armed && this.coldRun >= this.coldTicks) {
          this.armed = false;
        } else if (!this.armed && best > this.theta * this.rearm) {
          this.armed = true;
          this.coldRun = 0;
        }
      }

      const hold = !this.armed || top.ratio <= this.theta;
      if (!hold) {
        this._lastShotTick.set(top.target_id, tick);
        const live = new Set(tankItems.map((it) => it.fid));
        for (const fid of Array.from(this._lastShotTick.keys())) {
          if (!live.has(fid) && tick - this._lastShotTick.get(fid) > 120) this._lastShotTick.delete(fid);
        }
      }
      return Object.assign({}, baseRet, {
        shot: hold ? null : top,
        topCandidate: top,
        candidates: scored,
        events,
        bossInBand,
        sessionHalted: false,
        holdReason: hold ? (!this.armed ? "cold_disarm" : "below_theta") : null,
        armed: this.armed,
        coldRun: this.coldRun,
      });
    }

    // Synchronous per-render Section 3 ranking shaped like Wn() results.
    // wnList is original Wn(targets, turret, bet) so occlusion/distance/lead fields are preserved.
    rankTargets(targets, betDollars, chipsDollars, weaponId, turret, wnList) {
      this.updateContext({ chips: chipsDollars, bet: betDollars, weaponId });
      const tankItems = this.tankItemsFor(targets);
      this.lastTargets = targets || [];
      const cs = this._chipScale(betDollars);
      const chipsChips = Math.max(0, Math.floor(Number(chipsDollars) * cs.chipsPerDollar));
      const w = weaponSpec(weaponId || this.activeWeaponId);
      const candCount = tankItems.length;
      const nT = w.count ? Math.min(w.count, candCount) : 1;
      const byFid = new Map(tankItems.map((it) => [it.fid, it]));
      const evts = this.computeEvents(tankItems, this.tick, 0, false);
      const overkillFids = new Set();
      for (const e of evts) {
        if (e.name.startsWith("overkill:")) overkillFids.add(parseInt(e.name.split(":")[1], 10));
      }

      const base = Array.isArray(wnList) ? wnList : [];
      const mapped = base.map((wItem) => {
        const t = wItem.target;
        const fid = this.fidFor(t);
        const post = this.posteriorFor(t);
        const r = evalChips(post, cs.betChips, chipsChips, w, nT, this.costCapFrac, this.commitHorizon);
        const evDollars = r.ev * cs.dollarsPerChip;
        const costDollars = r.cost * cs.dollarsPerChip;
        const item = byFid.get(fid);
        return Object.assign({}, wItem, {
          target: Object.assign({}, t, {
            priorityBase: Number((Number(t.payoutOdds || 0) * cs.b).toFixed(2)),
            ev: evDollars,
            s3Ratio: r.ratio,
          }),
          ev: evDollars,
          ratio: r.ratio,
          s3Ratio: r.ratio,
          pKill: r.pKill,
          s3Cost: costDollars,
          s3VolleyCost: r.volleyCost * cs.dollarsPerChip,
          s3WeaponId: w.id,
          s3NT: nT,
          s3Overkill: overkillFids.has(fid),
        });
      });

      mapped.sort((a, b) => {
        const ka = (a.target.isBlocker || a.s3Overkill) ? -1e12 : a.ratio;
        const kb = (b.target.isBlocker || b.s3Overkill) ? -1e12 : b.ratio;
        return (kb - ka) || ((b.pKill || 0) - (a.pKill || 0));
      });
      return mapped;
    }

    // Pure Section 3 evaluation for one target in UI dollar currency.
    // Signature: evalTarget(target, betDollars, nT=1, chipsDollars=null, weaponId="STANDARD")
    evalTarget(target, betDollars, nT = 1, chipsDollars = null, weaponId = "STANDARD") {
      const cs = this._chipScale(betDollars);
      const chDollars = chipsDollars !== null && chipsDollars !== undefined ? Number(chipsDollars) : this.lastChipsDollars;
      const chipsChips = Math.max(0, Math.floor(chDollars * cs.chipsPerDollar));
      const w = weaponSpec(weaponId);
      const nt = nT == null ? (w.count || 1) : Math.max(1, Math.round(nT));
      const post = target && target.posterior instanceof FishPosterior ? target.posterior : this.posteriorFor(target);
      const r = evalChips(post, cs.betChips, chipsChips, w.id === "STANDARD" ? null : w, nt, this.costCapFrac, this.commitHorizon);
      return {
        ev: r.ev * cs.dollarsPerChip,
        cost: r.cost * cs.dollarsPerChip,
        volleyCost: r.volleyCost * cs.dollarsPerChip,
        pKill: r.pKill,
        ratio: r.ratio,
        mult: w.mult,
        nT: nt,
        shots: r.shots,
      };
    }

    // Golden Toad auto-fire gate: exact Section 3 step candidate + theta/armed/pattern/session gates.
    autoGate(opts = {}) {
      if (!this.enabled) return { allow: false, reason: "S3_DISABLED" };
      const targets = opts.targets || this.lastTargets || [];
      const betRaw = opts.bet !== undefined ? opts.bet : opts.betDollars;
      const chipsRaw = opts.chips !== undefined ? opts.chips : opts.chipsDollars;
      const betDollars = betRaw !== undefined ? Number(betRaw) : this.lastBetDollars;
      const chipsDollars = chipsRaw !== undefined ? Number(chipsRaw) : this.lastChipsDollars;
      const minBankroll = opts.minBankroll !== undefined ? Number(opts.minBankroll) : this.minBankroll;
      const hooked = opts.isHooked !== undefined ? !!opts.isHooked : this.isHooked;
      if (opts.startChipsDollars !== undefined) this.updateContext({ startChipsDollars: opts.startChipsDollars });
      this.updateContext({ chips: chipsDollars, bet: betDollars, weaponId: opts.weaponId, minBankroll, hooked });

      const res = this.stepCore({ targets, chipsDollars, betDollars, commit: false });
      const common = {
        ratio: res.topCandidate ? res.topCandidate.ratio : (res.candidates[0] ? res.candidates[0].ratio : 0),
        armed: res.armed,
        coldRun: res.coldRun,
        events: res.events,
      };
      if (minBankroll > 0 && chipsDollars < minBankroll) {
        return Object.assign({ allow: false, reason: "MIN_BANKROLL", target: null }, common);
      }
      if (res.holdReason === "lull_or_depletion") {
        return Object.assign({ allow: false, reason: "LULL_DEPLETION", target: null }, common);
      }
      if (res.sessionHalted || (res.holdReason && res.holdReason.startsWith("session:"))) {
        return Object.assign({ allow: false, reason: "SESSION_GATE", detail: res.sessionReason, target: null }, common);
      }
      if (!res.armed) {
        return Object.assign({ allow: false, reason: "COLD_DISARM", target: null }, common);
      }
      if (!res.topCandidate) {
        return Object.assign({ allow: false, reason: "NO_CANDIDATES", target: null }, common);
      }
      if (hooked && this.daemonHealthy !== true) {
        return Object.assign({ allow: false, reason: "DAEMON_UNHEALTHY", target: null }, common);
      }

      const top = res.topCandidate;
      const evDollars = top.ev * res.dollarsPerChip;
      const volleyDollars = top.cost * res.dollarsPerChip;
      const freshTarget = targets.find((t) => t.id === top.id && t.hitPoints > 0 && !t.isBlocker) || (top.item && top.item.target);
      if (top.ratio <= this.theta) {
        return Object.assign({ allow: false, reason: "BELOW_THETA", target: freshTarget || null, weaponId: top.weaponId, ev: evDollars }, common);
      }
      if (!freshTarget || volleyDollars > chipsDollars + 1e-9) {
        return Object.assign({ allow: false, reason: "NO_CANDIDATES", target: null }, common);
      }
      return {
        allow: true,
        reason: "OK",
        target: freshTarget,
        weaponId: top.weaponId,
        bet: betDollars,
        ev: evDollars,
        ratio: top.ratio,
        pKill: top.p_kill,
        volleyCost: volleyDollars,
        armed: res.armed,
        coldRun: res.coldRun,
        events: res.events,
      };
    }

    // Fail-closed gate for live CV -> Win32 shots.
    canLiveFire(x, chipsDollars, betDollars, hooked) {
      if (!this.enabled || !x) return false;
      const chD = chipsDollars !== undefined ? Number(chipsDollars) : this.lastChipsDollars;
      const betD = betDollars !== undefined ? Number(betDollars) : this.lastBetDollars;
      const isHook = hooked !== undefined ? !!hooked : true;
      this.updateContext({ chips: chD, bet: betD });

      if (isHook && this.daemonHealthy !== true) return false;
      if (chD < (this.minBankroll || 0)) return false;

      const cs = this._chipScale(betD);
      const chipsChips = Math.max(0, Math.floor(chD * cs.chipsPerDollar));
      const sessChips = this._sessionChips(this.session, cs);
      if (this._sessionStopReason(sessChips, this.tick, chipsChips) !== null) return false;
      if (!this.armed) return false;

      const tankItems = this.tankItemsFor(this.activeTankTargets());
      const events = this.computeEvents(tankItems, this.tick, this.killsThisInterval, false);
      const bossInBand = this._bossInBand(tankItems);
      if (events.some((e) => e.name === "lull" || e.name === "depletion") && !bossInBand) return false;

      // Direct overkill check at CV target coordinates (2+ recent flashes within 40px).
      const cx = Math.round(Number(x.x) || 0);
      const cy = Math.round(Number(x.y) || 0);
      let nearShots = 0;
      const recentFlashes = this._flashes.concat(this._pendingFlashes).filter((f) => f.tick >= this.tick - CONVERGE_WINDOW);
      for (const fl of recentFlashes) {
        if (Math.abs(fl.x - cx) < 40 && Math.abs(fl.y - cy) < 40) nearShots += 1;
      }
      if (nearShots >= OVERKILL_SHOOTERS) return false;

      // Per-target ratio must exceed theta using active Section 3 weapon.
      const w = weaponSpec(this.activeWeaponId);
      const pool = this.activeTankTargets();
      let match = (this.liveTargets || []).find((t) => String(t.id) === "cv_" + String(x.id));
      if (!match) {
        let bestD = Infinity;
        for (const t of pool) {
          if (!t || t.isBlocker) continue;
          const d = Math.hypot((Number(t.x) || 0) - cx, (Number(t.y) || 0) - cy);
          if (d < bestD && d <= 60) { bestD = d; match = t; }
        }
      }
      const post = match ? this.posteriorFor(match) : this.posteriorFor({
        id: "cv_" + String(x.id),
        name: x.name || "",
        payoutOdds: Number(x.oddsEstimate || x.payoutOdds || 1.85),
        x: cx,
        y: cy,
      });
      const r = evalChips(post, cs.betChips, chipsChips, w.id === "STANDARD" ? null : w, w.count || 1, this.costCapFrac, this.commitHorizon);
      return r.ratio > this.theta;
    }

    _loadSavedPosteriors() {
      try {
        if (typeof window === "undefined" || !window.localStorage) return null;
        const raw = window.localStorage.getItem("joefish-s3-posteriors-v1");
        if (!raw) return null;
        const data = JSON.parse(raw);
        if (!data || !Number.isFinite(Number(data.savedAt)) || !data.entries) return null;
        if (Date.now() - Number(data.savedAt) > 7 * 24 * 3600 * 1000) return null;
        return data.entries;
      } catch {
        return null;
      }
    }

    _savePosteriors() {
      try {
        if (typeof window === "undefined" || !window.localStorage) return;
        const entries = {};
        for (const p of this.posteriors.values()) {
          if (p.hitsCount > 0) {
            entries[p.cls + "|" + Number(p.odds).toFixed(4)] = { mu: p.mu, sigma: p.sigma, hits: p.hitsCount };
          }
        }
        window.localStorage.setItem("joefish-s3-posteriors-v1", JSON.stringify({ savedAt: Date.now(), entries }));
      } catch {
        // persistence is best-effort (private mode / quota)
      }
    }

    _ensureDaemonInit() {
      if (this._initPromise) return this._initPromise;
      if (typeof window === "undefined" || !window.joefishDesktop || !window.joefishDesktop.engineReset) {
        this.daemonHealthy = false;
        this.lastDaemonError = "joefishDesktop.engine* preload bridge missing";
        return Promise.resolve({ ok: false, error: this.lastDaemonError });
      }
      const sessChips = this._sessionChips(this.session, this._chipScale(this.lastBetDollars));
      this._initPromise = window.joefishDesktop.engineReset({
        theta: this.theta,
        coldTicks: this.coldTicks,
        rearm: this.rearm,
        sigmaD: this.sigmaD,
        commitHorizon: this.commitHorizon,
        shadowDiscount: this.shadowDiscount,
        costCapFrac: this.costCapFrac,
        convergeBonus: this.convergeBonus,
        convergePenalty: this.convergePenalty,
        freshPk: this.freshPk,
        session: sessChips,
      }).then((r) => {
        if (r && r.ok) {
          this.daemonHealthy = true;
          this.lastDaemonError = null;
          this.disabled = new Set(r.disabled || []);
        } else {
          this.daemonHealthy = false;
          this.lastDaemonError = (r && r.error) || "engine reset failed";
        }
        return r;
      }).catch((err) => {
        this.daemonHealthy = false;
        this.lastDaemonError = String(err && err.message ? err.message : err);
        return { ok: false, error: this.lastDaemonError };
      });
      return this._initPromise;
    }

    // Enqueue one daemon engine.step per local tickStep (strict order, no coalescing).
    _enqueueDaemonStep(payload) {
      const run = () => this._ensureDaemonInit().then(() => {
        if (typeof window === "undefined" || !window.joefishDesktop || !window.joefishDesktop.engineStep) {
          return { ok: false, error: "engine IPC unavailable" };
        }
        return window.joefishDesktop.engineStep(payload);
      }).then((r) => {
        if (r && r.ok) {
          this.daemonHealthy = true;
          this.lastDaemonError = null;
          this.daemonEverSynced = true;
          this.lastDaemonShot = r.shot || null;
          this.lastDaemonCandidates = r.candidates || [];
          const localShot = this._pendingLocalShots.get(r.tick);
          if (localShot !== undefined) {
            this._pendingLocalShots.delete(r.tick);
            const daemonShot = r.shot ? { target_id: r.shot.target_id, weapon: r.shot.weapon } : null;
            if (JSON.stringify(localShot.shot) === JSON.stringify(daemonShot)) this._shadowAgree += 1;
            else this._shadowDisagree += 1;
          }
          if (Array.isArray(r.disabled)) this.disabled = new Set(r.disabled);
          // Apply authoritative posteriors when daemon has caught up to latest local tick
          // and no newer unflushed observations exist that could be clobbered.
          const noPendingObs = Object.keys(this.obsDeltaSinceDaemon).length === 0;
          if (r.tick === this.tick && noPendingObs && r.posteriors) {
            for (const k of Object.keys(r.posteriors)) {
              const p = this.posteriors.get(Number(k));
              const pd = r.posteriors[k];
              if (p && pd) {
                p.mu = pd.mu;
                p.sigma = pd.sigma;
                p.hitsCount = pd.hits;
              }
            }
            if (typeof r.armed === "boolean") this.armed = r.armed;
            if (Number.isFinite(r.coldRun)) this.coldRun = r.coldRun;
          }
        } else {
          this.daemonHealthy = false;
          this.lastDaemonError = (r && r.error) || "engine step failed";
        }
        return r;
      }).catch((err) => {
        this.daemonHealthy = false;
        this.lastDaemonError = String(err && err.message ? err.message : err);
        return { ok: false, error: this.lastDaemonError };
      });
      this._syncChain = this._syncChain.then(run, run);
      return this._syncChain;
    }

    tickStep(ctx = {}) {
      if (ctx.targets) this.lastTargets = ctx.targets;
      const chipIn = ctx.chips !== undefined ? ctx.chips : ctx.chipsDollars;
      const betIn = ctx.bet !== undefined ? ctx.bet : ctx.betDollars;
      if (chipIn !== undefined) this.lastChipsDollars = Number(chipIn);
      if (betIn !== undefined && Number(betIn) > 0) this.lastBetDollars = Number(betIn);
      if (ctx.weaponId) this.activeWeaponId = ctx.weaponId;
      if (ctx.minBankroll !== undefined) this.minBankroll = Number(ctx.minBankroll) || 0;
      if (ctx.hooked !== undefined) this.isHooked = !!ctx.hooked;
      if (ctx.profitTarget !== undefined) {
        const pt = ctx.profitTarget && Number(ctx.profitTarget) > 0 ? Number(ctx.profitTarget) : null;
        this.session.targetChipsDollars = pt;
      }
      const prevStart = this.session.startChipsDollars;
      if (ctx.startChipsDollars !== undefined) this.updateContext({ startChipsDollars: ctx.startChipsDollars });
      if (Math.abs(this.session.startChipsDollars - prevStart) > 1e-9) {
        // Session baseline changed (session/bankroll reset): full clean engine and daemon reset.
        this.resetEngine({ startChips: this.session.startChipsDollars, clearLogs: false }).catch(() => {});
        return {
          armed: true, coldRun: 0, tick: 0,
          betDollars: this.lastBetDollars,
          chipsChips: Math.max(0, Math.floor(this.lastChipsDollars * this._chipScale(this.lastBetDollars).chipsPerDollar)),
          betChips: 100, dollarsPerChip: this.lastBetDollars / 100,
          shot: null, topCandidate: null, candidates: [], events: [], bossInBand: false,
          sessionHalted: false, holdReason: "session_reset",
        };
      }

      this.tick += 1;
      if (++this._ticksSinceSave >= 50) {
        this._ticksSinceSave = 0;
        this._savePosteriors();
      }
      const effTargets = this.activeTankTargets();
      const res = this.stepCore({
        targets: effTargets,
        chipsDollars: this.lastChipsDollars,
        betDollars: this.lastBetDollars,
        commit: true,
      });
      this.lastStepResult = res;
      if (this._pendingLocalShots.size > 20) this._pendingLocalShots.delete(this._pendingLocalShots.keys().next().value);
      this._pendingLocalShots.set(this.tick, {
        shot: res.shot ? { target_id: res.shot.target_id, weapon: res.shot.weapon } : null,
      });

      // Flush exact per-tick deltas to daemon so Python engine.step sees identical inputs.
      const obsSnapshot = this.obsDeltaSinceDaemon;
      this.obsDeltaSinceDaemon = {};
      const flashSnapshot = this.newFlashesSinceDaemon;
      this.newFlashesSinceDaemon = [];
      const killsSnapshot = this.killsSinceDaemon;
      this.killsSinceDaemon = 0;

      const itemsNow = this.tankItemsFor(effTargets);
      const aliveFids = new Set(itemsNow.map((it) => it.fid));
      for (const fid of Array.from(this.posteriors.keys())) {
        if (!aliveFids.has(fid)) this.posteriors.delete(fid);
      }
      const tankPayload = itemsNow.map((it) => ({
        fid: it.fid,
        cls: it.cls,
        odds: it.odds,
        x: it.x,
        y: it.y,
      }));
      const cs = this._chipScale(this.lastBetDollars);
      const chipsChips = Math.max(0, Math.floor(this.lastChipsDollars * cs.chipsPerDollar));
      this.lastSyncAt = Date.now();
      this._enqueueDaemonStep({
        tick: this.tick,
        chips: chipsChips,
        bet: cs.betChips,
        tank: tankPayload,
        observedDmg: obsSnapshot,
        weapons: this._weaponsParam(),
        flashes: flashSnapshot,
        kills: killsSnapshot,
        bossInBand: res.bossInBand,
        sess: this._sessionChips(this.session, cs),
        seatCount: this.seatCount,
        commitCooldown: true,
      });
      return res;
    }

    ensureDaemon() {
      return this._ensureDaemonInit();
    }

    syncNow() {
      return this._syncChain.then(() => this._ensureDaemonInit()).then(() => {
        if (typeof window === "undefined" || !window.joefishDesktop || !window.joefishDesktop.engineStatus) {
          return { ok: false, error: "engine IPC unavailable" };
        }
        return window.joefishDesktop.engineStatus().then((st) => {
          this.daemonHealthy = !!(st && st.ok);
          if (!this.daemonHealthy) this.lastDaemonError = (st && st.error) || "engine ping failed";
          return st;
        });
      });
    }

    async prune(nMin = 50) {
      if (typeof window === "undefined" || !window.joefishDesktop || !window.joefishDesktop.enginePrune) {
        return { ok: false, error: "engine IPC unavailable" };
      }
      try {
        await this._ensureDaemonInit();
        const r = await window.joefishDesktop.enginePrune({ nMin: Math.max(1, Math.round(Number(nMin) || 50)) });
        if (r && r.ok && Array.isArray(r.disabled)) {
          this.disabled = new Set(r.disabled);
        }
        return r;
      } catch (err) {
        return { ok: false, error: String(err && err.message ? err.message : err) };
      }
    }

    resetEngine(opts = {}) {
      this._initPromise = null;
      this.posteriors.clear();
      this._lastShotTick.clear();
      this.idToFid.clear();
      this.nextFid = 1;
      this.weaponReady = {};
      this.obsDeltaSinceDaemon = {};
      this.newFlashesSinceDaemon = [];
      this.killsSinceDaemon = 0;
      this.killsThisInterval = 0;
      this._flashes = [];
      this._pendingFlashes = [];
      this._kills = [];
      this._ratios = [];
      this._held = {};
      this.armed = true;
      this.coldRun = 0;
      this.tick = 0;
      if (opts.startChips !== undefined) this.session.startChipsDollars = Number(opts.startChips);
      this.session.started = 0;
      if (typeof window !== "undefined" && window.joefishDesktop && window.joefishDesktop.engineReset) {
        this._initPromise = window.joefishDesktop.engineReset({
          theta: this.theta,
          coldTicks: this.coldTicks,
          rearm: this.rearm,
          clearLogs: !!opts.clearLogs,
          clearDisabled: !!opts.clearDisabled,
          session: this._sessionChips(this.session, this._chipScale(this.lastBetDollars)),
        }).then((r) => {
          if (r && r.ok) {
            this.daemonHealthy = true;
            this.disabled = new Set(r.disabled || []);
          } else {
            this.daemonHealthy = false;
            this.lastDaemonError = (r && r.error) || "reset failed";
          }
          return r;
        });
        return this._initPromise;
      }
      return Promise.resolve({ ok: false, error: "engine IPC unavailable" });
    }

    getStatus() {
      return {
        enabled: this.enabled,
        version: this.version,
        tick: this.tick,
        armed: this.armed,
        coldRun: this.coldRun,
        theta: this.theta,
        coldTicks: this.coldTicks,
        rearm: this.rearm,
        stopLossFrac: this.stopLossFrac,
        session: Object.assign({}, this.session),
        disabled: Array.from(this.disabled),
        events: this.activeEvents.map((e) => e.name),
        armedPosteriors: this.posteriors.size,
        daemonHealthy: this.daemonHealthy,
        daemonEverSynced: this.daemonEverSynced,
        lastDaemonError: this.lastDaemonError,
        weaponReady: Object.assign({}, this.weaponReady),
        shadowAgree: this._shadowAgree,
        shadowDisagree: this._shadowDisagree,
      };
    }
  }

  const instance = new Section3Bridge();
  root.JoeFishS3 = instance;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = {
      Section3Bridge,
      FishPosterior,
      instance,
      CLASSES,
      PRIORS,
      TTL,
      S3_WEAPONS,
      DMG_CUT,
      normalCdf,
      erf,
      roundHalfEven,
      volleyCost,
      evalChips,
      classifyTarget,
      liveHitPointsFor,
    };
  }

  // Resilience watchdog: if the Vite bundle fails to mount, surface a fallback
  // message instead of a permanently blank window.
  if (typeof document !== "undefined" && typeof setTimeout === "function") {
    setTimeout(() => {
      try {
        const rootEl = document.getElementById("root");
        if (rootEl && rootEl.childElementCount === 0) {
          rootEl.innerHTML =
            '<div style="font-family:sans-serif;color:#f1f5f9;background:#070b12;height:100vh;display:flex;align-items:center;justify-content:center;text-align:center;padding:24px"><div><h1 style="font-size:20px;margin:0 0 8px">JoeFi$h failed to start</h1><p style="color:#94a3b8;margin:0">The interface bundle did not load. Please restart JoeFish 2.0.</p></div></div>';
        }
      } catch {}
    }, 10000);
  }

  // Blank-capture detector: a hooked window that is minimized/occluded yields
  // healthy-looking but pure-black frames. Warn once per episode (visual only).
  if (typeof document !== "undefined" && typeof setInterval === "function") {
    const seen = new WeakMap();
    setInterval(() => {
      try {
        const videos = document.querySelectorAll("video");
        let toast = document.getElementById("jf-blank-toast");
        let anyBlack = false;
        videos.forEach((v) => {
          if (!v || v.readyState < 2 || !v.videoWidth) return;
          const c = document.createElement("canvas");
          c.width = 32;
          c.height = 18;
          const ctx = c.getContext("2d");
          if (!ctx) return;
          ctx.drawImage(v, 0, 0, 32, 18);
          let d;
          try {
            d = ctx.getImageData(0, 0, 32, 18).data;
          } catch {
            return;
          }
          let sum = 0;
          for (let i = 0; i < d.length; i += 4) sum += (d[i] + d[i + 1] + d[i + 2]) / 3;
          const mean = sum / (d.length / 4);
          const streak = mean < 2 ? (seen.get(v) || 0) + 1 : 0;
          seen.set(v, streak);
          if (streak >= 3) anyBlack = true;
        });
        if (anyBlack && !toast) {
          toast = document.createElement("div");
          toast.id = "jf-blank-toast";
          toast.style.cssText =
            "position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:99999;background:#7f1d1d;color:#fff;font:600 13px system-ui,sans-serif;padding:10px 14px;border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.5);max-width:90vw;text-align:center";
          toast.textContent =
            "Hooked window appears blank — bring the game window to the front (not minimized), then re-hook if it stays black.";
          document.body.appendChild(toast);
          setTimeout(() => {
            try {
              toast.remove();
            } catch {}
          }, 9000);
        }
      } catch {}
    }, 2000);
  }
})(typeof window !== "undefined" ? window : globalThis);

/* ---- JF_FIELD_PANEL: field-state overlay + validateFields flag (appended) ---- */
(function () {
  'use strict';
  var root = typeof window !== 'undefined' ? window : null;
  if (!root || root.__jfFieldPanel) return;
  root.__jfFieldPanel = true;

  var HOLD_MS = 8000;
  var panel = null, holdTimer = 0;
  var state = { buckets: [], tuning: {}, sigma: null, valid: null, veto: null, enforced: false };

  function flag(key) {
    try { return root.localStorage.getItem(key) === '1'; } catch (e) { return false; }
  }
  function setFlag(key, on) {
    try { on ? root.localStorage.setItem(key, '1') : root.localStorage.removeItem(key); } catch (e) {}
  }
  function vetoFlag() { return flag('jf-veto-fields'); }

  function ensure() {
    if (panel && panel.isConnected) return panel;
    if (!document.body) return null;
    panel = document.createElement('div');
    panel.id = 'jf-field-panel';
    panel.style.cssText = [
      'position:fixed', 'left:12px', 'bottom:12px', 'z-index:2147483000',
      'font:11px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace',
      'color:#cfe8d8', 'background:rgba(8,14,12,.9)', 'border:1px solid #2a4a3c',
      'border-radius:6px', 'padding:8px 10px', 'min-width:240px', 'max-width:340px',
      'white-space:pre-wrap', 'pointer-events:auto', 'box-shadow:0 6px 24px rgba(0,0,0,.5)'
    ].join(';');
    document.body.appendChild(panel);
    return panel;
  }

  function pct(v) { return (v * 100).toFixed(1) + '%'; }

  function render() {
    var el = ensure();
    if (!el) return;
    var lines = ['FIELD STATE  ctrl+shift+F hides', ''];
    if (state.valid) {
      lines.push(state.valid.ok ? 'validation: pass' : 'validation: REFUSED - ' + state.valid.reason);
      lines.push('');
    }
    lines.push('validation flag: ' + (flag('jf-validate-fields') ? 'on  (ctrl+shift+V)' : 'off (ctrl+shift+V)'));
    if (state.veto != null) {
      var pctV = (state.veto * 100).toFixed(0) + '%';
      lines.push('field veto: ' + pctV + (state.enforced ? ' (enforced)' : ' (advisory)')
        + '  ctrl+shift+E ' + (state.enforced ? 'off' : 'on'));
    }
    lines.push('');
    if (state.buckets.length) {
      lines.push('top buckets (roi / n)');
      state.buckets.forEach(function (b) {
        lines.push('  ' + b.key + '  ' + pct(b.roi) + '  n=' + b.n + (b.known ? '' : ' (thin)'));
      });
    } else {
      lines.push('no buckets recorded yet');
    }
    lines.push('');
    var ks = Object.keys(state.tuning || {});
    lines.push(ks.length ? 'knobs: ' + ks.map(function (k) {
      return k + '=' + (typeof state.tuning[k] === 'number' ? state.tuning[k].toFixed(3) : state.tuning[k]);
    }).join(' ') : 'knobs: (engine not reset)');
    if (state.sigma != null) lines.push('sigma: ' + state.sigma);
    el.textContent = lines.join('\n');
  }

  function show(ms) {
    render();
    var el = ensure();
    if (!el) return;
    el.style.display = 'block';
    clearTimeout(holdTimer);
    if (ms) holdTimer = setTimeout(function () {
      if (!flag('jf-field-panel')) el.style.display = 'none';
    }, ms);
  }

  function hide() {
    if (panel) panel.style.display = 'none';
  }

  function onResponse(r) {
    if (!r || typeof r !== 'object') return;
    if (r.fieldState) {
      state.buckets = Array.isArray(r.fieldState.memory) ? r.fieldState.memory : [];
      state.tuning = r.fieldState.tuning || {};
      state.sigma = r.fieldState.sigma == null ? null : r.fieldState.sigma;
      state.veto = typeof r.fieldState.vetoRate === 'number' ? r.fieldState.vetoRate : null;
      state.enforced = !!r.fieldState.vetoEnforced;
    }
    if (r.fieldValid) state.valid = r.fieldValid;
    if (flag('jf-field-panel')) show(0);
    else if (r.fieldValid && r.fieldValid.ok === false) show(HOLD_MS);
    else if (r.fieldState) render();
  }

  function wrap() {
    var b = root.JoeFishS3;
    if (!b || b.__jfWrapped) return !!b;
    var proto = Object.getPrototypeOf(b);
    var orig = proto && proto._enqueueDaemonStep;
    if (typeof orig !== 'function') return false;
    proto._enqueueDaemonStep = function (msg) {
      try {
        if (msg && typeof msg === 'object' && !('validateFields' in msg)) {
          msg.validateFields = flag('jf-validate-fields');
        }
        if (msg && typeof msg === 'object' && !('vetoFields' in msg)) {
          msg.vetoFields = vetoFlag();
        }
      } catch (e) {}
      var out = orig.apply(this, arguments);
      if (out && typeof out.then === 'function') {
        return out.then(function (r) { try { onResponse(r); } catch (e) {} return r; });
      }
      return out;
    };
    b.__jfWrapped = true;
    return true;
  }

  if (typeof root.addEventListener === 'function') root.addEventListener('keydown', function (e) {
    if (!e.ctrlKey || !e.shiftKey) return;
    var k = (e.key || '').toLowerCase();
    if (k === 'f') {
      var on = !flag('jf-field-panel');
      setFlag('jf-field-panel', on);
      on ? show(0) : hide();
      e.preventDefault();
    } else if (k === 'v') {
      var von = !flag('jf-validate-fields');
      setFlag('jf-validate-fields', von);
      if (flag('jf-field-panel')) render();
      e.preventDefault();
    } else if (k === 'e') {
      var eon = !flag('jf-veto-fields');
      setFlag('jf-veto-fields', eon);
      if (flag('jf-field-panel')) render();
      e.preventDefault();
    }
  });

  root.JoeFishS3 && (root.JoeFishS3.showFieldPanel = function (on) {
    setFlag('jf-field-panel', on !== false);
    on === false ? hide() : show(0);
  });

  var tries = 0;
  (function boot() {
    if (wrap() || ++tries > 40) return;
    setTimeout(boot, 250);
  })();

  if (flag('jf-field-panel')) show(0);
})();

