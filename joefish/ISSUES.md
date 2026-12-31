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

## ISSUE-026 - Press-Failure Isolation & Overfire Latch
- **Priority:** High
- **Status:** Resolved
- **Affected Files:** `joefish/src/engine.py`
- **Resolution:** A failed press (main shot or anchor probe) is a refused shot with `fire_off()`, not a dead session; ledger reconcile against the per-read spend window latches `overfire_latched`, releases, and halts the session on unaccounted spend instead of warning and continuing.

## ISSUE-027 - Spend-Window Reconcile & Calibration Shot Lock
- **Priority:** High
- **Status:** Resolved
- **Affected Files:** `joefish/src/ledger.py`, `joefish/src/costcal.py`, `joefish/src/controls.py`
- **Resolution:** Reconcile compares confirmed HUD delta against the per-read spend window (consumed each read); calibration holds the shot lock for the whole sweep via `aim_and_shot(_lock=...)`; `aim()` is owner-gated mid-shot.

## ISSUE-028 - Table-Condition Gate (PLAY/THROTTLE/LEAVE)
- **Priority:** High
- **Status:** Resolved
- **Affected Files:** `joefish/src/table_state.py`, `joefish/src/engine.py`
- **Resolution:** `table_state.py` evaluates seat occupancy, fish density, boss pressure, own hit rate, z/RTP and jackpot ratio into PLAY/THROTTLE/LEAVE, wired into the bot loop with pending-skip (1 s in-flight window), a per-minute wager cap (20% of balance), and a freshness-safe throttle (halved shot frequency, never mid-confirmation wager changes). Depletion throttles sparse tables; only an empty table leaves.

## ISSUE-030 - Field Geometry Preflight Validation (OCR Negative Controls)
- **Priority:** Medium
- **Status:** Resolved
- **Affected Files:** `joefish/src/fieldvalid.py`, `joefish/src/engine.py`, `joefish/src/config_valid.py`, `joefish/config.yaml`, `joefish/README.md`
- **Resolution:** With `auto_field: true` (default false) the loop OCR-confirms the profile geometry before adopting it: the balance rect must read AND shifted control crops must not read the same value. On refusal the bundled geometry snapshot is restored. The validator never raises; a reader exception is a refusal, not a crash.

## ISSUE-031 - Field ROI Memory & Self-Tuning (+ Daemon Mirror)
- **Priority:** Medium
- **Status:** Resolved (tuning off by default; A/B verdict inconclusive)
- **Affected Files:** `joefish/src/fieldmem.py`, `joefish/src/selflearn.py`, `joefish/src/ledger.py`, `joefish/src/engine.py`, `joefish-electron/engine-daemon/src/engine/{fieldmem,selflearn,fieldvalid}.py`, `joefish-electron/engine-daemon/src/daemon.py`, `joefish-electron/tools/verify/tuner_ab.py`
- **Resolution:** Per-table-state ROI memory (`state_key` over seats/density/jackpot-or-bosses/regime, shrunk toward break-even; unknown buckets stay neutral at 1.0) attributed on confirmed reads. 1+1 self-tuning over `ev_floor`/`min_gap_ms`/`max_per_sec`/`hysteresis`/`still_px` (bot, `self_tune` default false) and daemon thresholds `theta`/`cold_ticks`/`rearm`/`fresh_pk`/`cost_cap_frac` (daemon, opt-in `selfTune` reset flag so JS-mirror parity is preserved by default); every candidate clamped to the validated range. `Ledger.z()` now uses the modelled (probe-free) shot count. Daemon mirror validates step payloads with structural checks plus odds/mu sensitivity and position-independence controls when the caller passes `validateFields`. Paired A/B on the deterministic sim (24 seeds x 1500 ticks): win/loss/tie 8/6/10, sign test p=0.79 - inconclusive, so tuning stays off.

## ISSUE-032 - Field Fallback Repair, Window Scoring & Decidable A/B
- **Priority:** Medium
- **Status:** Resolved (per-knob A/B inconclusive; tuning stays off)
- **Affected Files:** `joefish/src/engine.py`, `joefish/src/selflearn.py`, `joefish/tests/test_issue32_field_repair.py`, `joefish-electron/engine-daemon/src/daemon.py`, `joefish-electron/engine-daemon/src/engine/fieldvalid.py`, `joefish-electron/engine-daemon/src/engine/selflearn.py`, `joefish-electron/engine-daemon/tests/test_field_learning.py`, `joefish-electron/tools/verify/tuner_ab.py`
- **Resolution:** Refusal now falls back to `bundled_geometry()` (profile-shaped mapping from the bundled GAME constants; `foreign_cannons` list form is Observer-compatible) after a rect-repair attempt that adopts the first OCR proposal passing the negative controls; preflight capture is deadline-bounded (1.5 s). Bot tuning scores the wager window (100*returned/wagered delta, `TUNE_MIN_WAGER=5` floor, thin windows carry over unscored) instead of cumulative session RTP; daemon tuning likewise skips windows under `TUNE_MIN_SHOTS=8` shots and `_attribute` ages a stalled pending shot out after 30 stalled calls. Daemon payload odds are bounded in odds space (`hp/rtp`, not hp). `SelfTuner.propose` honours an optional `knobs` restriction. Per-knob A/B (24 seeds x 1500 ticks, min-shots windows, bet-normalised score): theta 6/9/9 p=0.61, fresh_pk 0/0/24 p=1.0, cost_cap_frac 4/10/10 p=0.18 - all inconclusive, no knob met p<0.10 with positive mean, so `self_tune` remains off by default.

## ISSUE-033 - Field-Memory Veto, Inert-Knob Verdict & Verify Runner
- **Priority:** Medium
- **Status:** Resolved
- **Affected Files:** `joefish/src/engine.py`, `joefish/src/fieldmem.py`, `joefish/tests/test_issue32_field_repair.py`, `joefish/tests/test_issue33_field_veto.py`, `joefish/requirements.txt`, `joefish-electron/engine-daemon/src/engine/fieldmem.py`, `joefish-electron/tools/verify/tuner_ab.py`, `scripts/verify_all.sh`, `.github/workflows/tuner-ab.yml`, `docs/LIVE-CHECK-auto-field.md`
- **Resolution:** The memory now changes behaviour: a known-bad bucket (`mult < FIELD_VETO=0.85`) demotes PLAY to THROTTLE with a `field roi` reason and status note, attributed under the pre-veto action so the bucket can rehabilitate; `fieldmem.save()` also runs in the loop `finally` block, not only on the 20 s timer. Two prerequisites made the veto reachable at all: `FieldMemory.roi()` now shrinks net ROI `(returned - wagered)` instead of a gross payout ratio (with gross math `mult` could never fall below 1.0 and no sub-1.0 threshold could ever fire), in both bot and daemon copies. The A/B harness reports `inert` when wins+losses <= max(1, n//10): `fresh_pk` re-verified 0/0/24 -> inert (it moves no outcome without a boss-heavy detector), distinct from inconclusive. `scripts/verify_all.sh` runs compileall, both pytest suites, Electron unit tests, renderer/version pins, a hard pytest-asyncio collection gate (dependency now declared in `joefish/requirements.txt`; the Issue-32 repair tests run as real async tests), the tuner selfcheck, and the per-knob sweep with inert as SKIP (`--fast` skips the sweep). A scheduled weekly workflow (`.github/workflows/tuner-ab.yml`) runs the sweep and fails only on `harmful`. `docs/LIVE-CHECK-auto-field.md` is the live-run checklist including the overfire accounting check and file-deletion rollback.

## ISSUE-034 - Veto-Rate Metric, Trace & Advisory Daemon Veto
- **Priority:** Medium
- **Status:** Resolved
- **Affected Files:** `joefish/src/engine.py`, `joefish/src/panel.py`, `joefish/ui/index.html`, `joefish/ui/app.js`, `joefish/tests/test_issue34_veto_rate.py`, `docs/LIVE-CHECK-auto-field.md`, `joefish-electron/engine-daemon/src/daemon.py`, `joefish-electron/engine-daemon/tests/test_field_learning.py`, `joefish-electron/app/electron/main.cjs`, `joefish-electron/app/dist/assets/section3-bridge.js`
- **Resolution:** Bot: every loop decision appends to a 200-deep veto window (`veto`/`veto_rate` in engine status, reset per session) rendered as a colour-thresholded tile (amber >=10%, red >=25%) in the FastAPI run tab, plus a 2 s-sampled trace (`push_trace`, cap 600) plotted in the Learning tab via `/api/veto_trace`. The denominator is all decisions, so the tile answers "how much firing is memory suppressing", not "how often memory would fire". Daemon mirror is advisory by default (`vetoFields` live-flippable per step, Ctrl+Shift+E in the overlay): it computes the same bucket multiplier, records the window, reports `vetoed`/`vetoRate`/`vetoEnforced`, and nulls the shot only when enforcement is on - so JS-mirror parity is preserved untouched (365/365). Also fixed: normal step responses now actually carry `fieldValid`/`fieldState` (that edit was guard-skipped in the original apply; the panel previously only received them on the field-invalid path). The live checklist now reads the tile thresholds instead of counting log lines.

## ISSUE-035 - Bucket Decay (Half-Life Weighting)
- **Priority:** Medium
- **Status:** Resolved
- **Affected Files:** `joefish/src/fieldmem.py`, `joefish-electron/engine-daemon/src/engine/fieldmem.py`, `joefish/tests/test_issue34_veto_rate.py`, `joefish-electron/engine-daemon/tests/test_field_learning.py`
- **Resolution:** Each bucket carries a wall-clock `ts` (stamped on `note()`, preserved on save; pre-decay files load with `ts` = load time). `roi()`/`known()`/`mult()` decay both sides by `0.5 ** (age / HALF_LIFE_S)` with `HALF_LIFE_S = 6h`, so age alone pulls a bucket to the break-even prior, expiry returns `mult` to neutral 1.0, and a fresh note re-stamps the whole bucket. The freshness guard is `ts is None` (0.0 is a legitimate epoch stamp and must age). Tests re-based on net-ROI semantics: fresh bad bucket vetoes, expiry, neutral return, ROI drift to prior, re-stamp, legacy load ageing - on both copies.

## ISSUE-036 - Field Boost (Known-Good Bucket Pacing)
- **Priority:** Medium
- **Status:** Resolved
- **Affected Files:** `joefish/src/engine.py`, `joefish/src/controls.py`, `joefish/tests/test_issue36_boost.py`
- **Resolution:** `FIELD_BOOST = 1.4` applies while the pre-decision bucket multiplier exceeds `FIELD_BOOST_MIN = 1.15` (which implies a known bucket): `Controls.pace(book, rng, mult)` shortens the cadence sleep by the clamped multiplier ([0.5, 2.0], hold pause unscaled) and the table THROTTLE skip is bypassed. Note the originating status claimed boost had landed earlier - it had not (`FIELD_BOOST` and the pace multiplier did not exist); implemented here with tests pinning the constant range, the shortened sleep, and clamp behaviour. Whether x1.4 is the right magnitude still needs a live dry run; the A/B sim has no wall clock and cannot measure it.

## ISSUE-037 - Coverage Gates: Overfire Pins, Eval Properties, mypy, Mutation CI
- **Priority:** Medium
- **Status:** Resolved
- **Affected Files:** `joefish/tests/test_issue37_overfire.py`, `joefish/tests/test_issue34_veto_rate.py`, `joefish-electron/engine-daemon/tests/test_eval_properties.py`, `joefish-electron/engine-daemon/requirements.txt`, `SECURITY.md`, `mypy.ini`, `.github/workflows/mutation.yml`, `scripts/apply_coverage_gates.sh`
- **Resolution:** Overfire tests pin the consumed spend window (fails closed once with OVERFIRE + counts, next read passes, probes count as spend). Decay extras appended to Issue-34 tests (epoch-0 ageing regression, ts=None unstamped, ROI bounded below by -1, ts round-trip, good-bucket boost). Daemon `_eval` properties via hypothesis (bet-neutral ratio to 1e-9, p_kill monotone, cost > 0, volley >= 1; hypothesis added to daemon test requirements, per-example temp dirs instead of the tmp_path fixture). `mypy.ini` scopes the four money modules - clean on first run. Weekly mutation workflow runs mutmut over `rules_engine.py`. `SECURITY.md` added (hash-pin path corrected to `joefish-electron/tools/bin/tool-hashes.json`). Numbering note: the originating paste numbered these 35-38 against its own series; mapped here to 036/037 to follow this file's sequence.

## ISSUE-038 - Panel Panic Wiring & Live Session Run Sheet
- **Priority:** Medium
- **Status:** Resolved
- **Affected Files:** `joefish/src/panel.py`, `joefish/ui/app.js`, `joefish/tests/test_issue38_panic_panel.py`, `docs/LIVE-SESSION-RUN-SHEET.md`, `docs/LIVE-CHECK-auto-field.md`
- **Resolution:** The run sheet's F8 panic did not exist in the bot panel (`Engine.panic()` was unwired). Added `POST /api/panic` (release-before-stop per Hard Rule #6), an F8 keydown handler in `ui/app.js`, and a `firing` flag on `/api/status` so teardown is checkable from the panel. `docs/LIVE-SESSION-RUN-SHEET.md` is the full phased procedure (preflight, geometry, read integrity, accounting, soak with hard stop conditions, teardown, analysis, decision matrix); the rollback ladder is corrected to mark rungs 3-4 (`FIELD_BOOST_MIN`, `MIN_WAGER`) as code constants requiring edit + restart. The earlier live-check sheet cross-links to it as the preflight subset.

## ISSUE-039 - Reconcile Attribution, MIN_WAGER Evidence Bar, ts Default
- **Priority:** High
- **Status:** Resolved
- **Affected Files:** `joefish/src/ledger.py`, `joefish/src/engine.py`, `joefish/src/fieldmem.py`, `joefish-electron/engine-daemon/src/engine/fieldmem.py`, `joefish/tests/test_issue37_overfire.py`, `joefish/tests/test_issue33_field_veto.py`, `joefish/tests/test_issue34_veto_rate.py`, `joefish-electron/engine-daemon/tests/test_field_learning.py`, `joefish/config.yaml`, `docs/LIVE-CHECK-auto-field.md`
- **Resolution:** From the reconciled external review (finding 7, B, ts default; G and the decay-lapse assessed, no change needed): (7) `Ledger.reconcile` now takes `resolved=` - an unattributed read with delta <= 0 (e.g. a false-high OCR digit) retains the spend window instead of clearing it, so over-fire evidence survives a bad read and the next attributable/excess read still trips the latch; engine passes `_resolved` from `on_confirmed_read`. (B) `MIN_WAGER` raised 25 -> 100 in both fieldmem copies: at 25 a single 5x kill (roi +1.54) slammed mult to its ceiling and a blank 25 vetoed (roi -0.385); buckets now need 100 decayed wager of evidence before they can move a multiplier. (ts) `_rec()` defaults `ts` to `time.time()` (was epoch 0.0, inconsistent with load) and `load()` preserves a legitimately stamped 0.0 via an explicit None check. G assessed already-handled: the boost bypass (`not _boost_active` in throttle_skip) lifts any THROTTLE including depletion; LEAVE (empty table / z-floor) is deliberately not liftable. Decay-lapse assessed by-design: buckets re-stamp on every attributed note, so play keeps them fresh; expiry to neutral only after hours idle. Tuner demoted in the config comment (experimental, keep off unless A/B clears p<0.10).

