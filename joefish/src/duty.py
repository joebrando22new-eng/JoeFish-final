"""Fire duty gate enforcing EV floor, minimum inter-shot gap, and max shots/sec."""


class Duty:
    """No shot without EV above the floor, plus gap and rate caps.

    Counts real presses (`note_press`), not gate decisions: `allow()` is a
    pure check, `note_press()` records a physical press in both the last-press
    timestamp and the rolling 1-second press window.
    """

    def __init__(self, ev_floor, min_gap_ms, max_per_s):
        self.floor, self.gap, self.cap = ev_floor, min_gap_ms, max_per_s
        self.last, self.recent = -1e9, []
        self._last_press = -1e9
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

    def fired(self, now):
        # Backward-compatible alias: decisions that physically fired are presses.
        self.note_press(now)
