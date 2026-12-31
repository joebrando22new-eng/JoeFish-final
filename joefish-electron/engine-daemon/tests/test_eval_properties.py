"""Properties of _eval: bet neutrality, monotonicity, sign."""
from pathlib import Path
import sys
import tempfile

from hypothesis import given, settings
from hypothesis import strategies as st

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from engine.rules_engine import Fish, RulesEngine, Weapon


def _eng():
    # Per-example temp dir instead of the tmp_path fixture: hypothesis does
    # not reset function-scoped fixtures between generated inputs.
    td = tempfile.TemporaryDirectory()
    eng = RulesEngine(log_path=td.name + "/l.jsonl", disabled_path=td.name + "/d.json")
    eng._td = td          # keep alive for the test's duration
    return eng


@settings(max_examples=40, deadline=None)
@given(bet=st.floats(1, 50), odds=st.floats(1.1, 300), mu=st.floats(0.2, 20))
def test_ratio_is_bet_neutral(bet, odds, mu):
    eng = _eng()
    f = Fish(1, "mid", odds, 10, 10)
    f.mu, f.sigma = mu, 0.2
    base = eng._eval(f, 1.0, 100_000, None)[:2]
    r1 = base[0] / base[1]
    e, c, _ = eng._eval(f, bet, 100_000, None)
    assert abs(e / c - r1) < 1e-9


@settings(max_examples=40, deadline=None)
@given(odds=st.floats(1.1, 300), mu=st.floats(0.2, 20))
def test_p_kill_monotone_in_budget(odds, mu):
    eng = _eng()
    f = Fish(1, "mid", odds, 10, 10)
    f.mu, f.sigma = mu, 0.2
    assert f.p_kill(0.0) <= f.p_kill(1.0) <= f.p_kill(50.0)


@settings(max_examples=40, deadline=None)
@given(odds=st.floats(1.1, 300))
def test_cost_always_positive(odds):
    eng = _eng()
    f = Fish(1, "mid", odds, 10, 10)
    _, cost, _ = eng._eval(f, 2.0, 1000, None)
    assert cost > 0


@settings(max_examples=30, deadline=None)
@given(mult=st.floats(1.0, 8.0))
def test_volley_cost_never_below_one(mult):
    eng = _eng()
    assert eng._volley_cost(1, Weapon("w", 0, mult, 1), 1) >= 1
