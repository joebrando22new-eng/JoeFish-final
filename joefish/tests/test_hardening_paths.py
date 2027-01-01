"""Hardening pass tests: exception-proof fire_off, panic halt, wall-clock refusal
timestamps, and panel config-key disclosure (overfire/spend-window/press-error
coverage lives in test_issue25/26/37)."""
import asyncio
import sys
import time
from pathlib import Path

import pytest

from controls import Controls
from ledger import Ledger

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


class FlakyReleaseAdapter:
    """Adapter whose release() raises, to prove fire_off never propagates."""

    def __init__(self):
        self.calls = []

    async def move(self, x, y, held=False):
        self.calls.append(("move", x, y, held))

    async def press(self, x, y):
        self.calls.append(("press", x, y))

    async def release(self, x, y):
        self.calls.append(("release", x, y))
        raise RuntimeError("input device gone mid-release")

    async def tap(self, key):
        self.calls.append(("tap", key))

    async def click(self, x, y):
        self.calls.append(("click", x, y))


class FlakyAdapter:
    def __init__(self, fail_release=False):
        self.calls = []
        self.fail_release = fail_release

    async def move(self, x, y, held=False):
        self.calls.append(("move", x, y, held))

    async def press(self, x, y):
        self.calls.append(("press", x, y))

    async def release(self, x, y):
        self.calls.append(("release", x, y))
        if self.fail_release:
            raise RuntimeError("release failed")

    async def tap(self, key):
        self.calls.append(("tap", key))

    async def click(self, x, y):
        self.calls.append(("click", x, y))


class FakeTremor:
    def offset(self):
        return (0.0, 0.0)


def test_release_failures_never_propagate_but_press_failures_do():
    """Release never raises (best effort); press failures still raise so the
    engine records a refused shot instead of phantom spend."""
    a = FlakyReleaseAdapter()
    ctl = Controls(a, {"still_px": 0}, FakeTremor())

    async def go():
        # Release raises inside the finally; expected=False'd: it must NOT raise,
        # and firing must be cleared.
        await ctl.aim_and_shot(5, 5, hold_s=0.0)
        assert ctl.firing is False
        assert ctl.release_failures == 1
        # The panic-path release also swallows its own adapter failure.
        await ctl.fire_off()
        assert ctl.firing is False

    asyncio.run(go())

    class FlakyPress:
        def __init__(self):
            self.calls = []

        async def move(self, x, y, held=False):
            pass

        async def press(self, x, y):
            raise RuntimeError("input device gone")

        async def release(self, x, y):
            pass

    ctl2 = Controls(FlakyPress(), {"still_px": 0}, FakeTremor())

    async def go2():
        with pytest.raises(RuntimeError):
            await ctl2.aim_and_shot(5, 5, hold_s=0.0)

    asyncio.run(go2())
    assert ctl2.press_failures == 1


def test_fire_off_clears_firing_state_self_consistently():
    a = FlakyAdapter(fail_release=True)
    ctl = Controls(a, {"still_px": 0}, FakeTremor())

    async def go():
        await ctl.fire_off()

    asyncio.run(go())
    assert ctl.firing is False
    assert ctl.release_failures == 0  # nothing was held; no release attempted


def test_panic_rearms_halt_and_records_wedged_loop():
    import threading

    from engine import Engine

    eng = Engine.__new__(Engine)
    eng._ctl = None
    eng.loop = None
    eng.stop_evt = threading.Event()
    eng.panic()
    assert eng.stop_evt.is_set()

    class FakeLoop:
        def is_running(self):
            return True

    class WedgedCtl:
        def __init__(self):
            self._halt = False
            self.firing = True
            self.release_failures = 0

        async def fire_off(self):
            # Simulates a loop where the release coroutine cannot run to
            # completion; panic must re-arm the halt and count the miss.
            raise RuntimeError("loop wedged")

    ctl = WedgedCtl()
    eng._ctl = ctl
    eng.loop = FakeLoop()
    eng.panic()
    assert ctl._halt is True
    assert ctl.release_failures == 1
    assert eng.stop_evt.is_set()


def test_ledger_refusal_timestamps_are_wall_clock_with_tick_for_ordering():
    led = Ledger("sig", 0.95, {}, 0, path="/tmp/returns.jsonl")
    mono_now = 12345.678  # a monotonic loop clock value
    before = time.time()
    row = led.refuse("duty", "gap", mono_now)
    after = time.time()
    # ts must be wall-clock, not the caller's monotonic tick.
    assert before - 1.0 <= row["ts"] <= after + 1.0
    # the caller's clock value is preserved separately for ordering.
    assert row["tick"] == pytest.approx(mono_now)
    # omitting now still yields a wall-clock ts and zero tick
    row2 = led.refuse("read", "unconfirmed 0.00")
    assert before - 1.0 <= row2["ts"] <= time.time() + 1.0
    assert row2["tick"] == 0.0


def test_put_cfg_reports_unknown_keys_instead_of_dropping_silently(tmp_path, monkeypatch):
    import shutil

    from fastapi.testclient import TestClient

    import panel

    # Isolate the write: panel.BASE_DIR is the repo data dir at import time.
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    monkeypatch.setattr(panel, "BASE_DIR", tmp_path)
    client = TestClient(panel.app)
    before = client.get("/api/config").json()
    r = client.put("/api/config", json={"coach": {"every_s": 5}, "fps": 30})
    body = r.json()
    assert body["ok"] is True
    assert "coach" in body.get("ignored", [])
    assert "unknown config keys" in body.get("warning", "")
    after = client.get("/api/config").json()
    assert "coach" not in after
    assert after["fps"] == 30
    # the repo file must be untouched by the isolated write
    import yaml

    repo_cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert repo_cfg["fps"] == before["fps"]
