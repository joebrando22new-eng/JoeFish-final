"""Issue 13 tests: --anchor CLI flag and Exam Idle->Anchored->Armed->Firing transitions."""
from pathlib import Path
import subprocess
import sys

from exam import Exam
from readverify import Read

ROOT = Path(__file__).resolve().parent.parent


def test_exam_state_machine_transitions_and_arm_on_confirmed_change():
    ex = Exam()
    assert ex.state == "Idle"
    assert ex.can_fire(1.0, 1500.0) == (False, "exam idle")
    assert ex.on_read(Read(True, 2000.0, "anchor"), 1.0) == (False, "exam idle")

    # Idle -> Anchored
    assert ex.set_anchor(2000.0, min_stake=0.10) == (True, "anchored")
    assert ex.state == "Anchored"

    # Confirmed anchor read must NOT arm!
    ok_a, reason_a = ex.on_read(Read(True, 2000.0, "anchor"), 1.0, min_stake=0.10)
    assert ok_a is True and reason_a == "anchor confirmed"
    assert ex.state == "Anchored"
    assert ex.can_fire(1.1, 1500.0) == (False, "exam anchored awaiting delta")

    # Confirmed payout read arms (upward confirmed change is evidence of a live read).
    ok_p, reason_p = ex.on_read(Read(True, 2010.0, "payout"), 1.2, min_stake=0.10)
    assert ok_p is True and reason_p == "armed on delta"
    assert ex.state == "Armed"

    # Armed -> Firing
    assert ex.can_fire(2.0, 1500.0) == (True, "ok")
    assert ex.state == "Firing"

    # Hard refusal from Firing drops to Anchored, NEVER Idle
    assert ex.hard_refusal("stale confirmed read") == (False, "stale confirmed read")
    assert ex.state == "Anchored"

    # Re-arm via delta, then unconfirmed read from Armed also drops to Anchored, not Idle
    assert ex.on_read(Read(True, 1998.0, "delta"), 3.0, min_stake=0.10) == (True, "armed on delta")
    assert ex.state == "Armed"
    assert ex.on_read(Read(False, 0.0, "unconfirmed 0.00"), 3.5, min_stake=0.10) == (
        False,
        "unconfirmed 0.00",
    )
    assert ex.state == "Anchored"


def test_run_cli_exposes_anchor_flag():
    out = subprocess.run(
        [sys.executable, str(ROOT / "run.py"), "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--anchor" in out.stdout
