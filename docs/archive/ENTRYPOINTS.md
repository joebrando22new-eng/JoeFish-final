# JoeFi$h 2.0 — Entry Points & Packaging Map

Every executable entry point, GUI, desktop installer, and GitHub Actions workflow in this repository is mapped below from verified source inspection.

## 1. Python Entry Points

| Entry Point | Architecture | Launches | Bundled Configs / Assets | Historical Persistence |
| --- | --- | --- | --- | --- |
| `joefish` (`harness/cli.py:main`) | **A (Authoritative)** | Headless `launch`, floating Tkinter `app`, plus `--version`, `--selftest`, `--diagnostics`, `--smoke` | `config/joefish_v2.json`, `config/profiles.py`, `config/*.json` | SQLite WAL (`telemetry/joefish_history.db`, `telemetry/live_session/session.db`) + `learned_params.json` |
| `joefish-app` (`harness/app_gui.py:main`) | **A (Authoritative)** | Compact borderless always-on-top **Tkinter GUI** (`JoeFishApp`) with DPI awareness (`SetProcessDpiAwareness(2)`) | Same as above (resolved via `sys._MEIPASS` when frozen) | Same as above + atomic `boxes.json` & `session_templates.json` |
| `python -m tools.replay_harness` | **A (Authoritative)** | Deterministic 30 FPS offline replay simulator (stdout JSON report) | `config/universal_fish_tables.json` | None (in-memory report) |
| `python -m tools.sim_1000_real_tables` | **A (Authoritative)** | Synthetic Model P / Model H / `--live-csv` moving-block bootstrap CLI | None (CLI args / optional CSV) | None (stdout summary) |
| `python -m tools.venice_client` | **A (Dev/Optional CLI)** | Standalone Venice AI `/chat/completions` smoke test (not imported by runtime `harness/`) | Optional `.env` (`VENICE_API_KEY`) | None |
| `joefish/app.py` -> `joefish/src/app.py` | **B (Nested Agent)** | FastAPI + uvicorn local web server serving `joefish/ui/index.html` and opening default web browser | `joefish/config.yaml`, `profiles/`, `tables/`, `values/`, `digits/`, `ui/` | Append-only JSONL (`returns.jsonl`) + `.npz` online logistic weights |
| `joefish/run.py` -> `joefish/src/run.py` | **B (Nested Agent)** | Headless CLI (`--slug`, `--dry`, `--anchor`, `--allow-unprofiled`) driving browser/window/ADB adapter | Same as `joefish/app.py` | Same as `joefish/app.py` |

## 2. PyInstaller Specs & Windows Installers

| Build Definition | Target Architecture | Entry Script | Output Artifact | Notes |
| --- | --- | --- | --- | --- |
| `tools/joefish.spec` | **A (Authoritative)** | `harness/app_gui.py` | `dist/JoeFish.exe` (~25.6 MB, single-file `EXE` with no `COLLECT`) | Bundles `config/*.json` plus `engine/` and `agent/` hidden imports; follows `ANTIGRAVITY_RULES.md` (`console=False`, `sys._MEIPASS`). |
| `tools/run.spec` | **A (Authoritative) / Golden Toad rules CLI** | `run.py` | `dist/run.exe` (single-file `EXE` with no `COLLECT`, `console=True`) | Golden Toad EV/pattern rules CLI (`--selftest`, verdict-gated `--sim`); bundled next to `JoeFish.exe` in `tools/JoeFish_2_0_Setup.iss` (`JoeFish-2.0-Setup.exe`). |
| `Install_JoeFish_to_Desktop.bat` + `tools/install_to_desktop.ps1` | **A (Authoritative)** | Compiles `tools/joefish.spec` | Copies `dist/JoeFish.exe` to Desktop | Local one-click Windows build script. |
| `joefish/installer/joefish_agent.spec` | **B (Nested Agent)** | `joefish/src/app.py` | `joefish/dist/JoeFish-Agent.exe` (~131 MB) | Bundles `ui/`, `profiles/`, `tables/`, `digits/`, `values/`, Playwright data; `console=True`. |
| `joefish/installer/JoeFish_Setup.iss` | **B (Nested Agent)** | Wraps `JoeFish-Agent.exe` | `joefish/dist/JoeFish-Setup-x64.exe` (~131.5 MB) | Inno Setup 6 wizard; optional post-install Tesseract + Playwright Chromium tasks. |
| `joefish/Install_JoeFish.bat` + `joefish/installer/install_windows.ps1` | **B (Nested Agent)** | Local venv / PyInstaller / Inno Setup | Desktop shortcut or `.exe` / Setup | Nested installer for Architecture B. |

## 3. GitHub Actions Workflows & Live Releases (Verified via `gh`)

| Workflow File | Architecture Built | Existing GitHub Release | Latest Observed Run Status |
| --- | --- | --- | --- |
| `.github/workflows/build-windows.yml` (`Build Windows JoeFish.exe`) | **A (Authoritative)** | `latest-windows` (`JoeFish.exe` 25.6 MB, `SHA256SUMS.txt`) | Run `49207413488` (2026-12-14): tests & PyInstaller **succeeded** (`24.44 MB`), failed at `actions/upload-artifact` due to GitHub artifact storage quota exhaustion. |
| `.github/workflows/build-joefish-installer.yml` (`Build JoeFi$h Windows Installer`) | **B (Nested Agent)** | `joefish-agent-latest` (`JoeFish-Agent.exe` 130.8 MB, `JoeFish-Setup-x64.exe` 131.5 MB, `SHA256SUMS.txt`) | Run `47414003846` (2026-12-04): **succeeded**. |
