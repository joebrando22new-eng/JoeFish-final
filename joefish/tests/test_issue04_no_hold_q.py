"""Issue 4 tests: verify hold_q is completely removed from src/ and Duty is wired at startup."""
from pathlib import Path
import time
import numpy as np
import yaml

from adapters.base import Adapter, Frame
from duty import Duty
from engine import Engine
from learn import FEATS, Model

ROOT = Path(__file__).resolve().parent.parent


def test_no_hold_q_anywhere_in_src(tmp_path):
    for p in (ROOT / "src").rglob("*.py"):
        txt = p.read_text(encoding="utf-8")
        assert "hold_q" not in txt, f"hold_q remained in {p}"

    m = Model(str(tmp_path / "m"))
    assert not hasattr(m, "hold_q")
    assert FEATS == 10
    m.update(np.ones(FEATS, np.float32), "small_fish", 1.0, wager=1.0)
    m.save()
    d = np.load(str(tmp_path / "m.npz"), allow_pickle=True)
    assert "hold_q" not in d.files


def test_duty_constructed_at_engine_startup(tmp_path):
    class QuietAdapter(Adapter):
        async def open(self, spec):
            self._img = np.zeros((625, 1366, 3), np.uint8)

        async def frame(self, after=0.0, timeout=0.25):
            import asyncio

            await asyncio.sleep(0.01)
            return Frame(self._img, time.monotonic())

        async def close(self):
            pass

    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "golden_toad.yaml").write_text(
        (ROOT / "profiles" / "golden_toad.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    eng = Engine(base_dir=tmp_path, adapter_factory=lambda _: QuietAdapter())
    eng.start(dry_run=True, adapter="browser", spec={"url": "https://dragonfury.club"}, slug="golden_toad")
    deadline = time.time() + 5.0
    while eng.duty is None and time.time() < deadline:
        time.sleep(0.02)
    assert isinstance(eng.duty, Duty)
    assert eng.duty.floor == float(eng.profile.get("ev_floor", cfg["ev_floor"]))
    assert eng.duty.gap == cfg["min_gap_ms"]
    assert eng.duty.cap == cfg["max_per_sec"]
    eng.stop()
    if eng.thread is not None:
        eng.thread.join(timeout=5)
