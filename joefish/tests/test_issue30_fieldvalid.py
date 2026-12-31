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
