"""Target scoring, ballistic lead calculation, and hysteresis selection."""
import math
from learn import features

# Duty compares select()'s top score against ev_floor; clamp so the floor is a
# stable selectivity knob instead of tracking an unbounded score.
SCORE_CEILING = 2.0


class Aimer:
    def __init__(
        self, cfg, values, model, observer, wager_fn, cannon, W, H, book, target_band=None
    ):
        self.cfg, self.values, self.model = cfg, values, model
        self.observer, self.wager_fn = observer, wager_fn
        self.anchor, self.W, self.H, self.book = cannon, W, H, book
        self.target_band = (
            (float(target_band[0]), float(target_band[1])) if target_band else None
        )
        self.current, self.since = None, 0.0

    def _lead(self, cx, cy, vx, vy):
        t, (ax, ay) = 0.0, self.anchor
        px, py = cx, cy
        for _ in range(6):
            px, py = cx + vx * t, cy + vy * t
            t = min(math.hypot(px - ax, py - ay) / self.cfg["bullet_speed_px_s"], 0.6)
        return px, py

    def value_with_provenance(self, t):
        """Field-read values beat table values beat tier guesses."""
        if getattr(t, "field_value", 0):
            return float(t.field_value), getattr(t, "field_provenance", "") or "measured"
        entry = self.values.get(t.cls)
        if entry is not None:
            if len(entry) >= 3:
                return float(entry[0]), entry[2]
            return float(entry[0]), "exact"
        return 2.0, "inferred"

    def value_of(self, t):
        v, _ = self.value_with_provenance(t)
        return v

    def in_band(self, t, params=None):
        band = (params or {}).get("target_band") or self.target_band
        if not band or len(band) != 2:
            return True
        v = self.value_of(t)
        return float(band[0]) <= v <= float(band[1])

    def _band_or_boosted(self, t, params):
        """Band is a preference, not a gate: anything the jackpot or habit
        model has boosted stays selectable even when its value is outside
        the band, or the boost could never reach a target."""
        if self.in_band(t, params):
            return True
        if (params or {}).get("jackpot_boost", {}).get(t.cls, 1.0) > 1.0:
            return True
        return self.book.class_boost().get(t.cls, 1.0) > 1.0

    def score(self, t, params, now):
        if not self.in_band(t, params):
            if not self._band_or_boosted(t, params):
                return 0.0
        if t.cls not in params["allow"] or now - getattr(t, "last_seen", now) > 0.4:
            return 0.0
        x = features(
            t, self.W, self.H, self.anchor, 0.0, self.wager_fn(), self.model.rate(t.cls), now
        )
        s = self.model.score(x, t.cls, max(self.wager_fn(), 1e-6), self.value_of(t))
        toward = (
            (t.center[0] - self.anchor[0]) * t.velocity[0]
            + (t.center[1] - self.anchor[1]) * t.velocity[1]
        ) > 0
        s *= 1.0 + float(self.book.get("radial_pref") or 0.0) * (1 if toward else -1)
        s *= 1.0 + float(self.book.get("dist_pref") or 0.0) * (1.0 - x[3])
        s *= self.book.class_boost().get(t.cls, 1.0)
        s *= params["priority"].get(t.cls, 1.0)
        s *= params.get("jackpot_boost", {}).get(t.cls, 1.0)
        # Duty compares this against ev_floor; clamp so the floor means
        # something stable instead of tracking an unbounded score.
        return max(0.0, min(SCORE_CEILING, s))

    def select(self, tracks, params, now):
        if not tracks:
            self.current = None
            return None, "no tracks"
        eligible = [t for t in tracks if self._band_or_boosted(t, params)]
        if not eligible:
            self.current = None
            band = (params or {}).get("target_band") or self.target_band
            reason = f"outside band {band[0]:g}..{band[1]:g}" if band else "outside band"
            return None, reason
        ranked = sorted(
            ((self.score(t, params, now), t) for t in eligible),
            key=lambda p: p[0],
            reverse=True,
        )
        if not ranked or ranked[0][0] <= 0:
            self.current = None
            return None, "no eligible target"
        top, best = ranked[0]
        hyst = params.get("hysteresis", self.cfg["hysteresis"])
        if self.current is not None and any(t.id == self.current.id for t in eligible):
            if self.score(self.current, params, now) > top * (1 - hyst):
                best = self.current
        if best is not self.current:
            self.since = now
        self.current = best
        lx, ly = self._lead(*best.center, *best.velocity)
        return (lx, ly, best, top), "ok"

    def choose(self, tracks, params, now):
        pick, _ = self.select(tracks, params, now)
        return pick

    def should_abandon(self, now):
        commit = float(self.book.get("commit_s") or 1.6)
        return self.current is not None and now - self.since > commit * 1.6
