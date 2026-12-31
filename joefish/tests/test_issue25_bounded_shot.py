"""Issue 25 tests: every shot is a bounded, accounted press (no held button)."""
import asyncio

from controls import Controls
from duty import Duty
from ledger import Ledger


class FakeAdapter:
    def __init__(self):
        self.calls = []

    async def move(self, x, y, held=False):
        self.calls.append(("move", x, y, held))

    async def press(self, x, y):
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


def test_press_and_release_are_balanced():
    a, cfg = FakeAdapter(), {"still_px": 0}
    ctl = Controls(a, cfg, FakeTremor())

    async def go():
        await ctl.aim_and_shot(100, 200, hold_s=0.02)

    asyncio.run(go())
    kinds = [c[0] for c in a.calls]
    assert kinds.count("press") == 1
    assert kinds.count("release") == 1
    assert not ctl.firing
    assert ctl.shots_pressed == 1


def test_fire_off_aborts_a_held_shot():
    a, cfg = FakeAdapter(), {"still_px": 0}
    ctl = Controls(a, cfg, FakeTremor())

    async def go():
        t = asyncio.create_task(ctl.aim_and_shot(100, 200, hold_s=5.0))
        await asyncio.sleep(0.05)
        await ctl.fire_off()
        await t

    asyncio.run(go())
    kinds = [c[0] for c in a.calls]
    assert kinds.count("press") == 1
    assert kinds.count("release") == 1
    assert not ctl.firing


def test_aim_is_ignored_mid_shot():
    a, cfg = FakeAdapter(), {"still_px": 0}
    ctl = Controls(a, cfg, FakeTremor())

    async def go():
        t = asyncio.create_task(ctl.aim_and_shot(100, 200, hold_s=0.1))
        await asyncio.sleep(0.02)
        await ctl.aim(999, 999)
        await t

    asyncio.run(go())
    moves = [c for c in a.calls if c[0] == "move"]
    assert all(c[1] != 999 for c in moves)


def test_probe_is_counted_but_never_pending():
    led = Ledger("sig", 0.95, {}, 0, path="/tmp/returns.jsonl")
    led.probe(5.0, gun=5.0, now=1.0)
    assert led.n == 1 and led.wagered == 5.0
    assert led.pending == {}
    assert led.shots_log[-1]["outcome"] == "probe"


def test_reconcile_flags_overfire():
    led = Ledger("sig", 0.95, {}, 0, path="/tmp/returns.jsonl")
    led.pending[7] = {"cls": "x", "box": (0, 0, 1, 1), "wager": 5.0, "x": None, "value": 0}
    led._since_read.append(5.0)          # <-- the spend window
    ok, reason = led.reconcile(100.0, 70.0, now=1.0)
    assert not ok and "OVERFIRE" in reason
    assert led.overfire_events == 1
    assert led.unaccounted_spend > 0
    led._since_read.append(4.0)
    ok2, _ = led.reconcile(70.0, 66.0, now=2.0)
    assert ok2


def test_duty_note_press_counts_presses():
    d = Duty(ev_floor=0.0, min_gap_ms=90.0, max_per_s=8)
    assert d.allow(0.0, 1.0)[0] is True
    d.note_press(0.0)
    assert d.allow(0.05, 1.0)[0] is False
    assert d.allow(0.2, 1.0)[0] is True
    d.fired(0.2)  # backward-compatible alias also records a press
    assert d.allow(0.25, 1.0)[0] is False
