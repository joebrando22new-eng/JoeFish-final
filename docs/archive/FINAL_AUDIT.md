# JoeFi$h 2.0 — Final Consolidation & Verification Audit (Phase 9)

**Branch:** `consolidate/joefish-v2` (branched from `main` @ `aaf16a8`)  
**Authoritative Architecture:** **Architecture A** (Root 9-Package Pure-Python Engine -> `JoeFish.exe`, `JoeFish-2.0-Portable.exe`, `JoeFish-2.0-Setup.exe`).

## 1. What Existed Before Development (`aaf16a8`)
- **Two completely independent Python applications** with zero cross-imports:
  - **Architecture A (Root):** 51 Python files across 9 strictly isolated packages (`budget`, `capture`, `config`, `harness`, `input`, `policy`, `predict`, `safety`, `telemetry`, `vision`) + `tools/`, native Tkinter GUI (`harness/app_gui.py`), SQLite WAL telemetry, PyInstaller spec (`tools/joefish.spec`), and GitHub Actions workflow `.github/workflows/build-windows.yml` -> Release `latest-windows` (`JoeFish.exe`, 25.6 MB).
  - **Architecture B (`joefish/`):** 49 production Python files + 7 superseded reference specs in `joefish/docs/spec/`, FastAPI + browser UI (`joefish/src/app.py`), OpenCV/Tesseract/Playwright dependencies, Inno Setup installer (`joefish/installer/JoeFish_Setup.iss`), and GitHub Actions workflow `.github/workflows/build-joefish-installer.yml` -> Release `joefish-agent-latest` (`JoeFish-Agent.exe` 130.8 MB + `JoeFish-Setup-x64.exe` 131.5 MB).
- **No Electron, React, or Node.js code** existed in the repository, and none was introduced.
- **No trained model weights** (`.onnx`, `.pt`, `.pth`, `.tflite`) existed anywhere in the repository.

## 2. What Was Genuinely Working vs. Incomplete

| Component | Baseline Status | Notes |
| --- | --- | --- |
| Root 9-Package Engine & Tests | **Working** | 128 passed, 0 failed, 2 skipped (81% coverage) in isolated venv; zero external binary dependencies. |
| Nested `joefish/` Agent & Tests | **Working (with Tesseract)** | 68/68 pass when system `tesseract-ocr` is installed; 2 OCR tests fail without it. |
| ONNX Neural & RL Wrappers | **Optional / No Weights** | `vision/neural_onnx.py` and `policy/rl_policy.py` fail closed cleanly (`NO_MODEL_FILE` / `DISABLED`); zero weights bundled. |
| `tools/sim_1000_real_tables.py` | **Synthetic Only** | Runs deterministic Model P/H synthetic draws (+ optional `--live-csv`); contains no empirical 1,000-table dataset. |
| `policy/cusum.py` | **High False-Alarm Rate** | Unbiased expectation, but 99.5%–100% false-alarm rate over 500 stationary heavy-tailed shots (`sd=3.88`) at `h=0.25`/`0.10`. |
| `joefish/src/returns.py` (`best_table`) | **Bug** | Fell back to `min(..., key=lambda r: r["z"])` (picking the worst table) when no table was `"hot"`. |
| `joefish/src/ledger.py` (`rtp`) | **Incomplete Metric** | Reported shot-weighted `r_sum / n` without exposing wager-weighted `returned / wagered`. |
| `.github/workflows/build-windows.yml` | **Broken on Latest Push** | `dist\JoeFish.exe` compiled (24.44 MB), then failed at `actions/upload-artifact` due to GitHub artifact storage quota exhaustion before updating the GitHub Release; lacked `--smoke` / `--selftest` and Inno Setup installer. |
| System Diagnostics & Unified Config Registry | **Missing** | No live diagnostics screen, no CLI `--version`/`--selftest`/`--diagnostics`/`--smoke`, no SQLite `PRAGMA integrity_check` or online backup utility, no unified config registry. |

## 3. What Was Repaired & Added
1. **Audit & Architecture Docs:** Added `ARCHITECTURE.md` (with ADRs), `ENTRYPOINTS.md`, `DEPENDENCIES.md`, `DUPLICATES.md`, `FEATURE_MATRIX.md`, `BASELINE_TEST_REPORT.md`, `STATISTICAL_VALIDATION.md`, `FINAL_AUDIT.md`, `RELEASE_NOTES.md`, `KNOWN_LIMITATIONS.md`.
2. **Unified Versioned Configuration Registry (`config/registry.py`):** Exposes value, default, type, source, constraints, UTC modification timestamp, version, and confidence for every setting + SHA-256 checksums for all 5 bundled `config/*.json` files.
3. **Statistical Reconciliation & SQLite Integrity/Backups (`telemetry/stats.py`):** Wager-weighted RTP, unweighted shot RTP, Bessel-corrected SD, 95% CI, missing/non-finite handling, balance-delta reconciliation, `PRAGMA integrity_check`, and online `sqlite3.Connection.backup()` with rotation.
4. **Statistical Bug Fixes in `joefish/`:** Repaired `best_table()` in `joefish/src/returns.py` to select highest z-score non-`"drop"` tables; added `wager_weighted_rtp()` to `joefish/src/ledger.py`.
5. **System Diagnostics & CLI Self-Test (`harness/diagnostics.py`, `harness/cli.py`, `harness/app_gui.py`):** Added `--version`, `--selftest`, `--diagnostics`, `--smoke`, `--export-diagnostics`, and a `Diag` button/modal inside the Tkinter GUI with `[RUN SELF TEST]` and `[EXPORT DIAGNOSTICS]`. Missing ONNX models report `NOT LOADED` honestly.
6. **Windows Release Pipeline Hardening (`tools/joefish.spec`, `tools/JoeFish_2_0_Setup.iss`, `.github/workflows/build-windows.yml`):** Added Inno Setup 6 installer (`JoeFish-2.0-Setup.exe`), portable build (`JoeFish-2.0-Portable.exe`), portable & silent-installer `--smoke` tests, `JoeFish-2.0-Diagnostics.zip`, `BUILD_REPORT.md`, `TEST_REPORT.md`, `SHA256SUMS.txt`, and `retention-days: 5` + `continue-on-error: true` on `upload-artifact` so GitHub Releases never fail on artifact storage quota.

## 4. Automated Test & Verification Results (Executed Locally on Linux x86_64)
- **Architecture A (`tests/`):** **135 passed, 0 failed, 2 skipped** (including `test_module_boundaries.py`, `test_pyinstaller_spec_rules`, `test_statistical_validation.py`, `test_diagnostics_and_registry.py`).
- **Architecture B (`joefish/tests/`):** **68 passed, 0 failed** (with `tesseract-ocr` installed).
- **CLI Smoke Verification:** `python -m harness.cli --version`, `--selftest`, `--diagnostics`, and `--smoke` all exited `0`.
- **Windows Native Packaging Verification:** Not executed inside this Linux VM (cannot run Windows `PyInstaller` PE32+ / `ISCC.exe` natively on Linux). The updated `.github/workflows/build-windows.yml` runs on `windows-latest` once pushed to GitHub.
