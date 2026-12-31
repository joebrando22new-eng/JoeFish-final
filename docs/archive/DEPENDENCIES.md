# JoeFi$h 2.0 — Dependency & Import Graph Audit

## 1. Package Dependency Matrix

### Architecture A (`pyproject.toml` — Authoritative)
- **Runtime (required):** `numpy>=1.26.0`, `mss>=10.2.0` (plus Python 3.11+ stdlib: `sqlite3`, `tkinter`, `json`, `ctypes`, `urllib`).
- **Optional GPU (`[gpu]`):** `dxcam>=0.3.0` (Windows DXGI capture; gracefully falls back to `mss` if unavailable).
- **Optional ML (not installed by default):** `onnxruntime` (checked lazily in `vision/neural_onnx.py` and `policy/rl_policy.py`; fails closed with `NO_MODEL_FILE` / `ONNXRUNTIME_NOT_INSTALLED`).
- **Dev / Release (`[dev]`):** `pytest>=8.0.0`, `pyinstaller>=6.22.0`.
- **External System Binaries Required:** **None.** Starts fully offline.

### Architecture B (`joefish/requirements.txt` — Nested Browser Agent)
- **Runtime (required):** `playwright`, `opencv-python`, `numpy`, `pytesseract`, `fastapi`, `uvicorn`, `pyyaml`, `httpx`, `mss`, `pynput`, `pygetwindow`, `opentelemetry-api<1.46.0` (+ Windows-only `pydirectinput`, `pywin32`).
- **External System Binaries Required:**
  - **Tesseract OCR** (`tesseract` executable — without it, `onfield.py` and `overlay_import.py` fail OCR tests).
  - **Playwright Chromium** browser binary (downloaded separately via `playwright install chromium`).

## 2. Internal Module Import Boundaries (Verified by AST Scan)

### Architecture A (9-Package Isolation — `ANTIGRAVITY_RULES.md`)
Verified cleanly by `tests/test_module_boundaries.py` and `tests/test_foundation.py`:
- Core packages: `budget`, `capture`, `config`, `harness`, `input`, `policy`, `predict`, `safety`, `telemetry`, `vision`.
- **Zero sibling imports** among non-harness core packages; only `harness/types.py` is shared.
- Only `harness/` (`app_gui.py`, `cli.py`, `live_loop.py`, `pipeline.py`, `wire.py`, `diagnostics.py`) wires sibling packages together.
- `tools/venice_client.py` is **not imported** by any runtime package (`harness/` or core packages); it is a standalone optional CLI utility.

### Architecture B (`joefish/src/`)
- Flat module tree with `joefish/src` placed on `sys.path`.
- Zero imports into Architecture A (`budget`, `policy`, etc. resolve to `joefish/src/budget.py` and `joefish/src/policy.py`).

## 3. Unused / Reference-Only Files Identified

| Path | Classification | Evidence |
| --- | --- | --- |
| `joefish/docs/spec/ceiling.py` | Reference Specification (superseded) | 20 lines vs `joefish/src/ceiling.py` (23 lines); never imported at runtime. |
| `joefish/docs/spec/contend.py` | Reference Specification (superseded) | 28 lines vs `joefish/src/contend.py` (30 lines); never imported at runtime. |
| `joefish/docs/spec/duty.py` | Reference Specification (superseded) | 20 lines vs `joefish/src/duty.py` (23 lines); never imported at runtime. |
| `joefish/docs/spec/fill.py` | Reference Specification (superseded) | 16 lines vs `joefish/src/fill.py` (19 lines); never imported at runtime. |
| `joefish/docs/spec/prep.py` | Reference Specification (superseded) | 64 lines vs `joefish/src/prep.py` (91 lines); never imported at runtime. |
| `joefish/docs/spec/readverify.py` | Reference Specification (superseded) | 104 lines vs `joefish/src/readverify.py` (140 lines); never imported at runtime. |
| `joefish/docs/spec/registry.py` | Reference Specification (superseded) | 53 lines vs `joefish/src/registry.py` (105 lines); never imported at runtime. |
| `joefish/src/simulate.py` | Standalone dev script | 0% test coverage; not imported by `panel.py` or `engine.py`. |
| `tools/venice_client.py` | Optional dev/smoke CLI | Stdlib-only OpenAI-compatible client; not imported by `harness/`. |
