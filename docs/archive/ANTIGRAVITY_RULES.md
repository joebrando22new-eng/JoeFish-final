# Antigravity Project Rules (`Joe-Fi-h-2.0`)

These rules are mandatory for every task, code change, review, and build in this repository.

## 1. Stack
- **Language & Target:** Pure Python 3.11+ targeting Windows 10/11.
- **Executable Packaging:** Build `JoeFish.exe` via PyInstaller 6.22+.
- **Prohibited Dependencies:** No C#/.NET dependencies.

## 2. 9-Package Boundaries
- **Core Packages (9):** `capture`, `vision`, `predict`, `input`, `policy`, `budget`, `safety`, `telemetry`, `harness`.
- **Supporting Directories:** `config`, `tools`, `tests`.
- **Import Isolation:**
  - Sibling packages MUST NEVER import each other directly.
  - Only `harness/types.py` is shared across packages.
  - Only `harness/` wires packages together.

## 3. Fail-Closed Safety Floors
- **Config Validation:** Fail closed and reject configs containing:
  - `"Apex"` (case-insensitive)
  - `auto_start: true`
  - `allow_silent_table_switch: true`
- **OCR Floors & Integrity:**
  - Enforce `min_digit_confidence_floor >= 0.86`.
  - Enforce `min_best_runner_up_margin >= 0.05`.
  - Enforce `abstain_on_decimals: true`.
  - Never fabricate digits or dummy ML weights.
- **Emergency Stop (`Esc`):**
  - `Esc` emergency stop must latch an atomic `threading.Event` and block `Armed`/`Firing` until cleared.
- **Recursive Self-Improvement Guardrail:**
  - Recursive self-improvement may ONLY tune soft parameters, never Tier-1 safety floors.

## 4. Windows Gotchas
- **DPI Awareness:** Call `ctypes.windll.shcore.SetProcessDpiAwareness(2)` before creating Tkinter windows so ROI drag coordinates match physical capture pixels 1:1.
- **DXCam Unchanged Frames:** `dxcam.grab()` returns `None` when the screen has not changed—reuse the last frame up to `2.0s` before failing over to `mss`.
- **PyInstaller `.spec` Files:**
  - NEVER pass `onefile=True` to `EXE()`.
  - Pass `a.binaries` and `a.datas` into `EXE()` with no `COLLECT()` call.
  - Resolve bundled files via `sys._MEIPASS`.

## 5. Atomic Persistence
- Write all JSON state files (`boxes.json`, `session_templates.json`, `learned_params.json`) via sibling `.tmp` + `os.fsync()` + `os.replace()`.
