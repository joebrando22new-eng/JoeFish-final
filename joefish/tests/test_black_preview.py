"""Regression tests for the black live-window preview."""
from __future__ import annotations

import asyncio
import importlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _module():
    last = None
    for name in ("src.adapters.window", "adapters.window"):
        try:
            return importlib.import_module(name)
        except Exception as exc:  # pragma: no cover
            last = exc
    raise RuntimeError(f"cannot import window adapter: {last}")


def _adapter_cls():
    mod = _module()
    for name in dir(mod):
        obj = getattr(mod, name)
        if isinstance(obj, type) and "_grab" in obj.__dict__:
            return obj
    raise RuntimeError("no window adapter class defining _grab")


def _bare():
    cls = _adapter_cls()
    return cls.__new__(cls)


np = pytest.importorskip("numpy")


def _black(h=32, w=32):
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[:, :, 3] = 255
    return arr


def _blue(h=32, w=32):
    arr = _black(h, w)
    arr[:, :, 0] = 200
    return arr


def test_frame_ok_ignores_alpha():
    a = _bare()
    assert a._frame_ok(_blue())
    assert not a._frame_ok(_black())
    assert not a._frame_ok(None)
    assert not a._frame_ok(np.zeros((0, 0, 4), dtype=np.uint8))


def test_black_printwindow_falls_through_to_fallback():
    a = _bare()
    a._grab_printwindow = lambda: _black()
    a._grab_screen = lambda: _blue()
    assert a._grab().mean() == pytest.approx(_blue().mean())


def test_printwindow_exception_falls_through():
    a = _bare()

    def boom():
        raise OSError("PrintWindow failed")

    a._grab_printwindow = boom
    a._grab_screen = lambda: _blue()
    assert a._grab().mean() == pytest.approx(_blue().mean())


def test_both_paths_failing_returns_none():
    a = _bare()
    a._grab_printwindow = lambda: None
    a._grab_screen = lambda: None
    assert a._grab() is None


def test_screenshot_raises_on_none_grab():
    a = _bare()
    a._grab = lambda: None
    with pytest.raises(RuntimeError):
        asyncio.run(a.screenshot())


def test_loop_publishes_before_it_fires():
    src = (ROOT / "src" / "engine.py").read_text(encoding="utf-8")
    gate = src.find('self.status["focused"]')
    assert gate != -1, "focus is never recorded in status"
    publish = src.find("self._publish(frame)")
    assert publish != -1, "no publish call found"
    assert gate < publish, "focus gate still runs before the frame is published"
    # Fire paths must be gated on focus (our engine uses inline conditions).
    assert "and focused" in src, "firing is not gated on focus"
    assert "if not focused:" in src
