"""Wiring contracts that capture tests cannot cover."""
from __future__ import annotations

import asyncio

import numpy as np
import pytest

from adapters import _MODES, make
from config_valid import ADAPTERS, capture_warnings, validate_config, with_defaults
from controls import Controls


class _Tremor:
    def offset(self):
        return 0.0, 0.0


class _Adapter:
    def __init__(self, gain=(1.0, 1.0)):
        self._gain = gain
        self.moves = []
        self.pressed = None
        self.released = None

    @property
    def aim_gain(self):
        return self._gain

    async def move(self, x, y, held=False):
        self.moves.append((x, y))

    async def press(self, x, y):
        self.pressed = (x, y)

    async def release(self, x, y):
        self.released = (x, y)


def test_factory_covers_every_configured_adapter():
    assert set(ADAPTERS) == set(_MODES)


def test_factory_rejects_unknown_kind():
    with pytest.raises(ValueError, match="unknown adapter"):
        make("nope")


def test_factory_imports_only_the_requested_module():
    assert make("window").name == "window"


@pytest.mark.parametrize("name", sorted(_MODES))
def test_every_adapter_implements_the_protocol(name):
    cls = getattr(__import__(f"adapters{_MODES[name][0]}", fromlist=["_"]), _MODES[name][1])
    for method in ("open", "close", "frame", "move", "press", "release", "tap", "click", "screenshot"):
        assert callable(getattr(cls, method, None)), f"{name} missing {method}"
    assert hasattr(cls, "bounds") and hasattr(cls, "focused")


def test_aim_scales_by_gain_and_press_uses_physical_coords():
    a = _Adapter(gain=(0.5, 0.5))
    c = Controls(a, {"still_px": 0}, _Tremor())
    asyncio.run(c.aim_and_shot(100, 200, hold_s=0.0))
    assert a.moves[-1] == (50.0, 100.0)
    assert a.pressed == (50.0, 100.0)
    assert a.released == (50.0, 100.0)


def test_aim_threshold_compares_reference_space():
    a = _Adapter(gain=(0.5, 0.5))
    c = Controls(a, {"still_px": 6}, _Tremor())
    asyncio.run(c.aim(100, 100))
    asyncio.run(c.aim(102, 101))          # inside threshold in reference px
    assert len(a.moves) == 1


def test_gain_defaults_when_adapter_has_no_property():
    a = _Adapter()
    del type(a).aim_gain
    c = Controls(a, {"still_px": 0}, _Tremor())
    asyncio.run(c.aim(10, 10))
    assert a.moves == [(10.0, 10.0)]


def test_uncalibrated_window_profile_warns_but_validates():
    cfg = with_defaults({"adapter": "window", "capture": {"mode": "window"}})
    assert validate_config(cfg) == []
    assert capture_warnings(cfg)


def test_capture_rect_aspect_mismatch_is_an_error():
    cfg = with_defaults({"adapter": "window", "capture": {"mode": "window", "rect": [0, 0, 768, 672]}})
    assert any("aspect" in e for e in validate_config(cfg))


def test_capture_mode_must_agree_with_adapter():
    cfg = with_defaults({"adapter": "window", "capture": {"mode": "cdp"}})
    assert any("disagrees" in e for e in validate_config(cfg))


def test_bounds_tracks_capture_rect():
    from adapters.window import WindowAdapter

    a = WindowAdapter.__new__(WindowAdapter)
    a.rect = (10, 20, 414, 552)
    a._window_bounds = lambda: (100, 200, 1087, 672)
    assert a.bounds() == (110, 220, 414, 552)


def test_crop_applied_exactly_once():
    from adapters.window import WindowAdapter

    a = WindowAdapter.__new__(WindowAdapter)
    a.rect = (2, 2, 8, 8)
    a._ref = (8, 8)
    a._normalize = False
    a._gain = (1.0, 1.0)
    frame = np.zeros((12, 12, 3), np.uint8)
    assert a._crop_capture(frame).shape == (8, 8, 3)


def test_grab_paths_do_not_crop():
    from adapters.window import WindowAdapter

    a = WindowAdapter.__new__(WindowAdapter)
    a.rect = (2, 2, 8, 8)
    a._ref, a._normalize, a._gain = (8, 8), False, (1.0, 1.0)
    a.hwnd = None
    a._window_bounds = lambda: (0, 0, 12, 12)
    assert a._grab_printwindow().shape == (12, 12, 3)


def test_pump_failure_is_recorded_not_swallowed():
    from adapters.window import WindowAdapter

    a = WindowAdapter.__new__(WindowAdapter)
    a.rect, a._ref, a._normalize = (0, 0, 768, 672), (768, 1024), False
    a.hwnd = 1
    a._grab_printwindow = lambda: np.zeros((672, 768, 3), np.uint8) + 10
    a._grab_screen = lambda: None
    a.error, a.img, a.ts, a._stop = "", None, 0.0, False

    async def run():
        task = asyncio.ensure_future(a._pump(60))
        await asyncio.sleep(0.05)
        a._stop = True
        await task

    asyncio.run(run())
    assert a.error and "aspect" in a.error
