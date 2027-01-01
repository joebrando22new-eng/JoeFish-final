"""Per-attempt shot ledger, kill attribution, RTP/z-score tracking, and JSONL persistence."""
import json
import math
import time


class Ledger:
    def __init__(self, sig, modeled, values, attempt, path="./returns.jsonl"):
        self.sig, self.modeled, self.values = sig, modeled, values
        self.attempt, self.path = attempt, path
        self.wagered = self.returned = self.n = self.r_sum = self.r_sq = 0.0
        self.by_class, self.pending = {}, {}
        self.refusals = []
        self.shots_log = []
        self.unaccounted_spend = 0.0
        self.overfire_events = 0
        self.dry_n = 0
        self._since_read = []          # wagers fired since the last confirmed read

    def refuse(self, stage, reason, now=None):
        msg = str(reason or "").strip()
        if not msg:
            raise ValueError("refusal reason must be non-empty")
        # `tick` carries the caller's clock (usually the monotonic loop clock)
        # for ordering; `ts` is always wall-clock so persistence and the panel
        # see one unit. Mixing the two made 'refusals' impossible to compare to
        # the wall-clock 'ts' of summary rows.
        self.refusals.append(
            {
                "stage": str(stage),
                "reason": msg,
                "ts": time.time(),
                "tick": 0.0 if now is None else float(now),
            }
        )
        return self.refusals[-1]

    def shot(
        self,
        track,
        wager,
        x,
        contention_s=0.0,
        distance_px=0.0,
        gun=0.0,
        payout=0.0,
        now=None,
    ):
        track.shots += 1
        self.n += 1
        self.wagered += wager
        pay = float(
            payout
            if payout
            else (getattr(track, "field_value", 0) or self.values.get(track.cls, (0.0,))[0])
        )
        gun_val = float(gun if gun else wager)
        self.pending[track.id] = {
            "cls": track.cls,
            "box": track.box,
            "wager": wager,
            "x": x,
            "value": getattr(track, "field_value", 0),
        }
        row = {
            "id": int(self.n),
            "track_id": track.id,
            "cls": track.cls,
            "wager": float(wager),
            "gun": gun_val,
            "payout": pay,
            "contention_s": round(float(contention_s), 4),
            "distance_px": round(float(distance_px), 2),
            "x": x,
            "ts": float(time.monotonic() if now is None else now),
            "outcome": "pending",
            "return_amount": 0.0,
        }
        self.shots_log.append(row)
        self._since_read.append(float(wager))
        return row

    def probe(self, wager, gun=0.0, now=None):
        """Record the anchor probe: a real, paid shot with no target.

        Counted in `n` and `wagered` so RTP stays honest, but it never enters
        `self.pending` and can never resolve as a kill.
        """
        self.n += 1
        self.wagered += float(wager)
        row = {
            "id": int(self.n),
            "track_id": None,
            "cls": "probe",
            "wager": float(wager),
            "gun": float(gun if gun else wager),
            "payout": 0.0,
            "contention_s": 0.0,
            "distance_px": 0.0,
            "x": None,
            "ts": float(time.monotonic() if now is None else now),
            "outcome": "probe",
            "return_amount": 0.0,
        }
        self.shots_log.append(row)
        self._since_read.append(float(wager))
        rec = self.by_class.setdefault("probe", {"shots": 0, "kills": 0})
        rec["shots"] += 1
        return row

    def pending_wager(self):
        """Cumulative wager of all unresolved shots (open positions)."""
        return sum(float(p.get("wager", 0.0)) for p in self.pending.values())

    def unreconciled_wager(self):
        """Wagers fired since the last confirmed balance read (the spend window)."""
        return sum(self._since_read)

    def reconcile(self, balance_before, balance_after, now=None, *, resolved=True):
        """Fail closed if HUD spend exceeds the wagers fired since the last read.

        Uses the per-window list, not the cumulative `pending` map: a pending
        entry only leaves when its fish resolves, so one long-lived fish would
        inflate `expected` indefinitely and mask a real over-fire.

        The window is consumed only when the read is attributable: an
        unresolved read with delta <= 0 (balance flat or up, e.g. a false-high
        OCR digit) must not clear it, or the evidence of an over-fire in that
        window is silently erased. Unattributed spend within tolerance still
        consumes the window; unattributed excess still trips the flag.
        """
        delta = float(balance_before) - float(balance_after)
        expected = float(self.unreconciled_wager())
        window = len(self._since_read)
        if not resolved and delta <= 0:
            return True, "unattributed read; spend window retained"
        self._since_read.clear()
        if expected > 0 and delta > expected * 1.5 + 1e-6:
            self.unaccounted_spend += delta - expected
            self.overfire_events += 1
            return False, f"OVERFIRE delta={delta:.2f} expected={expected:.2f} shots={window}"
        return True, "ok"

    def on_confirmed_read(self, read, prev_accepted, model=None, now=None):
        if not getattr(read, "confirmed", False) or prev_accepted is None:
            return False, "unconfirmed read"
        delta = float(read.value) - float(prev_accepted)
        if delta <= 0:
            return False, "non-positive delta"
        for row in self.shots_log:
            if row["outcome"] != "pending":
                continue
            expected = row["gun"] * row["payout"]
            if expected > 0 and abs(delta - expected) <= max(0.01, 0.005 * expected):
                row["outcome"] = "hit"
                row["return_amount"] = round(delta, 4)
                self.pending.pop(row["track_id"], None)
                rec = self.by_class.setdefault(row["cls"], {"shots": 0, "kills": 0})
                rec["shots"] += 1
                rec["kills"] += 1
                self.returned += delta
                self.r_sum += row["payout"]
                self.r_sq += row["payout"] ** 2
                if model is not None:
                    model.update(row["x"], row["cls"], 1.0, row["wager"])
                return True, "resolved"
        return False, f"no pending shot matching {delta:.2f}"

    def resolve(self, live_ids, size, model, observer, now, profiler=None):
        W, H = size
        for tid in list(self.pending):
            if tid in live_ids:
                continue
            p = self.pending.pop(tid)
            x1, y1, x2, y2 = p["box"]
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            killed = 40 < cx < W - 40 and 40 < cy < H - 40
            killer, killer_cid = (None, None)
            if killed:
                if hasattr(observer, "attribute_cid"):
                    killer, killer_cid = observer.attribute_cid(
                        type("T", (), {"center": (cx, cy)})(), now
                    )
                else:
                    killer = observer.attribute(
                        type("T", (), {"center": (cx, cy)})(), now
                    )
            rec = self.by_class.setdefault(p["cls"], {"shots": 0, "kills": 0})
            rec["shots"] += 1
            reward = 0.0
            if killed and killer == "ours":
                rec["kills"] += 1
                reward = 1.0
                value = p["value"] or self.values[p["cls"]][0]
                self.returned += value * p["wager"]
                self.r_sum += value
                self.r_sq += value**2
            elif killed and killer == "foreign" and profiler is not None and killer_cid is not None:
                profiler.on_kill(killer_cid)
            model.update(p["x"], p["cls"], reward, p["wager"])

    def accuracy(self, c):
        r = self.by_class.get(c)
        return (r["kills"] + 2) / (r["shots"] + 4) if r else 0.5

    def _modelled_n(self):
        # Probe shots are real spend but not bets on the model: exclude from z/RTP.
        probes = int(self.by_class.get("probe", {}).get("shots", 0))
        return max(0, int(self.n) - probes - int(getattr(self, "dry_n", 0)))

    def rtp(self):
        n = self._modelled_n()
        return self.r_sum / n if n else 0.0

    def wager_weighted_rtp(self):
        return self.returned / self.wagered if self.wagered > 0 else 0.0

    def sd(self):
        n = self._modelled_n()
        if n < 2:
            return 0.0
        m = self.r_sum / n
        return max(0.0, self.r_sq / n - m * m) ** 0.5

    def z(self):
        n = self._modelled_n()
        se = self.sd() / math.sqrt(n) if n else 0.0
        return (self.rtp() - self.modeled) / se if se else 0.0

    def summary(self):
        return {
            "sig": self.sig,
            "attempt": self.attempt,
            "ts": time.time(),
            "shots": int(self.n),
            "wagered": round(self.wagered, 2),
            "returned": round(self.returned, 2),
            "rtp": round(self.rtp(), 4),
            "wager_weighted_rtp": round(self.wager_weighted_rtp(), 4),
            "r_sq": round(self.r_sq, 4),
            "modeled": self.modeled,
            "z": round(self.z(), 2),
            "refusals": len(self.refusals),
            "unaccounted_spend": round(self.unaccounted_spend, 2),
            "overfire_events": int(self.overfire_events),
            "unreconciled_wager": round(self.unreconciled_wager(), 2),
            "provenance": "measured",
        }

    def dump(self):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(self.summary()) + "\n")
