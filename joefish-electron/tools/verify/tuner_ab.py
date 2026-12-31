#!/usr/bin/env python3
"""Paired A/B for the self-tuner, on the deterministic tick sim.

Same seed, same starting chips, two arms: tuning off and tuning on. Arms differ
by nothing else, so the chip delta is attributable. Reports a paired mean, a
win/loss/tie split and an exact two-sided sign test; a mean alone is not
evidence at these sample sizes.

  python tools/verify/tuner_ab.py --seeds 24 --ticks 1500
  python tools/verify/tuner_ab.py --seeds 24 --selfcheck
  python tools/verify/tuner_ab.py --seeds 24 --fail-on-harmful   # CI
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import statistics
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, "..", "..", "engine-daemon", "src"))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from agent.detector_sim import SimDetector            # noqa: E402
from agent.tick import boss_in_band, make_weapons     # noqa: E402
from engine.profiles import bet_for, load as load_profile   # noqa: E402
from engine.rules_engine import RulesEngine, Session  # noqa: E402
from engine.selflearn import SelfTuner                # noqa: E402

KNOB_ATTRS = {
    "theta": "theta",
    "cold_ticks": "cold_ticks",
    "rearm": "rearm",
    "fresh_pk": "fresh_pk",
    "cost_cap_frac": "cost_cap_frac",
}


def _engine_knobs(eng):
    return {k: getattr(eng, a) for k, a in KNOB_ATTRS.items()}


def _apply(eng, knobs):
    for k, a in KNOB_ATTRS.items():
        setattr(eng, a, knobs[k])


def arm(seed, ticks, tune, verdict, tune_every, knob=None, min_shots=8):
    """One arm of one seed. Deterministic given (seed, ticks, tune)."""
    prof = load_profile(verdict)
    with tempfile.TemporaryDirectory() as td:
        eng = RulesEngine(
            theta=prof["theta"],
            log_path=os.path.join(td, "pattern-log.jsonl"),
            disabled_path=os.path.join(td, "disabled.json"),
        )
        det = SimDetector(seed=seed)
        weapons = make_weapons()
        start = det.chips()
        sess = Session(start_chips=start, target_chips=10 ** 15, max_ticks=ticks)
        tuner = SelfTuner(_engine_knobs(eng), path=os.path.join(td, "tune.json"),
                          rng=random.Random(seed)) if tune else None
        shots = tuned = win_shots = 0
        profit = win_profit = 0.0
        last_tune, last_chips = 0, start
        if knob and tuner is not None:
            tuner.knobs = (knob,)
        for tick in range(ticks):
            chips = det.chips()
            if tuner is not None and tick - last_tune >= tune_every and win_shots >= min_shots:
                last_tune = tick
                score = 100.0 * win_profit / max(1, win_shots) / max(1.0, bet_for(chips))
                win_profit, win_shots = 0.0, 0
                applied = tuner.observe(score)
                if applied:
                    _apply(eng, applied)
                    tuned += 1
                elif tuner.candidate is None:
                    tuner.propose()
            tank, _obs, flashes, kills = det.sample(tick)
            shot = eng.step(
                tick=tick, tank=tank, weapons=weapons, chips=chips, bet=bet_for(chips),
                sess=sess, flashes=flashes, kills=kills,
                boss_in_band=boss_in_band(tank, eng),
            )
            eng.settle(tick, chips)
            if shot is None:
                last_chips = chips
                continue
            shots += 1
            det.fire(shot)
            d = det.chips() - chips
            profit += d
            win_profit += d
            win_shots += 1
            last_chips = chips
            if shot.weapon:
                w = next(x for x in weapons if x.name == shot.weapon)
                w.ready_at = tick + w.cooldown
        return {
            "start": start,
            "end": det.chips(),
            "shots": shots,
            "tuned": tuned,
            "knobs": _engine_knobs(eng),
        }


def sign_p(wins, losses):
    """Exact two-sided binomial sign test."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def selfcheck(ticks=200):
    a = arm(5, ticks, False, "NUMERIC", 60)
    b = arm(5, ticks, False, "NUMERIC", 60)
    ok = a["end"] == b["end"] and a["shots"] == b["shots"]
    tuned = arm(5, ticks, True, "NUMERIC", 60)
    return {
        "deterministic": ok,
        "tuner_changed_something": tuned["tuned"] > 0 or tuned["knobs"] != a["knobs"],
        "off_knobs": a["knobs"],
        "on_knobs": tuned["knobs"],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=16)
    ap.add_argument("--ticks", type=int, default=1200)
    ap.add_argument("--tune-every", type=int, default=60)
    ap.add_argument("--verdict", default="NUMERIC")
    ap.add_argument("--json", default="")
    ap.add_argument("--knob", default=None,
                    choices=["theta", "cold_ticks", "rearm", "fresh_pk", "cost_cap_frac"])
    ap.add_argument("--min-shots", type=int, default=8)
    ap.add_argument("--selfcheck", action="store_true")
    ap.add_argument("--fail-on-harmful", action="store_true")
    args = ap.parse_args()

    if args.selfcheck:
        res = selfcheck(args.ticks)
        print(json.dumps(res, indent=2))
        return 0 if res["deterministic"] and res["tuner_changed_something"] else 1

    rows, deltas = [], []
    for seed in range(1, args.seeds + 1):
        off = arm(seed, args.ticks, False, args.verdict, args.tune_every, args.knob, args.min_shots)
        on = arm(seed, args.ticks, True, args.verdict, args.tune_every, args.knob, args.min_shots)
        d = on["end"] - off["end"]
        deltas.append(d)
        rows.append({"seed": seed, "off": off["end"], "on": on["end"], "delta": d,
                     "shots_off": off["shots"], "shots_on": on["shots"], "tuned": on["tuned"]})
        print(f"seed {seed:>3}  off {off['end']:>8}  on {on['end']:>8}  delta {d:>+8}"
              f"  shots {off['shots']}/{on['shots']}  tunes {on['tuned']}")

    wins = sum(1 for d in deltas if d > 0)
    losses = sum(1 for d in deltas if d < 0)
    ties = len(deltas) - wins - losses
    # A knob that never moves the outcome is inert, not inconclusive: it cannot
    # be judged by a sign test and should not read as "nearly significant".
    inert = len(deltas) > 0 and (wins + losses) <= max(1, len(deltas) // 10)
    mean = statistics.fmean(deltas) if deltas else 0.0
    p = sign_p(wins, losses)
    if inert:
        verdict = "inert"
    elif p < 0.10 and mean > 0:
        verdict = "adopt"
    elif p < 0.10 and mean < 0:
        verdict = "harmful"
    else:
        verdict = "inconclusive"

    print("\n== summary ==")
    print(f"pairs {len(deltas)}  mean {mean:+.2f}  median {statistics.median(deltas):+.2f}")
    print(f"win/loss/tie {wins}/{losses}/{ties}  sign test p={p:.4f}")
    print(f"verdict: {verdict}")
    if inert:
        print("  inert: this knob never altered a single outcome - judge it on a"
              " boss-heavy detector before tuning it")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"rows": rows, "mean": mean, "p": p, "wins": wins,
                       "losses": losses, "ties": ties, "verdict": verdict}, fh, indent=2)
        print(f"wrote {args.json}")

    if args.fail_on_harmful and verdict == "harmful":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
