# JoeFi$h 2.0

Pure-Python Windows fish-table simulation, statistical analysis, replay, diagnostics, and telemetry engine.

## Authoritative Architecture
- **Architecture A (Python engine — `joefish/src/`):** `budget/`, `capture/`, `config/`, `harness/`, `input/`, `policy/`, `predict/`, `safety/`, `telemetry/`, `vision/`-era logic lives under `joefish/src/` (plus `joefish/tests/`, `profiles/`, `tools/`). Governed by [`ANTIGRAVITY_RULES.md`](ANTIGRAVITY_RULES.md). Windows agent installer build is wired via [`.github/workflows/build-joefish-installer.yml`](.github/workflows/build-joefish-installer.yml); the Electron desktop app is built from `joefish-electron/` (`tools/build/build_release.ps1` / NSIS installer).
- **Architecture B (`joefish/` — Preserved Legacy Browser Agent):** Separate FastAPI + Playwright + Tesseract agent packaged by [`.github/workflows/build-joefish-installer.yml`](.github/workflows/build-joefish-installer.yml). See [`ARCHITECTURE.md`](ARCHITECTURE.md) and [`DUPLICATES.md`](DUPLICATES.md).

## Quick Commands

```bash
# Install editable package + dev tools
pip install -e ".[dev]"

# Run full verification suite
pytest -v

# CLI Diagnostics & Offline Self-Test (safe: zero gameplay, zero network)
python -m harness.cli --version
python -m harness.cli --selftest
python -m harness.cli --diagnostics
python -m harness.cli --smoke --export-diagnostics telemetry/diagnostics_report.json

# Launch floating Tkinter GUI (includes live Diag panel)
python -m harness.app_gui
```

## Audit & Architecture Documentation
- [`ARCHITECTURE.md`](ARCHITECTURE.md) · [`ENTRYPOINTS.md`](ENTRYPOINTS.md) · [`DEPENDENCIES.md`](DEPENDENCIES.md) · [`DUPLICATES.md`](DUPLICATES.md) · [`FEATURE_MATRIX.md`](FEATURE_MATRIX.md)
- [`BASELINE_TEST_REPORT.md`](BASELINE_TEST_REPORT.md) · [`STATISTICAL_VALIDATION.md`](STATISTICAL_VALIDATION.md)
- [`FINAL_AUDIT.md`](FINAL_AUDIT.md) · [`RELEASE_NOTES.md`](RELEASE_NOTES.md) · [`KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md)

> Joe-Fi-h-2.0 is archived; this repository (JoeFish-final) is the only active tree.
