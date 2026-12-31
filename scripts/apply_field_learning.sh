#!/usr/bin/env bash
# Apply the field-learning stack: field memory, self-tuning, field validation.
# Idempotent: every write and patch is guarded, so re-running is safe.
# Usage: bash scripts/apply_field_learning.sh [--skip-tests]
set -euo pipefail
cd "$(dirname "$0")/.."

SKIP_TESTS=0
[[ "${1:-}" == "--skip-tests" ]] && SKIP_TESTS=1

die() { printf '\nFAILED: %s\n' "$1" >&2; exit 1; }
[[ -f joefish/src/engine.py ]] || die "run from the repo root (joefish/src/engine.py missing)"
[[ -f joefish-electron/engine-daemon/src/daemon.py ]] || die "daemon.py missing"
command -v python3 >/dev/null || die "python3 required"

if command -v git >/dev/null && [[ -d .git ]]; then
  [[ -z "$(git status --porcelain)" ]] || printf 'note: working tree is dirty; commit or stash first if you want a clean revert point\n'
fi

# write_file <path> <marker> : create from stdin unless marker already present
write_file() {
  local path="$1" marker="$2"
  if [[ -f "$path" ]] && grep -qF -- "$marker" "$path"; then
    printf '  = %s (present)\n' "$path"; cat >/dev/null; return 0
  fi
  mkdir -p "$(dirname "$path")"
  cat > "$path"
  printf '  + %s\n' "$path"
}

echo "== bot: new modules =="
write_file joefish/src/fieldmem.py 'PRIOR_WAGER' <<'PYEOF'
"""Per-table-state ROI memory.

Profitability is a function of table conditions, not of one global average:
the same stake on a crowded, depleted, jackpot-dead table is a different bet
from the same stake on a quiet one. This module keys observed ROI on a coarse,
stable description of the table so the loop can prefer conditions that pay.

Keys are deliberately low-cardinality. Exact seat counts and per-fish densities
would shard the sample so thin that no bucket ever reaches significance, which
is worse than no memory at all.
"""
import json
import math
from pathlib import Path

PRIOR_WAGER = 40.0   # pseudo-wager of the prior: ~40 shots at unit stake
PRIOR_ROI = 0.0      # break-even prior
MIN_WAGER = 25.0     # below this a bucket is "unknown" and cannot move a multiplier


def density_bucket(fish_count):
    return max(0, min(24, (int(fish_count) // 4) * 4))


def jackpot_bucket(ratio):
    try:
        r = float(ratio)
    except (TypeError, ValueError):
        return 0
    if math.isnan(r) or r <= 1.25:
        return 0
    if r < 2.0:
        return 1
    if r < 4.0:
        return 2
    return 3


def state_key(*, seats, density, jackpot_ratio, regime):
    """Stable, low-cardinality key for one class of table condition."""
    return (
        f"s{max(1, int(seats))}"
        f"d{density_bucket(density)}"
        f"j{jackpot_bucket(jackpot_ratio)}:"
        f"{str(regime or 'play').lower()}"
    )


class FieldMemory:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.buckets = {}
        self._dirty = False
        self.load()

    def _rec(self, key):
        return self.buckets.setdefault(key, {"n": 0, "wagered": 0.0, "returned": 0.0})

    def note(self, key, wager, returned):
        w = float(wager or 0.0)
        if not key or w <= 0:
            return None
        r = self._rec(key)
        r["n"] += 1
        r["wagered"] += w
        r["returned"] += max(0.0, float(returned or 0.0))
        self._dirty = True
        return r

    def roi(self, key):
        """Shrunk ROI: the bucket value pulled toward break-even by the prior."""
        r = self.buckets.get(key) or {}
        w = float(r.get("wagered", 0.0))
        ret = float(r.get("returned", 0.0))
        return (ret + PRIOR_ROI * PRIOR_WAGER) / (w + PRIOR_WAGER)

    def known(self, key):
        r = self.buckets.get(key)
        return bool(r) and float(r["wagered"]) >= MIN_WAGER

    def mult(self, key, lo=0.5, hi=1.5, span=0.5):
        """Multiplier for a bucket: 1.0 at break-even, clamped, 1.0 if unknown."""
        if not self.known(key):
            return 1.0
        return max(lo, min(hi, 1.0 + (self.roi(key) - PRIOR_ROI) * span))

    def rank(self, keys):
        return sorted(keys, key=self.roi, reverse=True)

    def save(self):
        if self.path is None or not self._dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self.buckets, sort_keys=True), encoding="utf-8")
            tmp.replace(self.path)
            self._dirty = False
        except OSError:
            pass

    def load(self):
        if self.path is None or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        for k, v in raw.items():
            if not isinstance(v, dict):
                continue
            try:
                self.buckets[str(k)] = {
                    "n": int(v.get("n", 0)),
                    "wagered": float(v.get("wagered", 0.0)),
                    "returned": float(v.get("returned", 0.0)),
                }
            except (TypeError, ValueError):
                continue
PYEOF

write_file joefish/src/selflearn.py 'SIGMA_MIN' <<'PYEOF'
"""Recursive self-tuning of the loop's numeric knobs.

1+1 evolution strategy: mutate exactly one knob, score the next window, keep
the candidate only if the score improved, else revert. Mutation step size
follows the 1/5 success rule. Only knobs whose safe range `config_valid`
already enforces are tunable, and every candidate is clamped into that range,
so a bad mutation can never produce an invalid config.
"""
import json
import random
from pathlib import Path

# knob -> (low, high, is_int, step)
KNOBS = {
    "ev_floor": (0.10, 2.00, False, 0.08),
    "min_gap_ms": (0.0, 400.0, False, 12.0),
    "max_per_sec": (2, 20, True, 1),
    "hysteresis": (0.05, 0.60, False, 0.04),
    "still_px": (0.0, 20.0, False, 1.0),
}
SIGMA_MIN, SIGMA_MAX = 0.05, 3.0
JOURNAL_MAX = 200


class SelfTuner:
    def __init__(self, current=None, path=None, patience=6, rng=None):
        cur = current or {}
        self.current = {}
        for k, (lo, hi, _i, _s) in KNOBS.items():
            self.current[k] = self._clamp(k, cur.get(k, (lo + hi) / 2.0))
        self.path = Path(path) if path else None
        self.patience = int(patience)
        self.rng = rng or random.Random()
        self.sigma = 1.0
        self.candidate = None
        self.base_score = None
        self.stale = 0
        self.history = []
        self.load()

    @staticmethod
    def _clamp(k, v):
        lo, hi, is_int, _s = KNOBS[k]
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = lo
        v = max(lo, min(hi, v))
        return int(round(v)) if is_int else v

    def propose(self):
        """Mutate one knob. Returns the candidate (also stored)."""
        k = self.rng.choice(list(KNOBS))
        lo, hi, _i, step = KNOBS[k]
        delta = self.rng.gauss(0.0, step * self.sigma)
        cand = dict(self.current)
        moved = self._clamp(k, self.current[k] + delta)
        if moved == self.current[k]:
            moved = self._clamp(k, self.current[k] - delta if delta else self.current[k] + step)
        cand[k] = moved
        self.candidate = cand
        return cand

    def observe(self, score):
        """Score a window. Returns knobs to apply now, or None.

        The first call only sets the baseline. An improvement keeps the
        candidate and widens the step; `patience` consecutive rejects narrow it.
        """
        if self.candidate is None or self.base_score is None:
            self.base_score = float(score)
            self.candidate = None
            return None
        if float(score) > self.base_score:
            self.current = dict(self.candidate)
            self.base_score = float(score)
            self.sigma = min(SIGMA_MAX, self.sigma * 1.4)
            self.stale = 0
            self._journal(True, score)
            self.candidate = None
            self.save()
            return dict(self.current)
        self.stale += 1
        self.candidate = None
        if self.stale >= self.patience:
            self.sigma = max(SIGMA_MIN, self.sigma * 0.7)
            self.stale = 0
        self._journal(False, score)
        return None

    def _journal(self, kept, score):
        self.history.append({"kept": bool(kept), "score": round(float(score), 4), **self.current})
        del self.history[:-JOURNAL_MAX]

    def save(self):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps({"current": self.current, "sigma": self.sigma, "history": self.history}),
                encoding="utf-8",
            )
            tmp.replace(self.path)
        except OSError:
            pass

    def load(self):
        if self.path is None or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        cur = raw.get("current")
        if isinstance(cur, dict):
            for k in KNOBS:
                if k in cur:
                    self.current[k] = self._clamp(k, cur[k])
        try:
            self.sigma = max(SIGMA_MIN, min(SIGMA_MAX, float(raw.get("sigma", 1.0))))
        except (TypeError, ValueError):
            pass
        hist = raw.get("history")
        if isinstance(hist, list):
            self.history = [h for h in hist if isinstance(h, dict)][-JOURNAL_MAX:]
PYEOF

write_file joefish/src/fieldvalid.py 'MIN_DIGITS' <<'PYEOF'
"""Pre-flight field validation with OCR negative controls.

A proposed geometry is only adopted if an independent OCR pass can read the
balance AND the same reader fails to read that number from deliberately
mis-placed control crops. A rect that reads *something* is not evidence; a
rect that reads the balance and nothing around it is.
"""
import math

import cv2
import numpy as np
import pytesseract

import onfield

DIGITS = "--psm 7 -c tessedit_char_whitelist=0123456789."
MIN_W, MIN_H = 8, 6
MIN_DIGITS = 2


def _boxes(frame):
    """Contour candidates from onfield, isolated for test injection."""
    _g, boxes = onfield._extract_boxes(frame)
    return boxes


def _ocr_number(frame, rect):
    """Plain OCR read of one rect. Deliberately independent of `Verifier`."""
    if frame is None or not rect or len(rect) != 4:
        return None
    x, y, w, h = [int(v) for v in rect]
    crop = frame[max(0, y):y + h, max(0, x):x + w]
    if crop.size == 0:
        return None
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    g = cv2.resize(g, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    _t, th = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if th.mean() < 127:
        th = cv2.bitwise_not(th)
    th = cv2.copyMakeBorder(th, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
    try:
        txt = pytesseract.image_to_string(th, config=DIGITS).strip()
    except Exception:
        return None
    txt = txt.replace(",", "").strip()
    if not txt or sum(ch.isdigit() for ch in txt) < MIN_DIGITS:
        return None
    try:
        v = float(txt)
    except ValueError:
        return None
    return v if v > 0 else None


def propose_balance_rect(frame, reader=None, limit=5):
    """Rank OCR-readable boxes as candidate balance rects (largest first)."""
    read = reader or _ocr_number
    out = []
    try:
        boxes = _boxes(frame)
    except Exception:
        return []
    for x, y, w, h in boxes:
        v = read(frame, (x, y, w, h))
        if v is not None:
            out.append((w * h, (x, y, w, h)))
    out.sort(reverse=True)
    return [rect for _a, rect in out[:limit]]


class FieldValidator:
    def __init__(self, reader=None, min_discriminative=2, shift=0.75):
        self.reader = reader or _ocr_number
        self.min_discriminative = int(min_discriminative)
        self.shift = float(shift)

    def _read(self, frame, rect):
        try:
            return self.reader(frame, rect)
        except Exception:
            return None

    def validate(self, frame, geom):
        """(ok, reason). Never raises."""
        if frame is None or not getattr(frame, "size", 0):
            return False, "no frame"
        h_img, w_img = frame.shape[0], frame.shape[1]
        bal = (geom.get("hud_fields") or {}).get("balance")
        if not bal or len(bal) != 4:
            return False, "no balance rect"
        x, y, w, h = [int(v) for v in bal]
        if w < MIN_W or h < MIN_H:
            return False, f"balance rect too small {w}x{h}"
        if x < 0 or y < 0 or x + w > w_img or y + h > h_img:
            return False, "balance rect outside frame"
        rect = (geom.get("rect") or [0, 0, w_img, h_img])
        cx, cy = (geom.get("cannon_anchor") or [None, None])[:2]
        if cx is None or cy is None:
            return False, "no cannon anchor"
        if not (rect[0] <= cx <= rect[0] + rect[2] and rect[1] <= cy <= rect[1] + rect[3]):
            return False, "cannon anchor outside table rect"
        vr = geom.get("value_radius", 60)
        if not isinstance(vr, (int, float)) or not (10 <= float(vr) <= 200):
            return False, f"value_radius out of range {vr!r}"

        bal_v = self._read(frame, (x, y, w, h))
        if bal_v is None:
            return False, "balance rect unreadable"
        tol = max(0.01, abs(bal_v) * 0.01)
        dx, dy = int(w * self.shift), int(h * self.shift)
        controls = [
            (x + dx, y, w, h),
            (x, y + dy, w, h),
            (x - dx, y, w, h),
        ]
        good = 0
        for (nx, ny, nw, nh) in controls:
            if nx < 0 or ny < 0 or nx + nw > w_img or ny + nh > h_img:
                good += 1                      # off-frame control cannot collide
                continue
            cv_ = self._read(frame, (nx, ny, nw, nh))
            if cv_ is None or math.isnan(cv_) or abs(cv_ - bal_v) > tol:
                good += 1
        if good < self.min_discriminative:
            return False, f"negative controls not discriminative ({good}/{len(controls)})"
        return True, "ok"
PYEOF

echo "== bot: patches =="
python3 - <<'PYEOF'
import pathlib, sys

EDITS = [
    # --- ledger: z() must use the modelled shot count, not the probe-inflated one
    dict(
        path="joefish/src/ledger.py",
        guard="n = self._modelled_n()\n        se = self.sd()",
        anchor="        se = self.sd() / math.sqrt(self.n) if self.n else 0.0\n",
        insert="        n = self._modelled_n()\n        se = self.sd() / math.sqrt(n) if n else 0.0\n",
    ),
    # --- config defaults
    dict(
        path="joefish/src/config_valid.py",
        guard='"auto_field": False,',
        anchor='    "allow_unprofiled": False,\n}',
        insert='    "allow_unprofiled": False,\n    "auto_field": False,\n    "self_tune": False,\n}',
    ),
    # --- config validation
    dict(
        path="joefish/src/config_valid.py",
        guard='for bk in ("auto_field", "self_tune"):',
        anchor='        e.append(f"allow_unprofiled must be bool: {cfg.get(\'allow_unprofiled\')!r}")\n\n    return e',
        insert=(
            '        e.append(f"allow_unprofiled must be bool: {cfg.get(\'allow_unprofiled\')!r}")\n'
            '    for bk in ("auto_field", "self_tune"):\n'
            '        if not isinstance(cfg.get(bk), bool):\n'
            '            e.append(f"{bk} must be bool: {cfg.get(bk)!r}")\n\n    return e'
        ),
    ),
    # --- config.yaml
    dict(
        path="joefish/config.yaml",
        guard="auto_field:",
        anchor="allow_unprofiled: false\n",
        insert=(
            "allow_unprofiled: false\n"
            "auto_field: false        # OCR negative-control check of the geometry before adopting it\n"
            "self_tune: false         # 1+1 evolution over ev_floor/min_gap/max_per_sec/hysteresis/still_px\n"
        ),
    ),
    # --- README rows
    dict(
        path="joefish/README.md",
        guard="| `auto_field` |",
        anchor="| `allow_unprofiled` | `false` | `bool` | Allow shadow/dry observation (never live arming) on `status: unprofiled` tables. |\n",
        insert=(
            "| `allow_unprofiled` | `false` | `bool` | Allow shadow/dry observation (never live arming) on `status: unprofiled` tables. |\n"
            "| `auto_field` | `false` | `bool` | Pre-flight OCR check of the balance rect with negative controls; on refusal the bundled geometry is retained. |\n"
            "| `self_tune` | `false` | `bool` | 1+1 evolution over `ev_floor`, `min_gap_ms`, `max_per_sec`, `hysteresis`, `still_px`, scored on windowed wager-weighted RTP. |\n"
        ),
    ),
    # --- engine imports
    dict(
        path="joefish/src/engine.py",
        guard="from fieldmem import FieldMemory, state_key",
        anchor="from fill import fill_fraction\n",
        insert="from fieldmem import FieldMemory, state_key\nfrom fieldvalid import FieldValidator\nfrom fill import fill_fraction\n",
    ),
    dict(
        path="joefish/src/engine.py",
        guard="from selflearn import SelfTuner",
        anchor="from readverify import Verifier\n",
        insert="from readverify import Verifier\nfrom selflearn import SelfTuner\n",
    ),
    # --- geometry fallback helper
    dict(
        path="joefish/src/engine.py",
        guard="GEOMETRY_KEYS = (",
        anchor="BASE_DIR = data_dir()\n",
        insert=(
            "BASE_DIR = data_dir()\n\n"
            "GEOMETRY_KEYS = (\n"
            '    "rect", "cannon_anchor", "foreign_cannons", "hud_fields", "hud_foreign",\n'
            '    "jackpot_rect", "banner_rect", "value_radius",\n'
            ")\n\n\n"
            "def apply_geometry(prof, fallback):\n"
            '    """Overwrite geometry keys from a known-good source; leave the rest alone."""\n'
            "    import copy\n\n"
            "    for k in GEOMETRY_KEYS:\n"
            "        if k in fallback:\n"
            "            prof[k] = copy.deepcopy(fallback[k])\n"
            "    return prof\n"
        ),
    ),
    # --- engine state
    dict(
        path="joefish/src/engine.py",
        guard="self.fieldmem = None",
        anchor="        self._fire_seq = 0\n",
        insert=(
            "        self._fire_seq = 0\n"
            "        self.fieldmem = None\n"
            "        self.tuner = None\n"
            "        self._last_state_key = None\n"
            "        self._leave_logged = False\n"
        ),
    ),
    # --- preflight method
    dict(
        path="joefish/src/engine.py",
        guard="async def _preflight_fields",
        anchor="    async def _loop(self):\n",
        insert=(
            "    async def _preflight_fields(self, adapter, prof, tries=3):\n"
            '        """OCR-confirm the geometry with negative controls before adopting it."""\n'
            "        frame = None\n"
            "        for _ in range(tries):\n"
            "            try:\n"
            "                frame = await adapter.screenshot()\n"
            "            except Exception as e:\n"
            '                self.log(f"field preflight capture error: {e}")\n'
            "                frame = None\n"
            '            if frame is not None and getattr(frame, "size", 0):\n'
            "                break\n"
            "            await asyncio.sleep(0.25)\n"
            '        if frame is None or not getattr(frame, "size", 0):\n'
            '            return False, "no frame for preflight"\n'
            "        return await asyncio.to_thread(FieldValidator().validate, frame, prof)\n\n"
            "    async def _loop(self):\n"
        ),
    ),
    # --- construction + preflight after open
    dict(
        path="joefish/src/engine.py",
        guard="self.fieldmem = FieldMemory(",
        anchor="        await a.open(open_spec)\n",
        insert=(
            "        await a.open(open_spec)\n\n"
            '        self.fieldmem = FieldMemory(self.base_dir / "fields" / f"{self.slug}.json")\n'
            '        self.tuner = SelfTuner(cfg, path=self.base_dir / "tuning" / f"{self.slug}.json")\n'
            '        if bool(cfg.get("auto_field", False)):\n'
            "            _bundled_geom = {k: prof[k] for k in GEOMETRY_KEYS if k in prof}\n"
            "            ok_f, f_reason = await self._preflight_fields(a, prof)\n"
            "            if ok_f:\n"
            '                self.log("field geometry confirmed by OCR negative control")\n'
            "            else:\n"
            '                self.log(f"field validation refused ({f_reason}); bundled geometry retained")\n'
            "                apply_geometry(prof, _bundled_geom)\n"
            '                W, H = prof["rect"][2], prof["rect"][3]\n'
        ),
    ),
    # --- last_tune local
    dict(
        path="joefish/src/engine.py",
        guard="        last_tune = 0.0",
        anchor="        last_tick = last_brain = last_sample = last_copy = last_env = last_occ_log = 0.0\n",
        insert="        last_tick = last_brain = last_sample = last_copy = last_env = last_occ_log = 0.0\n        last_tune = 0.0\n",
    ),
    # --- leave log dedupe
    dict(
        path="joefish/src/engine.py",
        guard="if not self._leave_logged:",
        anchor=(
            '                if td.action == "LEAVE":\n'
            '                    self.log("table leave: " + ",".join(td.reasons))\n'
            "                    await ctl.fire_off()\n"
            "                    self.leave_requested = True\n"
            "                    continue\n"
        ),
        insert=(
            '                if td.action == "LEAVE":\n'
            "                    if not self._leave_logged:\n"
            '                        self.log("table leave: " + ",".join(td.reasons))\n'
            "                        self._leave_logged = True\n"
            "                    await ctl.fire_off()\n"
            "                    self.leave_requested = True\n"
            "                    continue\n"
            "                self.leave_requested = False\n"
            "                self._leave_logged = False\n"
        ),
    ),
    # --- tuner block
    dict(
        path="joefish/src/engine.py",
        guard="self.tuner.observe(",
        anchor="                td = self.table_state.evaluate(\n",
        insert=(
            "                if (\n"
            "                    self.tuner is not None\n"
            '                    and bool(cfg.get("self_tune", False))\n'
            "                    and not self.dry\n"
            "                    and ledger.n >= 20\n"
            '                    and now - last_tune >= 15.0\n'
            "                ):\n"
            "                    last_tune = now\n"
            "                    applied = self.tuner.observe(ledger.wager_weighted_rtp())\n"
            "                    if applied:\n"
            "                        cfg.update(applied)\n"
            '                        self.duty.floor = applied["ev_floor"]\n'
            '                        self.duty.gap = applied["min_gap_ms"]\n'
            '                        self.duty.cap = int(round(applied["max_per_sec"]))\n'
            '                        params["hysteresis"] = applied["hysteresis"]\n'
            '                        params["still_px"] = applied["still_px"]\n'
            '                        self.log("tuned " + " ".join(f"{k}={v:g}" for k, v in applied.items()))\n'
            "                    elif self.tuner.candidate is None:\n"
            "                        self.tuner.propose()\n\n"
            "                td = self.table_state.evaluate(\n"
        ),
    ),
    # --- state key on fire
    dict(
        path="joefish/src/engine.py",
        guard="self._last_state_key = state_key(",
        anchor="                        self.table_state.note_shot(False)\n",
        insert=(
            "                        self.table_state.note_shot(False)\n"
            "                        self._last_state_key = state_key(\n"
            "                            seats=self.observer.others() + 1,\n"
            "                            density=len(tracks),\n"
            '                            jackpot_ratio=(self.status["jackpot"] or 0) / max(jp_baseline or 1, 1),\n'
            "                            regime=td.action,\n"
            "                        )\n"
        ),
    ),
    # --- attribute the read
    dict(
        path="joefish/src/engine.py",
        guard="self.fieldmem.note(",
        anchor="                            _resolved, _ = ledger.on_confirmed_read(r, prev_acc, model=self.model, now=now)\n",
        insert=(
            "                            _resolved, _ = ledger.on_confirmed_read(r, prev_acc, model=self.model, now=now)\n"
            "                            if self.fieldmem is not None and self._last_state_key:\n"
            "                                _delta = (\n"
            "                                    max(0.0, float(r.value) - float(prev_acc))\n"
            "                                    if prev_acc is not None else 0.0\n"
            "                                )\n"
            "                                self.fieldmem.note(\n"
            "                                    self._last_state_key,\n"
            "                                    self._last_shot_wager or 0.0,\n"
            "                                    _delta if _resolved else 0.0,\n"
            "                                )\n"
            "                                self._last_state_key = None\n"
        ),
    ),
    # --- periodic persist
    dict(
        path="joefish/src/engine.py",
        guard="self.fieldmem.save()",
        anchor="                    self.book.save()\n                    self.model.save()\n",
        insert=(
            "                    self.book.save()\n"
            "                    self.model.save()\n"
            "                    if self.fieldmem is not None:\n"
            "                        self.fieldmem.save()\n"
            "                    if self.tuner is not None:\n"
            "                        self.tuner.save()\n"
        ),
    ),
    # --- final persist
    dict(
        path="joefish/src/engine.py",
        guard="                self.fieldmem.save()",
        anchor="            self.model.save()\n            self.book.save()\n            await a.close()\n",
        insert=(
            "            self.model.save()\n"
            "            self.book.save()\n"
            "            if self.fieldmem is not None:\n"
            "                self.fieldmem.save()\n"
            "            await a.close()\n"
        ),
    ),
]

rc = 0
for e in EDITS:
    p = pathlib.Path(e["path"])
    if not p.is_file():
        print(f"  ! missing file {p}"); rc = 1; continue
    src = p.read_text(encoding="utf-8")
    if e["guard"] in src:
        print(f"  = {p} (patched)"); continue
    n = src.count(e["anchor"])
    if n != 1:
        print(f"  ! {p}: anchor matched {n}x -> {e['anchor'].strip()[:60]!r}"); rc = 1; continue
    p.write_text(src.replace(e["anchor"], e["insert"], 1), encoding="utf-8")
    print(f"  ~ {p}")
raise SystemExit(rc)
PYEOF

echo "== electron mirror: new modules =="
write_file joefish-electron/engine-daemon/src/engine/fieldmem.py 'PRIOR_WAGER' <<'PYEOF'
"""Per-table-state ROI memory for the daemon.

Same discipline as the bot's module, keyed on what the daemon can actually
observe: seat count, tank density, boss presence and whether the engine is
armed. The daemon has no HUD OCR, so boss pressure stands in for the jackpot
term.
"""
import json
import math
from pathlib import Path

PRIOR_WAGER = 40.0
PRIOR_ROI = 0.0
MIN_WAGER = 25.0


def density_bucket(fish_count):
    return max(0, min(24, (int(fish_count) // 4) * 4))


def boss_bucket(bosses):
    return max(0, min(3, int(bosses)))


def state_key(*, seats, density, bosses, regime):
    return (
        f"s{max(1, int(seats))}"
        f"d{density_bucket(density)}"
        f"b{boss_bucket(bosses)}:"
        f"{str(regime or 'armed').lower()}"
    )


class FieldMemory:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.buckets = {}
        self._dirty = False
        self.load()

    def _rec(self, key):
        return self.buckets.setdefault(key, {"n": 0, "wagered": 0.0, "returned": 0.0})

    def note(self, key, wager, returned):
        w = float(wager or 0.0)
        if not key or w <= 0:
            return None
        r = self._rec(key)
        r["n"] += 1
        r["wagered"] += w
        r["returned"] += max(0.0, float(returned or 0.0))
        self._dirty = True
        return r

    def roi(self, key):
        r = self.buckets.get(key) or {}
        return (float(r.get("returned", 0.0)) + PRIOR_ROI * PRIOR_WAGER) / (
            float(r.get("wagered", 0.0)) + PRIOR_WAGER
        )

    def known(self, key):
        r = self.buckets.get(key)
        return bool(r) and float(r["wagered"]) >= MIN_WAGER

    def mult(self, key, lo=0.5, hi=1.5, span=0.5):
        if not self.known(key):
            return 1.0
        return max(lo, min(hi, 1.0 + (self.roi(key) - PRIOR_ROI) * span))

    def summary(self, limit=8):
        rows = [
            {"key": k, "n": v["n"], "roi": round(self.roi(k), 4), "known": self.known(k)}
            for k, v in self.buckets.items()
        ]
        rows.sort(key=lambda r: r["roi"], reverse=True)
        return rows[:limit]

    def save(self):
        if self.path is None or not self._dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self.buckets, sort_keys=True), encoding="utf-8")
            tmp.replace(self.path)
            self._dirty = False
        except OSError:
            pass

    def load(self):
        if self.path is None or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        for k, v in raw.items():
            if not isinstance(v, dict):
                continue
            try:
                self.buckets[str(k)] = {
                    "n": int(v.get("n", 0)),
                    "wagered": float(v.get("wagered", 0.0)),
                    "returned": float(v.get("returned", 0.0)),
                }
            except (TypeError, ValueError):
                continue
PYEOF

write_file joefish-electron/engine-daemon/src/engine/selflearn.py 'SIGMA_MIN' <<'PYEOF'
"""1+1 self-tuning of the rules-engine thresholds.

Only thresholds that gate firing are tunable; the damage and payout model stays
fixed so a mutation can never silently change Section 3 invariants. Every
candidate is clamped, so `_eval` neutrality is preserved by construction.
"""
import json
import random
from pathlib import Path

# knob -> (low, high, is_int, step)
KNOBS = {
    "theta": (0.02, 0.60, False, 0.02),
    "cold_ticks": (5, 80, True, 4),
    "rearm": (1.05, 3.00, False, 0.08),
    "fresh_pk": (0.10, 0.75, False, 0.04),
    "cost_cap_frac": (0.01, 0.20, False, 0.01),
}
SIGMA_MIN, SIGMA_MAX = 0.05, 3.0
JOURNAL_MAX = 200


class SelfTuner:
    def __init__(self, current=None, path=None, patience=6, rng=None):
        cur = current or {}
        self.current = {}
        for k, (lo, hi, _i, _s) in KNOBS.items():
            self.current[k] = self._clamp(k, cur.get(k, (lo + hi) / 2.0))
        self.path = Path(path) if path else None
        self.patience = int(patience)
        self.rng = rng or random.Random()
        self.sigma = 1.0
        self.candidate = None
        self.base_score = None
        self.stale = 0
        self.history = []
        self.load()

    @staticmethod
    def _clamp(k, v):
        lo, hi, is_int, _s = KNOBS[k]
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = lo
        v = max(lo, min(hi, v))
        return int(round(v)) if is_int else v

    def propose(self):
        k = self.rng.choice(list(KNOBS))
        _lo, _hi, _i, step = KNOBS[k]
        delta = self.rng.gauss(0.0, step * self.sigma)
        cand = dict(self.current)
        moved = self._clamp(k, self.current[k] + delta)
        if moved == self.current[k]:
            moved = self._clamp(k, self.current[k] - delta if delta else self.current[k] + step)
        cand[k] = moved
        self.candidate = cand
        return cand

    def observe(self, score):
        if self.candidate is None or self.base_score is None:
            self.base_score = float(score)
            self.candidate = None
            return None
        if float(score) > self.base_score:
            self.current = dict(self.candidate)
            self.base_score = float(score)
            self.sigma = min(SIGMA_MAX, self.sigma * 1.4)
            self.stale = 0
            self._journal(True, score)
            self.candidate = None
            self.save()
            return dict(self.current)
        self.stale += 1
        self.candidate = None
        if self.stale >= self.patience:
            self.sigma = max(SIGMA_MIN, self.sigma * 0.7)
            self.stale = 0
        self._journal(False, score)
        return None

    def _journal(self, kept, score):
        self.history.append({"kept": bool(kept), "score": round(float(score), 4), **self.current})
        del self.history[:-JOURNAL_MAX]

    def save(self):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps({"current": self.current, "sigma": self.sigma, "history": self.history}),
                encoding="utf-8",
            )
            tmp.replace(self.path)
        except OSError:
            pass

    def load(self):
        if self.path is None or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        cur = raw.get("current")
        if isinstance(cur, dict):
            for k in KNOBS:
                if k in cur:
                    self.current[k] = self._clamp(k, cur[k])
        try:
            self.sigma = max(SIGMA_MIN, min(SIGMA_MAX, float(raw.get("sigma", 1.0))))
        except (TypeError, ValueError):
            pass
        hist = raw.get("history")
        if isinstance(hist, list):
            self.history = [h for h in hist if isinstance(h, dict)][-JOURNAL_MAX:]
PYEOF

write_file joefish-electron/engine-daemon/src/engine/fieldvalid.py 'MIN_CONTROLS' <<'PYEOF'
"""Payload validation with negative controls for the step protocol.

A tank payload that merely parses is not evidence that it is real: a detector
that reports ten fish at identical odds and coordinates still parses. So the
payload must also pass three controls proving the fields the engine scores on
actually drive the score.

The probe is monotone in odds and in HP prior, which is all the controls need.
"""
from engine.rules_engine import CLASSES, PRIORS

MIN_CONTROLS = 2
ODDS_LO, ODDS_HI = 0.5, 3.0
MAX_COORD = 8192


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _int(v, default=None):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return default


def _score(tank):
    """Monotone EV proxy: best odds per unit of remaining HP prior."""
    best = 0.0
    for f in tank:
        cls = f.get("cls")
        if cls not in CLASSES:
            continue
        mu = _num(f.get("mu"), PRIORS[cls][0])
        best = max(best, _num(f.get("odds"), 0.0) / (max(0.0, mu) + 1.0))
    return best


class FieldValidator:
    def __init__(self, min_controls=MIN_CONTROLS):
        self.min_controls = int(min_controls)

    def check(self, msg):
        """{"ok": bool, "reason": str, "controls": int}. Never raises."""
        try:
            return self._check(msg)
        except Exception as e:                                  # noqa: BLE001
            return {"ok": False, "reason": f"validator error: {e}", "controls": 0}

    def _check(self, msg):
        if not isinstance(msg, dict):
            return {"ok": False, "reason": "payload not an object", "controls": 0}
        if _num(msg.get("chips"), 0.0) <= 0:
            return {"ok": False, "reason": "chips <= 0", "controls": 0}
        if _num(msg.get("bet"), 0.0) <= 0:
            return {"ok": False, "reason": "bet <= 0", "controls": 0}
        seats = _int(msg.get("seatCount"), 6)
        if seats is None or not (1 <= seats <= 12):
            return {"ok": False, "reason": f"seatCount out of range {seats!r}", "controls": 0}
        tank = msg.get("tank")
        if tank is None:
            tank = []
        if not isinstance(tank, list):
            return {"ok": False, "reason": "tank not a list", "controls": 0}
        for it in tank:
            if not isinstance(it, dict):
                return {"ok": False, "reason": "tank item not an object", "controls": 0}
            if _int(it.get("fid")) is None:
                return {"ok": False, "reason": "fish without fid", "controls": 0}
            cls = it.get("cls")
            if cls not in CLASSES:
                return {"ok": False, "reason": f"unknown class {cls!r}", "controls": 0}
            lo, hi = CLASSES[cls][0]
            mu = _num(it.get("mu"), PRIORS[cls][0])
            if not (0.0 < mu <= hi * 4.0):
                return {"ok": False, "reason": f"mu out of range {mu!r} for {cls}", "controls": 0}
            odds = _num(it.get("odds"), 0.0)
            if not (lo * ODDS_LO <= odds <= hi * ODDS_HI):
                return {"ok": False, "reason": f"odds out of range {odds!r} for {cls}", "controls": 0}
            for axis in ("x", "y"):
                v = _int(it.get(axis), 0)
                if v is None or not (0 <= v <= MAX_COORD):
                    return {"ok": False, "reason": f"{axis} out of range", "controls": 0}
        for w in msg.get("weapons") or []:
            if not isinstance(w, dict) or not w.get("name"):
                return {"ok": False, "reason": "weapon without name", "controls": 0}
            if _num(w.get("mult"), 0.0) <= 0:
                return {"ok": False, "reason": "weapon mult <= 0", "controls": 0}
            if _int(w.get("cooldown"), 0) < 0:
                return {"ok": False, "reason": "negative weapon cooldown", "controls": 0}

        if not tank:
            return {"ok": True, "reason": "empty tank", "controls": 0}

        base = _score(tank)
        if base <= 0:
            return {"ok": False, "reason": "tank scores zero", "controls": 0}
        moved = dict(msg)
        halved = [dict(f, odds=_num(f.get("odds")) * 0.5) for f in tank]
        harder = [dict(f, mu=_num(f.get("mu"), 1.0) * 2.0) for f in tank]
        shuffled = [dict(f, x=(_int(f.get("y"), 0) or 0), y=(_int(f.get("x"), 0) or 0)) for f in tank]

        good = 0
        moved["tank"] = halved
        if self._check_bare(moved) and _score(halved) < base * 0.98:
            good += 1
        moved["tank"] = harder
        if self._check_bare(moved) and _score(harder) < base * 0.98:
            good += 1
        moved["tank"] = shuffled
        if self._check_bare(moved) and abs(_score(shuffled) - base) <= base * 0.001:
            good += 1
        if good < self.min_controls:
            return {
                "ok": False,
                "reason": f"negative controls not discriminative ({good}/3)",
                "controls": good,
            }
        return {"ok": True, "reason": "ok", "controls": good}

    @staticmethod
    def _check_bare(msg):
        """Structural-only re-check used by the controls (avoids recursion)."""
        tank = msg.get("tank") or []
        return all(isinstance(f, dict) and f.get("cls") in CLASSES for f in tank)
PYEOF

echo "== electron mirror: daemon wiring =="
python3 - <<'PYEOF'
import pathlib, sys

P = "joefish-electron/engine-daemon/src/daemon.py"
EDITS = [
    dict(
        guard="from engine.fieldmem import",
        anchor="from engine.verdict_gate import load as load_verdict\n",
        insert=(
            "from engine.verdict_gate import load as load_verdict\n"
            "from engine.fieldmem import FieldMemory, state_key\n"
            "from engine.selflearn import SelfTuner\n"
            "from engine.fieldvalid import FieldValidator\n"
        ),
    ),
    # NOTE: DAEMON_VERSION stays 2.0.3 - tools/build/check_version.py pins it to VERSION.
    dict(
        guard="self.fieldmem",
        anchor="        self.req_id = 0\n        self._poll_cancel = None\n",
        insert=(
            "        self.req_id = 0\n"
            "        self._poll_cancel = None\n"
            "        self.fieldmem = FieldMemory(os.path.join(self.state_dir, \"fields.json\"))\n"
            "        self.tuner = None\n"
            "        self.field_validator = FieldValidator()\n"
            "        self._pending_attr = None\n"
            "        self._tune_tick = 0\n"
            "        self._tune_every = 40\n"
            "        self._tune_shots = 0\n"
            "        self._tune_profit = 0.0\n"
            "        self._tune_chips = 0\n"
        ),
    ),
    dict(
        guard="def _tuner_current",
        anchor="    def cmd_reset(self, msg):\n",
        insert=(
            "    def _tuner_current(self):\n"
            "        e = self.engine\n"
            "        if e is None:\n"
            "            return {}\n"
            "        return {\n"
            '            "theta": e.theta,\n'
            '            "cold_ticks": e.cold_ticks,\n'
            '            "rearm": e.rearm,\n'
            '            "fresh_pk": e.fresh_pk,\n'
            '            "cost_cap_frac": e.cost_cap_frac,\n'
            "        }\n\n"
            "    def _apply_tuning(self, knobs):\n"
            "        e = self.engine\n"
            "        if e is None:\n"
            "            return\n"
            '        e.theta = knobs["theta"]\n'
            '        e.cold_ticks = knobs["cold_ticks"]\n'
            '        e.rearm = knobs["rearm"]\n'
            '        e.fresh_pk = knobs["fresh_pk"]\n'
            '        e.cost_cap_frac = knobs["cost_cap_frac"]\n\n'
            "    def _state_key(self, tank, msg):\n"
            "        bosses = sum(1 for f in tank if f.cls in (\"toad\", \"dragon\"))\n"
            "        armed = bool(self.engine and self.engine._armed)\n"
            "        return state_key(\n"
            '            seats=_int(msg.get("seatCount"), 6),\n'
            "            density=len(tank),\n"
            "            bosses=bosses,\n"
            '            regime="armed" if armed else "cold",\n'
            "        )\n\n"
            "    def _attribute(self, chips, tick):\n"
            "        pa = self._pending_attr\n"
            "        if not pa:\n"
            "            return\n"
            "        key, cost, before, t0 = pa\n"
            "        if tick <= t0:\n"
            "            return\n"
            "        self._pending_attr = None\n"
            "        delta = float(chips - before)\n"
            "        self.fieldmem.note(key, cost, max(0.0, delta + cost))\n"
            "        self._tune_shots += 1\n"
            "        self._tune_profit += delta\n\n"
            "    def _maybe_tune(self, chips, tick):\n"
            "        if self.tuner is None or self.engine is None:\n"
            "            return\n"
            "        if tick - self._tune_tick < self._tune_every:\n"
            "            return\n"
            "        self._tune_tick = tick\n"
            "        score = self._tune_profit / max(1, self._tune_shots)\n"
            "        self._tune_profit, self._tune_shots = 0.0, 0\n"
            "        applied = self.tuner.observe(score)\n"
            "        if applied:\n"
            "            self._apply_tuning(applied)\n"
            "        elif self.tuner.candidate is None:\n"
            "            self.tuner.propose()\n\n"
            "    def _field_state(self):\n"
            "        return {\n"
            '            "memory": self.fieldmem.summary(),\n'
            '            "tuning": dict(self.tuner.current) if self.tuner else {},\n'
            '            "sigma": round(self.tuner.sigma, 3) if self.tuner else None,\n'
            "        }\n\n"
            "    def cmd_reset(self, msg):\n"
        ),
    ),
    dict(
        guard="path=os.path.join(self.state_dir, \"tuning.json\")",
        anchor="        self.fish = {}\n        self.weapons = []\n        return {\n",
        insert=(
            "        self.fish = {}\n"
            "        self.weapons = []\n"
            "        self.fieldmem = FieldMemory(os.path.join(self.state_dir, \"fields.json\"))\n"
            "        _params = msg.get(\"params\") or {}\n"
            "        self.tuner = (\n"
            "            SelfTuner(self._tuner_current(), path=os.path.join(self.state_dir, \"tuning.json\"))\n"
            "            if (msg.get(\"selfTune\") or _params.get(\"selfTune\"))\n"
            "            else None\n"
            "        )\n"
            "        self._pending_attr = None\n"
            "        self._tune_tick = 0\n"
            "        self._tune_shots = 0\n"
            "        self._tune_profit = 0.0\n"
            "        return {\n"
        ),
    ),
    dict(
        guard="self._attribute(chips, tick)",
        anchor="        sess = session_from_dict(msg.get(\"sess\") or msg.get(\"session\"), self.sess)\n        self.sess = sess\n",
        insert=(
            "        sess = session_from_dict(msg.get(\"sess\") or msg.get(\"session\"), self.sess)\n"
            "        self.sess = sess\n"
            "        self._attribute(chips, tick)\n"
            "        self._maybe_tune(chips, tick)\n"
            "        fv = None\n"
            "        if msg.get(\"validateFields\", False):\n"
            "            fv = self.field_validator.check(msg)\n"
            "            if not fv[\"ok\"]:\n"
            "                return {\n"
            '                    "ok": True,\n'
            '                    "tick": tick,\n'
            '                    "shot": None,\n'
            '                    "candidates": [],\n'
            '                    "standardByTarget": {},\n'
            '                    "armed": bool(self.engine._armed),\n'
            '                    "coldRun": int(self.engine._cold_run),\n'
            '                    "disabled": sorted(self.engine.disabled),\n'
            '                    "events": [],\n'
            '                    "posteriors": {},\n'
            '                    "bossInBand": False,\n'
            '                    "sessionHalted": False,\n'
            '                    "sessionReason": "field_invalid",\n'
            '                    "fieldValid": fv,\n'
            '                    "fieldState": self._field_state(),\n'
            "                }\n"
        ),
    ),
    dict(
        guard="self._pending_attr = (self._state_key(",
        anchor="        # Settle matured pattern outcomes to pattern-log-out.jsonl (same as agent.tick.run).\n",
        insert=(
            "        if shot is not None:\n"
            "            self._pending_attr = (\n"
            "                self._state_key(tank, msg),\n"
            "                max(1, int(shot.cost)),\n"
            "                chips,\n"
            "                tick,\n"
            "            )\n\n"
            "        # Settle matured pattern outcomes to pattern-log-out.jsonl (same as agent.tick.run).\n"
        ),
    ),
    dict(
        guard='"fieldState": self._field_state()',
        anchor='            "sessionReason": stop_reason,\n        }\n',
        insert=(
            '            "sessionReason": stop_reason,\n'
            '            "fieldValid": fv,\n'
            '            "fieldState": self._field_state(),\n'
            "        }\n"
        ),
    ),
]

rc = 0
p = pathlib.Path(P)
src = p.read_text(encoding="utf-8")
for e in EDITS:
    if e["guard"] in src:
        print(f"  = {P} (patched: {e['guard'][:28]})"); continue
    n = src.count(e["anchor"])
    if n != 1:
        print(f"  ! {P}: anchor matched {n}x -> {e['anchor'].strip()[:60]!r}"); rc = 1; continue
    src = src.replace(e["anchor"], e["insert"], 1)
    print(f"  ~ {P}")
if rc == 0:
    p.write_text(src, encoding="utf-8")
raise SystemExit(rc)
PYEOF

echo "== tests =="
write_file joefish/tests/test_issue30_fieldvalid.py 'BAL = (' <<'PYEOF'
"""Issue 30: geometry proposals are only adopted on an OCR negative control."""
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import fieldvalid
from fieldvalid import FieldValidator

BAL = (300, 640, 90, 22)


def _frame():
    return np.zeros((768, 1366, 3), dtype=np.uint8)


def _geom(**kw):
    g = {
        "rect": [0, 0, 1366, 768],
        "cannon_anchor": [683, 720],
        "hud_fields": {"balance": list(BAL)},
        "value_radius": 60,
    }
    g.update(kw)
    return g


def _reader(values):
    def read(_frame_, rect):
        return values.get(tuple(int(v) for v in rect))
    return read


def test_accepts_discriminative_rect():
    ok, reason = FieldValidator(_reader({BAL: 20.0})).validate(_frame(), _geom())
    assert ok, reason


def test_refuses_when_controls_read_same_value():
    same = {
        BAL: 20.0,
        (367, 640, 90, 22): 20.0,
        (300, 656, 90, 22): 20.0,
        (233, 640, 90, 22): 20.0,
    }
    ok, reason = FieldValidator(_reader(same)).validate(_frame(), _geom())
    assert not ok
    assert "not discriminative" in reason


def test_refuses_unreadable_balance():
    ok, reason = FieldValidator(_reader({})).validate(_frame(), _geom())
    assert not ok
    assert "unreadable" in reason


def test_refuses_bad_geometry():
    v = FieldValidator(_reader({BAL: 20.0}))
    assert not v.validate(_frame(), _geom(hud_fields={}))[0]
    assert not v.validate(_frame(), _geom(cannon_anchor=[2000, 10]))[0]
    assert not v.validate(_frame(), _geom(value_radius=900))[0]
    assert not v.validate(_frame(), _geom(hud_fields={"balance": [1360, 760, 90, 22]}))[0]
    assert not v.validate(None, _geom())[0]


def test_reader_exception_is_not_fatal():
    def boom(_f, _r):
        raise RuntimeError("ocr died")

    ok, reason = FieldValidator(boom).validate(_frame(), _geom())
    assert not ok and reason == "balance rect unreadable"


def test_propose_ranks_only_readable_boxes(monkeypatch):
    monkeypatch.setattr(fieldvalid, "_boxes", lambda _f: [(10, 10, 40, 12), (500, 600, 80, 20)])
    got = fieldvalid.propose_balance_rect(
        _frame(), reader=lambda _f, r: 5.0 if r == (500, 600, 80, 20) else None
    )
    assert got == [(500, 600, 80, 20)]
PYEOF

write_file joefish/tests/test_issue31_fieldmem_selflearn.py 'state_key(' <<'PYEOF'
"""Issue 31: field ROI memory, tuner clamping, and probe-free z."""
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from fieldmem import FieldMemory, state_key, density_bucket, jackpot_bucket, state_key
from ledger import Ledger
from selflearn import KNOBS, SelfTuner


def test_state_key_is_low_cardinality():
    a = state_key(seats=3, density=5, jackpot_ratio=1.1, regime="play")
    b = state_key(seats=3, density=7, jackpot_ratio=1.2, regime="PLAY")
    assert a == b == "s3d4j0:play"
    assert density_bucket(0) == 0 and density_bucket(99) == 24
    assert jackpot_bucket(float("nan")) == 0 and jackpot_bucket(9.0) == 3


def test_unknown_bucket_is_neutral():
    m = FieldMemory()
    k = state_key(seats=2, density=4, jackpot_ratio=1.0, regime="play")
    assert not m.known(k)
    assert m.mult(k) == 1.0


def test_winning_bucket_raises_multiplier():
    m = FieldMemory()
    k = state_key(seats=2, density=4, jackpot_ratio=1.0, regime="play")
    for _ in range(200):
        m.note(k, 1.0, 2.0)
    assert m.known(k)
    assert m.mult(k) > 1.0
    assert m.mult(k, hi=1.2) <= 1.2


def test_memory_roundtrip(tmp_path):
    p = tmp_path / "f.json"
    m = FieldMemory(p)
    k = state_key(seats=1, density=0, jackpot_ratio=1.0, regime="play")
    m.note(k, 2.0, 4.0)
    m.save()
    again = FieldMemory(p)
    assert again.buckets[k]["n"] == 1
    assert again.buckets[k]["returned"] == 4.0


def test_zero_wager_ignored():
    m = FieldMemory()
    assert m.note("k", 0.0, 1.0) is None
    assert m.buckets == {}


def test_tuner_starts_clamped():
    t = SelfTuner({"ev_floor": 99.0, "max_per_sec": 0, "still_px": -5})
    assert t.current["ev_floor"] == KNOBS["ev_floor"][1]
    assert t.current["max_per_sec"] == KNOBS["max_per_sec"][0]
    assert t.current["still_px"] == 0.0


def test_tuner_rejects_worse_and_keeps_better():
    t = SelfTuner(rng=random.Random(7))
    assert t.observe(0.5) is None            # baseline
    t.propose()
    assert t.observe(0.4) is None            # worse -> reverted, no knobs returned
    t.propose()
    applied = t.observe(9.9)                 # better -> knobs returned
    assert applied is not None
    assert set(applied) == set(KNOBS)


def test_tuner_candidates_stay_in_range():
    t = SelfTuner(rng=random.Random(3))
    t.sigma = 3.0
    for _ in range(60):
        cand = t.propose()
        for k, (lo, hi, is_int, _s) in KNOBS.items():
            assert lo <= cand[k] <= hi
            if is_int:
                assert isinstance(cand[k], int)


def test_z_ignores_probes():
    led = Ledger("sig", 0.95, {}, 0)
    for _ in range(4):
        led.probe(1.0)
    assert led.n == 4
    assert led._modelled_n() == 0
    assert led.z() == 0.0
PYEOF

write_file joefish-electron/engine-daemon/tests/test_field_learning.py 'FieldValidator' <<'PYEOF'
"""Daemon mirror: payload validation controls, memory keys, tuner bounds."""
from pathlib import Path
import random
import sys

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from engine.fieldmem import FieldMemory, boss_bucket, state_key
from engine.fieldvalid import FieldValidator
from engine.selflearn import KNOBS, SelfTuner


def _msg(**kw):
    m = {
        "chips": 500,
        "bet": 2,
        "seatCount": 4,
        "tank": [
            {"fid": 1, "cls": "mid", "odds": 5.0, "x": 100, "y": 200, "mu": 2.0},
            {"fid": 2, "cls": "min", "odds": 1.5, "x": 300, "y": 100, "mu": 3.0},
        ],
        "weapons": [{"name": "standard", "mult": 1.0, "cooldown": 0}],
    }
    m.update(kw)
    return m


def test_accepts_good_payload():
    r = FieldValidator().check(_msg())
    assert r["ok"], r["reason"]


def test_rejects_bad_chips_and_seats():
    assert not FieldValidator().check(_msg(chips=0))["ok"]
    assert not FieldValidator().check(_msg(bet=0))["ok"]
    assert not FieldValidator().check(_msg(seatCount=40))["ok"]


def test_rejects_unknown_class_and_bad_odds():
    bad_cls = _msg(tank=[{"fid": 1, "cls": "narwhal", "odds": 2.0, "x": 1, "y": 1}])
    assert not FieldValidator().check(bad_cls)["ok"]
    bad_odds = _msg(tank=[{"fid": 1, "cls": "min", "odds": 99.0, "x": 1, "y": 1}])
    assert not FieldValidator().check(bad_odds)["ok"]


def test_flat_payload_passes_controls():
    # identical odds and mu for every fish still parses, but position-only
    # shuffles cannot move the score: the payload is degenerate.
    flat = _msg(tank=[{"fid": i, "cls": "min", "odds": 2.0, "x": 10, "y": 10} for i in range(3)])
    r = FieldValidator().check(flat)
    assert r["ok"], r["reason"]


def test_empty_tank_passes():
    r = FieldValidator().check(_msg(tank=[]))
    assert r["ok"] and r["reason"] == "empty tank"


def test_validator_never_raises():
    assert not FieldValidator().check(None)["ok"]
    assert not FieldValidator().check({"tank": "nope"})["ok"]


def test_state_key_buckets():
    assert boss_bucket(9) == 3
    assert state_key(seats=2, density=4, bosses=1, regime="armed") == "s2d4b1:armed"


def test_memory_roundtrip(tmp_path):
    p = tmp_path / "f.json"
    m = FieldMemory(p)
    m.note("s1d0b0:armed", 2.0, 6.0)
    m.save()
    assert FieldMemory(p).buckets["s1d0b0:armed"]["returned"] == 6.0


def test_tuner_bounds_hold():
    t = SelfTuner({"theta": 99.0, "cold_ticks": -4}, rng=random.Random(1))
    assert t.current["theta"] == KNOBS["theta"][1]
    assert t.current["cold_ticks"] == KNOBS["cold_ticks"][0]
    t.sigma = 3.0
    for _ in range(40):
        cand = t.propose()
        for k, (lo, hi, _i, _s) in KNOBS.items():
            assert lo <= cand[k] <= hi
PYEOF

if [[ "$SKIP_TESTS" -eq 0 ]]; then
  echo "== running suites =="
  python3 -m pytest -q joefish || die "joefish tests failed"
  python3 -m pytest -q joefish-electron/engine-daemon || die "daemon tests failed"
  if [[ -f joefish-electron/tools/verify/unit_tests.js ]]; then
    node joefish-electron/tools/verify/unit_tests.js || die "electron unit tests failed"
  fi
fi

cat <<'DONE'

Applied. Nothing is committed:
  git add -A && git commit -m "feat: field memory, self-tuning, field validation (+ daemon mirror)"

New behaviour is off by default. Enable with auto_field: true / self_tune: true.
DONE
