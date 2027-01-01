"""A1-A4: band/boost selection, clamped score, missing-key safety."""
import math
import os
import tempfile

from aim import Aimer, SCORE_CEILING
from detect import Track
from learn import Model


class FakeBook:
    def __init__(self, data=None):
        self._d = {} if data is None else dict(data)

    def get(self, k, default=None):
        return self._d.get(k, default)

    def class_boost(self):
        return dict(self._d.get("class_boost", {}))


def _track(value_cls="mid", cls="turtle", value=30, **kw):
    # use a track whose class maps to the given value in values dict
    defaults = dict(
        id=kw.pop("id", 1),
        cls=cls,
        box=(100, 100, 140, 130),
        velocity=(1.0, 0.0),
        shots=0,
        kills=0,
        last_seen=kw.pop("last_seen", 0.0),
    )
    defaults.update(kw)
    return Track(**defaults)


def _aimer(band=(20, 60), book=None):
    tmp = os.path.join(tempfile.gettempdir(), "aim_test_model")
    model = Model(tmp)
    values = {
        "small_fish": (2.0, 0, "exact"),
        "turtle": (30.0, 0, "exact"),
        "octopus": (40.0, 0, "exact"),
        "golden_dragon": (200.0, 0, "exact"),
        "toad_statue": (300.0, 0, "exact"),
    }
    cfg = {"bullet_speed_px_s": 2200, "hysteresis": 0.18}
    return Aimer(
        cfg,
        values,
        model,
        observer=None,
        wager_fn=lambda: 1.0,
        cannon=(683, 700),
        W=1366,
        H=768,
        book=FakeBook(book),
        target_band=band,
    )


def _params(**over):
    p = {
        "allow": ["small_fish", "turtle", "octopus", "golden_dragon", "toad_statue"],
        "priority": {},
        "jackpot_boost": {},
        "hysteresis": 0.0,
    }
    p.update(over)
    return p


def test_band_excludes_but_boost_overrides():
    a = _aimer(band=(20, 60))
    turtle = _track(cls="turtle")
    toad = _track(cls="toad_statue", id=2)
    assert a.in_band(turtle)
    assert not a.in_band(toad)
    assert a._band_or_boosted(toad, {"jackpot_boost": {"toad_statue": 1.6}})
    assert not a._band_or_boosted(toad, {"jackpot_boost": {}})


def test_boosted_target_selectable_outside_band():
    a = _aimer(band=(20, 60))
    pick, reason = a.select(
        [_track(cls="toad_statue")],
        _params(jackpot_boost={"toad_statue": 1.6}),
        0.0,
    )
    assert pick is not None and reason == "ok"
    assert pick[2].cls == "toad_statue"


def test_boosted_target_selectable_when_no_in_band_targets():
    a = _aimer(band=(20, 60))
    # only a jackpot fish on screen -> must not refuse "outside band"
    pick, reason = a.select(
        [_track(cls="golden_dragon")],
        _params(jackpot_boost={"golden_dragon": 1.35}),
        0.0,
    )
    assert pick is not None
    assert reason == "ok"


def test_score_is_clamped():
    a = _aimer()
    s = a.score(_track(cls="turtle"), _params(), 0.0)
    assert 0.0 <= s <= SCORE_CEILING
    assert SCORE_CEILING == 2.0


def test_missing_book_keys_do_not_raise():
    a = _aimer(book={})
    s = a.score(_track(cls="turtle"), _params(), 0.0)
    assert s >= 0.0
    # should_abandon must not raise with missing commit_s
    assert a.should_abandon(0.0) in (True, False)


def test_missing_last_seen_does_not_raise():
    a = _aimer()
    t = _track(cls="turtle")
    # simulate a track object missing last_seen attribute
    delattr(t, "last_seen")
    s = a.score(t, _params(), 1.0)
    assert s >= 0.0
