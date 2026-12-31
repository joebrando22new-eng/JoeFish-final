"""Issue 32: bundled-geometry fallback, rect repair, and thin tune windows."""
from pathlib import Path
import sys

import pytest

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import engine as engine_mod
from config_valid import DEFAULTS, validate_config, with_defaults


def test_bundled_geometry_matches_profile_keys():
    g = engine_mod.bundled_geometry()
    assert set(g) == set(engine_mod.GEOMETRY_KEYS)
    assert len(g["rect"]) == 4 and len(g["cannon_anchor"]) == 2


def test_apply_geometry_actually_overwrites():
    prof = {"rect": [0, 0, 10, 10], "value_radius": 1}
    engine_mod.apply_geometry(prof, engine_mod.bundled_geometry())
    assert prof["rect"] != [0, 0, 10, 10]
    assert prof["value_radius"] != 1


def test_apply_geometry_leaves_non_geometry_keys():
    prof = {"rect": [0, 0, 10, 10], "signature": "keep/me", "ev_floor": 0.9}
    engine_mod.apply_geometry(prof, engine_mod.bundled_geometry())
    assert prof["signature"] == "keep/me" and prof["ev_floor"] == 0.9


class _Adapter:
    def __init__(self, frame):
        self._f = frame
        self.calls = 0

    async def screenshot(self):
        self.calls += 1
        return self._f


def _prof():
    return {"rect": [0, 0, 1366, 768], "cannon_anchor": [683, 720],
            "hud_fields": {"balance": [1, 1, 40, 12]}, "value_radius": 60}


@pytest.mark.asyncio
async def test_repair_adopts_first_valid_proposal(monkeypatch):
    frame = np.zeros((768, 1366, 3), dtype=np.uint8)
    eng = engine_mod.Engine(base_dir=str(ROOT))
    prof = _prof()

    class _V:
        def validate(self, _f, geom):
            ok = geom["hud_fields"]["balance"] == [500, 600, 80, 20]
            return ok, "ok" if ok else "nope"

    monkeypatch.setattr(engine_mod, "FieldValidator", lambda *a, **k: _V())
    monkeypatch.setattr(engine_mod, "propose_balance_rect",
                        lambda *a, **k: [(1, 1, 40, 12), (500, 600, 80, 20)])
    assert await eng._repair_fields(_Adapter(frame), prof) is True
    assert prof["hud_fields"]["balance"] == [500, 600, 80, 20]


@pytest.mark.asyncio
async def test_repair_returns_false_without_proposals(monkeypatch):
    frame = np.zeros((768, 1366, 3), dtype=np.uint8)
    eng = engine_mod.Engine(base_dir=str(ROOT))
    prof = _prof()
    monkeypatch.setattr(engine_mod, "propose_balance_rect", lambda *a, **k: [])
    assert await eng._repair_fields(_Adapter(frame), prof) is False
    assert prof["hud_fields"]["balance"] == [1, 1, 40, 12]


def test_tune_floor_is_positive():
    assert engine_mod.TUNE_MIN_WAGER > 0


def test_new_keys_are_valid_and_defaulted():
    cfg = with_defaults({})
    assert validate_config(cfg) == []
    assert cfg["auto_field"] is False and cfg["self_tune"] is False
    assert set(DEFAULTS) >= {"auto_field", "self_tune"}
