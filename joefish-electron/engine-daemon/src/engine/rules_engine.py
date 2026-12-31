from __future__ import annotations

import json
import os
from collections import deque
from dataclasses import dataclass, field
from statistics import NormalDist

from engine.rules_spec import (
    CLASSES,
    CONVERGE_RADIUS,
    CONVERGE_SEATS,
    CONVERGE_WINDOW,
    DEPLETION_FISH,
    DMG_CUT,
    LULL_MIN_KILLS,
    LULL_WINDOW,
    OUTCOME_HORIZON,
    OVERKILL_SHOOTERS,
    PRIORS,
    TTL,
)

NORM = NormalDist()


@dataclass
class Fish:
    fid: int
    cls: str
    odds: float
    x: int = 0
    y: int = 0
    hits: list = field(default_factory=list)
    last_hit: int = -10_000
    hp: float = 0.0

    def __post_init__(self):
        self.mu, self.sigma = PRIORS[self.cls]
        self._s0 = self.sigma
        if self.hp <= 0:
            self.hp = self.mu

    def observe(self, dmg, tick, sigma_d):
        self.hits.append(max(0.0, dmg))
        self.last_hit = tick
        self.mu = max(0.0, self.mu - max(0.0, dmg))
        self.sigma = max(0.03, self._s0 / ((len(self.hits) + 1) ** 0.5))

    def p_kill(self, budget):
        if self.sigma <= 1e-9:
            return 1.0 if budget >= self.mu else 0.0
        return min(1.0, max(0.0, NORM.cdf((budget - self.mu) / self.sigma)))


@dataclass
class Weapon:
    name: str
    cooldown: int
    mult: float
    count: int | None
    ready_at: int = 0


@dataclass
class Flash:
    tick: int
    seat: int
    x: int
    y: int


@dataclass
class Shot:
    target_id: int
    weapon: str | None
    bet: int
    ev: float
    ratio: float
    p_kill: float
    cooldown: int = 0
    mult: float = 1.0
    cost: int = 0
    targets: int = 1


@dataclass
class Session:
    start_chips: int
    target_chips: int
    max_ticks: int
    stop_loss_frac: float = 0.60
    started: int = 0


@dataclass
class Event:
    name: str
    strength: float
    redirect: str
    ttl: int
    hard: bool = False


class RulesEngine:
    def __init__(
        self,
        theta=0.15,
        cold_ticks=25,
        rearm=1.6,
        sigma_d=0.18,
        commit_horizon=6,
        refire_ticks=None,
        shadow_discount=0.55,
        cost_cap_frac=0.05,
        converge_bonus=0.25,
        converge_penalty=0.30,
        fresh_pk=0.35,
        log_path="pattern-log.jsonl",
        disabled_path="disabled.json",
    ):
        self.theta, self.cold_ticks, self.rearm = theta, cold_ticks, rearm
        self.sigma_d, self.commit_horizon = sigma_d, commit_horizon
        self.shadow_discount, self.cost_cap_frac = shadow_discount, cost_cap_frac
        # Never re-issue the same fish inside its commit horizon: a shot is a
        # commitment, not a per-tick poll. Defaults to the horizon it commits to.
        self.refire_ticks = int(commit_horizon if refire_ticks is None else refire_ticks)
        self._last_shot_tick = {}
        self.converge_bonus = converge_bonus
        self.converge_penalty = converge_penalty
        self.fresh_pk = fresh_pk
        self.log_path, self.disabled_path = log_path, disabled_path
        self._ratios = deque(maxlen=cold_ticks)
        self._armed, self._cold_run = True, 0
        self._kills = deque(maxlen=LULL_WINDOW)
        self._flashes = deque(maxlen=200)
        self._held = {}
        self.last_events = []
        self._pending = deque()
        self.disabled = set()
        if os.path.exists(disabled_path):
            with open(disabled_path, encoding="utf-8") as fh:
                self.disabled = set(json.load(fh).get("disabled", []))

    def _log(self, tick, name, strength, chips=0):
        self._pending.append((tick + OUTCOME_HORIZON, name, chips))
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {"t": tick, "name": name, "s": round(strength, 3), "chips": chips}
                )
                + "\n"
            )

    def settle(self, tick, chips):
        out = self.log_path.replace(".jsonl", "-out.jsonl")
        rows = []
        while self._pending and self._pending[0][0] <= tick:
            _, name, chips0 = self._pending.popleft()
            rows.append(
                json.dumps(
                    {
                        "name": name,
                        "chips": chips,
                        "delta": chips - chips0,
                        "dt": OUTCOME_HORIZON,
                    }
                )
            )
        if rows:
            with open(out, "a", encoding="utf-8") as fh:
                fh.write("\n".join(rows) + "\n")

    def _fire(self, out, tick, name, strength, redirect, chips=0, hard=False, events_out=None):
        base = name.split(":")[0]
        if base in self.disabled:
            return
        out.append(Event(name, strength, redirect, TTL.get(base, 15), hard))
        if events_out is not None:
            events_out.append(out[-1])
        if self._held.get(base, 0) <= 0:
            self._held[base] = TTL.get(base, 15)
            self._log(tick, name, strength, chips)

    def score_patterns(self, tick, tank, flashes, kills, chips=0, events_out=None, converge_seats=None):
        out = []
        self._kills.append(kills)
        self._flashes.extend(flashes)
        while self._flashes and self._flashes[0].tick < tick - CONVERGE_WINDOW:
            self._flashes.popleft()
        if tick >= LULL_WINDOW and sum(self._kills) < LULL_MIN_KILLS:
            self._fire(out, tick, "lull", 1.0, "pass", chips, hard=True, events_out=events_out)
        if tank and len(tank) < DEPLETION_FISH:
            self._fire(
                out,
                tick,
                "depletion",
                1 - len(tank) / DEPLETION_FISH,
                "cheapest",
                chips,
                hard=True,
                events_out=events_out,
            )
        for f in tank:
            n = sum(
                1
                for x in self._flashes
                if abs(x.x - f.x) < 40 and abs(x.y - f.y) < 40
            )
            if n >= OVERKILL_SHOOTERS:
                self._fire(
                    out,
                    tick,
                    "overkill:%d" % f.fid,
                    min(1.0, n / 4),
                    "drop",
                    chips,
                    hard=True,
                    events_out=events_out,
                )
        for b in [f for f in tank if f.cls in ("toad", "dragon")]:
            seats = {
                x.seat
                for x in self._flashes
                if abs(x.x - b.x) < CONVERGE_RADIUS and abs(x.y - b.y) < CONVERGE_RADIUS
            }
            if len(seats) >= (converge_seats or CONVERGE_SEATS):
                self._fire(
                    out,
                    tick,
                    "converge:%d" % b.fid,
                    min(1.0, len(seats) / 6),
                    "band check",
                    chips,
                    events_out=events_out,
                )
        for k in list(self._held):
            self._held[k] -= 1
            if self._held[k] <= 0:
                del self._held[k]
        return out

    @staticmethod
    def _volley_cost(bet, w, n_t):
        mult = w.mult if w else 1.0
        return max(1, int(round(bet * mult * n_t)))

    def _eval(self, f, bet, chips, w, n_t=None):
        mult = w.mult if w else 1.0
        if n_t is None:
            n_t = (w.count if w and w.count else 1)
        dps = DMG_CUT * mult
        # Per-target cost share: bet*mult buys DMG_CUT*mult damage, so damage per chip
        # (and therefore RTP on a clean kill) is independent of weapon mult and bet.
        ct = max(1e-9, bet * mult)
        volley = self._volley_cost(bet, w, n_t)
        cap = max(volley, int(chips * self.cost_cap_frac))
        shots = max(1, min(self.commit_horizon, cap // volley))
        p = f.p_kill(dps * shots)
        # Expected bullets paid when stopping on kill after at most `shots` bullets.
        exp_bullets = sum(1.0 - f.p_kill(dps * k) for k in range(shots))
        cost = max(ct * exp_bullets, 1e-9)
        # Payout on base bet only (Section 3 invariant).
        return p * (bet * f.odds) - cost, cost, p

    def _shadow(self, w, tick, bet, best):
        rem = max(0, w.ready_at - tick)
        return best * bet * rem * self.shadow_discount if rem and best > 0 else 0.0

    def step(
        self,
        *,
        tick,
        tank,
        weapons,
        chips,
        bet,
        sess,
        flashes=None,
        kills=0,
        boss_in_band=False,
        events_out=None,
        seat_count=None,
    ):
        self.last_events = []
        if chips < 1 or tick - sess.started > sess.max_ticks:
            return None
        if chips >= sess.target_chips:
            return None
        if chips <= sess.start_chips * (1 - sess.stop_loss_frac):
            return None
        eff_converge = None
        if seat_count is not None:
            eff_converge = min(CONVERGE_SEATS, max(2, min(12, int(seat_count)) - 1))
        ev = self.score_patterns(
            tick, tank, flashes or [], kills, chips, events_out=events_out, converge_seats=eff_converge
        )
        self.last_events = ev
        if any(e.name in ("lull", "depletion") for e in ev) and not boss_in_band:
            self._ratios.append(0.0)
            return None
        exclude = {int(e.name.split(":")[1]) for e in ev if e.name.startswith("overkill:")}
        # Drop fish we already committed a shot to inside the refire window.
        fresh = [
            f
            for f in tank
            if f.fid not in exclude
            and tick - self._last_shot_tick.get(f.fid, -10**9) >= self.refire_ticks
        ]
        if not fresh:
            # Everything is already being shot at. Hold fire rather than double-tap.
            live = {f.fid for f in tank}
            for fid in list(self._last_shot_tick):
                if fid not in live:
                    del self._last_shot_tick[fid]
            return None
        cand = fresh
        if not cand:
            return None
        best, scored = 0.0, []
        for f in cand:
            e, c, p = self._eval(f, bet, chips, None)
            r = e / c
            best = max(best, r)
            scored.append(
                Shot(
                    target_id=f.fid,
                    weapon=None,
                    bet=bet,
                    ev=e,
                    ratio=r,
                    p_kill=p,
                    mult=1.0,
                    cost=self._volley_cost(bet, None, 1),
                    targets=1,
                )
            )
        for w in [x for x in weapons if x.ready_at <= tick]:
            shadow = self._shadow(w, tick, bet, best)
            n_t = min(w.count, len(cand)) if w.count else 1
            volley = self._volley_cost(bet, w, n_t)
            if volley > chips:
                continue
            for f in cand:
                e, c, p = self._eval(f, bet, chips, w, n_t)
                if e > shadow:
                    scored.append(
                        Shot(
                            target_id=f.fid,
                            weapon=w.name,
                            bet=bet,
                            ev=e,
                            ratio=e / c,
                            p_kill=p,
                            cooldown=w.cooldown,
                            mult=w.mult,
                            cost=volley,
                            targets=n_t,
                        )
                    )
        for e in [x for x in ev if x.name.startswith("converge:")]:
            fid = int(e.name.split(":")[1])
            for s in scored:
                if s.target_id != fid:
                    continue
                s.ratio *= (
                    (1 + self.converge_bonus)
                    if s.p_kill >= self.fresh_pk
                    else (1 - self.converge_penalty)
                )
        scored.sort(key=lambda s: (s.ratio, s.p_kill), reverse=True)
        top = scored[0]
        best = max(best, top.ratio)
        self._ratios.append(best)
        self._cold_run = self._cold_run + 1 if best < self.theta else 0
        if self._armed and self._cold_run >= self.cold_ticks:
            self._armed = False
        elif not self._armed and best > self.theta * self.rearm:
            self._armed, self._cold_run = True, 0
        if not self._armed or top.ratio <= self.theta:
            return None
        # Never inflate top.bet: bet is the base bet used for payout.
        self._last_shot_tick[top.target_id] = tick
        live = {f.fid for f in tank}
        for fid in list(self._last_shot_tick):
            if fid not in live and tick - self._last_shot_tick[fid] > 120:
                del self._last_shot_tick[fid]
        return top
