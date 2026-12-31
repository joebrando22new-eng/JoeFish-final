# Live session run sheet — auto_field, field memory, boost

Operational procedure. Follow phases in order; do not skip a gate. Every
threshold here is a stop condition, not a suggestion.

Scope: `joefish/` (the Python bot). The Electron app has its own advisory-only
veto and is out of scope for this sheet.

Baseline assumption: `auto_field: true`, `self_tune: false`, minimum ladder rung.

---

## Phase 0 — Pre-flight (no game window yet)

- [ ] `git log --oneline -1` recorded below. You will want it for the write-up.
- [ ] `python3 -m pytest -q joefish` — all green, `test_issue32`..`test_issue38` present.
- [ ] `python3 joefish-electron/tools/patch/patch_renderer.py --check` — clean.
- [ ] `bash scripts/verify_all.sh --fast` — no FAIL rows. SKIP rows are acceptable.
- [ ] `mypy` — clean on the scoped money modules.
- [ ] Panic path tested: start a dry run, press `F8`, confirm the log shows a
      release before `stopped` and that `firing` is false in `/api/status`.
- [ ] `fields/golden_toad.json` backed up to `fields/golden_toad.json.bak`, or
      deleted if you want a clean memory.
- [ ] `returns.jsonl` copied aside — the overfire check reads only new rows.

Record:

    HEAD:            ______________________
    Start balance:   ______________________
    Stake rung:      ______________________
    Table:           ______________________
    Operator:        ______________________
    Time started:    ______________________

## Phase 1 — Geometry pre-flight (dry, 2 minutes)

`auto_field: true`, dry run on. Watch the log only; ignore the preview.

Exactly one of these must appear, once:

| Line | Meaning | Go? |
| --- | --- | --- |
| `field geometry confirmed by OCR negative control` | bundled rect is credible | yes |
| `field rect replaced by OCR proposal (...)` | rect was wrong, a proposal passed the controls | yes, but read Phase 2 carefully |
| `field validation refused (...); bundled geometry restored` | neither rect passed | yes, on bundled geometry — but treat balance reads as suspect |

Stop immediately if:

- `no frame for preflight` appears and the loop never starts — adapter problem, not geometry.
- All three appear across two consecutive starts — the geometry is flapping; fix before live.
- `field preflight capture error` repeats — adapter `screenshot()` is failing.

## Phase 2 — Read integrity (dry, 5 minutes)

The bot is blind if the balance read is wrong. Confirm on the panel:

- [ ] Balance value moves with real play and settles when you stop.
- [ ] `read` refusals are not dominated by `segments`, `low margin`, or `topology`
      — a handful is normal, a stream means the rect is off.
- [ ] `accuracy` for the classes you actually see is above 0.5 and drifting up.

Abort if balance stays frozen for 60 s while fish are being killed, or if the
value is consistently off by a factor (10×, 100×) — that is a rect on the wrong
label and every gate downstream inherits it.

## Phase 3 — Accounting dry, then arm (dry → live)

Still dry:

- [ ] `shots` increases, `spm` is plausible for the stake rung, `z` stays near 0.
- [ ] No `OVERFIRE` line in the log.

Now go live at the **minimum rung**. First live minute:

- [ ] `overfire` stays false in `/api/status`.
- [ ] Balance decreases by roughly `shots × wager` minus returns.
- [ ] No `press error` stream; the occasional one is a refused shot, not a fault.

## Phase 4 — Soak (live, 45-60 minutes)

Watch three numbers at fixed cadence, not continuously:

| Minute | `veto_rate` | `overfire_events` | `z` |
| --- | --- | --- | --- |
| 5 | | | |
| 15 | | | |
| 30 | | | |
| 45 | | | |
| 60 | | | |

Read `veto_rate` off the **field veto** tile (run tab). Read the other two from
`returns.jsonl` after each checkpoint:

    python3 - <<'PY'
    import json, pathlib
    rows = [json.loads(l) for l in pathlib.Path("returns.jsonl").read_text().splitlines() if l.strip()]
    last = rows[-1] if rows else {}
    print({k: last.get(k) for k in ("shots", "overfire_events", "unaccounted_spend", "rtp", "z")})
    PY

Watch the Learning tab's veto-rate trace for shape: a flat line at 0 means the
memory never acts; a rising staircase means buckets are degrading.

### Stop conditions — hard

Stop the session (Stop button, then `F8`) on any of:

| Condition | Threshold | Why |
| --- | --- | --- |
| `overfire_events` | ≥ 1 | accounting and physical shots have diverged |
| `unaccounted_spend` | > 0 | same, quantified in currency |
| `veto_rate` | > 40% for 5 min | memory is suppressing most play; the table is wrong for you |
| `veto_rate` | 0% for 20 min with buckets recorded | memory is inert; something is not attributing |
| `z` | ≤ −3.0 | model says the table is running cold against you |
| Balance | −60% from start | bankroll stop |
| Any `stuck press released at loop top` | more than once per 10 min | release path is degrading |

An overfire latches and halts the session by design. Do **not** just restart —
read the reason string, which carries `delta`, `expected`, and `shots`. A second
overfire after restart means the geometry or `shot_hold_s` is wrong, not the gates.

## Phase 5 — Teardown

- [ ] Stop, wait for `stopped` in the log.
- [ ] Confirm `firing` is false in `/api/status` and the mouse button is not stuck down.
- [ ] Copy `returns.jsonl`, `notes.jsonl`, `fields/golden_toad.json`, and the
      session log to `sessions/<date>/`.
- [ ] Fill the Phase 4 table and the summary below.

## Phase 6 — Post-session analysis

- [ ] `overfire_events` — must be 0. Anything else is a bug report, not a tuning note.
- [ ] RTP vs the modelled value: is the gap within `z` of ±2?
- [ ] Veto rate shape against the trace: did vetoes precede losses, or follow them?
- [ ] Bucket review: `python3 -m json.tool fields/golden_toad.json | head -40` —
      are the buckets that vetoed plausible (crowded, depleted, no jackpot), or noise?
- [ ] `press_failures` from `controls` — nonzero and rising means input timing is marginal.

### Rollback ladder

1. `auto_field: false` — geometry checks stop, memory keeps recording. No restart needed.
2. Delete `fields/golden_toad.json` — veto returns to neutral everywhere. No restart needed.
3. `FIELD_BOOST_MIN` up to 1.25 — boost stops applying on marginal buckets.
   This is a constant in `joefish/src/engine.py`: edit + restart required.
4. Raise `MIN_WAGER` — veto needs more evidence before acting.
   This is a constant in `joefish/src/fieldmem.py`: edit + restart required.

## Summary block

    overfire_events:      ______  (target 0)
    unaccounted_spend:    ______  (target 0.00)
    shots:                ______
    spm:                  ______
    final RTP / z:        ______ / ______
    peak veto_rate:       ______
    buckets known:        ______
    decision:             keep / tune / rollback
    notes:

---

## Appendix A — Decision matrix

| Symptom | Most likely cause | First action |
| --- | --- | --- |
| `overfire` true, `expected` much less than `delta` | button held past the press, or game auto-fire | check `shot_hold_s` ≤ 0.12, then the release path |
| `expected` 0 with nonzero delta | shot not recorded before the read | confirm `aim_and_shot` returned true on the last row |
| Veto rate high, `roi` of vetoing buckets near 0 | `MIN_WAGER` too low, buckets are noise | raise `MIN_WAGER`, review the file |
| Veto rate 0, buckets have `n > 0` | state key mismatch between shot and read | confirm `_last_state_key` is set on the fire path |
| Balance reads frozen | rect on a static label | re-run Calibrate, re-run Phase 1 |
| `spm` far below expectation | duty gap or freshness skips | check `min_gap_ms`, `freshness_ms` |

## Appendix B — What this sheet does not cover

- Electron app behaviour (separate advisory veto, separate panel).
- Multi-attempt campaigns (`/api/attempts/start`) — run those only after a clean
  single-session result.
- `self_tune: true` — no knob has cleared significance yet; leave it off.

## Appendix C — Why the numbers are where they are

`veto_rate` above 40% for five minutes means memory is holding back nearly half
your attempts, which only pays if the buckets are right — so it is a
stop-and-review, not an auto-rollback. `z ≤ −3` is roughly three standard
errors against the modelled RTP; below that the table, not the code, is the
problem. The stuck-press cadence is set at one per ten minutes because a single
stuck release is recovered by the loop-top guard, but a pattern means the guard
is doing the releasing rather than `finally`.

The rollback ladder is ordered by blast radius: config, then memory, then boost
sensitivity, then evidence threshold. Rungs 1–2 back out mid-session with no
restart; rungs 3–4 are code constants and need an edit plus a restart.
