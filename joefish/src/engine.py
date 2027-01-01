"""Main real-time pixel-only agent loop coordinating vision, learning, habits, budget, and control."""
import asyncio
import base64
import math
import queue
import random
import threading
import time
from collections import deque
from pathlib import Path
import cv2
import numpy as np
import yaml

from adapters import make
from aim import Aimer
from budget import Budget
from ceiling import Ceiling
from config_valid import ensure_valid_config, with_defaults
from contend import Contention
from controls import Controls
import costcal
from detect import Detector
from duty import Duty
from exam import Exam
from fieldmem import FieldMemory, state_key
from fieldvalid import FieldValidator, propose_balance_rect
from fill import fill_fraction
from habits import HabitBook
from learn import Model, features
from ledger import Ledger
from observe import Observer
import onfield
from paths import bundle_dir, configure_playwright_browsers, configure_tesseract, data_dir
from policy import TargetPolicy
from profiler import Profiler
from profiles import load as load_profile
from readverify import Verifier
from selflearn import SelfTuner
import registry
from status_gate import check_status
from game.golden_toad import GAME
from table_state import TableDecision, TableState
from tremor import Tremor

BASE_DIR = data_dir()

GEOMETRY_KEYS = (
    "rect", "cannon_anchor", "foreign_cannons", "hud_fields", "hud_foreign",
    "jackpot_rect", "banner_rect", "value_radius",
)


def apply_geometry(prof, fallback):
    """Overwrite geometry keys from a known-good source; leave the rest alone."""
    import copy

    for k in GEOMETRY_KEYS:
        if k in fallback:
            prof[k] = copy.deepcopy(fallback[k])
    return prof


def bundled_geometry():
    """Profile-shaped geometry built from the bundled golden-toad constants.

    GAME uses its own key names (region/cannon/hud/...), so it cannot be merged
    directly: this is the same mapping `_load_selected_profile` applies.
    """
    return {
        "rect": list(GAME["region"]),
        "cannon_anchor": list(GAME["cannon"]),
        "foreign_cannons": list(GAME["foreign"]),
        "hud_fields": dict(GAME["hud"]),
        "hud_foreign": dict(GAME["hud_foreign"]),
        "jackpot_rect": list(GAME["jackpot"]),
        "banner_rect": list(GAME["banner"]),
        "value_radius": GAME["value_radius"],
    }


TUNE_MIN_WAGER = 5.0   # below this a tune window is too thin to score
FIELD_VETO = 0.85      # known-bad bucket ROI multiplier below which PLAY is demoted
FIELD_BOOST = 1.4      # pace multiplier while the bucket is known-good
FIELD_BOOST_MIN = 1.15  # bucket multiplier above which the boost applies


def apply_field_veto(td, mult):
    """Demote PLAY to THROTTLE when the field bucket for these conditions is
    known-bad (mult < FIELD_VETO). Returns td unchanged otherwise."""
    if td.action == "PLAY" and mult < FIELD_VETO:
        return TableDecision(
            "THROTTLE", 0.5, tuple(td.reasons) + (f"field roi {mult:.2f}",), td.score
        )
    return td


def veto_rate(hist):
    """Share of recent decisions the field veto suppressed, 0.0 when empty."""
    if not hist:
        return 0.0
    return sum(hist) / len(hist)


def _as_frame(frame):
    """Adapters' screenshot() returns PNG bytes; the validator needs an ndarray."""
    if isinstance(frame, (bytes, bytearray)):
        return cv2.imdecode(np.frombuffer(bytes(frame), np.uint8), cv2.IMREAD_COLOR)
    return frame


def push_trace(trace, t, rate, cap=600):
    """Append one (seconds, rate) point, keeping the newest `cap`."""
    trace.append((round(float(t), 1), round(float(rate), 3)))
    del trace[:-cap]
    return trace


class Engine:
    def __init__(self, base_dir=None, adapter_factory=None):
        configure_tesseract()
        configure_playwright_browsers()
        self.base_dir = Path(base_dir) if base_dir else data_dir()
        self._make_adapter = adapter_factory or make
        self.frames, self.events = queue.Queue(maxsize=2), queue.Queue()
        self.status = {
            "state": "idle",
            "dry": False,
            "elapsed": 0,
            "balance": None,
            "wager": 1,
            "shots": 0,
            "spm": 0,
            "accuracy": {},
            "rtp": 0,
            "z": 0,
            "note": "",
            "error": "",
            "jackpot": None,
            "others": 0,
            "veto_rate": 0.0,
            "veto": 0,
        }
        self.thread = self.loop = None
        self.stop_evt = threading.Event()
        self.paused = False
        self.dry = False
        self.hit_target = False
        self.attempt = 0
        self.adapter = None
        self.observer = None
        self.model = None
        self.book = None
        self.profiler = None
        self._ctl = None
        self._budget = None
        self.duty = None
        self.contention = None
        self.ceiling = None
        self.verifier = None
        self.exam = None
        self.anchor = None
        self.allow_unprofiled = False
        self.profile = None
        self._calibrating = False
        self._pub = 0.0
        self.overfire_latched = False
        self.table_state = TableState()
        self.leave_requested = False
        self._stake_mult = 1.0
        self._wager_window = []
        self._last_shot_wager = None
        self._fire_seq = 0
        self.fieldmem = None
        self.tuner = None
        self._last_state_key = None
        self._leave_logged = False
        self._veto_hist = deque(maxlen=200)
        self._veto_trace = []
        self._veto_last = 0.0

    def log(self, m):
        self.events.put(f"{time.strftime('%H:%M:%S')}  {m}")

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def stop(self):
        self.stop_evt.set()

    def panic(self):
        """Hard Rule #6: Release the mouse BEFORE stopping anything else."""
        ctl, loop = self._ctl, self.loop
        if ctl is not None:
            # Synchronous first: arm the halt so an in-flight hold loop exits on
            # its own even if the loop never runs fire_off below.
            ctl._halt = True
            if loop is not None and loop.is_running():
                coro = ctl.fire_off()
                fut = None
                try:
                    fut = asyncio.run_coroutine_threadsafe(coro, loop)
                    fut.result(timeout=0.5)
                except Exception:
                    # Second line: fire_off itself is exception-proof, but if the
                    # loop wedged and the coroutine never ran, re-arm and record.
                    ctl._halt = True
                    ctl.release_failures += 1
                    if fut is None:
                        # Scheduling itself failed: close the never-started
                        # coroutine instead of leaking it.
                        coro.close()
        self.stop_evt.set()

    def can_redeem(self, amount, now=None):
        if self.ceiling is None:
            return False, "no ceiling configured"
        ts = time.time() if now is None else float(now)
        return self.ceiling.can_redeem(float(amount), ts)

    def arm(self, anchor):
        if self.profile is None:
            return False, "no profile loaded"
        if self.exam is None:
            self.exam = Exam()
        min_stake = float((self.profile.get("stake_ladder") or [0.0])[0])
        return self.exam.set_anchor(
            anchor,
            min_stake=min_stake,
            profile=self.profile,
            allow_unprofiled=self.allow_unprofiled,
        )

    def evaluate_fire_gates(
        self, tracks, params, now, cfg, prof, budget, aim, ledger, start_bal, wall_now=None
    ):
        st_ok, st_reason = check_status(
            prof, allow_unprofiled=bool(cfg.get("allow_unprofiled", self.allow_unprofiled)), arm=True
        )
        if not st_ok:
            ledger.refuse("status", st_reason, now)
            return False, "status", st_reason, None

        seats = self.observer.others() + 1
        min_seats = int(prof.get("min_seats", 1))
        if seats < min_seats:
            reason = f"seats {seats}/{min_seats}"
            ledger.refuse("occupancy", reason, now)
            return False, "occupancy", reason, None

        pick, band_reason = aim.select(tracks, params, now)
        if pick is None:
            if band_reason.startswith("outside band"):
                ledger.refuse("band", band_reason, now)
                return False, "band", band_reason, None
            return False, "aim", band_reason, None

        ex_ok, ex_reason = self.exam.can_fire(now, cfg["freshness_ms"])
        if not ex_ok:
            ledger.refuse("exam", ex_reason, now)
            return False, "exam", ex_reason, None

        bal_chk = self.status["balance"] if self.status["balance"] is not None else start_bal
        arm_ok, arm_reason = budget.can_arm(bal_chk)
        if not arm_ok:
            self.exam.hard_refusal(arm_reason)
            ledger.refuse("budget", arm_reason, now)
            return False, "budget", arm_reason, None

        ts_wall = time.time() if wall_now is None else float(wall_now)
        ceil_ok, ceil_reason = (
            self.ceiling.can_redeem(max(0.0, float(bal_chk) - float(start_bal)), ts_wall)
            if self.ceiling is not None
            else (True, "ok")
        )
        if not ceil_ok:
            self.exam.hard_refusal(ceil_reason)
            ledger.refuse("ceiling", ceil_reason, now)
            return False, "ceiling", ceil_reason, None

        lt_ms = self.contention.lifetime_ms(pick[2], now)
        budget_ms = float(cfg["latency_budget_ms"]) + float(cfg["burst_ms"])
        if lt_ms > budget_ms:
            c_reason = (
                "uncontested"
                if math.isinf(lt_ms)
                else f"lifetime {lt_ms:.0f}ms > {budget_ms:.0f}ms"
            )
            ledger.refuse("contention", c_reason, now)
            return False, "contention", c_reason, None

        d_ok, d_reason = self.duty.allow(now, pick[3])
        if not d_ok:
            ledger.refuse("duty", d_reason, now)
            return False, "duty", d_reason, None

        return True, "ok", "ok", {"pick": pick, "lt_ms": lt_ms}

    def _load_selected_profile(self, slug):
        if not slug or not str(slug).strip():
            raise ValueError("profile slug required")
        tdir = self.base_dir / "tables"
        if not tdir.exists():
            tdir = bundle_dir() / "tables"
        tables = registry.load(tdir)
        if slug not in tables:
            raise ValueError(f"unknown profile {slug}")
        table = dict(tables[slug])
        geom_path = self.base_dir / "profiles" / f"{slug}.yaml"
        if geom_path.exists():
            geom = load_profile(geom_path) or {}
        else:
            geom = {
                "signature": f"{table.get('platform', 'local')}/{slug}",
                "rect": list(GAME["region"]),
                "cannon_anchor": list(GAME["cannon"]),
                "foreign_cannons": GAME["foreign"],
                "hud_fields": dict(GAME["hud"]),
                "hud_foreign": dict(GAME["hud_foreign"]),
                "jackpot_rect": list(GAME["jackpot"]),
                "banner_rect": list(GAME["banner"]),
                "value_radius": GAME["value_radius"],
            }
        merged = {**geom, **table}
        merged["class_centroids"] = (
            list(geom.get("classes", [])) if isinstance(geom.get("classes"), list) else []
        )
        merged.setdefault("wager_ladder", list(table["stake_ladder"]))
        return merged

    def start(
        self,
        dry_run=False,
        adapter="browser",
        spec=None,
        slug=None,
        attempt=0,
        anchor=None,
        allow_unprofiled=None,
    ):
        if self.running():
            return
        self.profile = self._load_selected_profile(slug)
        cfg_path = self.base_dir / "config.yaml"
        if not cfg_path.exists():
            cfg_path = bundle_dir() / "config.yaml"
        with open(cfg_path, encoding="utf-8") as f:
            raw_cfg = yaml.safe_load(f) or {}
        cfg = ensure_valid_config(with_defaults(raw_cfg))
        cfg_allow = bool(cfg.get("allow_unprofiled", False))
        self.allow_unprofiled = cfg_allow if allow_unprofiled is None else bool(allow_unprofiled)

        st_run, st_reason = check_status(
            self.profile, allow_unprofiled=self.allow_unprofiled, arm=False
        )
        if not st_run:
            raise ValueError(st_reason)
        if not dry_run and self.profile.get("status") != "live":
            st_arm, arm_reason = check_status(
                self.profile, allow_unprofiled=self.allow_unprofiled, arm=True
            )
            if not st_arm:
                raise ValueError(arm_reason)

        self.ceiling = Ceiling(
            float(self.profile["ceiling_per_24h"]),
            int(self.profile.get("ceiling_slots", 1)),
            self.profile.get("session_reset_at"),
        )
        self.anchor = anchor
        self.dry = bool(dry_run or self.profile.get("status") in ("shadow", "unprofiled"))
        self.adapter_kind = adapter
        self.spec = dict(spec or {})
        self.slug = slug
        self.attempt = attempt
        self.hit_target = False
        self.stop_evt.clear()
        self.paused = False
        self.status.update(state="starting", dry=self.dry, error="")
        self._veto_hist.clear()
        self._veto_trace.clear()
        self._veto_last = 0.0
        self.thread = threading.Thread(target=self._boot, daemon=True)
        self.thread.start()

    def _boot(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._loop())
        except Exception as e:
            self.status.update(state="error", error=str(e))
        finally:
            self.loop.close()
            self.loop = None
            self.thread = None
            if self.status["state"] != "error":
                self.status["state"] = "idle"

    def capture(self, timeout=25):
        if not self.running() or not self.loop:
            return None
        try:
            return asyncio.run_coroutine_threadsafe(self._shot(), self.loop).result(timeout)
        except Exception:
            return None

    async def _shot(self):
        img = await self.adapter.screenshot()
        return {"image": base64.b64encode(img).decode(), "rect": self.adapter.bounds()}

    def measure_cost(self, cannon, samples=4, timeout=60):
        """Run cost calibration on the engine's event loop and apply immediately to budget."""
        if not self.running() or not self.loop or not self._ctl or not self.verifier:
            return None
        self._calibrating = True
        try:
            bal_box = ((self.profile or {}).get("hud_fields") or {}).get("balance")
            anchor = (
                self.status.get("balance")
                if self.status.get("balance") is not None
                else self.anchor
            )
            ladder = self._budget.ladder if self._budget is not None else None
            fut = asyncio.run_coroutine_threadsafe(
                costcal.measure(
                    self.adapter,
                    self._ctl,
                    self.verifier,
                    cannon,
                    samples=samples,
                    box=bal_box,
                    anchor=anchor,
                    ladder=ladder,
                ),
                self.loop,
            )
            try:
                costs = fut.result(timeout)
            except Exception:
                fut.cancel()
                raise
            if costs and self._budget is not None:
                self._budget.set_costs(costs)
                self.log(f"costcal measured: {costs}")
            return costs
        finally:
            self._calibrating = False

    def _publish(self, frame):
        now = time.monotonic()
        if now - self._pub < 0.1:
            return
        self._pub = now
        s = cv2.resize(frame, (480, int(480 * frame.shape[0] / frame.shape[1])))
        ok, buf = cv2.imencode(".jpg", s, [cv2.IMWRITE_JPEG_QUALITY, 62])
        if ok:
            if self.frames.full():
                try:
                    self.frames.get_nowait()
                except queue.Empty:
                    pass
            self.frames.put(buf.tobytes())

    async def _preflight_fields(self, adapter, prof, tries=3):
        """OCR-confirm the geometry with negative controls before adopting it."""
        frame = None
        deadline = time.monotonic() + 1.5
        for _ in range(tries):
            try:
                frame = _as_frame(await adapter.screenshot())
            except Exception as e:
                self.log(f"field preflight capture error: {e}")
                frame = None
            if frame is not None and getattr(frame, "size", 0):
                break
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.25)
        if frame is None or not getattr(frame, "size", 0):
            return False, "no frame for preflight"
        return await asyncio.to_thread(FieldValidator().validate, frame, prof)

    async def _repair_fields(self, adapter, prof, tries=5):
        """Adopt the first OCR-readable rect that passes the negative controls."""
        try:
            frame = _as_frame(await adapter.screenshot())
        except Exception as e:
            self.log(f"field repair capture error: {e}")
            return False
        if frame is None or not getattr(frame, "size", 0):
            return False
        cands = await asyncio.to_thread(propose_balance_rect, frame, None, tries)
        for rect in cands:
            trial = dict(prof)
            trial["hud_fields"] = {**(prof.get("hud_fields") or {}), "balance": [int(v) for v in rect]}
            ok, _reason = await asyncio.to_thread(FieldValidator().validate, frame, trial)
            if ok:
                prof["hud_fields"] = trial["hud_fields"]
                return True
        return False

    async def _loop(self):
        prof = self.profile or self._load_selected_profile(self.slug)
        cfg_path = self.base_dir / "config.yaml"
        if not cfg_path.exists():
            cfg_path = bundle_dir() / "config.yaml"
        with open(cfg_path, encoding="utf-8") as f:
            raw_cfg = yaml.safe_load(f) or {}
        cfg = ensure_valid_config(with_defaults(raw_cfg))
        W, H = prof["rect"][2], prof["rect"][3]

        open_spec = dict(self.spec)
        open_spec.setdefault("rect", prof["rect"])
        raw_profile_dir = open_spec.get("profile_dir") or cfg.get("profile_dir", "./chrome-profile")
        p_dir = Path(raw_profile_dir).expanduser()
        if not p_dir.is_absolute():
            p_dir = (self.base_dir / p_dir).resolve()
        open_spec["profile_dir"] = str(p_dir)
        open_spec.setdefault("viewport", cfg.get("viewport", [1366, 768]))
        open_spec.setdefault("fps", cfg.get("fps", 30))
        open_spec.setdefault("url", cfg.get("url", ""))
        open_spec.setdefault("cdp_url", cfg.get("cdp_url", ""))
        open_spec.setdefault("auto_hook", bool(cfg.get("auto_hook", True)))
        open_spec.setdefault("window_title", cfg.get("window_title", ""))
        if prof.get("capture"):
            open_spec.setdefault("capture", prof.get("capture"))
        open_spec.setdefault("on_log", self.log)

        a = self.adapter = self._make_adapter(self.adapter_kind)
        await a.open(open_spec)
        # Adapter may rescale rect when hooking to an existing Chrome window.
        scaled_hook = False
        actual = a.bounds() if hasattr(a, "bounds") else None
        if actual and len(actual) == 4 and not getattr(a, "rect", None):
            ar = [int(v) for v in actual]
            if ar[2] > 0 and ar[3] > 0 and ar != list(prof["rect"]):
                self.log(f"adapter rect -> {ar} (profile was {prof['rect']})")
                prof = dict(prof)
                prof["rect"] = ar
                # scale point-based geometry proportionally
                pr = list(self.profile["rect"]) if self.profile else ar
                ow, oh = float(pr[2]) or 1.0, float(pr[3]) or 1.0
                nw, nh = float(ar[2]) or 1.0, float(ar[3]) or 1.0
                sx, sy = nw / ow, nh / oh
                def _sp(pt):
                    return [int(round(pt[0] * sx)), int(round(pt[1] * sy))]
                if "cannon_anchor" in prof:
                    prof["cannon_anchor"] = _sp(prof["cannon_anchor"])
                if isinstance(prof.get("foreign_cannons"), dict):
                    prof["foreign_cannons"] = {k: _sp(v) for k, v in prof["foreign_cannons"].items()}
                for key in ("hud_fields", "hud_foreign", "legend_rects"):
                    if isinstance(prof.get(key), dict):
                        prof[key] = {k: [int(round(v[0]*sx)), int(round(v[1]*sy)), int(round(v[2]*sx)), int(round(v[3]*sy))] for k, v in prof[key].items()}
                for key in ("jackpot_rect", "banner_rect"):
                    if isinstance(prof.get(key), (list, tuple)) and len(prof[key]) == 4:
                        v = prof[key]
                        prof[key] = [int(round(v[0]*sx)), int(round(v[1]*sy)), int(round(v[2]*sx)), int(round(v[3]*sy))]
                for key in ("wager_minus", "wager_plus", "skill_point"):
                    if isinstance(prof.get(key), (list, tuple)) and len(prof[key]) == 2:
                        prof[key] = _sp(prof[key])
                self.profile = prof
                scaled_hook = True
        W, H = prof["rect"][2], prof["rect"][3]

        self.fieldmem = FieldMemory(self.base_dir / "fields" / f"{self.slug}.json")
        self.tuner = SelfTuner(cfg, path=self.base_dir / "tuning" / f"{self.slug}.json")
        if bool(cfg.get("auto_field", False)):
            ok_f, f_reason = await self._preflight_fields(a, prof)
            if ok_f:
                self.log("field geometry confirmed by OCR negative control")
            elif await self._repair_fields(a, prof):
                self.log(f"field rect replaced by OCR proposal ({f_reason})")
            else:
                if scaled_hook:
                    # Hooked/scaled session: keep the scaled geometry; bundled coords
                    # are in the original profile space and would be wrong here.
                    self.log(f"field validation refused ({f_reason}); keeping scaled geometry for hooked session")
                else:
                    self.log(f"field validation refused ({f_reason}); bundled geometry restored")
                    apply_geometry(prof, bundled_geometry())
                W, H = prof["rect"][2], prof["rect"][3]

        values = {
            k: (float(v["value"]), int(v["shots_est"]), v.get("provenance", "exact"))
            for k, v in (prof.get("values") or {}).items()
        }
        for k, v in (prof.get("classes") or {}).items():
            if isinstance(v, (int, float)):
                values[k] = (float(v), max(1, int(round(float(v) ** 0.55))), "exact")
        cannon = tuple(prof["cannon_anchor"])
        tremor = Tremor(cfg["tremor"]["sigma_px"], cfg["tremor"]["saccade_p"])
        ctl = self._ctl = Controls(a, cfg, tremor)
        budget = self._budget = Budget(cfg, cfg["start_balance"], prof)
        policy = TargetPolicy(cfg, budget)
        self.book = HabitBook(str(self.base_dir / "habits" / f"{self.slug}.json"))
        if not (self.book.get("class_mix") or {}):
            _seed = {k: 1.0 / max(1, len(values)) for k in values}
            if _seed:
                self.book.habits["class_mix"].value = _seed
        self.model = Model(str(self.base_dir / "models" / self.slug))
        self.observer = Observer(
            cannon, W, H, foreign_cannons=prof.get("foreign_cannons")
        )
        self.profiler = Profiler(W, H)
        det = Detector({**prof, "classes": prof.get("class_centroids", [])}, values, cannon)
        ledger = Ledger(
            prof["signature"],
            prof.get("modeled_rtp", 0.95),
            values,
            self.attempt,
            path=str(self.base_dir / "returns.jsonl"),
        )
        aim = Aimer(
            cfg,
            values,
            self.model,
            self.observer,
            budget.wager,
            cannon,
            W,
            H,
            self.book,
            target_band=prof["target_band"],
        )
        self.duty = Duty(
            float(prof.get("ev_floor", cfg["ev_floor"])),
            float(cfg["min_gap_ms"]),
            int(cfg["max_per_sec"]),
        )
        self.contention = Contention()
        digits_dir = (
            (self.base_dir / "digits")
            if (self.base_dir / "digits").exists()
            else (bundle_dir() / "digits")
        )
        self.verifier = Verifier(budget.ladder, digits_dir=digits_dir)
        self.exam = Exam()
        anchor_seed = self.anchor if self.anchor is not None else float(cfg["start_balance"])
        ok_a, a_reason = self.exam.set_anchor(
            anchor_seed,
            budget.ladder[0],
            profile=prof,
            allow_unprofiled=self.allow_unprofiled,
        )
        if not ok_a:
            ledger.refuse("exam", a_reason, time.monotonic())
            self.status["note"] = f"exam not anchored: {a_reason}" 
        params = {
            "allow": list(values),
            "priority": {},
            "jackpot_boost": {},
            "hysteresis": cfg["hysteresis"],
            "still_px": cfg["still_px"],
            "reaction_ms": cfg["reaction_ms"],
        }
        self.status.update(state="running", wager=budget.level, dry=self.dry)
        self.log("started" + (" (dry)" if self.dry else ""))

        started = time.monotonic()
        last_tick = last_brain = last_sample = last_copy = last_env = last_occ_log = 0.0
        last_tune = 0.0
        last_occ_msg = ""
        last_hud_crop = None
        probe_sent = False
        samples, task, env_task = [], None, None
        tune_wagered0, tune_returned0 = 0.0, 0.0
        start_bal = cfg["start_balance"]
        jp_baseline = None

        async def strategise(frame, now):
            bal = self.status["balance"]
            state = {"balance": bal, "wager": budget.wager()}

            # Local policy only: no network call may sit between observation and fire.
            prev_level = budget.level
            # NOTE: the table stake multiplier is applied as a fire-rate throttle
            # in the main loop, not by resizing the wager here: changing the
            # wager between a shot and its confirming read breaks the verifier's
            # exact-delta check (stake_hint must be the wager at shot time).
            want = budget.resize(policy.choose_level(bal), bal)
            if want > prev_level and self.ceiling is not None:
                gain = max(0.0, float(bal if bal is not None else start_bal) - float(start_bal))
                ok_ceil, ceil_reason = self.ceiling.can_redeem(
                    gain + budget.ladder[want - 1], time.time()
                )
                if not ok_ceil:
                    want = budget.resize(prev_level, bal)
                    ledger.refuse("ceiling", ceil_reason, time.monotonic())
            if want != prev_level and not self.dry:
                key = cfg["wager_up_key"] if want > prev_level else cfg["wager_down_key"]
                async with ctl._shot_lock:  # no shot in flight: a burst can't bill at the new stake
                    for _ in range(abs(want - prev_level)):
                        await ctl.tap(key)
                        await asyncio.sleep(0.09)
            self.status["wager"] = budget.level

        async def scan_env(frame, now):
            nonlocal jp_baseline
            jp = await asyncio.to_thread(onfield.read_jackpot, frame, prof.get("jackpot_rect"))
            if jp:
                self.status["jackpot"] = jp["max"]
                if jp_baseline is None:
                    jp_baseline = jp["max"]
                ratio = jp["max"] / max(jp_baseline, 1.0)
                if ratio >= cfg["jackpot"]["chase_ratio"]:
                    params["jackpot_boost"] = {
                        "toad_statue": 1.6,
                        "golden_dragon": 1.35,
                        "silver_dragon": 1.2,
                    }
                else:
                    params["jackpot_boost"] = {}
            banner = await asyncio.to_thread(
                onfield.detect_wave_banner, frame, prof.get("banner_rect")
            )
            if banner:
                self.status["note"] = "wave banner detected: pre-positioning"
                if not self.dry:
                    await ctl.aim(W * 0.5, H * 0.45, params.get("still_px"))

        try:
            while not self.stop_evt.is_set():
                now = time.monotonic()
                if self.paused or self._calibrating:
                    if not self._calibrating:
                        await ctl.fire_off()
                    await asyncio.sleep(0.10)
                    continue
                if ctl.firing:
                    self.log("stuck press released at loop top")
                    await ctl.fire_off()
                # Focus gates firing, not capture. Gating capture starved the
                # preview whenever the panel had focus, because _publish never ran.
                focused = a.focused()
                self._focused = bool(focused)
                self.status["focused"] = focused
                if not focused:
                    await ctl.fire_off()

                fr = await a.frame(after=last_tick)
                if fr.image is None or (fr.ts > 0 and now - fr.ts > cfg["stale_ms"] / 1000):
                    await ctl.fire_off()
                    await asyncio.sleep(0.05)
                    continue
                last_tick = fr.ts
                frame = fr.image

                tracks = det.track(frame, now)
                for t in tracks:
                    t.fill, _ = fill_fraction(frame, t.box)
                if tracks:
                    await asyncio.to_thread(
                        onfield.attach, frame, tracks, prof.get("value_radius", 60)
                    )
                shot_events = self.observer.update(frame, tracks, now)
                for cid, bx, by, nearest, radial, seat in shot_events:
                    self.profiler.on_shot(cid, now, nearest, radial)
                noted = set()
                for bx, by in getattr(self.observer, "last_blobs", ()):
                    for t in tracks:
                        if t.id not in noted and (
                            (t.center[0] - bx) ** 2 + (t.center[1] - by) ** 2
                        ) ** 0.5 < 70.0:
                            self.contention.note(t.id, now)
                            noted.add(t.id)

                live_ids = {t.id for t in tracks}
                self.contention.prune(live_ids)
                ledger.resolve(
                    live_ids,
                    (W, H),
                    self.model,
                    self.observer,
                    now,
                    profiler=self.profiler,
                )
                self._publish(frame)

                if now - last_env > 1.5 and (env_task is None or env_task.done()):
                    last_env = now
                    env_task = asyncio.create_task(scan_env(frame.copy(), now))

                if now - last_brain > 1.0 and (task is None or task.done()):
                    last_brain = now
                    task = asyncio.create_task(strategise(frame.copy(), now))

                if now - last_copy > 20:
                    last_copy = now
                    self.book.window(ledger.rtp())
                    self.book.save()
                    self.model.save()
                    if self.fieldmem is not None:
                        self.fieldmem.save()
                    if self.tuner is not None:
                        self.tuner.save()

                if now - last_sample > 1.0:
                    last_sample = now
                    samples = (
                        samples + [(now - started, cv2.resize(frame, (320, 180)))]
                    )[-8:]

                bal_box = (prof.get("hud_fields") or {}).get("balance")
                if bal_box and self.exam.state != "Idle":
                    hx, hy, hw, hh = [int(v) for v in bal_box]
                    hud_crop = frame[hy : hy + hh, hx : hx + hw]
                    if hud_crop.size > 0 and (
                        last_hud_crop is None
                        or hud_crop.shape != last_hud_crop.shape
                        or float(
                            np.abs(
                                hud_crop.astype(np.int16) - last_hud_crop.astype(np.int16)
                            ).mean()
                        )
                        > 0.5
                    ):
                        last_hud_crop = hud_crop.copy()
                        prev_acc = self.exam.last_accepted
                        r = self.verifier.read(
                            frame,
                            bal_box,
                            self.exam.anchor,
                            prev_acc,
                            self._last_shot_wager or budget.wager(),
                        )
                        _, r_reason = self.exam.on_read(r, now, budget.ladder[0])
                        if r.confirmed:
                            self.status["balance"] = r.value
                            budget.set_balance(r.value, cfg["goal"]["fraction"])
                            _resolved, _ = ledger.on_confirmed_read(r, prev_acc, model=self.model, now=now)
                            if self.fieldmem is not None and self._last_state_key:
                                _delta = (
                                    max(0.0, float(r.value) - float(prev_acc))
                                    if prev_acc is not None else 0.0
                                )
                                self.fieldmem.note(
                                    self._last_state_key,
                                    self._last_shot_wager or 0.0,
                                    _delta if _resolved else 0.0,
                                )
                                self._last_state_key = None
                            self._last_shot_wager = None
                            if _resolved:
                                self.table_state.note_shot(True)
                            if prev_acc is not None and not self.dry:
                                ok_rec, rec_reason = ledger.reconcile(prev_acc, r.value, now, resolved=_resolved)
                                if not ok_rec:
                                    # Over-fire is a bankroll event, not a warning:
                                    # release, refuse, latch, and stop the session.
                                    self.overfire_latched = True
                                    self.log(f"{rec_reason} -> halting session")
                                    await ctl.fire_off()
                                    ledger.refuse("overfire", rec_reason, now)
                                    self.status["note"] = rec_reason
                                    self.stop_evt.set()
                                    break
                            policy.note(r.value)
                            self.table_state.note_read(True)
                            if policy.halt(r.value):
                                self.hit_target = True
                                self.log(f"target hit {r.value}")
                                self.stop_evt.set()
                                break
                        else:
                            ledger.refuse("read", r_reason, now)
                        if (
                            self.exam.state == "Anchored"
                            and self.exam.last_accepted is not None
                            and not probe_sent
                            and not self.dry
                            and focused
                        ):
                            probe_sent = True
                            try:
                                probe_ok = await ctl.aim_and_shot(
                                    cannon[0],
                                    cannon[1],
                                    hold_s=float(cfg.get("shot_hold_s", 0.08)),
                                )
                            except Exception as e:
                                self.log(f"probe press error: {e}")
                                probe_ok = False
                                await ctl.fire_off()
                            if probe_ok:
                                self.duty.note_press(now)
                                ledger.probe(budget.wager(), gun=budget.wager(), now=now)
                                self._last_shot_wager = budget.wager()
                        if self.exam.state != "Anchored":
                            probe_sent = False

                if (
                    self.tuner is not None
                    and bool(cfg.get("self_tune", False))
                    and not self.dry
                    and ledger.n >= 20
                    and now - last_tune >= 15.0
                ):
                    last_tune = now
                    # Score the window, not the session: cumulative RTP moves in
                    # the third decimal between windows, so the 1+1 would compare
                    # rounding noise. A thin window is skipped, never scored.
                    _dw = ledger.wagered - tune_wagered0
                    _dr = ledger.returned - tune_returned0
                    applied = None
                    if _dw >= TUNE_MIN_WAGER:
                        tune_wagered0, tune_returned0 = ledger.wagered, ledger.returned
                        applied = self.tuner.observe(100.0 * _dr / _dw)
                    if applied:
                        cfg.update(applied)
                        self.duty.floor = applied["ev_floor"]
                        self.duty.gap = applied["min_gap_ms"]
                        self.duty.cap = int(round(applied["max_per_sec"]))
                        params["hysteresis"] = applied["hysteresis"]
                        params["still_px"] = applied["still_px"]
                        self.log("tuned " + " ".join(f"{k}={v:g}" for k, v in applied.items()))
                    elif _dw >= TUNE_MIN_WAGER and self.tuner.candidate is None:
                        self.tuner.propose()

                td = self.table_state.evaluate(
                    seats=self.observer.others() + 1,
                    others_flashes=len(getattr(self.observer, "last_blobs", ())) / 10.0,
                    fish_count=len(tracks),
                    boss_count=sum(1 for t in tracks if t.cls in ("toad", "dragon")),
                    own_hit_rate=ledger.wager_weighted_rtp(),
                    z=ledger.z(),
                    rtp=ledger.rtp(),
                    n=int(ledger.n),
                    jackpot_ratio=(self.status["jackpot"] or 0) / max(jp_baseline or 1, 1),
                    contested_frac=(len(noted) / max(1, len(tracks))) if tracks else 0.0,
                )
                self.status["table"] = td.action
                self._stake_mult = td.stake_mult
                _pre_key = state_key(
                    seats=self.observer.others() + 1,
                    density=len(tracks),
                    jackpot_ratio=(self.status["jackpot"] or 0) / max(jp_baseline or 1, 1),
                    regime=td.action,
                )
                _fm = self.fieldmem.mult(_pre_key) if self.fieldmem is not None else 1.0
                # A bucket with a known-bad record demotes PLAY to THROTTLE. The
                # memory has to change behaviour or it is only a log. Attribute
                # the shot under the pre-veto action so the bucket can rehabilitate.
                _attrib_regime = td.action
                _vetoed = False
                _td2 = apply_field_veto(td, _fm)
                if _td2 is not td:
                    _vetoed = True
                    td = _td2
                    self.status["table"] = td.action
                    self.status["note"] = "field veto: known-bad conditions"
                self._veto_hist.append(1 if _vetoed else 0)
                _boost_active = _fm > FIELD_BOOST_MIN
                if td.action == "LEAVE":
                    if not self._leave_logged:
                        self.log("table leave: " + ",".join(td.reasons))
                        self._leave_logged = True
                    await ctl.fire_off()
                    self.leave_requested = True
                    continue
                self.leave_requested = False
                self._leave_logged = False

                gate_ok, gate_stage, gate_reason, gate_info = self.evaluate_fire_gates(
                    tracks, params, now, cfg, prof, budget, aim, ledger, start_bal
                )
                pick = gate_info["pick"] if gate_info else None
                if not gate_ok:
                    if gate_stage == "occupancy" and (
                        gate_reason != last_occ_msg or now - last_occ_log >= 1.0
                    ):
                        self.log(f"occupancy {gate_reason}")
                        last_occ_msg = gate_reason
                        last_occ_log = now
                    await ctl.fire_off()
                else:
                    lt_ms = gate_info["lt_ms"]
                    # Skip only while a previous shot at this fish is still in
                    # flight (~1s): longer would deadlock on fish that never
                    # resolve (pending clears on hit/leave, which can lag).
                    _pend_ts = None
                    for _row in reversed(ledger.shots_log):
                        if _row.get("track_id") == pick[2].id and _row.get("outcome") == "pending":
                            _pend_ts = _row.get("ts")
                            break
                    pending_skip = (
                        pick[2].id in ledger.pending
                        and _pend_ts is not None
                        and (now - float(_pend_ts)) < 1.0
                    )
                    wager_cap_hit = False
                    if pending_skip:
                        ledger.refuse("pending", "unresolved fish", now)
                    elif not self.dry:
                        bal_now = self.status["balance"] if self.status["balance"] is not None else start_bal
                        self._wager_window = [(t, w) for (t, w) in self._wager_window if now - t <= 60.0]
                        recent_wager = sum(w for _, w in self._wager_window)
                        wager_cap_frac = float(cfg.get("wager_cap_frac", 0.20))
                        if recent_wager + budget.wager() > wager_cap_frac * max(float(bal_now), 0.0):
                            wager_cap_hit = True
                            ledger.refuse("wager_cap", "per-minute wager cap", now)
                    # THROTTLE halves shot frequency (not wager): changing the
                    # wager mid-confirmation breaks the verifier's exact delta.
                    # Never skip when the exam's last confirmed read is ageing
                    # out: a skipped shot means no balance change, no fresh read.
                    _fresh_age = (now - self.exam.last_confirmed_ts) if self.exam.last_confirmed_ts is not None else 0.0
                    _pace_est = 1.0 / max(0.6, self.book.get("cadence_hz") or 0.6) + 0.5
                    throttle_skip = (
                        td.action == "THROTTLE"
                        and not _boost_active
                        and (self._fire_seq % 2 == 0)
                        and _fresh_age + _pace_est < float(cfg["freshness_ms"]) / 1000.0
                    )
                    self._fire_seq += 1
                    if throttle_skip:
                        ledger.refuse("table", "throttle", now)
                    fired_ok = False
                    may_fire = not pending_skip and not wager_cap_hit and not throttle_skip
                    if may_fire and self.dry:
                        fired_ok = True
                    elif may_fire and focused:
                        try:
                            fired_ok = await ctl.aim_and_shot(
                                pick[0],
                                pick[1],
                                hold_s=float(cfg.get("shot_hold_s", 0.08)),
                                still_px=params.get("still_px"),
                            )
                        except Exception as e:
                            # A failed press is a refused shot, not a dead session.
                            self.log(f"press error: {e}")
                            fired_ok = False
                            await ctl.fire_off()
                    if fired_ok:
                        if self.dry:
                            ledger.dry_n += 1
                        else:
                            self.duty.note_press(now)
                        gun_val = budget.wager()
                        self._last_shot_wager = gun_val
                        self._wager_window.append((now, gun_val))
                        self.table_state.note_shot(False)
                        self._last_state_key = state_key(
                            seats=self.observer.others() + 1,
                            density=len(tracks),
                            jackpot_ratio=(self.status["jackpot"] or 0) / max(jp_baseline or 1, 1),
                            regime=_attrib_regime,
                        )
                        dist_px = math.hypot(
                            pick[2].center[0] - cannon[0],
                            pick[2].center[1] - cannon[1],
                        )
                        ledger.shot(
                            pick[2],
                            gun_val,
                            features(
                                pick[2],
                                W,
                                H,
                                cannon,
                                0.0,
                                gun_val,
                                self.model.rate(pick[2].cls),
                                now,
                            ),
                            contention_s=lt_ms / 1000.0,
                            distance_px=dist_px,
                            gun=gun_val,
                            payout=aim.value_of(pick[2]),
                            now=now,
                        )
                    elif not pending_skip and not wager_cap_hit and not throttle_skip:
                        ledger.refuse("input", "press failed", now)
                if pick and aim.should_abandon(now):
                    aim.current = None

                el = max(now - started, 1e-6)
                if now - self._veto_last >= 2.0:
                    self._veto_last = now
                    push_trace(self._veto_trace, el, veto_rate(self._veto_hist))
                self.status.update(
                    shots=int(ledger.n),
                    elapsed=int(el),
                    spm=int(ledger.n / el * 60),
                    dry=self.dry,
                    overfire=self.overfire_latched,
                    accuracy={c: round(ledger.accuracy(c), 2) for c in values},
                    rtp=round(ledger.rtp(), 4),
                    z=round(ledger.z(), 2),
                    others=self.observer.others(),
                    veto=sum(self._veto_hist),
                    veto_rate=round(veto_rate(self._veto_hist), 3),
                )
                _pace_mult = (FIELD_BOOST if _boost_active else 1.0) * max(
                    0.5, float(self._stake_mult or 1.0)
                )
                await ctl.pace(self.book, random, _pace_mult)
        finally:
            if task and not task.done():
                task.cancel()
            if env_task and not env_task.done():
                env_task.cancel()
            await ctl.fire_off()
            if not self.dry or self.attempt > 0:
                ledger.dump()
            self.model.save()
            self.book.save()
            if self.fieldmem is not None:
                self.fieldmem.save()
            await a.close()
            self.log("stopped")
