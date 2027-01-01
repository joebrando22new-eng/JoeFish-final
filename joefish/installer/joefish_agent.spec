# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 6.22+ one-file build spec for JoeFi$h (Golden Toad Jackpot Agent).

Rules (ANTIGRAVITY_RULES.md):
- NEVER pass `onefile=True` to `EXE()`.
- Pass `a.binaries` and `a.datas` directly into `EXE()` with NO `COLLECT()` call.
- Bundled files are resolved at runtime via `sys._MEIPASS` (see `paths.py`).
"""
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

playwright_datas = collect_data_files("playwright", include_py_files=False)

hidden = (
    [
        "panel",
        "engine",
        "paths",
        "adapters",
        "adapters.base",
        "adapters.browser",
        "adapters.window",
        "adapters.adb",
        "game",
        "game.golden_toad",
        "aim",
        "attempts",
        "budget",
        "ceiling",
        "config_valid",
        "contend",
        "controls",
        "costcal",
        "detect",
        "discover",
        "duty",
        "exam",
        "fill",
        "habits",
        "hotkeys",
        "learn",
        "ledger",
        "observe",
        "onfield",
        "overlay_import",
        "policy",
        "prep",
        "profiler",
        "profiles",
        "readverify",
        "registry",
        "returns",
        "status_gate",
        "tremor",
        "values",
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "cv2",
        "numpy",
        "pytesseract",
        "yaml",
        "httpx",
        "mss",
        "pynput",
    ]
    + collect_submodules("pynput")
    + collect_submodules("playwright")
    + (
        ["win32gui", "win32ui", "win32api", "win32con", "pydirectinput", "pygetwindow"]
        if sys.platform == "win32"
        else ["pygetwindow"]
    )
)

a = Analysis(
    ["../src/app.py"],
    pathex=["../src"],
    binaries=[],
    datas=[
        ("../config.yaml", "."),
        ("../ui", "ui"),
        ("../profiles", "profiles"),
        ("../tables", "tables"),
        ("../digits", "digits"),
        ("../values", "values"),
    ]
    + playwright_datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="JoeFish-Agent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
