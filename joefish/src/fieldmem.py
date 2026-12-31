"""Per-table-state ROI memory.

Profitability is a function of table conditions, not of one global average:
the same stake on a crowded, depleted, jackpot-dead table is a different bet
from the same stake on a quiet one. This module keys observed ROI on a coarse,
stable description of the table so the loop can prefer conditions that pay.

Keys are deliberately low-cardinality. Exact seat counts and per-fish densities
would shard the sample so thin that no bucket ever reaches significance, which
is worse than no memory at all.
"""
import json
import math
import time
from pathlib import Path

PRIOR_WAGER = 40.0   # pseudo-wager of the prior: ~40 shots at unit stake
PRIOR_ROI = 0.0      # break-even prior
MIN_WAGER = 100.0    # below this a bucket is "unknown" and cannot move a multiplier
                     # (at 25 one lucky kill slams mult to its ceiling and one
                     # blank streak vetoes - a single event must not decide)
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


def jackpot_bucket(ratio):
    try:
        r = float(ratio)
    except (TypeError, ValueError):
        return 0
    if math.isnan(r) or r <= 1.25:
        return 0
    if r < 2.0:
        return 1
    if r < 4.0:
        return 2
    return 3


def state_key(*, seats, density, jackpot_ratio, regime):
    """Stable, low-cardinality key for one class of table condition."""
    return (
        f"s{max(1, int(seats))}"
        f"d{density_bucket(density)}"
        f"j{jackpot_bucket(jackpot_ratio)}:"
        f"{str(regime or 'play').lower()}"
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
        """Shrunk net ROI: (returned - wagered) pulled toward break-even.

        Net, not gross: with a gross ratio a losing bucket's mult can never
        fall below 1.0, which would make any sub-1.0 veto threshold unreachable.
        Both sides decay together, so age alone pulls the bucket to the prior.
        """
        r = self.buckets.get(key) or {}
        f = _freshness(r.get("ts"), time.time() if now is None else float(now))
        w = float(r.get("wagered", 0.0)) * f
        ret = float(r.get("returned", 0.0)) * f
        return (ret - w + PRIOR_ROI * PRIOR_WAGER) / (w + PRIOR_WAGER)

    def known(self, key, now=None):
        r = self.buckets.get(key)
        if not r:
            return False
        f = _freshness(r.get("ts"), time.time() if now is None else float(now))
        return float(r["wagered"]) * f >= MIN_WAGER

    def mult(self, key, lo=0.5, hi=1.5, span=0.5, now=None):
        """Multiplier for a bucket: 1.0 at break-even, clamped, 1.0 if unknown."""
        if not self.known(key, now):
            return 1.0
        return max(lo, min(hi, 1.0 + (self.roi(key, now) - PRIOR_ROI) * span))

    def rank(self, keys):
        return sorted(keys, key=self.roi, reverse=True)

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
