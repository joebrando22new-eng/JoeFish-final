"""Issue 37: reconcile fails closed once, and the spend window is consumed."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from ledger import Ledger


def _led():
    return Ledger("sig", 0.95, {}, 0)


def _track():
    return type("T", (), {"id": 1, "cls": "min", "box": [0, 0, 1, 1], "shots": 0, "field_value": 1})()


def test_overfire_flags_and_counts():
    led = _led()
    led.shot(_track(), 1.0, 0.0)
    ok, reason = led.reconcile(100.0, 90.0)      # spent 10, fired 1
    assert not ok and "OVERFIRE" in reason
    assert led.overfire_events == 1
    assert led.unaccounted_spend == 9.0


def test_window_is_consumed_so_second_read_passes():
    led = _led()
    led.shot(_track(), 1.0, 0.0)
    assert not led.reconcile(100.0, 90.0)[0]
    assert led.reconcile(90.0, 89.9)[0]          # nothing fired since


def test_exact_spend_passes():
    led = _led()
    led.shot(_track(), 2.0, 0.0)
    assert led.reconcile(100.0, 98.0)[0]


def test_probe_counts_as_spend():
    led = _led()
    led.probe(3.0)
    assert led.unreconciled_wager() == 3.0
    assert led.reconcile(100.0, 97.0)[0]
