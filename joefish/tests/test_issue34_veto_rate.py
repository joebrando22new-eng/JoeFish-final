"""Issue 34: veto rate is a windowed share, not a manual count."""
from collections import deque
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from engine import push_trace, veto_rate


def test_empty_is_zero():
    assert veto_rate(deque(maxlen=200)) == 0.0


def test_all_suppressed_is_one():
    assert veto_rate(deque([1] * 50, maxlen=200)) == 1.0


def test_mixed_is_exact():
    assert veto_rate(deque([1, 0, 1, 0])) == 0.5


def test_window_caps():
    h = deque(maxlen=200)
    for i in range(400):
        h.append(1 if i >= 200 else 0)
    assert len(h) == 200
    assert veto_rate(h) == 1.0


def test_denominator_counts_non_vetoed_ticks():
    # Three ordinary ticks and one veto is 25%, not 100%.
    assert veto_rate(deque([0, 0, 0, 1])) == 0.25


def test_trace_appends_and_caps():
    tr = []
    for i in range(700):
        push_trace(tr, i, i / 700)
    assert len(tr) == 600
    assert tr[-1][0] == 699.0


def test_trace_rounds():
    tr = []
    push_trace(tr, 12.3456, 0.12345)
    assert tr[0] == (12.3, 0.123)
