"""Anchor-confirm balance reader. Confirms or refuses; never originates."""
from dataclasses import dataclass
import math
from pathlib import Path
import cv2
import numpy as np
import prep

SUFFIX = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}
SEPARATORS = {",", " ", "'"}
MARGIN_MIN = 0.35
# A win above this multiple of the last accepted balance is implausible and
# almost certainly an OCR misread; below it, accept it as a payout.
JUMP_MULT = 25.0


@dataclass
class Read:
    confirmed: bool
    value: float
    reason: str


def _templates(digits_dir=None):
    out = {}
    root = (
        Path(digits_dir)
        if digits_dir
        else (
            Path("./digits")
            if Path("./digits").exists()
            else Path(__file__).resolve().parent.parent / "digits"
        )
    )
    if not root.exists():
        return out
    for p in root.glob("*.png"):
        if p.stem.isdigit():
            img = cv2.imread(str(p))
            if img is not None:
                out[p.stem] = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return out


def _match(glyph, tmpl):
    if not tmpl or glyph.size == 0:
        return "", 0.0
    g = cv2.resize(glyph, (20, 28))
    best, label = -1.0, ""
    for k, t in tmpl.items():
        r = float(cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED).max())
        if r > best:
            best, label = r, k
    return label, best


def parse(glyphs):
    mult, g = 1.0, list(glyphs)
    if g and g[-1] in SUFFIX:
        mult, g = SUFFIX[g.pop()], g
    g = [ch for ch in g if ch not in SEPARATORS]
    if "." in g:
        whole, _, frac = "".join(g).partition(".")
        s, div = whole + frac, 10 ** len(frac)
    else:
        s, div = "".join(g), 1
    if not s or not s.isdigit() or len(s) > 12:
        return float("nan")
    try:
        return float(s) * mult / div
    except ValueError:
        return float("nan")


class Verifier:
    """Two decoders, causally independent: offset crop + adaptive vs plain + Otsu."""

    def __init__(self, ladder, digits_dir=None):
        # Templates are fixed-size at match time; resizing them per glyph per
        # frame is pure waste.
        self.tmpl = {
            k: cv2.resize(v, (20, 28)) for k, v in _templates(digits_dir).items()
        }
        self.ladder = ladder

    def read(self, frame, box, anchor, last_accepted, last_stake):
        if not box or len(box) != 4:
            return Read(False, 0.0, "no box")
        x, y, w, h = [int(v) for v in box]
        if w <= 0 or h <= 0 or frame is None or frame.size == 0:
            return Read(False, 0.0, "no box")
        crop = frame[max(0, y - 4) : y + h + 4, max(0, x - 4) : x + w + 4]
        if crop.size == 0:
            return Read(False, 0.0, "no box")

        shifted = crop.shape[0] > 4 and crop.shape[1] > 4
        a = prep.prepare(crop)
        b = prep.prepare(crop[2:, 2:] if shifted else crop)
        if a is None or b is None:
            return Read(False, 0.0, "empty crop")

        spans = prep.segments(a["joined"])
        if not 3 <= len(spans) <= 9:
            return Read(False, 0.0, f"segments {len(spans)}")
        if prep.height_variance(a["joined"], spans) > 0.35:
            return Read(False, 0.0, "height variance")

        off = 6 if shifted else 0
        digits = []
        for sx, sw in spans:
            ys = np.where((a["joined"][:, sx : sx + sw] > 0).any(axis=1))[0]
            if not len(ys):
                return Read(False, 0.0, "empty span")
            top, bot = int(ys[0]), int(ys[-1])
            ga = a["joined"][top : bot + 1, sx : sx + sw]
            by0 = max(0, top - off)
            by1 = max(by0 + 1, bot + 1 - off)
            bx0 = max(0, sx - off)
            bx1 = max(bx0 + 1, sx + sw - off)
            gb = b["adaptive"][by0:by1, bx0:bx1]
            da, ma = _match(ga, self.tmpl)
            db, mb = _match(gb, self.tmpl)
            if not da or not db or ma < MARGIN_MIN or mb < MARGIN_MIN:
                return Read(False, 0.0, "low margin")
            if da != db:
                return Read(False, 0.0, f"disagree {da}/{db}")
            if not prep.topology_ok(da, a["joined"], sx, sw, top, bot):
                return Read(False, 0.0, "topology")
            digits.append(da)

        value = parse(digits)
        if math.isnan(value):
            return Read(False, 0.0, "parse")
        if value < 0:
            return Read(False, 0.0, "negative")

        if last_accepted is None:
            if anchor is not None and abs(value - anchor) <= 0.01:
                return Read(True, value, "anchor")
            delta = value - (anchor or 0.0)
            msg = "unconfirmed 0.00" if abs(delta) < 0.005 else f"unconfirmed {delta:+.2f}"
            return Read(False, 0.0, msg)

        if last_accepted > 0 and value > last_accepted * JUMP_MULT:
            return Read(False, 0.0, "jump")

        delta = value - last_accepted
        # Tolerance scales with balance but is capped to avoid false-arming at
        # high balances (caveat). It must still allow a stake fully rounded away
        # by an integer display.
        balance = max(abs(last_accepted), 1.0)
        tol = max(0.01, 0.005 * balance)
        if last_stake and last_stake > 0:
            tol = max(0.01, min(tol, 0.25 * float(last_stake)))
            tol = max(tol, min(float(last_stake), 0.5))
        if last_stake and last_stake > 0 and abs(delta + last_stake) <= tol:
            return Read(True, value, "delta")
        if 0 < delta <= max(abs(last_accepted), 1.0) * JUMP_MULT:
            return Read(True, value, "payout")
        msg = "unconfirmed 0.00" if abs(delta) < 0.005 else f"unconfirmed {delta:+.2f}"
        return Read(False, 0.0, msg)
