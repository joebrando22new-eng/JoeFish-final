"""Issue 36: a known-good bucket tightens pacing and skips the table throttle."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from controls import Controls
from engine import FIELD_BOOST


class _A:
    async def move(self, *a, **k): pass
    async def press(self, *a, **k): pass
    async def release(self, *a, **k): pass
    async def tap(self, *a, **k): pass
    async def click(self, *a, **k): pass


class _R:
    def random(self): return 0.99        # never take the hold branch
    def uniform(self, a, b): return a


class _Book:
    def get(self, k): return {"cadence_hz": 1.0}.get(k, 0)


def _ctl():
    return Controls(_A(), {"still_px": 1}, type("T", (), {"offset": lambda s: (0, 0)})())


def test_boost_constant_is_above_neutral():
    assert 1.0 < FIELD_BOOST < 2.0


@pytest.mark.asyncio
async def test_pace_multiplier_shortens_sleep():
    import time
    ctl = _ctl()
    t0 = time.monotonic()
    await ctl.pace(_Book(), _R(), 2.0)
    fast = time.monotonic() - t0
    t1 = time.monotonic()
    await ctl.pace(_Book(), _R(), 1.0)
    slow = time.monotonic() - t1
    assert fast < slow


@pytest.mark.asyncio
async def test_pace_multiplier_clamps():
    ctl = _ctl()
    await ctl.pace(_Book(), _R(), 99.0)     # clamps to 2.0, must not raise
    await ctl.pace(_Book(), _R(), 0.0)      # clamps to 0.5
