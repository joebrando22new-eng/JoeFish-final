"""1+1 self-tuning of the rules-engine thresholds.

Only thresholds that gate firing are tunable; the damage and payout model stays
fixed so a mutation can never silently change Section 3 invariants. Every
candidate is clamped, so `_eval` neutrality is preserved by construction.
"""
import json
import random
from pathlib import Path

# knob -> (low, high, is_int, step)
KNOBS = {
    "theta": (0.02, 0.60, False, 0.02),
    "cold_ticks": (5, 80, True, 4),
    "rearm": (1.05, 3.00, False, 0.08),
    "fresh_pk": (0.10, 0.75, False, 0.04),
    "cost_cap_frac": (0.01, 0.20, False, 0.01),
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
        k = self.rng.choice(list(getattr(self, "knobs", KNOBS)))
        _lo, _hi, _i, step = KNOBS[k]
        delta = self.rng.gauss(0.0, step * self.sigma)
        cand = dict(self.current)
        moved = self._clamp(k, self.current[k] + delta)
        if moved == self.current[k]:
            moved = self._clamp(k, self.current[k] - delta if delta else self.current[k] + step)
        cand[k] = moved
        self.candidate = cand
        return cand

    def observe(self, score):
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
