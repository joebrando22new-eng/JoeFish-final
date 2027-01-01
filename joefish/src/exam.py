"""Per-session exam state machine: Idle -> Anchored -> Armed -> Firing."""
from status_gate import check_status


class Exam:
    """Enforces anchor entry, arm-on-delta confirmation, freshness, and safe fallback."""

    def __init__(self):
        self.state = "Idle"
        self.anchor = None
        self.last_accepted = None
        self.last_confirmed_ts = None

    def set_anchor(self, value, min_stake=0.0, profile=None, allow_unprofiled=False):
        if profile is not None:
            st_ok, st_reason = check_status(
                profile, allow_unprofiled=allow_unprofiled, arm=True
            )
            if not st_ok:
                return False, st_reason
        if value is None or float(value) <= 0:
            return False, "anchor required"
        v = float(value)
        if min_stake > 0 and v < float(min_stake) - 1e-9:
            return False, "below minimum stake"
        self.anchor = v
        self.last_accepted = None
        self.last_confirmed_ts = None
        self.state = "Anchored"
        return True, "anchored"

    def hard_refusal(self, reason):
        msg = str(reason or "").strip() or "exam refusal"
        if self.state in ("Armed", "Firing"):
            if self.last_accepted is not None:
                self.anchor = self.last_accepted
            self.last_accepted = None
            self.state = "Anchored"
        return False, msg

    def on_read(self, read, now, min_stake=0.0):
        if self.state == "Idle":
            return False, "exam idle"
        if not read.confirmed:
            if self.state in ("Armed", "Firing"):
                return self.hard_refusal(read.reason)
            return False, read.reason
        if min_stake > 0 and read.value < float(min_stake) - 1e-9:
            return self.hard_refusal("below minimum stake")
        self.last_confirmed_ts = float(now)
        if self.state == "Anchored":
            self.last_accepted = float(read.value)
            if read.reason == "anchor":
                return True, "anchor confirmed"
            if read.reason in ("delta", "payout"):
                self.state = "Armed"
                return True, "armed on delta"
            return False, "awaiting delta"
        self.last_accepted = float(read.value)
        return True, read.reason

    def can_fire(self, now, freshness_ms):
        if self.state == "Idle":
            return False, "exam idle"
        if self.state == "Anchored":
            return False, "exam anchored awaiting delta"
        if self.last_confirmed_ts is None:
            return self.hard_refusal("no confirmed read")
        age_ms = (float(now) - self.last_confirmed_ts) * 1000.0
        if age_ms > float(freshness_ms):
            return self.hard_refusal("stale confirmed read")
        self.state = "Firing"
        return True, "ok"
