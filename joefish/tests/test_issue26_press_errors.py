"""Issue 26: a failed press is refused, not fatal; overfire latches a halt."""
import asyncio
from pathlib import Path

import pytest

from controls import Controls
from ledger import Ledger

ROOT = Path(__file__).resolve().parent.parent


class FlakyAdapter:
    def __init__(self, fail_press=False):
        self.calls = []
        self.fail_press = fail_press

    async def move(self, x, y, held=False):
        self.calls.append(("move", x, y, held))

    async def press(self, x, y):
        if self.fail_press:
            raise RuntimeError("input device gone")
        self.calls.append(("press", x, y))

    async def release(self, x, y):
        self.calls.append(("release", x, y))

    async def tap(self, key):
        self.calls.append(("tap", key))

    async def click(self, x, y):
        self.calls.append(("click", x, y))


class FakeTremor:
    def offset(self):
        return (0.0, 0.0)


def test_failed_press_raises_and_counts_but_does_not_leave_button_down():
    a = FlakyAdapter(fail_press=True)
    ctl = Controls(a, {"still_px": 0}, FakeTremor())

    async def go():
        with pytest.raises(RuntimeError):
            await ctl.aim_and_shot(10, 10, hold_s=0.02)

    asyncio.run(go())
    assert ctl.press_failures == 1
    assert ctl.firing is False
    assert ctl.shots_pressed == 0
    assert [c[0] for c in a.calls].count("release") == 0


def test_overfire_latch_is_sticky_in_engine_source():
    # The latch behaviour lives in Engine._loop (release + refuse + stop);
    # pin its presence in source, mirroring test_issue04's source-scan style.
    src = (ROOT / "src" / "engine.py").read_text(encoding="utf-8")
    assert "self.overfire_latched = True" in src
    assert "self.stop_evt.set()" in src
    assert "overfire=self.overfire_latched" in src
    # And the ledger half of the latch trips on a window over-spend.
    led = Ledger("sig", 0.95, {}, 0, path="/tmp/returns.jsonl")
    led.pending[1] = {"cls": "x", "box": (0, 0, 1, 1), "wager": 5.0, "x": None, "value": 0}
    led._since_read.append(5.0)
    ok, reason = led.reconcile(100.0, 60.0, now=1.0)
    assert not ok and "OVERFIRE" in reason
    assert led.overfire_events == 1
