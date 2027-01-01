from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import queue
import threading
from collections import deque
from logging.handlers import RotatingFileHandler
import sys
import tempfile
import traceback
from collections import defaultdict

# Ensure local packages resolve both from source and from PyInstaller _MEIPASS.
_HERE = os.path.dirname(os.path.abspath(__file__))
if not getattr(sys, "frozen", False) and _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from engine.rules_engine import CLASSES, DMG_CUT, PRIORS, Fish, Flash, RulesEngine, Session, Weapon
from engine.prune import _write_atomic
from engine.profiles import load as load_profile
from engine.verdict_gate import load as load_verdict
from engine.fieldmem import FieldMemory, state_key
from engine.selflearn import SelfTuner
from engine.fieldvalid import FieldValidator
from agent.detector_sim import SimDetector
from agent.tick import WEAPON_SPECS, boss_in_band, make_weapons, run as tick_run

DAEMON_VERSION = "2.0.007.89"
TUNE_MIN_SHOTS = 8   # below this a tune window is too thin to score
VETO_FLOOR = 0.85    # mirrors the bot's FIELD_VETO


class _SimCancelled(Exception):
    """Raised when a cancel-sim request aborts a long sim/selftest run."""


def default_state_dir():
    env = os.environ.get("JOEFISH_ENGINE_STATE_DIR")
    if env:
        return os.path.abspath(env)
    return os.path.abspath(os.path.join(os.getcwd(), "engine-state"))


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def _acquire_state_lock(state_dir):
    """Best-effort single-daemon lock via engine.lock (stale PIDs are replaced)."""
    try:
        os.makedirs(state_dir, exist_ok=True)
        lock_path = os.path.join(state_dir, "engine.lock")
        try:
            with open(lock_path, encoding="utf-8") as fh:
                existing = fh.read().strip()
            if existing and int(existing) != os.getpid() and _pid_alive(int(existing)):
                logging.getLogger(__name__).warning(
                    "engine state dir already in use by pid %s: %s", existing, state_dir
                )
                return False
        except (OSError, ValueError):
            pass
        with open(lock_path, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
        return True
    except Exception:
        return True  # never block startup on lock bookkeeping


def _setup_file_logging():
    try:
        log_dir = os.path.join(default_state_dir(), "logs")
        os.makedirs(log_dir, exist_ok=True)
        handler = RotatingFileHandler(
            os.path.join(log_dir, "engine-daemon.log"),
            maxBytes=2_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
            root.addHandler(handler)
    except Exception:
        pass


def _num(v, default):
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _int(v, default):
    try:
        if v is None:
            return default
        return int(round(float(v)))
    except (TypeError, ValueError):
        return default


def shot_to_dict(s):
    if s is None:
        return None
    return {
        "target_id": s.target_id,
        "targetId": s.target_id,
        "weapon": s.weapon,
        "bet": s.bet,
        "ev": s.ev,
        "ratio": s.ratio,
        "p_kill": s.p_kill,
        "pKill": s.p_kill,
        "cooldown": s.cooldown,
        "mult": s.mult,
        "cost": s.cost,
        "targets": s.targets,
    }


def event_to_dict(e):
    return {
        "name": e.name,
        "strength": e.strength,
        "redirect": e.redirect,
        "ttl": e.ttl,
        "hard": bool(e.hard),
    }


def session_from_dict(d, fallback=None):
    base = fallback or Session(start_chips=200, target_chips=10**15, max_ticks=4000, stop_loss_frac=0.60, started=0)
    if not isinstance(d, dict):
        return base
    tc_raw = d.get("targetChips", d.get("target_chips", base.target_chips))
    tc = 10**15 if tc_raw is None or _int(tc_raw, 0) <= 0 else _int(tc_raw, base.target_chips)
    return Session(
        start_chips=_int(d.get("startChips", d.get("start_chips", base.start_chips)), base.start_chips),
        target_chips=tc,
        max_ticks=_int(d.get("maxTicks", d.get("max_ticks", base.max_ticks)), base.max_ticks),
        stop_loss_frac=float(_num(d.get("stopLossFrac", d.get("stop_loss_frac", base.stop_loss_frac)), base.stop_loss_frac)),
        started=_int(d.get("started", base.started), base.started),
    )


def session_stop_reason(sess, tick, chips):
    if chips < 1:
        return "chips<1"
    if tick - sess.started > sess.max_ticks:
        return "max_ticks"
    if chips >= sess.target_chips:
        return "target_chips"
    if chips <= sess.start_chips * (1 - sess.stop_loss_frac):
        return "stop_loss"
    return None


def run_selftest_checks(cancel_check=None):
    """Full selftest: CLI-equivalent sims plus Section 3 invariants, prune and verdict gates."""
    results = {}
    r = tick_run(SimDetector(seed=7), "PROBE", ticks=800, dry_run=True, cancel_check=cancel_check)
    if r.get("cancelled"):
        raise _SimCancelled()
    assert r["shots"] > 0, "engine never fired"
    live = tick_run(SimDetector(seed=11), "NUMERIC", ticks=600, dry_run=False, cancel_check=cancel_check)
    if live.get("cancelled"):
        raise _SimCancelled()
    assert live["end"] >= 0, "negative bankroll"
    results["sim_dry"] = r
    results["sim_live"] = live

    # Section 3: HP prior formula and DMG_CUT
    assert abs(DMG_CUT - 0.75) < 1e-12
    for cls, ((lo, hi), rtp) in CLASSES.items():
        mu0, _ = PRIORS[cls]
        assert abs(mu0 - (lo + hi) / 2 * DMG_CUT / rtp) < 1e-12

    eng = RulesEngine(log_path=os.path.join(tempfile.gettempdir(), "jf_unused_a.jsonl"),
                      disabled_path=os.path.join(tempfile.gettempdir(), "jf_unused_b.json"))
    f = Fish(1, "mid", 5.0, 100, 100)

    # Bet neutrality of ev / cost ratio (fixed commit horizon)
    f.mu, f.sigma = 2.0, 0.25
    ratios = [eng._eval(f, b, chips=100_000, w=None)[:2] for b in (1, 2, 5)]
    rs = [e / c for e, c in ratios]
    assert abs(rs[0] - rs[1]) < 1e-9 and abs(rs[0] - rs[2]) < 1e-9, "bet neutrality violated"

    # Step keeps shot.bet at base bet and cost at volley cost
    with tempfile.TemporaryDirectory() as td0:
        eng_b = RulesEngine(theta=0.15, log_path=os.path.join(td0, "l.jsonl"), disabled_path=os.path.join(td0, "d.json"))
        fb = Fish(1, "big", 15.0, 500, 300)
        fb.mu, fb.sigma = 5.5, 0.05
        fillers = []
        for i in range(5):
            fl = Fish(100 + i, "min", 1.2, x=50 + i * 100, y=30)
            fl.mu, fl.sigma = 5.0, 0.3
            fillers.append(fl)
        sh = eng_b.step(
            tick=0, tank=[fb] + fillers, weapons=[Weapon("fullcatch", 200, 8.0, 1)],
            chips=1000, bet=4, sess=Session(1000, 10000, 4000), flashes=[], kills=5,
        )
        assert sh is not None and sh.target_id == 1 and sh.weapon == "fullcatch"
        assert sh.bet == 4 and sh.cost == 32

    # Base-bet payout on kill (never multiplied by weapon mult)
    det = SimDetector(chips=10000, seats=1, seed=3)
    det.tank = [Fish(99, "min", 2.0, 100, 100, hp=DMG_CUT)]
    chips0 = det.chips()
    shot = type("S", (), {"fid": 99, "target_id": 99, "bet": 10, "mult": 8.0, "cost": 80, "targets": 1, "weapon": "fullcatch"})()
    det.fire(shot)
    # cost 80 deducted, payout = 10 * 2.0 = 20 on base bet only (not 160)
    assert det.chips() == chips0 - 80 + 20, f"base-bet payout violated: {det.chips()} vs {chips0 - 80 + 20}"

    # Session stop-loss gate (60% drawdown -> stops at <= 40% of start chips)
    eng2 = RulesEngine(log_path=os.path.join(tempfile.gettempdir(), "jf_unused_c.jsonl"),
                       disabled_path=os.path.join(tempfile.gettempdir(), "jf_unused_d.json"))
    sess = Session(start_chips=200, target_chips=10000, max_ticks=4000, stop_loss_frac=0.60, started=0)
    s80 = eng2.step(tick=1, tank=[Fish(2, "min", 2.0)], weapons=[], chips=80, bet=2, sess=sess)
    assert s80 is None, "stop-loss must hold at 80 chips from 200"

    # Atomic prune disabling negative-mean pattern + daemon reload semantics
    with tempfile.TemporaryDirectory() as td:
        logp = os.path.join(td, "pattern-log.jsonl")
        outp = os.path.join(td, "pattern-log-out.jsonl")
        dis = os.path.join(td, "disabled.json")
        with open(logp, "w", encoding="utf-8") as fh:
            for _ in range(3):
                fh.write(json.dumps({"t": 1, "name": "badpat:1", "s": 1.0, "chips": 100}) + "\n")
        with open(outp, "w", encoding="utf-8") as fh:
            for d in (-5, -3, -4):
                fh.write(json.dumps({"name": "badpat:2", "chips": 90, "delta": d, "dt": 40}) + "\n")
        rep, disabled = prune_files(logp, outp, dis, 2)
        assert disabled == ["badpat"], f"prune disabled mismatch: {disabled}"
        assert os.path.exists(dis) and not os.path.exists(dis + ".tmp")
        eng3 = RulesEngine(log_path=logp, disabled_path=dis)
        assert "badpat" in eng3.disabled

        # Verdict gate fail-closed: missing file and confidence < 0.67 without force
        missing_ok = False
        try:
            load_verdict(os.path.join(td, "absent-report.json"), force=False)
        except SystemExit:
            missing_ok = True
        assert missing_ok, "verdict gate failed open on missing report"

        lowp = os.path.join(td, "low-report.json")
        with open(lowp, "w", encoding="utf-8") as fh:
            json.dump({"verdict": "NUMERIC", "confidence": 0.50}, fh)
        low_ok = False
        try:
            load_verdict(lowp, force=False)
        except SystemExit:
            low_ok = True
        assert low_ok, "verdict gate failed open on confidence < 0.67"
        v, _ = load_verdict(lowp, force=True)
        assert v == "NUMERIC"

    return results


def prune_files(log_path, out_path, disabled_path, n_min):
    counts, vals = defaultdict(int), defaultdict(list)
    with open(log_path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                name = json.loads(line)["name"]
                counts[name.split(":")[0]] += 1
    if os.path.exists(out_path):
        with open(out_path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    o = json.loads(line)
                    vals[o["name"].split(":")[0]].append(o.get("delta", o.get("chips", 0)))
    report, disabled = [], []
    for name, n in counts.items():
        v = vals.get(name, [])
        if len(v) < n_min:
            continue
        m = sum(v) / len(v)
        report.append({"name": name, "n": len(v), "mean": round(m, 1)})
        if m < 0:
            disabled.append(name)
    _write_atomic(disabled_path, {"disabled": disabled, "report": report})
    return report, disabled


class EngineDaemon:
    def __init__(self):
        self.state_dir = default_state_dir()
        self.engine = None
        self.sess = None
        self.fish = {}
        self.weapons = []
        self.req_id = 0
        self._poll_cancel = None
        self.fieldmem = FieldMemory(os.path.join(self.state_dir, "fields.json"))
        self.tuner = None
        self.field_validator = FieldValidator()
        self._pending_attr = None
        self._tune_tick = 0
        self._tune_every = 40
        self._tune_shots = 0
        self._tune_profit = 0.0
        self._tune_chips = 0
        self._veto_hist = deque(maxlen=200)
        self._veto_enforce = False

    @property
    def log_path(self):
        return os.path.join(self.state_dir, "pattern-log.jsonl")

    @property
    def disabled_path(self):
        return os.path.join(self.state_dir, "disabled.json")

    def _build_engine(self, params):
        p = params or {}
        return RulesEngine(
            theta=float(_num(p.get("theta"), 0.15)),
            cold_ticks=_int(p.get("coldTicks", p.get("cold_ticks")), 25),
            rearm=float(_num(p.get("rearm"), 1.6)),
            sigma_d=float(_num(p.get("sigmaD", p.get("sigma_d")), 0.18)),
            commit_horizon=_int(p.get("commitHorizon", p.get("commit_horizon")), 6),
            refire_ticks=_int(p.get("refireTicks", p.get("refire_ticks")), None),
            shadow_discount=float(_num(p.get("shadowDiscount", p.get("shadow_discount")), 0.55)),
            cost_cap_frac=float(_num(p.get("costCapFrac", p.get("cost_cap_frac")), 0.05)),
            converge_bonus=float(_num(p.get("convergeBonus", p.get("converge_bonus")), 0.25)),
            converge_penalty=float(_num(p.get("convergePenalty", p.get("converge_penalty")), 0.30)),
            fresh_pk=float(_num(p.get("freshPk", p.get("fresh_pk")), 0.35)),
            log_path=self.log_path,
            disabled_path=self.disabled_path,
        )

    def _tuner_current(self):
        e = self.engine
        if e is None:
            return {}
        return {
            "theta": e.theta,
            "cold_ticks": e.cold_ticks,
            "rearm": e.rearm,
            "fresh_pk": e.fresh_pk,
            "cost_cap_frac": e.cost_cap_frac,
        }

    def _apply_tuning(self, knobs):
        e = self.engine
        if e is None:
            return
        e.theta = knobs["theta"]
        e.cold_ticks = knobs["cold_ticks"]
        e.rearm = knobs["rearm"]
        e.fresh_pk = knobs["fresh_pk"]
        e.cost_cap_frac = knobs["cost_cap_frac"]

    def _state_key(self, tank, msg):
        bosses = sum(1 for f in tank if f.cls in ("toad", "dragon"))
        armed = bool(self.engine and self.engine._armed)
        return state_key(
            seats=_int(msg.get("seatCount"), 6),
            density=len(tank),
            bosses=bosses,
            regime="armed" if armed else "cold",
        )

    def _attribute(self, chips, tick):
        pa = self._pending_attr
        if not pa:
            return
        key, cost, before, t0 = pa
        if tick <= t0:
            # A stalled tick is not a new attribution: keep the shot pending
            # rather than dropping it, but age it out after 30 stalled calls.
            # (Comparing tick values cannot age a true stall - tick repeats.)
            self._pending_stall = getattr(self, "_pending_stall", 0) + 1
            if self._pending_stall > 30:
                self._pending_attr = None
                self._pending_stall = 0
            return
        self._pending_attr = None
        self._pending_stall = 0
        delta = float(chips - before)
        self.fieldmem.note(key, cost, max(0.0, delta + cost))
        self._tune_shots += 1
        self._tune_profit += delta

    def _maybe_tune(self, chips, tick):
        if self.tuner is None or self.engine is None:
            return
        if tick - self._tune_tick < self._tune_every:
            return
        # A zero-shot window scores a confident 0.0 and can revert a good
        # candidate. Keep accumulating and re-check next tick instead.
        if self._tune_shots < TUNE_MIN_SHOTS:
            return
        self._tune_tick = tick
        score = self._tune_profit / self._tune_shots
        self._tune_profit, self._tune_shots = 0.0, 0
        applied = self.tuner.observe(score)
        if applied:
            self._apply_tuning(applied)
        elif self.tuner.candidate is None:
            self.tuner.propose()

    def _field_state(self):
        return {
            "memory": self.fieldmem.summary(),
            "tuning": dict(self.tuner.current) if self.tuner else {},
            "sigma": round(self.tuner.sigma, 3) if self.tuner else None,
            "veto": int(sum(self._veto_hist)),
            "vetoRate": round(sum(self._veto_hist) / len(self._veto_hist), 3) if self._veto_hist else 0.0,
            "vetoEnforced": bool(self._veto_enforce),
        }

    def cmd_reset(self, msg):
        sd = msg.get("stateDir")
        if sd:
            self.state_dir = os.path.abspath(str(sd))
            os.makedirs(self.state_dir, exist_ok=True)
            _acquire_state_lock(self.state_dir)
            os.environ["JOEFISH_ENGINE_STATE_DIR"] = self.state_dir
        if msg.get("clearLogs"):
            for p in (self.log_path, self.log_path.replace(".jsonl", "-out.jsonl")):
                if os.path.exists(p):
                    os.remove(p)
        if msg.get("clearDisabled") and os.path.exists(self.disabled_path):
            os.remove(self.disabled_path)

        self.engine = self._build_engine(msg.get("params") or msg)
        self.sess = session_from_dict(msg.get("session") or msg.get("sess"), self.sess)
        self.fish = {}
        self.weapons = []
        # Field tuning is opt-in (selfTune in the reset msg/params): left on by
        # default it would mutate engine thresholds mid-stream and break the
        # JS-mirror parity the daemon is verified against. Memory recording
        # (_attribute) is always on; it never feeds back into decisions.
        self.fieldmem = FieldMemory(os.path.join(self.state_dir, "fields.json"))
        _params = msg.get("params") or {}
        self.tuner = (
            SelfTuner(
                self._tuner_current(), path=os.path.join(self.state_dir, "tuning.json")
            )
            if (msg.get("selfTune") or _params.get("selfTune"))
            else None
        )
        self._pending_attr = None
        self._tune_tick = 0
        self._tune_shots = 0
        self._tune_profit = 0.0
        return {
            "ok": True,
            "version": DAEMON_VERSION,
            "stateDir": self.state_dir,
            "armed": self.engine._armed,
            "coldRun": self.engine._cold_run,
            "disabled": sorted(self.engine.disabled),
        }

    def _ensure(self, msg):
        os.makedirs(self.state_dir, exist_ok=True)
        if self.engine is None:
            self.cmd_reset(msg)

    def _sync_tank(self, tank_in, obs):
        tank = []
        seen = set()
        for it in tank_in:
            if not isinstance(it, dict) or "fid" not in it:
                continue
            fid = _int(it.get("fid"), None)
            if fid is None or fid in seen:
                continue
            cls = it.get("cls") if it.get("cls") in CLASSES else "min"
            odds = float(_num(it.get("odds"), 1.0))
            x = _int(it.get("x", 0), 0)
            y = _int(it.get("y", 0), 0)
            seen.add(fid)
            f = self.fish.get(fid)
            if f is None or f.cls != cls or abs(f.odds - odds) > 1e-9:
                f = Fish(fid, cls, odds, x, y)
            else:
                f.x, f.y = x, y
            if "mu" in it and it["mu"] is not None:
                f.mu = float(it["mu"])
            if "sigma" in it and it["sigma"] is not None:
                f.sigma = float(it["sigma"])
            self.fish[fid] = f
            tank.append(f)
        # Drop posteriors for fish no longer on the table so id reuse cannot leak state.
        for k in list(self.fish.keys()):
            if k not in seen:
                del self.fish[k]
        if isinstance(obs, dict):
            for ks, d in obs.items():
                try:
                    fid = int(ks)
                except (TypeError, ValueError):
                    continue
                f = self.fish.get(fid)
                if f is None:
                    continue
                vals = d if isinstance(d, list) else [d]
                for dv in vals:
                    dmg = _num(dv, 0.0)
                    if dmg > 0:
                        f.observe(dmg, self._cur_tick, self.engine.sigma_d)
        return tank

    def _parse_weapons(self, msg):
        wl = msg.get("weapons")
        if isinstance(wl, list):
            out = []
            for w in wl:
                if not isinstance(w, dict) or not w.get("name"):
                    continue
                cnt = w.get("count")
                out.append(Weapon(
                    name=str(w["name"]),
                    cooldown=_int(w.get("cooldown"), 0),
                    mult=float(_num(w.get("mult"), 1.0)),
                    count=None if cnt is None else _int(cnt, 1),
                    ready_at=_int(w.get("readyAt", w.get("ready_at")), 0),
                ))
            return out
        if self.weapons:
            return self.weapons
        return make_weapons()

    @staticmethod
    def _parse_flashes(fl):
        out = []
        for f in fl or []:
            if not isinstance(f, dict):
                continue
            out.append(Flash(_int(f.get("tick"), 0), _int(f.get("seat"), 0), _int(f.get("x"), 0), _int(f.get("y"), 0)))
        return out

    def cmd_step(self, msg):
        self._ensure(msg)
        tick = _int(msg.get("tick"), 0)
        self._cur_tick = tick
        chips = _int(msg.get("chips"), 0)
        bet_raw = _num(msg.get("bet"), 1.0)
        bet = int(bet_raw) if float(bet_raw).is_integer() else bet_raw
        sess = session_from_dict(msg.get("sess") or msg.get("session"), self.sess)
        self.sess = sess
        self._attribute(chips, tick)
        self._maybe_tune(chips, tick)
        fv = None
        if msg.get("validateFields", False):
            fv = self.field_validator.check(msg)
            if not fv["ok"]:
                return {
                    "ok": True,
                    "tick": tick,
                    "shot": None,
                    "candidates": [],
                    "standardByTarget": {},
                    "armed": bool(self.engine._armed),
                    "coldRun": int(self.engine._cold_run),
                    "disabled": sorted(self.engine.disabled),
                    "events": [],
                    "posteriors": {},
                    "bossInBand": False,
                    "sessionHalted": False,
                    "sessionReason": "field_invalid",
                    "fieldValid": fv,
                    "fieldState": self._field_state(),
                }

        tank = self._sync_tank(msg.get("tank") or [], msg.get("observedDmg"))
        if "vetoFields" in msg:
            # Live-flippable, so the panel can enable enforcement without a reset
            # (and without breaking JS-mirror parity for users who never do).
            self._veto_enforce = bool(msg.get("vetoFields"))
        _vkey = self._state_key(tank, msg)
        _vm = self.fieldmem.mult(_vkey)
        vetoed = _vm < VETO_FLOOR
        self._veto_hist.append(1 if vetoed else 0)
        weapons = self._parse_weapons(msg)
        self.weapons = weapons
        flashes = self._parse_flashes(msg.get("flashes"))
        kills = _int(msg.get("kills"), 0)
        bib = bool(msg["bossInBand"]) if "bossInBand" in msg else boss_in_band(tank, self.engine)

        emitted = []
        shot = self.engine.step(
            tick=tick,
            tank=tank,
            weapons=weapons,
            chips=chips,
            bet=bet,
            sess=sess,
            flashes=flashes,
            kills=kills,
            boss_in_band=bib,
            events_out=emitted,
            seat_count=_int(msg.get("seatCount"), 6),
        )

        if vetoed and self._veto_enforce and shot is not None:
            shot = None

        if shot is not None:
            self._pending_attr = (
                self._state_key(tank, msg),
                max(1, int(shot.cost)),
                chips,
                tick,
            )
            self._pending_stall = 0

        # Settle matured pattern outcomes to pattern-log-out.jsonl (same as agent.tick.run).
        self.engine.settle(tick, chips)

        if shot is not None and shot.weapon and msg.get("commitCooldown", False):
            for w in self.weapons:
                if w.name == shot.weapon:
                    w.ready_at = tick + w.cooldown

        # Read-only candidate table for UI inspection (uses exact _eval, no side effects).
        candidates = []
        standard_by_target = {}
        stop_reason = session_stop_reason(sess, tick, chips)
        if stop_reason is None and tank:
            excl = {int(e.name.split(":")[1]) for e in emitted if e.name.startswith("overkill:")}
            cand = [f for f in tank if f.fid not in excl] or list(tank)
            for f in tank:
                e0, c0, p0 = self.engine._eval(f, bet, chips, None)
                standard_by_target[str(f.fid)] = {
                    "ev": e0,
                    "cost": c0,
                    "pKill": p0,
                    "ratio": e0 / c0,
                }
            best_std = 0.0
            for f in cand:
                e, c, p = self.engine._eval(f, bet, chips, None)
                r = e / c
                best_std = max(best_std, r)
                candidates.append({
                    "target_id": f.fid, "weapon": None, "bet": bet, "ev": e,
                    "cost": c, "volleyCost": self.engine._volley_cost(bet, None, 1),
                    "ratio": r, "pKill": p, "mult": 1.0, "targets": 1, "cooldown": 0,
                })
            for w in [x for x in weapons if x.ready_at <= tick]:
                shadow = self.engine._shadow(w, tick, bet, best_std)
                n_t = min(w.count, len(cand)) if w.count else 1
                volley = self.engine._volley_cost(bet, w, n_t)
                if volley > chips:
                    continue
                for f in cand:
                    e, c, p = self.engine._eval(f, bet, chips, w, n_t)
                    if e > shadow:
                        candidates.append({
                            "target_id": f.fid, "weapon": w.name, "bet": bet, "ev": e,
                            "cost": c, "volleyCost": volley, "ratio": e / c, "pKill": p,
                            "mult": w.mult, "targets": n_t, "cooldown": w.cooldown,
                        })
            for e in [x for x in emitted if x.name.startswith("converge:")]:
                fid = int(e.name.split(":")[1])
                for s in candidates:
                    if s["target_id"] == fid:
                        s["ratio"] *= (1 + self.engine.converge_bonus) if s["pKill"] >= self.engine.fresh_pk else (1 - self.engine.converge_penalty)
            candidates.sort(key=lambda s: (s["ratio"], s["pKill"]), reverse=True)

        return {
            "ok": True,
            "tick": tick,
            "shot": shot_to_dict(shot),
            "candidates": candidates,
            "standardByTarget": standard_by_target,
            "armed": bool(self.engine._armed),
            "coldRun": int(self.engine._cold_run),
            "disabled": sorted(self.engine.disabled),
            "events": [event_to_dict(e) for e in emitted],
            "posteriors": {
                str(fid): {"mu": f.mu, "sigma": f.sigma, "hits": len(f.hits)}
                for fid, f in self.fish.items()
            },
            "bossInBand": bib,
            "sessionHalted": stop_reason is not None,
            "sessionReason": stop_reason,
            "fieldValid": fv,
            "fieldState": self._field_state(),
            "vetoed": vetoed,
        }

    def cmd_eval(self, msg):
        """Pure _eval evaluation for parity & bet-neutrality verification (no engine side effects)."""
        self._ensure(msg)
        tmp_eng = self._build_engine(msg.get("params"))
        tmp_eng.log_path = os.path.join(self.state_dir, "pattern-log.jsonl")
        chips = _int(msg.get("chips"), 200)
        bet = _num(msg.get("bet"), 1.0)
        if float(bet).is_integer():
            bet = int(bet)
        out = {}
        for it in msg.get("tank") or []:
            fid = _int(it.get("fid"), 0)
            cls = it.get("cls") if it.get("cls") in CLASSES else "min"
            odds = float(_num(it.get("odds"), 1.0))
            f = Fish(fid, cls, odds, _int(it.get("x", 0), 0), _int(it.get("y", 0), 0))
            for h in it.get("history") or []:
                f.observe(_num(h, 0.0), 0, tmp_eng.sigma_d)
            if "mu" in it and it["mu"] is not None:
                f.mu = float(it["mu"])
            if "sigma" in it and it["sigma"] is not None:
                f.sigma = float(it["sigma"])
            w_in = it.get("weapon")
            w = None
            if w_in:
                cnt = w_in.get("count")
                w = Weapon(str(w_in.get("name", "w")), 0, float(_num(w_in.get("mult"), 1.0)), None if cnt is None else _int(cnt, 1))
            n_t = it.get("nT")
            n_t_eff = (w.count if w and w.count else 1) if n_t is None else _int(n_t, 1)
            e, c, p = tmp_eng._eval(f, bet, chips, w, None if n_t is None else n_t_eff)
            out[str(fid)] = {
                "ev": e, "cost": c, "pKill": p, "ratio": e / c,
                "mu": f.mu, "sigma": f.sigma,
                "volleyCost": tmp_eng._volley_cost(bet, w, n_t_eff),
            }
        return {"ok": True, "results": out}

    def cmd_prune(self, msg):
        self._ensure(msg)
        n_min = _int(msg.get("nMin"), 50)
        logp = msg.get("logPath") or self.log_path
        outp = msg.get("outPath") or logp.replace(".jsonl", "-out.jsonl")
        disp = msg.get("disabledPath") or self.disabled_path
        if not os.path.exists(logp):
            return {"ok": False, "error": "no pattern log %s - run a session first" % logp}
        report, disabled = prune_files(logp, outp, disp, n_min)
        self.engine.disabled = set(disabled)
        return {"ok": True, "disabled": sorted(disabled), "report": report, "disabledPath": disp}

    def cmd_verdict(self, msg):
        report_path = msg.get("reportPath") or os.path.join(os.getcwd(), "platform-report.json")
        v, r = load_verdict(str(report_path), force=bool(msg.get("force", False)))
        return {"ok": True, "verdict": v, "report": r, "profile": load_profile(v)}

    def cmd_sim(self, msg):
        report_path = msg.get("reportPath") or os.path.join(os.getcwd(), "platform-report.json")
        force = bool(msg.get("force", False))
        # Fail-closed verdict gate BEFORE running any simulation.
        verdict, _ = load_verdict(str(report_path), force=force)
        ticks = _int(msg.get("ticks"), 4000)
        dry_run = bool(msg.get("dryRun", False))
        target = _int(msg.get("target"), 10000)
        seed = _int(msg.get("seed"), 7)
        chips0 = _int(msg.get("chips"), 200)
        seats = _int(msg.get("seats"), 6)
        sim_dir = os.path.join(self.state_dir, "sim-run")
        os.makedirs(sim_dir, exist_ok=True)
        prev_cwd = os.getcwd()
        buf = io.StringIO()
        try:
            os.chdir(sim_dir)
            with contextlib.redirect_stdout(buf):
                res = tick_run(
                    SimDetector(chips=chips0, seats=seats, seed=seed),
                    verdict,
                    ticks=ticks,
                    dry_run=dry_run,
                    target=target,
                    cancel_check=getattr(self, "_poll_cancel", None),
                )
        finally:
            os.chdir(prev_cwd)
        if res.get("cancelled"):
            return {"ok": False, "error": "SIM_CANCELLED", "verdict": verdict, "result": res}
        return {"ok": True, "verdict": verdict, "result": res, "output": buf.getvalue()}

    def cmd_selftest(self, _msg):
        prev_cwd = os.getcwd()
        buf = io.StringIO()
        try:
            with tempfile.TemporaryDirectory() as td:
                try:
                    os.chdir(td)
                    with contextlib.redirect_stdout(buf):
                        res = run_selftest_checks(cancel_check=getattr(self, "_poll_cancel", None))
                finally:
                    os.chdir(prev_cwd)
        except _SimCancelled:
            return {"ok": False, "error": "SIM_CANCELLED"}
        return {"ok": True, "selftest": res, "output": ("selftest ok: %s" % res)}

    def handle(self, msg):
        cmd = (msg or {}).get("cmd")
        if cmd == "ping":
            return {"ok": True, "pong": True, "version": DAEMON_VERSION, "pid": os.getpid(), "engine": "RulesEngine"}
        if cmd == "reset":
            return self.cmd_reset(msg)
        if cmd == "step":
            return self.cmd_step(msg)
        if cmd == "eval":
            return self.cmd_eval(msg)
        if cmd == "prune":
            return self.cmd_prune(msg)
        if cmd == "verdict":
            return self.cmd_verdict(msg)
        if cmd == "sim":
            return self.cmd_sim(msg)
        if cmd == "selftest":
            return self.cmd_selftest(msg)
        if cmd in ("cancel-sim", "cancel_sim"):
            return {"ok": True, "cancelled": True}
        if cmd in ("shutdown", "quit", "exit"):
            return {"ok": True, "bye": True, "_quit": True}
        return {"ok": False, "error": "unknown cmd %r" % cmd}


def run_stdio_loop():
    _setup_file_logging()
    daemon = EngineDaemon()
    out = sys.stdout
    inbox = queue.Queue()
    deferred = deque()

    def _reader():
        for raw in sys.stdin:
            inbox.put(raw)
        inbox.put(None)

    def _poll_cancel():
        # Drain queued input during long-running commands (sim/selftest).
        # cancel-sim lines abort the run; everything else is deferred and
        # processed afterwards, in order, by the main loop below.
        found = False
        while True:
            try:
                raw = inbox.get_nowait()
            except queue.Empty:
                break
            if raw is None:
                inbox.put(None)
                break
            deferred.append(raw)
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if isinstance(msg, dict) and msg.get("cmd") in ("cancel-sim", "cancel_sim"):
                found = True
        return found

    daemon._poll_cancel = _poll_cancel
    threading.Thread(target=_reader, daemon=True).start()

    while True:
        if deferred:
            raw = deferred.popleft()
        else:
            raw = inbox.get()
            if raw is None:
                break
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as e:
            out.write(json.dumps({"ok": False, "error": "invalid JSON: %s" % e}) + "\n")
            out.flush()
            continue
        should_quit = False
        try:
            # Capture any accidental library stdout prints so stdio protocol stays pure JSON.
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                resp = daemon.handle(msg)
        except SystemExit as e:
            resp = {"ok": False, "error": str(e) if str(e) else "SystemExit", "systemExit": True}
        except Exception as e:
            logging.getLogger(__name__).exception("daemon handle failed")
            resp = {"ok": False, "error": "%s: %s" % (type(e).__name__, e), "traceback": traceback.format_exc()}
        if isinstance(resp, dict) and resp.pop("_quit", False):
            should_quit = True
        if isinstance(resp, dict) and isinstance(msg, dict) and "id" in msg:
            resp.setdefault("id", msg["id"])
        try:
            out.write(json.dumps(resp, ensure_ascii=False, allow_nan=False) + "\n")
            out.flush()
        except Exception:
            out.write(json.dumps({"ok": False, "error": "unserializable response"}) + "\n")
            out.flush()
        if should_quit:
            break


def main():
    argv = sys.argv[1:]
    if not argv or "--daemon" in argv:
        run_stdio_loop()
        return
    if "--selftest" in argv:
        try:
            with tempfile.TemporaryDirectory() as td:
                prev_cwd = os.getcwd()
                try:
                    os.chdir(td)
                    res = run_selftest_checks()
                finally:
                    os.chdir(prev_cwd)
            print("selftest ok:", res)
            sys.exit(0)
        except SystemExit:
            raise
        except Exception as e:
            print("selftest failed: %s" % e, file=sys.stderr)
            sys.exit(1)
    # Delegate CLI flags (--sim, --force, --ticks, --report, --dry-run) to run.py main().
    import run as run_cli

    run_cli.main()


if __name__ == "__main__":
    main()

