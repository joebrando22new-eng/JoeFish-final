#!/usr/bin/env python3
"""Verify every version string in the tree matches the top-level VERSION file.

Checks package.json, app/package.json, daemon DAEMON_VERSION, the renderer
bridge version, and the NSIS default APP_VERSION. Fails loudly on drift so a
version bump is a single-file change plus regeneration.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
failures = []


def check(label, actual):
    expected = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if actual != expected:
        failures.append(f"{label}: {actual!r} != VERSION {expected!r}")
    return expected


def main() -> int:
    expected = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(\.\d+)?", expected):
        print(f"VERSION file malformed: {expected!r}", file=sys.stderr)
        return 1

    check("package.json", json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"])
    check("app/package.json", json.loads((ROOT / "app" / "package.json").read_text(encoding="utf-8"))["version"])

    daemon = (ROOT / "engine-daemon" / "src" / "daemon.py").read_text(encoding="utf-8")
    m = re.search(r'DAEMON_VERSION\s*=\s*"([^"]+)"', daemon)
    check("daemon.py DAEMON_VERSION", m.group(1) if m else None)

    bridge = (ROOT / "app" / "dist" / "assets" / "section3-bridge.js").read_text(encoding="utf-8")
    m = re.search(r'this\.version\s*=\s*"([^"]+)"', bridge)
    check("section3-bridge.js version", m.group(1) if m else None)

    nsi = (ROOT / "installer" / f"joefish-{expected}.nsi").read_text(encoding="utf-8")
    m = re.search(r'!define APP_VERSION\s+"([^"]+)"', nsi)
    check("installer APP_VERSION default", m.group(1) if m else None)

    if failures:
        for f in failures:
            print("FAIL:", f, file=sys.stderr)
        return 1
    print(f"version OK: all locations at {expected} (VERSION)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

