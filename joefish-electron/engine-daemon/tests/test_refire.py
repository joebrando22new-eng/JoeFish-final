"""Daemon refire memory: the same fish is not re-issued inside the window."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from engine.rules_engine import Fish, RulesEngine, Session, Weapon


def _fish(fid, cls="min", odds=1.85):
    f = Fish(fid=fid, cls=cls, odds=odds)
    f.mu, f.sigma = 0.1, 0.05
    return f


def test_same_fish_is_not_reissued_inside_the_refire_window():
    eng = RulesEngine(theta=0.15)
    sess = Session(start_chips=1000, target_chips=10**9, max_ticks=1000)
    # 5 fish keep the tank at the depletion floor so depletion doesn't hold fire.
    fish = [_fish(1), _fish(2), _fish(3), _fish(4), _fish(5)]
    weapons = [Weapon("needle", 40, 1.0, 3)]

    first = eng.step(tick=0, tank=fish, weapons=weapons, chips=1000, bet=5, sess=sess)
    assert first is not None
    picked = first.target_id

    second = eng.step(tick=1, tank=fish, weapons=weapons, chips=1000, bet=5, sess=sess)
    assert second is None or second.target_id != picked

    later = eng.step(
        tick=eng.refire_ticks,
        tank=fish,
        weapons=weapons,
        chips=1000,
        bet=5,
        sess=sess,
    )
    assert later is not None


def test_single_fish_tank_holds_fire_inside_refire_window():
    eng = RulesEngine(theta=0.15)
    sess = Session(start_chips=1000, target_chips=10**9, max_ticks=1000)
    weapons = [Weapon("needle", 40, 1.0, 3)]
    # A lone toad with a beaten-down mu is boss_in_band, so depletion doesn't hold fire.
    one = [_fish(7, cls="toad", odds=300)]

    assert eng.step(tick=0, tank=one, weapons=weapons, chips=1000, bet=5, sess=sess, boss_in_band=True) is not None
    assert eng.step(tick=1, tank=one, weapons=weapons, chips=1000, bet=5, sess=sess, boss_in_band=True) is None
    assert eng.step(tick=eng.refire_ticks, tank=one, weapons=weapons, chips=1000, bet=5, sess=sess, boss_in_band=True) is not None
