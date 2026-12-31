# JoeFi$h 2.0 — Source-Level File-by-File Audit Verdict

Every source file in the repository classified from actual code inspection and test execution (`KEEP`, `REPAIR`, `MERGE`, `ARCHIVE`, or `ADDED`).

## 1. Architecture A — Authoritative Root 9-Package Engine

| Path | Verdict | Evidence / Action |
| --- | --- | --- |
| `harness/types.py` | **KEEP + ENHANCED** | Pure stdlib shared leaf; added `Evidence`, `Decimal`-validated `Observation`, `StatisticalEstimate`, `RecognitionResult`. |
| `harness/app_gui.py` | **KEEP + ENHANCED** | Working DPI-aware Tkinter GUI; added `Diag` modal (`RUN SELF TEST` / `EXPORT DIAGNOSTICS`) + headless `--version/--selftest/--diagnostics/--smoke`. |
| `harness/cli.py` | **KEEP + ENHANCED** | Working CLI; wired `--version`, `--selftest`, `--diagnostics`, `--smoke`, `--export-diagnostics`. |
| `harness/diagnostics.py` | **ADDED** | Live System Diagnostics & offline self-test with honest status reporting (`NOT LOADED` for absent ONNX weights). |
| `harness/live_loop.py` | **KEEP** | 85% coverage; orchestrates 9 packages cleanly. |
| `harness/pipeline.py` | **KEEP** | Working async input executor with stale-drop & E-stop abort. |
| `harness/hotkey_guard.py` | **KEEP** | Atomic `Esc` E-stop / `F9` disarm / `F8` start guard. |
| `harness/wire.py` | **KEEP** | `sys._MEIPASS` bundled path resolution and DPI mismatch guard. |
| `budget/policy.py` | **KEEP + ENHANCED** | Working discrete turret snapping & trailing floor; added exact `Decimal` `FinancialSummary` + `summarize()`. |
| `policy/cusum.py` | **REPAIRED + ENHANCED** | Preserved `PageHinkleyCusum` (documented heavy-tail FA sensitivity) and added unified `ChangeDetector` protocol + calibrated `BernoulliCusum`, `GaussianCusum`, `EwmaDetector`. |
| `policy/preplay_cusum.py` | **KEEP** | Working half-life decayed pre-play estimator (92% coverage). |
| `policy/adaptive_controller.py` | **KEEP** | Working 4-mode deterministic controller (95% coverage). |
| `policy/archetypes.py` | **KEEP** | Universal table archetype policy (88% coverage). |
| `policy/pacing.py` | **KEEP** | Human pacing & break scheduler (90% coverage). |
| `policy/vulture.py` | **KEEP** | Rival-damage vulture scoring (100% coverage). |
| `policy/rl_policy.py` | **KEEP (OPTIONAL)** | Fail-closed ONNX advisor; defaults `DISABLED`, never fabricates weights; honestly reported in Diagnostics. |
| `capture/dxgi.py` | **KEEP** | DXCam 2.0s frame reuse with automatic `mss` failover. |
| `capture/window_hook.py` | **KEEP** | Win32 window hook with cross-platform fallback. |
| `vision/balance_reader.py` | **KEEP** | Enforces Tier-1 OCR floors (`>=0.86`, `>=0.05`, abstain decimals). |
| `vision/template_calibrator.py` | **KEEP** | Atomic JSON template calibration (`os.fsync` + `os.replace`). |
| `vision/live_vision.py` | **KEEP** | Gold-channel OCR & motion detector (90% coverage). |
| `vision/entity_detector.py` | **KEEP** | 4-state Kalman tracker + optional ONNX fallback (80% coverage). |
| `vision/feature_hud.py` | **KEEP** | Feature weapon & rival fire detector (86% coverage). |
| `vision/box_store.py` | **KEEP** | Atomic ROI box store with Windows permission-retry. |
| `vision/neural_onnx.py` | **KEEP (OPTIONAL)** | Fail-closed ONNX digit classifier; reports `NO_MODEL_FILE` honestly when weights absent. |
| `predict/ballistics.py` | **KEEP** | Pure mathematical intercept & single-bounce solver. |
| `predict/targeting_math.py` | **KEEP** | Pure LOS & ETK math (97% coverage). |
| `predict/aoe_solver.py` | **KEEP** | Deterministic AoE splash/beam solver (96% coverage). |
| `input/emit.py`, `input/trajectory.py` | **KEEP** | Win32 input emission & Bezier cursor trajectory. |
| `safety/provenance.py` | **KEEP** | Fail-closed config validator & SHA-256 tree fingerprint. |
| `safety/scene_guard.py` | **KEEP** | Focus, stale-OCR, disconnect & popup guard (98% coverage). |
| `safety/session_fsm.py` | **KEEP** | Central session state machine with atomic `Esc` latch. |
| `telemetry/history_store.py` | **KEEP + ENHANCED** | SQLite WAL store; added `schema_migrations`, append-only UUID `observations`, non-destructive `observation_corrections`, and `experiment_runs`. |
| `telemetry/journal.py` | **KEEP** | SQLite WAL live shot/event journal (99% coverage). |
| `telemetry/stats.py` | **ADDED** | Wager-weighted RTP, Bessel SD/95% CI, financial reconciliation, SQLite `PRAGMA integrity_check`, online WAL backup + rotation. |
| `telemetry/debrief.py` | **KEEP** | Atomic Markdown post-session debrief writer. |
| `config/registry.py` | **ADDED** | Unified versioned config registry with per-key provenance & file SHA-256 verification. |
| `config/profiles.py`, `config/*.json` | **KEEP** | Bundled runtime config & entity catalogs (all 5 verified). |
| `tools/recursive_tuner.py` | **KEEP + ENHANCED** | Bounded soft-param tuner; added held-out train/val/test `run_validated_experiment()` preventing overfitting promotion. |
| `tools/replay_harness.py` | **KEEP** | Deterministic 30 FPS synthetic replay harness. |
| `tools/sim_1000_real_tables.py` | **KEEP (LABELED SYNTHETIC)** | Deterministic Model P/H synthetic simulator + `--live-csv` moving-block bootstrap; explicitly labeled synthetic in `STATISTICAL_VALIDATION.md`. |
| `tools/venice_client.py` | **KEEP (OPTIONAL CLI)** | Standalone stdlib Venice AI HTTP client; never imported at runtime. |
| `tools/joefish.spec` | **KEEP + ENHANCED** | Compliant one-file PyInstaller 6.22+ spec updated with new hiddenimports. |
| `tools/JoeFish_2_0_Setup.iss` | **ADDED** | Inno Setup 6 Windows installer for authoritative Architecture A. |

## 2. Architecture B — Preserved Nested Browser Agent (`joefish/`)

| Path | Verdict | Evidence / Action |
| --- | --- | --- |
| `joefish/src/returns.py` | **REPAIRED** | Fixed `best_table()` choosing lowest (`min`) z-score when no table was `"hot"`. |
| `joefish/src/ledger.py` | **REPAIRED** | Added `wager_weighted_rtp()` alongside backward-compatible `rtp()`. |
| `joefish/src/*.py` (remaining 47 files) | **KEEP (SEPARATE LEGACY AGENT)** | 68/68 pytest green with `tesseract-ocr`; preserved intact without deletion. |
| `joefish/docs/spec/*.py` (7 files) | **ARCHIVE / REFERENCE ONLY** | Earlier shorter specs superseded by `joefish/src/*.py`; never edit as production code. |
| `joefish/src/simulate.py` | **ARCHIVE / DEV SCRIPT** | Unseeded Monte Carlo script, 0% test coverage, unused by `panel.py`/`engine.py`. |
| `joefish/ui/*` | **KEEP (WITH ARCHITECTURE B)** | Served by `joefish/src/panel.py` FastAPI dashboard. |
| `.github/workflows/build-windows.yml` | **REPAIRED** | Fixed artifact storage quota failure; added portable & silent-installer `--smoke` tests + Diagnostics ZIP. |
| `.github/workflows/verify.yml` | **ADDED** | Separate read-only CI running both Root and Nested test suites + `pip check` + `compileall`. |
| `.github/workflows/build-joefish-installer.yml` | **KEEP** | Preserved for Architecture B releases (`joefish-agent-latest`). |
