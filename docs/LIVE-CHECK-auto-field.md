# Live check: auto_field and field memory

> Full-session procedure (phases, stop conditions, rollback ladder):
> `docs/LIVE-SESSION-RUN-SHEET.md`. This sheet is the preflight subset.

Run on a table with a real balance. `auto_field: false`, `self_tune: false`,
`dry` off only after step 3.

## Before

- [ ] `python3 -m pytest -q joefish` green, including `test_issue32_field_repair`
- [ ] `python3 joefish-electron/tools/patch/patch_renderer.py --check` clean
- [ ] `python3 tools/verify/tuner_ab.py --selfcheck` reports `"deterministic": true`
- [ ] `fields/<slug>.json` backed up or deleted
- [ ] F8 panic tested once before any live shot

## 1. Preflight, auto_field on, dry

Expect exactly one of these in the log, and nothing else:

| Log line | Meaning | Action |
| --- | --- | --- |
| `field geometry confirmed by OCR negative control` | bundled rect is good | continue |
| `field rect replaced by OCR proposal (...)` | rect was bad, proposal validated | continue, watch balance reads |
| `field validation refused (...); bundled geometry restored` | neither rect passed | continue on bundled geometry |

Abort if all three appear across restarts (flapping), or if
`no frame for preflight` repeats — the adapter is not returning frames.

## 2. Balance reads

For 60 s dry, confirm on the panel (`ctrl+shift+F`):

- [ ] balance ticks upward/downward with real play, not stuck at one value
- [ ] no `read` refusals with `segments`/`low margin` in bulk
- [ ] `field roi` appears in the table reasons only after ~25 wagered in a bucket

## 3. Accounting, live

Run 10 minutes live. **`overfire_events` must stay 0** — check `returns.jsonl`
at the end, not the panel:

```bash
tail -1 returns.jsonl | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["overfire_events"], d["unaccounted_spend"])'
```

Abort immediately on any non-zero `overfire_events` or `unaccounted_spend > 0`.
An overfire latches and halts by design; a second one after a restart means the
geometry or `shot_hold_s` is wrong, not the gates.

## 4. Memory and veto

- [ ] buckets accumulate: `fields/<slug>.json` grows in `n` and `wagered`
- [ ] a bucket reaches known (wagered ≥ 25) within ~30 min
- [ ] **field veto** tile stays under 10% (grey); amber 10–25% means a live
  bucket is genuinely bad; red above 25% means it is stale or over-fitted —
  stop and let decay clear it, or raise `MIN_WAGER`

## 5. Rollback

`auto_field: false` and delete `fields/<slug>.json`. The veto reads that file;
an emptied file returns `mult()` to 1.0 for every bucket, so deleting is the
whole rollback — no code change needed.

## Verify

```bash
bash scripts/verify_all.sh          # full, includes the async gate and sweep
bash scripts/verify_all.sh --fast   # skips the sweep
```

Expected on this tree: pytest-asyncio gate PASS (dependency declared in
`joefish/requirements.txt`), `fresh_pk` SKIP (inert), `theta` and
`cost_cap_frac` PASS (inconclusive).

Two honest caveats: `fresh_pk` can only be measured on ticks with a boss in the
tank, so a boss-heavy detector is the real fix and the inert verdict is a flag
to build one, not a conclusion that the knob is useless. And the veto now reads
a file that grows monotonically — with `MIN_WAGER = 25` a single unlucky
30-wager bucket can suppress PLAY for a long stretch, which is why the
checklist has you watch the veto rate rather than assume it. (Attribution under
the pre-veto action lets such a bucket rehabilitate over time, but slowly.)
