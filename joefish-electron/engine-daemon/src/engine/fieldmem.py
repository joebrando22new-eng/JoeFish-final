"""Per-table-state ROI memory for the daemon.

Same discipline as the bot's module, keyed on what the daemon can actually
observe: seat count, tank density, boss presence and whether the engine is
armed. The daemon has no HUD OCR, so boss pressure stands in for the jackpot
term.
"""
import json
import math
import time
from pathlib import Path

PRIOR_WAGER = 40.0
PRIOR_ROI = 0.0
MIN_WAGER = 100.0    # below this a bucket is "unknown" (see bot fieldmem)
HALF_LIFE_S = 6 * 3600.0   # bucket weight halves every 6h of wall clock


def _freshness(ts, now):
    """1.0 when just written, 0.5 after one half-life, 1.0 if never stamped.

    The guard is `ts is None`, not falsiness: 0.0 is a legitimate (epoch)
    stamp and must age normally.
    """
    if ts is None:
        return 1.0
    return 0.5 ** (max(0.0, now - float(ts)) / HALF_LIFE_S)


def density_bucket(fish_count):
    return max(0, min(24, (int(fish_count) // 4) * 4))


def boss_bucket(bosses):
    return max(0, min(3, int(bosses)))


def state_key(*, seats, density, bosses, regime):
    return (
        f"s{max(1, int(seats))}"
        f"d{density_bucket(density)}"
        f"b{boss_bucket(bosses)}:"
        f"{str(regime or 'armed').lower()}"
    )


class FieldMemory:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.buckets = {}
        self._dirty = False
        self.load()

    def _rec(self, key):
        return self.buckets.setdefault(
            key, {"n": 0, "wagered": 0.0, "returned": 0.0, "ts": time.time()}
        )

    def note(self, key, wager, returned, now=None):
        w = float(wager or 0.0)
        if not key or w <= 0:
            return None
        r = self._rec(key)
        r["n"] += 1
        r["wagered"] += w
        r["returned"] += max(0.0, float(returned or 0.0))
        r["ts"] = time.time() if now is None else float(now)
        self._dirty = True
        return r

    def roi(self, key, now=None):
        # Net ROI shrunk to break-even (see bot fieldmem): (returned - wagered),
        # both sides decayed by bucket age so age alone pulls toward the prior.
        r = self.buckets.get(key) or {}
        f = _freshness(r.get("ts"), time.time() if now is None else float(now))
        w = float(r.get("wagered", 0.0)) * f
        return (float(r.get("returned", 0.0)) * f - w + PRIOR_ROI * PRIOR_WAGER) / (
            w + PRIOR_WAGER
        )

    def known(self, key, now=None):
        r = self.buckets.get(key)
        if not r:
            return False
        f = _freshness(r.get("ts"), time.time() if now is None else float(now))
        return float(r["wagered"]) * f >= MIN_WAGER

    def mult(self, key, lo=0.5, hi=1.5, span=0.5, now=None):
        if not self.known(key, now):
            return 1.0
        return max(lo, min(hi, 1.0 + (self.roi(key, now) - PRIOR_ROI) * span))

    def summary(self, limit=8):
        rows = [
            {"key": k, "n": v["n"], "roi": round(self.roi(k), 4), "known": self.known(k)}
            for k, v in self.buckets.items()
        ]
        rows.sort(key=lambda r: r["roi"], reverse=True)
        return rows[:limit]

    def save(self):
        if self.path is None or not self._dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self.buckets, sort_keys=True), encoding="utf-8")
            tmp.replace(self.path)
            self._dirty = False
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
        for k, v in raw.items():
            if not isinstance(v, dict):
                continue
            try:
                self.buckets[str(k)] = {
                    "n": int(v.get("n", 0)),
                    "wagered": float(v.get("wagered", 0.0)),
                    "returned": float(v.get("returned", 0.0)),
                    "ts": float(v["ts"]) if v.get("ts") is not None else time.time(),
                }
            except (TypeError, ValueError):
                continue
