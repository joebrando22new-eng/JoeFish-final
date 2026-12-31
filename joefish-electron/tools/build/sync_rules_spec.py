#!/usr/bin/env python3
"""Single source of truth for Section 3 numeric rules.

Reads shared/rules-spec.json and materializes:
  - engine-daemon/src/engine/rules_spec.py (authoritative Python daemon constants)
  - the generated block inside app/dist/assets/section3-bridge.js (renderer mirror constants)

Usage:
  python tools/build/sync_rules_spec.py           # rewrite generated outputs
  python tools/build/sync_rules_spec.py --check   # fail if checked-in outputs drifted
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "shared" / "rules-spec.json"
PY_PATH = ROOT / "engine-daemon" / "src" / "engine" / "rules_spec.py"
JS_PATH = ROOT / "app" / "dist" / "assets" / "section3-bridge.js"
JS_BEGIN = "  // <rules-spec:begin>"
JS_END = "  // <rules-spec:end>"


def fmt_num(v):
    if isinstance(v, bool):
        raise TypeError("boolean is not a numeric constant")
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


def py_num(v):
    if isinstance(v, bool):
        raise TypeError("boolean is not a numeric constant")
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


def generate_python(spec: dict) -> str:
    lines = [
        '"""GENERATED from shared/rules-spec.json by tools/build/sync_rules_spec.py.',
        "",
        "Do not edit by hand; edit the JSON spec and run the sync tool.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        f"DMG_CUT = {py_num(spec['dmgCut'])}",
        f"BOSS_BUDGET_MULT = {py_num(spec['bossBudgetMult'])}",
        "",
        "CLASSES = {",
    ]
    for name, cls in spec["classes"].items():
        lo, hi = cls["odds"]
        lines.append(
            f'    "{name}": (({py_num(lo)}, {py_num(hi)}), {py_num(cls["rtp"])}),'
        )
    lines += [
        "}",
        "",
        "PRIORS = {",
        "    c: ((lo + hi) / 2 * DMG_CUT / r, max(1e-6, (hi - lo) / 4 * DMG_CUT / r))",
        "    for c, ((lo, hi), r) in CLASSES.items()",
        "}",
        "",
        f"LULL_WINDOW = {py_num(spec['lullWindow'])}",
        f"LULL_MIN_KILLS = {py_num(spec['lullMinKills'])}",
        f"DEPLETION_FISH = {py_num(spec['depletionFish'])}",
        f"OVERKILL_SHOOTERS = {py_num(spec['overkillShooters'])}",
        f"CONVERGE_SEATS = {py_num(spec['convergeSeats'])}",
        f"CONVERGE_WINDOW = {py_num(spec['convergeWindow'])}",
        f"CONVERGE_RADIUS = {py_num(spec['convergeRadius'])}",
        f"OUTCOME_HORIZON = {py_num(spec['outcomeHorizon'])}",
        "",
        "TTL = {",
    ]
    for name, ttl in spec["ttl"].items():
        lines.append(f'    "{name}": {py_num(ttl)},')
    lines += ["}", ""]
    return "\n".join(lines)


def generate_js_block(spec: dict) -> str:
    lines = [
        JS_BEGIN + " (generated from shared/rules-spec.json by tools/build/sync_rules_spec.py; do not edit by hand)",
        f"  const DMG_CUT = {fmt_num(spec['dmgCut'])};",
        f"  const BOSS_BUDGET_MULT = {fmt_num(spec['bossBudgetMult'])};",
        "  const SQRT_PI = Math.sqrt(Math.PI);",
        "  const SQRT2 = Math.SQRT2;",
        "",
        "  const CLASSES = {",
    ]
    for name, cls in spec["classes"].items():
        lo, hi = cls["odds"]
        lines.append(f"    {name}: [[{fmt_num(lo)}, {fmt_num(hi)}], {fmt_num(cls['rtp'])}],")
    lines += [
        "  };",
        "",
        "  const PRIORS = {};",
        "  for (const k of Object.keys(CLASSES)) {",
        "    const [[lo, hi], r] = CLASSES[k];",
        "    PRIORS[k] = [(lo + hi) / 2 * DMG_CUT / r, Math.max(1e-6, (hi - lo) / 4 * DMG_CUT / r)];",
        "  }",
        "",
        f"  const LULL_WINDOW = {fmt_num(spec['lullWindow'])};",
        f"  const LULL_MIN_KILLS = {fmt_num(spec['lullMinKills'])};",
        f"  const DEPLETION_FISH = {fmt_num(spec['depletionFish'])};",
        f"  const OVERKILL_SHOOTERS = {fmt_num(spec['overkillShooters'])};",
        f"  const CONVERGE_SEATS = {fmt_num(spec['convergeSeats'])};",
        f"  const CONVERGE_WINDOW = {fmt_num(spec['convergeWindow'])};",
        f"  const CONVERGE_RADIUS = {fmt_num(spec['convergeRadius'])};",
        "",
        "  const TTL = {",
    ]
    for name, ttl in spec["ttl"].items():
        lines.append(f"    {name}: {fmt_num(ttl)},")
    lines += [
        "  };",
        "",
        "  // Section 3 weapon specs in Electron renderer (costMultiplier == _eval mult).",
        "  const S3_WEAPONS = {",
    ]
    for wid, w in spec["weapons"].items():
        wname = "null" if w["name"] is None else json.dumps(w["name"])
        lines.append(
            f'    {wid}: {{ id: {json.dumps(w["id"])}, name: {wname}, mult: {fmt_num(w["mult"])}, '
            f'count: {fmt_num(w["count"])}, cooldown: {fmt_num(w["cooldown"])} }},'
        )
    lines += ["  };", JS_END]
    return "\n".join(lines)


def replace_js_block(text: str, block: str) -> str:
    lines = text.splitlines(keepends=True)
    start = end = None
    for idx, line in enumerate(lines):
        stripped = line.rstrip("\r\n")
        if stripped.startswith(JS_BEGIN):
            start = idx
        elif stripped.startswith(JS_END):
            end = idx
            break
    if start is None or end is None or end <= start:
        raise SystemExit(f"JS constants markers not found or invalid in {JS_PATH}")
    if sum(1 for line in lines if line.startswith(JS_BEGIN)) != 1:
        raise SystemExit("Expected exactly one JS rules-spec begin marker")
    nl = "\r\n" if "\r\n" in text else "\n"
    block_with_nl = block.replace("\n", nl) + nl
    return "".join(lines[:start]) + block_with_nl + "".join(lines[end + 1 :])


def main() -> int:
    check = "--check" in sys.argv[1:]
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    if spec.get("schemaVersion") != 1:
        raise SystemExit(f"Unsupported rules-spec schemaVersion: {spec.get('schemaVersion')!r} (expected 1)")
    py_expected = generate_python(spec)
    js_text = JS_PATH.read_text(encoding="utf-8")
    js_expected = replace_js_block(js_text, generate_js_block(spec))

    drift = []
    py_current = PY_PATH.read_text(encoding="utf-8") if PY_PATH.exists() else ""
    if py_current != py_expected:
        drift.append(str(PY_PATH.relative_to(ROOT)))
    if js_text != js_expected:
        drift.append(str(JS_PATH.relative_to(ROOT)))

    if check:
        if drift:
            print("rules-spec drift detected in: " + ", ".join(drift), file=sys.stderr)
            print("Run: python tools/build/sync_rules_spec.py", file=sys.stderr)
            return 1
        print("rules-spec OK: shared/rules-spec.json matches Python and JS constants")
        return 0

    PY_PATH.parent.mkdir(parents=True, exist_ok=True)
    PY_PATH.write_text(py_expected, encoding="utf-8", newline="\n")
    JS_PATH.write_text(js_expected, encoding="utf-8", newline="")
    print("rules-spec synced:", ", ".join(str(p.relative_to(ROOT)) for p in (PY_PATH, JS_PATH)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
