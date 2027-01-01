"""Crop preprocessing. Upscale before threshold — never binarise at native size."""
import cv2
import numpy as np

TOPOLOGY = {
    "0": "1111110",
    "1": "0110000",
    "2": "1101101",
    "3": "1111001",
    "4": "0110011",
    "5": "1011011",
    "6": "1011111",
    "7": "1110000",
    "8": "1111111",
    "9": "1111011",
}

_CLAHE = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))


def prepare(crop):
    if crop.size == 0:
        return None
    up = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_LANCZOS4)
    # Accept a grayscale crop as well as BGR; the verifier's test fixtures
    # render single-channel in places.
    gray = up if up.ndim == 2 else cv2.cvtColor(up, cv2.COLOR_BGR2GRAY)
    eq = _CLAHE.apply(gray)
    _, otsu = cv2.threshold(eq, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    joined = cv2.dilate(otsu, cv2.getStructuringElement(cv2.MORPH_RECT, (2, 3)))
    adaptive = cv2.adaptiveThreshold(
        eq, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 15, -4
    )
    return {"joined": joined, "adaptive": adaptive}


def segments(bin_img, gap=1, min_width=4):
    cols = (bin_img > 0).sum(axis=0)
    raw, run = [], -1
    for x, on in enumerate(cols > 0):
        if on and run < 0:
            run = x
        elif not on and run >= 0:
            raw.append((run, x - run))
            run = -1
    if run >= 0:
        raw.append((run, len(cols) - run))
    if gap > 0 and len(raw) > 1:
        merged = [raw[0]]
        for sx, sw in raw[1:]:
            px, pw = merged[-1]
            if sx - (px + pw) <= gap:
                merged[-1] = (px, (sx + sw) - px)
            else:
                merged.append((sx, sw))
        raw = merged
    # min_width must stay below the narrowest glyph at 3x, or a thin "1"
    # disappears and "100" reads as "00".
    return [(x, w) for x, w in raw if w >= min_width]


def height_variance(bin_img, spans):
    if len(spans) < 2:
        return 0.0
    hs = []
    for x, w in spans:
        ys = np.where((bin_img[:, x : x + w] > 0).any(axis=1))[0]
        hs.append(float(ys[-1] - ys[0]) if len(ys) else 0.0)
    m = sum(hs) / len(hs)
    if not m:
        return 1.0
    return sum(abs(h - m) for h in hs) / len(hs) / m


def topology_ok(digit, bin_img, x, w, y0, y1):
    want = TOPOLOGY.get(digit)
    if not want or y1 - y0 < 6 or w < 3:
        return False
    h, mid = y1 - y0, (y0 + y1) // 2
    band = max(2, h // 5)
    thr = 0.32

    def dens(a0, a1, b0, b1):
        sub = bin_img[
            max(b0, 0) : min(b1, bin_img.shape[0]),
            max(a0, 0) : min(a1, bin_img.shape[1]),
        ]
        return (sub > 0).mean() if sub.size else 0.0

    got = [
        dens(x, x + w, y0, y0 + band) > thr,
        dens(x + w - w // 3, x + w, y0, mid) > 0.30,
        dens(x + w - w // 3, x + w, mid, y1) > 0.30,
        dens(x, x + w, y1 - band, y1) > thr,
        dens(x, x + w // 3, mid, y1) > 0.30,
        dens(x, x + w // 3, y0, mid) > 0.30,
        dens(x, x + w, mid - h // 8, mid + h // 8) > thr,
    ]
    return "".join("1" if g else "0" for g in got) == want
