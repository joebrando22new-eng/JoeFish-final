class Duty:
    """No shot without EV above the floor, plus gap and rate caps."""

    def __init__(self, ev_floor, min_gap_ms, max_per_s):
        self.floor, self.gap, self.cap = ev_floor, min_gap_ms, max_per_s
        self.last, self.recent = 0.0, []
        self._last_press = 0.0
        self._presses = []

    def allow(self, now, ev):
        if ev < self.floor:
            return False, f"ev {ev:.2f}"
        if (now - self._last_press) * 1000 < self.gap:
            return False, "gap"
        self._presses = [t for t in self._presses if now - t <= 1.0]
        if len(self._presses) >= self.cap:
            return False, "rate"
        return True, "ok"

    def note_press(self, now):
        self._last_press = now
        self.last = now
        self._presses.append(now)
        self.recent = list(self._presses)
