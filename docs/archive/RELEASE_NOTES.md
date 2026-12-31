# JoeFi$h 2.0 — Release Notes

## Highlights
- **Authoritative Windows Application Designated:** Consolidated release engineering around the pure-Python 9-package engine (`JoeFish.exe`), preserving the nested `joefish/` browser agent intact as a separate legacy target.
- **Built-in System Diagnostics (`--version`, `--selftest`, `--diagnostics`, `--smoke`):**
  - Available both headless via CLI (`JoeFish.exe --smoke`, `joefish --diagnostics`) and interactively from the Tkinter toolbar (`Diag` -> `[RUN SELF TEST]` / `[EXPORT DIAGNOSTICS]`).
  - Reports actual component status with zero simulated green states (missing `.onnx` weights report `NOT LOADED`).
  - Exports sanitized JSON diagnostics with secrets and home directory paths redacted.
- **Unified Versioned Configuration Registry (`config/registry.py`):** Explicitly lists every loaded configuration file, its SHA-256 digest, and per-key metadata (value, default, type, source, constraints, timestamp, confidence).
- **Statistical Reconciliation & Database Safety (`telemetry/stats.py`):**
  - Added wager-weighted RTP, Bessel-corrected empirical SD & 95% CI, missing-observation handling, and exact balance reconciliation.
  - Added SQLite `PRAGMA integrity_check` verification and safe online WAL database backup with automatic rotation.
- **Statistical Bug Fixes (`joefish/`):**
  - Fixed `joefish/src/returns.py:best_table()` selecting the worst (`min`) z-score table when no table is `"hot"`.
  - Exposed `wager_weighted_rtp` in `joefish/src/ledger.py`.
- **Hardened Windows Release Pipeline (`.github/workflows/build-windows.yml` & `tools/JoeFish_2_0_Setup.iss`):**
  - Fixed artifact storage quota failure that blocked GitHub Release publication on commit `aaf16a8`.
  - Produces `JoeFish-2.0-Setup.exe`, `JoeFish-2.0-Portable.exe`, `JoeFish.exe`, `JoeFish-2.0-Diagnostics.zip`, `SHA256SUMS.txt`, `BUILD_REPORT.md`, and `TEST_REPORT.md` with automated portable and silent-installer `--smoke` tests on `windows-latest`.
