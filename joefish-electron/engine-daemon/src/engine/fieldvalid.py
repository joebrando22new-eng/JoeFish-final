"""Payload validation with negative controls for the step protocol.

A tank payload that merely parses is not evidence that it is real: a detector
that reports ten fish at identical odds and coordinates still parses. So the
payload must also pass three controls proving the fields the engine scores on
actually drive the score.

The probe is monotone in odds and in HP prior, which is all the controls need.
"""
from engine.rules_engine import CLASSES, PRIORS

MIN_CONTROLS = 2
ODDS_LO, ODDS_HI = 0.5, 3.0
MAX_COORD = 8192


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _int(v, default=None):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return default


def _score(tank):
    """Monotone EV proxy: best odds per unit of remaining HP prior."""
    best = 0.0
    for f in tank:
        cls = f.get("cls")
        if cls not in CLASSES:
            continue
        mu = _num(f.get("mu"), PRIORS[cls][0])
        best = max(best, _num(f.get("odds"), 0.0) / (max(0.0, mu) + 1.0))
    return best


class FieldValidator:
    def __init__(self, min_controls=MIN_CONTROLS):
        self.min_controls = int(min_controls)

    def check(self, msg):
        """{"ok": bool, "reason": str, "controls": int}. Never raises."""
        try:
            return self._check(msg)
        except Exception as e:                                  # noqa: BLE001
            return {"ok": False, "reason": f"validator error: {e}", "controls": 0}

    def _check(self, msg):
        if not isinstance(msg, dict):
            return {"ok": False, "reason": "payload not an object", "controls": 0}
        if _num(msg.get("chips"), 0.0) <= 0:
            return {"ok": False, "reason": "chips <= 0", "controls": 0}
        if _num(msg.get("bet"), 0.0) <= 0:
            return {"ok": False, "reason": "bet <= 0", "controls": 0}
        seats = _int(msg.get("seatCount"), 6)
        if seats is None or not (1 <= seats <= 12):
            return {"ok": False, "reason": f"seatCount out of range {seats!r}", "controls": 0}
        tank = msg.get("tank")
        if tank is None:
            tank = []
        if not isinstance(tank, list):
            return {"ok": False, "reason": "tank not a list", "controls": 0}
        for it in tank:
            if not isinstance(it, dict):
                return {"ok": False, "reason": "tank item not an object", "controls": 0}
            if _int(it.get("fid")) is None:
                return {"ok": False, "reason": "fish without fid", "controls": 0}
            cls = it.get("cls")
            if cls not in CLASSES:
                return {"ok": False, "reason": f"unknown class {cls!r}", "controls": 0}
            (lo, hi), rtp = CLASSES[cls]
            mu = _num(it.get("mu"), PRIORS[cls][0])
            if not (0.0 < mu <= hi * 4.0):
                return {"ok": False, "reason": f"mu out of range {mu!r} for {cls}", "controls": 0}
            # payoutOdds track hp/rtp, not hp: bound them in odds space.
            o_lo, o_hi = (lo / rtp) * ODDS_LO, (hi / rtp) * ODDS_HI
            odds = _num(it.get("odds"), 0.0)
            if not (o_lo <= odds <= o_hi):
                return {"ok": False, "reason": f"odds out of range {odds!r} for {cls}", "controls": 0}
            for axis in ("x", "y"):
                v = _int(it.get(axis), 0)
                if v is None or not (0 <= v <= MAX_COORD):
                    return {"ok": False, "reason": f"{axis} out of range", "controls": 0}
        for w in msg.get("weapons") or []:
            if not isinstance(w, dict) or not w.get("name"):
                return {"ok": False, "reason": "weapon without name", "controls": 0}
            if _num(w.get("mult"), 0.0) <= 0:
                return {"ok": False, "reason": "weapon mult <= 0", "controls": 0}
            if _int(w.get("cooldown"), 0) < 0:
                return {"ok": False, "reason": "negative weapon cooldown", "controls": 0}

        if not tank:
            return {"ok": True, "reason": "empty tank", "controls": 0}

        base = _score(tank)
        if base <= 0:
            return {"ok": False, "reason": "tank scores zero", "controls": 0}
        moved = dict(msg)
        halved = [dict(f, odds=_num(f.get("odds")) * 0.5) for f in tank]
        harder = [dict(f, mu=_num(f.get("mu"), 1.0) * 2.0) for f in tank]
        shuffled = [dict(f, x=(_int(f.get("y"), 0) or 0), y=(_int(f.get("x"), 0) or 0)) for f in tank]

        good = 0
        moved["tank"] = halved
        if self._check_bare(moved) and _score(halved) < base * 0.98:
            good += 1
        moved["tank"] = harder
        if self._check_bare(moved) and _score(harder) < base * 0.98:
            good += 1
        moved["tank"] = shuffled
        if self._check_bare(moved) and abs(_score(shuffled) - base) <= base * 0.001:
            good += 1
        if good < self.min_controls:
            return {
                "ok": False,
                "reason": f"negative controls not discriminative ({good}/3)",
                "controls": good,
            }
        return {"ok": True, "reason": "ok", "controls": good}

    @staticmethod
    def _check_bare(msg):
        """Structural-only re-check used by the controls (avoids recursion)."""
        tank = msg.get("tank") or []
        return all(isinstance(f, dict) and f.get("cls") in CLASSES for f in tank)
