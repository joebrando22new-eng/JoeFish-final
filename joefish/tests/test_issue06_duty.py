"""Issue 6 tests: Duty gate blocks firing with stage 'duty' refusal and releases button."""
import asyncio
import numpy as np
import pytest

from detect import Track
from duty import Duty
from ledger import Ledger


def test_duty_blocks_all_shots_for_60s_when_ev_floor_exceeds_scores():
    duty = Duty(ev_floor=1000.0, min_gap_ms=90.0, max_per_s=8)
    ledger = Ledger("dragonfury.club", 0.95, {"small_fish": (2.0, 1)}, 1)
    released = False

    for tick in range(1800):  # 60s @ 30Hz
        now = tick / 30.0
        score = 50.0  # below ev_floor=1000.0
        ok, reason = duty.allow(now, score)
        if not ok:
            ledger.refuse("duty", reason, now)
            released = True
        else:
            duty.note_press(now)
            t = Track(1, "small_fish", (200, 200, 240, 240))
            ledger.shot(t, 1.0, np.ones(10, np.float32))

    assert ledger.n == 0
    assert released is True
    assert len(ledger.refusals) == 1800
    assert all(r["stage"] == "duty" and r["reason"].startswith("ev ") for r in ledger.refusals)


def test_duty_gap_and_rate_caps():
    duty = Duty(ev_floor=0.5, min_gap_ms=100.0, max_per_s=2)
    assert duty.allow(10.0, 1.0) == (True, "ok")
    duty.note_press(10.0)
    assert duty.allow(10.05, 1.0) == (False, "gap")
    assert duty.allow(10.20, 1.0) == (True, "ok")
    duty.note_press(10.20)
    assert duty.allow(10.50, 1.0) == (False, "rate")
    assert duty.allow(11.10, 1.0) == (True, "ok")


def test_ledger_refuse_requires_nonempty_reason():
    ledger = Ledger("dragonfury.club", 0.95, {}, 1)
    with pytest.raises(ValueError):
        ledger.refuse("duty", "")
