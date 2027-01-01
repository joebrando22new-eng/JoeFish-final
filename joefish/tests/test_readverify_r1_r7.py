"""Targeted readverify regressions for R1-R7 + exam arming."""
import cv2
import numpy as np
import prep
import readverify
from exam import Exam
from readverify import Read


def _render_glyph(digit, w=14, h=24, fg=(245, 245, 245), bg=(18, 18, 18)):
    canvas = np.full((h, w, 3), bg, np.uint8)
    bits = prep.TOPOLOGY[str(digit)]
    mid = h // 2
    if str(digit) == "1":
        cv2.rectangle(canvas, (w - 3, 1), (w - 2, h - 2), fg, -1)
        cv2.rectangle(canvas, (4, 6), (w - 3, 6), fg, -1)
        return canvas
    if str(digit) == "4":
        cv2.rectangle(canvas, (1, 1), (1, mid), fg, -1)
        cv2.rectangle(canvas, (w - 2, 1), (w - 2, h - 2), fg, -1)
        cv2.rectangle(canvas, (1, mid), (w - 2, mid + 1), fg, -1)
        return canvas
    x_bar = 4 if str(digit) in ("2", "3", "5", "9") else 3
    if bits[0] == "1":
        cv2.rectangle(canvas, (3, 1), (w - 4, 2), fg, -1)
    if bits[1] == "1":
        cv2.rectangle(canvas, (w - 3, 4), (w - 2, mid - 2), fg, -1)
    if bits[2] == "1":
        cv2.rectangle(canvas, (w - 3, mid + 3), (w - 2, h - 4), fg, -1)
    if bits[3] == "1":
        cv2.rectangle(canvas, (x_bar, h - 3), (w - 4, h - 2), fg, -1)
    if bits[4] == "1":
        cv2.rectangle(canvas, (1, mid + 3), (2, h - 4), fg, -1)
    if bits[5] == "1":
        cv2.rectangle(canvas, (1, 4), (2, mid - 2), fg, -1)
    if bits[6] == "1":
        cv2.rectangle(canvas, (x_bar, mid), (w - 4, mid + 1), fg, -1)
    return canvas


def _make_templates(tmp_path):
    ddir = tmp_path / "digits"
    ddir.mkdir()
    strip = np.full((30, 200, 3), 18, np.uint8)
    for i, d in enumerate("0123456789"):
        strip[3:27, 5 + i * 19 : 5 + i * 19 + 14] = _render_glyph(d)
    p = prep.prepare(strip)["joined"]
    for i, (sx, sw) in enumerate(prep.segments(p)):
        ys = np.where((p[:, sx : sx + sw] > 0).any(axis=1))[0]
        top, bot = int(ys[0]), int(ys[-1])
        cv2.imwrite(str(ddir / f"{i}.png"), p[top : bot + 1, sx : sx + sw])
    return ddir


def _frame(text, box=(150, 555, 140, 32)):
    frame = np.full((625, 1366, 3), 25, np.uint8)
    x, y, w, h = box
    cv2.rectangle(frame, (x, y), (x + w, y + h), (18, 18, 18), -1)
    for idx, ch in enumerate(str(text)):
        gx = x + 6 + idx * 19
        frame[y + 4 : y + 28, gx : gx + 14] = _render_glyph(ch)
    return frame


def _v(tmp_path):
    ddir = _make_templates(tmp_path)
    return readverify.Verifier([0.10, 0.20, 1.0, 5.0], digits_dir=ddir)


def test_big_win_confirms_instead_of_jumping(tmp_path):
    r = _v(tmp_path).read(_frame("500"), [150, 555, 140, 32], 0.0, 100.0, 1.0)
    assert r.confirmed and r.reason == "payout"
    assert r.value == 500.0


def test_implausible_jump_refused(tmp_path):
    r = _v(tmp_path).read(_frame("99999"), [150, 555, 140, 32], 0.0, 100.0, 1.0)
    assert not r.confirmed and r.reason == "jump"


def test_whole_unit_display_arms_on_small_stake(tmp_path):
    # display stayed at whole unit; stake 0.10 was rounded away -> delta 0.0
    r = _v(tmp_path).read(_frame("200"), [150, 555, 140, 32], 200.0, 200.0, 0.10)
    assert r.confirmed and r.reason in ("delta", "payout")


def test_parse_strips_separators():
    from readverify import parse

    assert parse(["1", ",", "2", "3", "4"]) == 1234.0
    assert parse(["1", " ", "2", "3", "4"]) == 1234.0
    assert parse(["1", "'", "2", "3", "4"]) == 1234.0


def test_parse_handles_decimal():
    from readverify import parse

    assert parse(["1", ".", "2", "K"]) == 1200.0
    assert parse(["0", ".", "1", "0"]) == 0.10


def test_zero_balance_does_not_reenter_anchor_branch(tmp_path):
    # last_accepted is 0.0 (a real accepted value) — must not be treated as falsy/unanchored.
    r = _v(tmp_path).read(_frame("100"), [150, 555, 140, 32], 0.0, 0.0, 1.0)
    assert r.reason != "anchor"


def test_exam_arms_on_payout():
    ex = Exam()
    assert ex.set_anchor(100.0, min_stake=0.10) == (True, "anchored")
    ok, reason = ex.on_read(Read(True, 150.0, "payout"), 1.0, min_stake=0.10)
    assert ok is True
    assert ex.state == "Armed"
