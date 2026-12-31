"""Issue 27: reconcile uses the spend window; calibration holds the shot lock."""
import asyncio
import types

from costcal import measure
from ledger import Ledger


def test_reconcile_uses_window_wagers_not_cumulative_pending():
    led = Ledger("sig", 0.95, {}, 0, path="/tmp/returns.jsonl")
    # A long-lived fish keeps one big pending entry forever...
    led.pending[9] = {"cls": "boss", "box": (0, 0, 1, 1), "wager": 50.0, "x": None, "value": 0}
    # ...but only 5.0 was actually fired since the last confirmed read.
    led._since_read.append(5.0)
    ok, reason = led.reconcile(100.0, 85.0, now=1.0)      # 15 spent vs 5 expected
    assert not ok and "OVERFIRE" in reason
    assert "shots=1" in reason
    assert led.unreconciled_wager() == 0.0                # window consumed


def test_reconcile_clears_window_on_a_clean_read():
    led = Ledger("sig", 0.95, {}, 0, path="/tmp/returns.jsonl")
    led._since_read.append(5.0)
    ok, _ = led.reconcile(100.0, 95.0, now=1.0)           # 5 spent, 5 expected
    assert ok and led.unreconciled_wager() == 0.0


def test_shot_and_probe_both_fill_the_window():
    led = Ledger("sig", 0.95, {}, 0, path="/tmp/returns.jsonl")
    led._since_read.append(2.0)
    led.probe(3.0, gun=3.0, now=1.0)
    assert led.unreconciled_wager() == 5.0


def test_probe_excluded_from_modelled_rtp():
    led = Ledger("sig", 0.95, {}, 0, path="/tmp/returns.jsonl")
    led.probe(5.0, gun=5.0, now=1.0)
    assert led.n == 1
    assert led.rtp() == 0.0
    assert led.sd() == 0.0


class _Frame:
    def __init__(self, ts):
        self.image = b"x"
        self.ts = ts


class _Adapter:
    def __init__(self):
        self.ts = 0.0

    async def frame(self, after=0.0, timeout=0.25):
        self.ts += 0.1
        return _Frame(self.ts)


class _Reader:
    def __init__(self):
        self.value = 100.0

    def read(self, image, box, anchor, last_accepted, stake_hint):
        self.value -= 1.0
        return types.SimpleNamespace(confirmed=True, value=self.value)


class _Ctl:
    def __init__(self):
        self._shot_lock = asyncio.Lock()
        self.shots = []
        self.taps = []

    async def tap(self, key):
        self.taps.append(key)

    async def aim_and_shot(self, x, y, hold_s=0.08, still_px=None, *, _lock=True):
        assert _lock is False, "costcal must hold the lock itself"
        assert self._shot_lock.locked(), "calibration ran outside the shot lock"
        self.shots.append((x, y, hold_s))
        return True


def test_calibration_holds_the_shot_lock_and_uses_bounded_shots():
    ctl = _Ctl()
    asyncio.run(
        measure(
            _Adapter(), ctl, _Reader(), (10, 10),
            samples=1, levels=(1,), box=(0, 0, 1, 1), anchor=100.0, ladder=[1.0],
        )
    )
    assert ctl.shots, "calibration never fired"
    assert all(s[2] == 0.16 for s in ctl.shots)
