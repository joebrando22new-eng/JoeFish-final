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
