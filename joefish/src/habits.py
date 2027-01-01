"""HabitBook storing learned/adopted shooting habits with conversion-gated reversion."""
import json
import os
from dataclasses import asdict, dataclass

DEFAULTS = {
    "cadence_hz": 4.0,
    "hold_frac": 0.20,
    "commit_s": 1.6,
    "radial_pref": -0.35,
    "dist_pref": 0.45,
    "class_mix": {},
}
BOUNDS = {
    "cadence_hz": (0.6, 9.0),
    "hold_frac": (0.0, 0.8),
    "commit_s": (0.4, 5.0),
    "radial_pref": (-1.0, 1.0),
    "dist_pref": (0.0, 1.5),
}


@dataclass
class Habit:
    name: str
    value: object
    source: str = "default"
    support: float = 0.0
    score: float = 0.0
    locked: bool = False


class HabitBook:
    _FIELDS = set(Habit.__dataclass_fields__)

    def __init__(self, path, own_weight=0.35):
        self.path, self.own_weight, self.baseline = path, own_weight, None
        self.habits = {
            k: Habit(k, dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()
        }
        self.load_error = ""
        self._load()

    def _load(self):
        """A bad habits file must degrade to defaults, never kill the session."""
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw.get("baseline"), (int, float)):
                self.baseline = float(raw["baseline"])
            for d in raw.get("habits", []):
                if not isinstance(d, dict) or d.get("name") not in DEFAULTS:
                    continue
                fields = {k: v for k, v in d.items() if k in self._FIELDS}
                name = fields.pop("name")
                base = DEFAULTS[name]
                if isinstance(base, dict) and not isinstance(fields.get("value"), dict):
                    fields["value"] = dict(base)
                lo, hi = BOUNDS.get(name, (None, None))
                v = fields.get("value")
                if lo is not None and isinstance(v, (int, float)):
                    fields["value"] = max(lo, min(hi, float(v)))
                self.habits[name] = Habit(name=name, **fields)
        except (OSError, ValueError, TypeError) as exc:
            self.load_error = f"{type(exc).__name__}: {exc}"

    def lock(self, name, locked=True):
        h = self.habits.get(name)
        if h is None:
            return False
        h.locked = bool(locked)
        return True

    def adopt(self, incoming):
        for name, (value, mass) in incoming.items():
            h = self.habits.get(name)
            if not h or h.locked or mass < 25:
                continue
            w = min(0.85, mass / (mass + 400.0)) * (1 - self.own_weight)
            if isinstance(h.value, dict) and isinstance(value, dict):
                keys = set(h.value) | set(value)
                h.value = {
                    k: h.value.get(k, 0.0) * (1 - w) + value.get(k, 0.0) * w for k in keys
                }
            elif not isinstance(h.value, dict):
                lo, hi = BOUNDS[name]
                h.value = h.value * (1 - w) + max(lo, min(hi, float(value))) * w
            h.support = 0.7 * h.support + 0.3 * mass
            h.source = "copy"

    def get(self, n):
        h = self.habits.get(n)
        return h.value if h else DEFAULTS.get(n, 0.0)

    def class_boost(self):
        mix = self.get("class_mix") or {}
        if not mix:
            return {}
        m = sum(mix.values()) / len(mix)
        return {c: 1.0 + 0.5 * (s - m) for c, s in mix.items()}

    def window(self, conversion):
        if self.baseline is None:
            self.baseline = conversion
            return
        delta = conversion - self.baseline
        for h in self.habits.values():
            if h.source != "copy" or isinstance(h.value, dict):
                continue
            h.score = 0.85 * h.score + 0.15 * delta
            if h.score < -0.02 and h.support < 400:
                h.value = h.value * 0.5 + DEFAULTS[h.name] * 0.5
                h.source, h.score = "reverted", 0.0
        self.baseline = 0.5 * self.baseline + 0.5 * conversion

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        if self.load_error:
            try:
                os.replace(self.path, self.path + ".bad")
            except OSError:
                pass
            self.load_error = ""
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(
                {"habits": [asdict(h) for h in self.habits.values()], "baseline": self.baseline},
                f,
                indent=1,
            )
        os.replace(tmp, self.path)

    def table(self):
        return [asdict(h) for h in self.habits.values()]
