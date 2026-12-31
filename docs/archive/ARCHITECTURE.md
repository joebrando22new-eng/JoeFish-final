# JoeFi$h 2.0 — Repository Architecture Audit

**Audit Commit Base:** `aaf16a8` (branch `consolidate/joefish-v2`)  
**Decision:** **Architecture A (Root 9-Package Pure-Python Engine)** is the **authoritative architecture** for the local simulation, statistical analysis, replay, diagnostics, and Windows desktop release (`JoeFish.exe`). Architecture B (`joefish/`) is preserved intact as a separate, self-contained pixel/Playwright browser agent (`JoeFish-Agent.exe` / `JoeFish-Setup-x64.exe`) and is not deleted or silently merged.

## 1. Two Completely Independent Applications

Static AST import tracing across all 100 production Python files (51 in Architecture A, 49 in Architecture B) proves **zero shared runtime code** between the two trees:

- **Cross-imports A -> B:** `0`
- **Cross-imports B -> A:** `0` (`joefish/src/engine.py` imports `budget` and `policy` from `joefish/src/`, not from root `budget/` or `policy/`, because `joefish/pytest.ini` and `joefish/installer/joefish_agent.spec` put `joefish/src` on `sys.path`).

```mermaid
flowchart LR
    subgraph A["Architecture A (Authoritative — Root 9-Package Engine)"]
        A_CLI["harness/cli.py (joefish)"]
        A_GUI["harness/app_gui.py (Tkinter GUI / JoeFish.exe)"]
        A_DIAG["harness/diagnostics.py (System Diagnostics & Self-Test)"]
        A_LOOP["harness/live_loop.py + harness/pipeline.py"]
        A_PKGS["budget · capture · config · input · policy · predict · safety · telemetry · vision"]
        A_TOOLS["tools/ (replay_harness, sim_1000_real_tables, recursive_tuner, venice_client)"]
        A_CLI --> A_GUI
        A_CLI --> A_DIAG
        A_CLI --> A_LOOP
        A_GUI --> A_LOOP
        A_GUI --> A_DIAG
        A_LOOP --> A_PKGS
    end

    subgraph B["Architecture B (Legacy / Separate Nested Browser Agent — joefish/)"]
        B_APP["joefish/src/app.py (FastAPI + uvicorn + Browser UI / JoeFish-Agent.exe)"]
        B_RUN["joefish/src/run.py (CLI)"]
        B_ENG["joefish/src/engine.py + adapters/{browser,window,adb}"]
        B_APP --> B_ENG
        B_RUN --> B_ENG
    end
```

## 2. Why Architecture A Is Authoritative

| Criterion | Architecture A (Root 9-Package Engine) | Architecture B (`joefish/`) |
| --- | --- | --- |
| **Packaging & Dependencies** | Pure Python + `numpy` + `mss` (+ optional `dxcam`). **No external binaries** required. Single-file `JoeFish.exe` (~24.4 MB). | Requires OpenCV (`cv2`), Playwright Chromium download, FastAPI/uvicorn, and system **Tesseract OCR** binary (`JoeFish-Agent.exe` ~131 MB). |
| **Offline Startup** | Starts completely offline with bundled JSON configs via `sys._MEIPASS`. | Launches localhost web server; browser adapter requires Playwright Chromium + external target URL (`dragonfury.club`). |
| **Architectural Boundaries** | Enforced 9-package isolation verified by `tests/test_module_boundaries.py` and `ANTIGRAVITY_RULES.md`. | Flat `joefish/src/` module namespace with 36 files; 7 earlier reference copies in `joefish/docs/spec/`. |
| **Persistence & Telemetry** | SQLite WAL (`telemetry/history_store.py`, `telemetry/journal.py`) + atomic JSON (`os.fsync` + `os.replace`) + Markdown debriefs. | Append-only JSONL (`returns.jsonl`) + `.npz` weight files. |
| **Baseline Test Health** | **128 passed, 0 failed, 2 skipped** (81% statement coverage across 6,213 statements). | 66 passed, 2 failed without system Tesseract binary (67% coverage across 3,280 statements). |
| **Simulation & Replay** | Deterministic `tools/replay_harness.py`, `tools/sim_1000_real_tables.py` (Model P/H + moving-block bootstrap), `tools/recursive_tuner.py`. | Unseeded Monte Carlo script `joefish/src/simulate.py` (0% test coverage). |

## 3. Architecture Decision Records (ADRs)

### ADR-001: Preserve Both Trees; Designate Architecture A as Authoritative Release Target
- **Context:** Both trees have passing test suites, separate GitHub Actions workflows, and separate existing GitHub Releases (`latest-windows` and `joefish-agent-latest`).
- **Decision:** Keep Architecture B (`joefish/`) untouched so existing users and tests are not broken, while designating **Architecture A** as the authoritative JoeFi$h 2.0 application for configuration registry, diagnostics, statistical validation, and Windows release packaging.
- **Consequences:** No Electron, React, or Node.js migration is introduced; `ANTIGRAVITY_RULES.md` 9-package boundaries remain strictly enforced.

### ADR-002: Unified Versioned Configuration Registry in `config/registry.py`
- **Context:** Root has 5 JSON files under `config/` plus `config/profiles.py`, while `joefish/` uses `config.yaml` + `tables/` + `profiles/` + `values/`.
- **Decision:** Add `config/registry.py` (within the allowed `config/` supporting directory) exposing metadata (`name`, `current_value`, `default_value`, `data_type`, `source`, `constraints`, `last_modified_utc`, `version`, `confidence`) for every authoritative configuration key and loaded file without violating 9-package sibling import rules.

### ADR-003: Built-in System Diagnostics (`harness/diagnostics.py`) + CLI Flags
- **Context:** With 9 core packages, optional ONNX models (`vision/neural_onnx.py`, `policy/rl_policy.py`), and SQLite telemetry, users need honest runtime truth rather than assumed green indicators.
- **Decision:** Implement `harness/diagnostics.py` wired into `harness/cli.py` (`--version`, `--selftest`, `--diagnostics`, `--smoke`, `--export-diagnostics`) and `harness/app_gui.py` (Diagnostics dialog + `[RUN SELF TEST]` / `[EXPORT DIAGNOSTICS]`). Every status is derived from live checks; missing `.onnx` models report `NOT LOADED (NO_MODEL_FILE)` honestly.
