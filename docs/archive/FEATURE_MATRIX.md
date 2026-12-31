# JoeFi$h 2.0 — Feature & Reality Matrix

Honest code-level verification of what is genuinely implemented, what is optional/unloaded, and what is synthetic.

| Feature | Implementation File(s) | Status | Verified Reality |
| --- | --- | --- | --- |
| Native Windows Tkinter GUI | `harness/app_gui.py` | **Working** | 1,540-line DPI-aware borderless control bar, ROI drag selector, live telemetry panel, hotkey hooks, Diagnostics dialog. |
| Screen & Window Capture | `capture/dxgi.py`, `capture/window_hook.py` | **Working** | DXCam frame reuse up to `2.0s` + automatic failover to `mss`; Win32 window hook with cross-platform fallback. |
| Template Balance OCR | `vision/balance_reader.py`, `vision/template_calibrator.py`, `vision/live_vision.py` | **Working** | Enforces Tier-1 floors (`conf >= 0.86`, `margin >= 0.05`, `abstain_on_decimals = True`); atomic JSON persistence. |
| Neural Digit Classifier (ONNX) | `vision/neural_onnx.py` | **Optional — No Weights Bundled** | Code is complete and fail-closed, but `models/digit_classifier.onnx` does not exist in repo; reports `NO_MODEL_FILE` honestly. |
| ONNX Fish Detector | `vision/entity_detector.py` (`OnnxFishDetector`) | **Optional — No Weights Bundled** | Falls back cleanly to `MotionTargetDetector` + 4-state Kalman tracker (`KalmanTargetTracker`). |
| RL Policy Advisor (ONNX) | `policy/rl_policy.py` (`RlPolicyWrapper`) | **Optional — Disabled & No Weights** | Defaults to `enabled=False`; returns deterministic `(active=False, stake_multiplier=1.0, ev_bias=0.0)` when disabled or model absent. |
| Page-Hinkley CUSUM | `policy/cusum.py` | **Implemented — High False-Alarm Sensitivity** | Mathematically unbiased on uncapped returns, but at `h=0.25`/`0.10` exhibits ~99.5%–100% false-alarm rate over 500 stationary heavy-tailed shots (see `STATISTICAL_VALIDATION.md`). |
| Pre-Play Time-Decayed CUSUM | `policy/preplay_cusum.py` | **Working** | Half-life decay (`1800s`) + bounded `tanh` jackpot pressure `[-0.15, +0.15]`. |
| Adaptive Mode Controller | `policy/adaptive_controller.py` | **Working** | Deterministic mode switching (`GOAL_LOCK`, `PRESSING`, `DEFENSIVE`, `BALANCED`) clamped to soft bounds. |
| Bankroll & Turret Snapping | `budget/policy.py` | **Working** | Anchor vs peak drawdown tracking, trailing profit floor, discrete turret step snapping (`snap_to_turret_bet`). |
| Fail-Closed Config & Provenance | `safety/provenance.py`, `safety/session_fsm.py`, `safety/scene_guard.py` | **Working** | Rejects `"Apex"`, `auto_start: true`, `allow_silent_table_switch: true`; deterministic SHA-256 tree hash; atomic `Esc` E-stop latch. |
| SQLite WAL History & Journal | `telemetry/history_store.py`, `telemetry/journal.py`, `telemetry/debrief.py` | **Working** | WAL mode + `TRUNCATE` checkpoint on close + atomic Markdown debrief writer. |
| Offline Replay Harness | `tools/replay_harness.py` | **Working (Synthetic)** | Reproducible 30 FPS replay verifying Kalman coasting, LOS ricochets, ETK aborts, vulture shots, and AoE clusters. |
| 1,000-Table Benchmark Sim | `tools/sim_1000_real_tables.py` | **Working (Synthetic Only unless `--live-csv`)** | Despite filename, contains **no real table dataset**; runs synthetic Model P/H distributions plus optional `--live-csv` moving-block bootstrap. |
| Bounded Recursive Tuner | `tools/recursive_tuner.py` | **Working** | Tunes only 4 soft parameters; rejects Tier-1 safety keys fail-closed; atomic `learned_params.json`. |
| Venice AI Client | `tools/venice_client.py` | **Optional Standalone CLI** | Stdlib HTTP client (`VENICE_API_KEY`); not required at runtime and not imported by `harness/`. |
| Nested Browser Agent (`joefish/`) | `joefish/src/*`, `joefish/ui/*` | **Separate Working Agent** | FastAPI UI + Playwright/Window/ADB adapters + NumPy logistic Thompson bandit (`learn.py`); requires system Tesseract + Chromium. |
| System Diagnostics & CLI Self-Test | `harness/diagnostics.py`, `harness/cli.py`, `harness/app_gui.py` | **Added in Phase 7** | Real component checks (`--version`, `--selftest`, `--diagnostics`, `--smoke`), SQLite `PRAGMA integrity_check`, sanitized report export. |
| Unified Config Registry | `config/registry.py` | **Added in Phase 6** | Versioned registry exposing value, default, type, source, constraints, timestamp, and confidence for every setting. |
