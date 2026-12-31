"""Recursive self-tuning of the loop's numeric knobs.

1+1 evolution strategy: mutate exactly one knob, score the next window, keep
the candidate only if the score improved, else revert. Mutation step size
follows the 1/5 success rule. Only knobs whose safe range `config_valid`
already enforces are tunable, and every candidate is clamped into that range,
so a bad mutation can never produce an invalid config.
"""
import json
import random
from pathlib import Path

# knob -> (low, high, is_int, step)
KNOBS = {
    "ev_floor": (0.10, 2.00, False, 0.08),
    "min_gap_ms": (0.0, 400.0, False, 12.0),
    "max_per_sec": (2, 20, True, 1),
    "hysteresis": (0.05, 0.60, False, 0.04),
    "still_px": (0.0, 20.0, False, 1.0),
}
SIGMA_MIN, SIGMA_MAX = 0.05, 3.0
JOURNAL_MAX = 200


class SelfTuner:
    def __init__(self, current=None, path=None, patience=6, rng=None):
        cur = current or {}
        self.current = {}
        for k, (lo, hi, _i, _s) in KNOBS.items():
            self.current[k] = self._clamp(k, cur.get(k, (lo + hi) / 2.0))
        self.path = Path(path) if path else None
        self.patience = int(patience)
        self.rng = rng or random.Random()
        self.sigma = 1.0
        self.candidate = None
        self.base_score = None
        self.stale = 0
        self.history = []
        self.load()

    @staticmethod
    def _clamp(k, v):
        lo, hi, is_int, _s = KNOBS[k]
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = lo
        v = max(lo, min(hi, v))
        return int(round(v)) if is_int else v

    def propose(self):
        """Mutate one knob. Returns the candidate (also stored)."""
        k = self.rng.choice(list(getattr(self, "knobs", KNOBS)))
        lo, hi, _i, step = KNOBS[k]
        delta = self.rng.gauss(0.0, step * self.sigma)
        cand = dict(self.current)
        moved = self._clamp(k, self.current[k] + delta)
        if moved == self.current[k]:
            moved = self._clamp(k, self.current[k] - delta if delta else self.current[k] + step)
        cand[k] = moved
        self.candidate = cand
        return cand

    def observe(self, score):
        """Score a window. Returns knobs to apply now, or None.

        The first call only sets the baseline. An improvement keeps the
        candidate and widens the step; `patience` consecutive rejects narrow it.
        """
        if self.candidate is None or self.base_score is None:
            self.base_score = float(score)
            self.candidate = None
            return None
        if float(score) > self.base_score:
            self.current = dict(self.candidate)
            self.base_score = float(score)
            self.sigma = min(SIGMA_MAX, self.sigma * 1.4)
            self.stale = 0
            self._journal(True, score)
            self.candidate = None
            self.save()
            return dict(self.current)
        self.stale += 1
        self.candidate = None
        if self.stale >= self.patience:
            self.sigma = max(SIGMA_MIN, self.sigma * 0.7)
            self.stale = 0
        self._journal(False, score)
        return None

    def _journal(self, kept, score):
        self.history.append({"kept": bool(kept), "score": round(float(score), 4), **self.current})
        del self.history[:-JOURNAL_MAX]

    def save(self):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps({"current": self.current, "sigma": self.sigma, "history": self.history}),
                encoding="utf-8",
            )
            tmp.replace(self.path)
        except OSError:
            pass

    def load(self):
        if self.path is None or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        cur = raw.get("current")
        if isinstance(cur, dict):
            for k in KNOBS:
                if k in cur:
                    self.current[k] = self._clamp(k, cur[k])
        try:
            self.sigma = max(SIGMA_MIN, min(SIGMA_MAX, float(raw.get("sigma", 1.0))))
        except (TypeError, ValueError):
            pass
        hist = raw.get("history")
        if isinstance(hist, list):
            self.history = [h for h in hist if isinstance(h, dict)][-JOURNAL_MAX:]
