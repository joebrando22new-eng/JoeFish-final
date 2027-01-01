"""Online logistic conversion model with Beta-Bernoulli Thompson sampling (NumPy only)."""
import json
import math
import os
import numpy as np

FEATS = 10


def features(t, W, H, cannon, contest, wager, class_rate, now):
    x1, y1, x2, y2 = t.box
    cx, cy = t.center
    w, h = x2 - x1, y2 - y1
    r = max(1e-6, math.hypot(cx - cannon[0], cy - cannon[1]))
    return np.array(
        [
            1.0,
            min(1.0, w * h / 25600.0),
            min(1.0, (w / max(h, 1)) / 3.0),
            min(1.0, r / (H * 1.2)),
            min(1.0, t.velocity_norm / 25.0),
            max(
                -1.0,
                min(
                    1.0,
                    ((cx - cannon[0]) * t.velocity[0] + (cy - cannon[1]) * t.velocity[1])
                    / r
                    / 25.0,
                ),
            ),
            min(1.0, (now - getattr(t, "last_seen", now)) / 3.0),
            min(1.0, contest / 4.0),
            min(1.0, wager / 5.0),
            class_rate,
        ],
        np.float32,
    )


class Model:
    def __init__(self, path):
        self.path = path
        self.w = np.zeros(FEATS, np.float32)
        self.beta, self.hits, self.n = {}, 0, 0
        if os.path.exists(path + ".npz"):
            d = np.load(path + ".npz", allow_pickle=True)
            self.w = d["w"].astype(np.float32)
            self.hits, self.n = int(d["hits"]), int(d["n"])
            self.beta = json.loads(str(d["beta"]))

    def rate(self, c):
        a, b = self.beta.get(c, [1.0, 1.0])
        return a / (a + b)

    def sample(self, c):
        a, b = self.beta.get(c, [1.0, 1.0])
        return float(np.random.beta(a, b))

    def score(self, x, c, wager, value):
        p = float(1 / (1 + math.exp(-np.clip(self.w @ x, -12, 12))))
        p = max(0.02, min(0.98, 0.5 * p + 0.5 * self.rate(c)))
        return (p * value / max(wager, 1e-6)) * (0.4 + 0.9 * self.sample(c))

    def update(self, x, c, reward, wager=1.0):
        p = float(1 / (1 + math.exp(-np.clip(self.w @ x, -12, 12))))
        self.w += (0.22 / (1 + self.n / 400.0)) * (reward - p) * x
        self.w *= 0.9997
        a, b = self.beta.get(c, [1.0, 1.0])
        self.beta[c] = [a + reward, b + (1 - reward)]
        self.n += 1
        self.hits += int(reward)

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        np.savez(
            self.path + ".npz",
            w=self.w,
            hits=self.hits,
            n=self.n,
            beta=json.dumps(self.beta),
        )

    def read(self):
        return [
            {"cls": c, "rate": round(self.rate(c), 3), "n": round(a + b - 2)}
            for c, (a, b) in sorted(self.beta.items(), key=lambda kv: -self.rate(kv[0]))
        ]
