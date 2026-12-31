#!/usr/bin/env python3
"""Calibrate capture.rect to the game canvas inside a live window.

Grabs the window, auto-guesses a centred box at the reference aspect, then
lets you nudge it onto the canvas. Writes capture into the profile (YAML).

  python tools/diag/calibrate_canvas.py "Circus Jackpot" --profile profiles/circus_jackpot.yaml

Keys: arrows/w/a/s/d move, +/- resize, enter save, esc abort.
"""
from __future__ import annotations

import argparse
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

import cv2
import yaml

# allow running from joefish/ root
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from adapters.window import WindowAdapter  # noqa: E402

user32 = ctypes.windll.user32
REF = (768, 1024)
TOLERANCE = 0.02


def windows():
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            found.append((hwnd, buf.value))
        return True

    user32.EnumWindows(cb, 0)
    return found


def guess(w, h):
    aspect = REF[0] / REF[1]
    if w / h > aspect:
        bh = h
        bw = round(bh * aspect)
    else:
        bw = w
        bh = round(bw / aspect)
    return [(w - bw) // 2, (h - bh) // 2, bw, bh]


def clamp(rect, w, h):
    x, y, bw, bh = rect
    bw = max(64, min(bw, w))
    bh = max(64, min(bh, h))
    x = max(0, min(x, w - bw))
    y = max(0, min(y, h - bh))
    return [x, y, bw, bh]


def resize(rect, dh, w, h):
    x, y, bw, bh = rect
    aspect = REF[0] / REF[1]
    cx, cy = x + bw / 2, y + bh / 2
    bh = max(64, bh + dh)
    bw = max(64, round(bh * aspect))
    return clamp([round(cx - bw / 2), round(cy - bh / 2), bw, bh], w, h)


def grab(hwnd):
    a = WindowAdapter.__new__(WindowAdapter)
    a.hwnd = hwnd
    a.title = ""
    a.rect = None
    a._capture_rect = None
    a._ref = REF
    a._normalize = True
    a._gain = (1.0, 1.0)
    a._BLACK_MEAN = 3.0
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    frame = a._grab_printwindow()
    if frame is None or not a._frame_ok(frame):
        frame = a._grab_screen()
    if frame is None:
        raise SystemExit("both grab paths returned nothing")
    return frame


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("title", help="substring of the window title")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--rect", help="x,y,w,h to skip the guess")
    ap.add_argument("--no-gui", action="store_true")
    args = ap.parse_args()

    match = [(h, t) for h, t in windows() if args.title.lower() in t.lower()]
    if not match:
        print(f"no window matching {args.title!r}", file=sys.stderr)
        return 1
    hwnd, title = match[0]
    print(f"target: {title!r}")

    frame = grab(hwnd)
    fh, fw = frame.shape[:2]
    print(f"frame: {fw}x{fh}")

    rect = [int(v) for v in args.rect.split(",")] if args.rect else guess(fw, fh)
    rect = clamp(rect, fw, fh)

    if not args.no_gui:
        while True:
            view = frame.copy()
            x, y, w, h = rect
            cv2.rectangle(view, (x, y), (x + w, y + h), (0, 0, 255), 2)
            gain = w / REF[0]
            cv2.putText(view, f"{w}x{h} gain={gain:.3f} arrows move +/- resize enter save esc abort",
                        (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
            cv2.imshow("calibrate", view)
            key = cv2.waitKey(0) & 0xFF
            if key in (13, 10):
                break
            if key == 27:
                cv2.destroyAllWindows()
                return 1
            dx = -4 if key in (81, ord("a")) else 4 if key in (83, ord("d")) else 0
            dy = -4 if key in (82, ord("w")) else 4 if key in (84, ord("s")) else 0
            if dx or dy:
                rect = clamp([rect[0] + dx, rect[1] + dy, rect[2], rect[3]], fw, fh)
            if key in (ord("+"), ord("=")):
                rect = resize(rect, 8, fw, fh)
            if key in (ord("-"), ord("_")):
                rect = resize(rect, -8, fw, fh)
        cv2.destroyAllWindows()

    x, y, w, h = rect
    crop = frame[y:y + h, x:x + w]
    band = crop[..., :3] if crop.ndim == 3 else crop
    mean = float(band.mean())
    aspect = w / h
    expected = REF[0] / REF[1]
    print(f"rect:   {rect}")
    print(f"gain:   {w / REF[0]:.4f} x {h / REF[1]:.4f}")
    print(f"mean:   {mean:.2f}")
    if abs(aspect / expected - 1.0) > TOLERANCE:
        print(f"aspect off by {abs(aspect / expected - 1) * 100:.1f}% - adjust and rerun")
        return 1
    if mean < 3.0:
        print("crop is near-black - it is probably on the pillarbox or the toolbar")
        return 1

    path = Path(args.profile)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data["capture"] = {"mode": "window", "rect": rect, "ref": list(REF), "normalize": True}
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
