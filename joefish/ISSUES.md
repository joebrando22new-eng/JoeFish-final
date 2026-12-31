1  prep.py: crop preprocessing (upscale, CLAHE, Otsu, dilate, projection)
2  readverify.py: anchor/delta confirm, dual causal decoders, topology
3  digits/ template bootstrap + 6 recorded fixtures
4  delete hold_q from learn.py; construct Duty
5  contend.py + fill.py
6  duty.py; gate the fire path
7  delete contested() from aim.py; replace with lifetime gate
8  registry.py + tables/_base.yaml + 3 profiles + fail-closed validation
9  target band in aim.py (min/max, inclusive)
10 stake ladder in budget.py (largest <= wager, never below min)
11 ceiling.py; wire redemption guard
12 occupancy gate (min_seats from profile)
13 --anchor CLI + arm-on-delta exam state machine
14 ledger schema: contention_s, distance_px, gun, outcome resolution
15 refusal-reason audit across all refusal sites
16 HSV base/override merge + hue 0..179 validation
17 status gates: live / shadow / unprofiled / avoid
18 tier-1 invariant tests (one per invariant, must be 100%)
19 README key table + .env.example
20 delete dead paths, run full suite, final audit

---

## ISSUE-021 — Overlapping Repository Entry Points (Architecture A vs Architecture B)
- **Priority:** Critical
- **Status:** Resolved (`consolidate/joefish-v2`)
- **Affected Files:** `harness/app_gui.py`, `harness/cli.py`, `joefish/app.py`, `joefish/run.py`
- **Resolution:** Documented zero cross-imports in `ARCHITECTURE.md` and `ENTRYPOINTS.md`. Designated Architecture A (root 9-package engine) as authoritative; preserved `joefish/` intact as a separate legacy browser agent.

## ISSUE-022 — Reference Specs vs Production Modules under `joefish/docs/spec/`
- **Priority:** High
- **Status:** Resolved (`consolidate/joefish-v2`)
- **Affected Files:** `joefish/docs/spec/{ceiling,contend,duty,fill,prep,readverify,registry}.py`
- **Rule:** Files under `joefish/docs/spec/` are earlier reference specifications and MUST NOT be edited as production source code (`joefish/src/` is active).

## ISSUE-023 — `best_table()` Fallback Bug & Unweighted RTP in `joefish/src/`
- **Priority:** High
- **Status:** Resolved (`consolidate/joefish-v2`)
- **Affected Files:** `joefish/src/returns.py`, `joefish/src/ledger.py`
- **Resolution:** Repaired `best_table()` fallback from `min()` to `max()` over non-`"drop"` tables; exposed `wager_weighted_rtp()` in `Ledger.summary()`.

## ISSUE-024 — Heavy-Tail CUSUM Calibration & Out-of-Sample Experiment Validation
- **Priority:** High
- **Status:** Resolved (`consolidate/joefish-v2`)
- **Affected Files:** `policy/cusum.py`, `telemetry/history_store.py`, `tools/recursive_tuner.py`
- **Resolution:** Added unified `ChangeDetector` protocol (`BernoulliCusum`, `GaussianCusum`, `EwmaDetector`), append-only UUID observations + non-destructive corrections, and held-out train/val/test experiment gating.

## ISSUE-025 - Bounded Shot (Over-Firing via Held Button)
- **Priority:** Critical
- **Status:** Resolved (`fix/bounded-shot`)
- **Affected Files:** `joefish/src/controls.py`, `joefish/src/engine.py`, `joefish/src/ledger.py`, `joefish/src/duty.py`, `joefish/src/config_valid.py`, `joefish/config.yaml`
- **Resolution:** `Controls.aim_and_shot()` makes every shot a bounded press with unconditional release (`finally`) and a hard hold ceiling; the anchor probe is duty/ledger-accounted via `Ledger.probe()`; wager taps serialize on the shot lock; `Duty` counts real presses via `note_press()`; `Ledger.reconcile()` fails closed when confirmed HUD spend exceeds accounted pending wagers. `shot_hold_s` (default 0.08 s) is validated in `(0, 0.5]` and documented in the README key table.

