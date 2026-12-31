# 150-improvement pass — status

Legend: **[done]** implemented and verified · **[ready]** wired/configured,
externally blocked from full activation · **[blocked]** needs an external
asset (certificate, upstream sources, native source, hosting, git remote).

## Electron shell & windows
- [done] Window-state persistence, tray with bot controls, GPU fallback switch,
  DPI-scaled picker thumbnails (+5 s source cache)
- [ready] Second-instance focus (already shipped); deep-link argv parsing is
  logged-only pending a link scheme
- [blocked] Per-edition install dirs (would break the shared-`$INSTDIR`
  preservation requirement), mini-HUD auto-exit (UX risk, deliberately not added)

## Security & supply chain
- [done] Self-hosted fonts (zero Google requests), CSP tightened accordingly,
  vendored-tool hash pins, SBOM + SHA256SUMS per release, ASAR integrity
  self-check via fuses, remote-debug surfacing documented in smoke
- [ready] Authenticode signing hook (`JOEFISH_SIGN_PFX`…), signature assert in
  smoke (`JOEFISH_EXPECT_SIGNATURE=1`), signed-manifest publication
- [blocked] Actual signing (no certificate), git signed tags (not a git repo here)

## IPC & validation
- [done] Schema caps + sanitizers for tank/damage/flashes, step rate limiter,
  fire interlock (25 ms), report-path confinement, sim tick cap, structured
  error codes, sender-host pinning, IPC fuzz unit tests

## Python engine
- [done] Rotating file logging, state-dir lock, `events_out` event sink
  (monkeypatch removed), hold telemetry in sim results, daemon robustness
  fuzz checks, pytest suite (8 tests), protocol version handshake, single-
  sourced sim classes/boss budget
- [done] `mypy` clean on `rules_spec.py` + `rules_engine.py` (gated in verify;
  config in `engine-daemon/mypy.ini`)
- [blocked] Non-blocking stdio + sim cancellation (needs threaded daemon;
  sequential loop is deliberate for determinism), full `mypy --strict`
  on the untyped daemon glue

## Section 3 rules & live CV
- [done] Posterior-scaled live HP, opt-in posterior persistence (7-day TTL),
  shadow agree/disagree counters (365/0 in parity), golden fixtures in-repo,
  spec `schemaVersion`
- [blocked] Per-platform live calibration/seat-count thresholds (needs
  per-platform ground truth + protocol fields)

## Bridge & input
- [done] RTT stats (p50/p95/max), version tracking, stderr tail, spawn backoff,
  protocol-v2 client readiness (ids attached; matched when echoed, FIFO otherwise)
- [blocked] Native request IDs + focus-loss auto-release (no bridge source in-tree)

## Renderer
- [done] All audio alerts silenced (see CHANGELOG), reduced-motion CSS,
  self-hosted fonts, output-hash pins
- [blocked] Source rebuild, error boundaries, list virtualization, i18n,
  Gemini offline mode (all need upstream sources/UI wiring)

## OCR / voice / hotkeys / capture
- [done] OCR language-pack error, voice confidence parameter, hotkey conflict
  detection, profile import/export, trigger history, media-status IPC,
  picker select-flow smoke coverage

## Performance
- [done] Startup budget in smoke (~1.6 s), icon optimization (ASCII-art-free
  right-sized PNG/JPEG, ASAR 6.8 MB → ~4.1 MB), keepalive pings, soak script
  with RSS reporting, picker thumbnail cache
- [blocked] NSIS preset benchmark (measured builds are minutes each; SOLID lzma kept)

## Installer & distribution
- [done] Staged rollback (`JoeFish-prev.exe` until first successful launch),
  opt-in `JOEFISH_REMOVE_USERDATA=1` uninstall, 4 installer languages,
  `SHA256SUMS.txt`, update metadata generation, guard-test script
- [ready] Delta-update channel (`update.json` + diagnostics `update` field;
  feed URL via `JOEFISH_UPDATE_FEED_URL`/flags)
- [blocked] Machine-wide mode, hosting-backed delta updates, in-installer
  hash plugin (no crypto plugin vendored; preflight + manifest cover integrity)

## Build & reproducibility
- [done] VERSION single-source + drift check, pinned PyInstaller, hermetic
  `requirements.txt`, `SOURCE_DATE_EPOCH`, cleanroom `npm ci --dry-run` verified,
  tool-hash verification, CI workflow + nightly schedule (`.github/workflows`),
  Dependabot config
- [blocked] CI execution + signed tags (no git remote in this environment)

## Testing
- [done] Chaos kill test, soak script, golden ASAR list, golden fixtures,
  staging drift alarm, picker select phase, storage round-trip, screenshot
  capture, installer-guard script, upgrade-preserves-userData evidence
- [blocked] axe audit (no DOM audit dependency vendored)

## Observability & support
- [done] Structured rotating logs, diagnostics IPC, redacted support-bundle
  export, heartbeat `status.json`, feature flags, local Crashpad retention,
  opt-in telemetry flag (local-only)
- [blocked] In-app diagnostics/help UI pages (renderer source needed)

## Docs & maintainability
- [done] README, CONTRIBUTING runbook, CHANGELOG, API reference, ADRs,
  this status file

## Post-audit hardening & deletions (ISSUE-025..029)
- [done] Bounded shot everywhere: `aim_and_shot` is the only firing path in
  the Python bot; Electron fire IPC dedupes per (weapon,target), releases
  after every shot, and commits weapon cooldowns to the daemon
- [done] Overfire latch: ledger reconcile against the per-read spend window
  halts the session on unaccounted spend; press failures refuse one shot
  instead of killing the loop; calibration holds the shot lock
- [done] Daemon per-fish refire memory (`refire_ticks`, mirrored in JS;
  parity 365/365, shadow 365/0)
- [done] `table_state.py` PLAY/THROTTLE/LEAVE gate wired into the bot loop
  (pending-skip + per-minute wager cap + freshness-safe throttle)
- [done] Dead architecture deleted: root Architecture A stack, its CI jobs
  and release workflow, LLM brain/coach decision path, cross-seat habit
  copying, hold-to-fire surface, `duty.fired` alias (separate gated commits
  on `chore/delete-dead-architecture`, merged to `main`)
- [done] `Joe-Fi-h-2.0` archived on GitHub; JoeFish-final is the only
  active tree (rollback point: tag `pre-deletion-snapshot`)

## Field learning (ISSUE-030/031)
- [done] Bot: `fieldmem.py` per-table-state ROI memory, `selflearn.py` 1+1
  tuner (clamped to validated ranges), `fieldvalid.py` OCR negative-control
  geometry preflight; `auto_field`/`self_tune` default false, documented
- [done] Daemon mirror: `engine/{fieldmem,selflearn,fieldvalid}.py`, payload
  validation behind opt-in `validateFields`, tuning behind opt-in `selfTune`
  reset flag; responses carry `fieldState`/`fieldValid`; parity preserved
  (365/365, shadow 365/0), `DAEMON_VERSION` stays 2.0.3 (VERSION-pinned)
- [done] Renderer: appended field-state overlay in `section3-bridge.js`
  (Ctrl+Shift+F panel, Ctrl+Shift+V validation flag; no pinned hash moves)
  and explicit `validateFields` boolean passthrough in `main.cjs`
- [done] Paired tuner A/B harness (`tools/verify/tuner_ab.py`): 24 seeds x
  1500 ticks verdict **inconclusive** (8/6/10, p=0.79) - tuning stays off
- [done] ISSUE-032 hardening: bundled-geometry fallback + OCR rect repair,
  deadline-bounded preflight, window (not session) tune scoring with
  thin-window carry-over on both sides, odds-space payload bounds, stalled
  attribution ageing; per-knob A/B (`--knob` mode) also inconclusive
  (theta p=0.61, fresh_pk p=1.0, cost_cap_frac p=0.18) - tuning stays off
- [done] ISSUE-033: field-memory veto wired (known-bad bucket demotes PLAY to
  THROTTLE; net-ROI shrinkage in both `fieldmem` copies so sub-1.0 multipliers
  are reachable; finally-block persist), `inert` A/B verdict (`fresh_pk`
  0/0/24 re-verified inert), `scripts/verify_all.sh` with pytest-asyncio hard
  gate, weekly scheduled `tuner-ab.yml`, `docs/LIVE-CHECK-auto-field.md`
- [done] ISSUE-039: reconcile retains the spend window on unattributed
  false-high reads (OCR-masking hole closed), `MIN_WAGER` 25 → 100 in both
  fieldmem copies (single events no longer flip buckets), consistent `ts`
  defaults; G assessed already-handled via the boost throttle bypass
- [done] ISSUE-038: live session run sheet (`docs/LIVE-SESSION-RUN-SHEET.md`)
  with hard stop conditions and corrected rollback ladder; panel F8 panic
  wired (`POST /api/panic`, release-before-stop) + `firing` flag in
  `/api/status` so teardown is checkable
- [done] ISSUE-034: veto-rate window metric (bot tile + Learning-tab trace,
  amber 10% / red 25%) and advisory-by-default daemon veto
  (`vetoFields` live toggle, Ctrl+Shift+E; enforcement proven to null a shot
  end-to-end, parity untouched at 365/365); normal step responses now carry
  `fieldValid`/`fieldState`/`vetoed`
- [done] ISSUE-035: field-bucket decay (`HALF_LIFE_S` = 6h wall clock, both
  `fieldmem` copies) - age pulls ROI to the prior, expired buckets return to
  neutral, legacy files stamp at load; veto-rate tile thresholds are now
  decay-aware
- [done] ISSUE-036: field boost - known-good bucket (`mult > 1.15`) tightens
  pacing by `FIELD_BOOST = 1.4` (clamped pace multiplier) and skips the table
  throttle; magnitude still needs a live dry run to validate
- [done] ISSUE-037: coverage gates - overfire window-consumption pins,
  hypothesis `_eval` properties (bet-neutrality/monotonicity/positivity),
  scoped `mypy.ini` (clean), weekly mutmut CI, `SECURITY.md`,
  `scripts/apply_coverage_gates.sh`
- [done] Apply scripts kept at repo-root `scripts/apply_field_learning.sh`
  and `scripts/apply_field_ui_ab.sh` (idempotent, guarded)
