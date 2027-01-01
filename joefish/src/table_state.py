"""Table-condition evaluator: PLAY / THROTTLE / LEAVE plus a stake multiplier.

The bot decides *whether* a table is worth playing, separately from what to
shoot. Decisions are pure functions of observable state (plus the cold-streak
counter fed by `note_shot`), so they are unit-testable without a live loop.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class TableDecision:
    action: str          # "PLAY" | "THROTTLE" | "LEAVE"
    stake_mult: float    # 0.0 .. 1.0, multiplied into the ladder choice
    reasons: tuple
    score: float         # 0..1, for logging and table ranking


class TableState:
    def __init__(self, min_seats=1, max_others_flash=0.55, min_fish=4,
                 z_floor=-2.0, z_leave=-3.0, cold_shots=120):
        # min_seats defaults to 1: single-seat tables are legitimate here;
        # enforceable occupancy minimums live in the profile fire gate.
        self.min_seats = min_seats
        self.max_others_flash = max_others_flash
        self.min_fish = min_fish
        self.z_floor, self.z_leave = z_floor, z_leave
        self.cold_shots = cold_shots
        self.cold_run = 0

    def evaluate(self, *, seats, others_flashes, fish_count, boss_count,
                 own_hit_rate, z, rtp, n, jackpot_ratio, contested_frac):
        r = []
        # 1. Occupancy: an empty or crowded table is a bad table.
        if seats < self.min_seats:
            return TableDecision("LEAVE", 0.0, (f"seats {seats}<{self.min_seats}",), 0.0)
        # 2. Contention: if other seats are firing more than us, our EV is being
        #    eaten by their bullets. Throttle rather than leave.
        if others_flashes > self.max_others_flash:
            r.append(f"contention {others_flashes:.2f}")
        # 3. Depletion: an empty table is a leave; a sparse one throttles
        #    (tables legitimately start sparse and fill as fish spawn).
        if fish_count == 0:
            return TableDecision("LEAVE", 0.0, ("no fish on screen",), 0.0)
        if fish_count < self.min_fish:
            r.append(f"depleted {fish_count}<{self.min_fish}")
        # 4. Statistical edge: z below floor means the table is running cold
        #    against the model. Never chase.
        if n >= 40 and z <= self.z_leave:
            return TableDecision("LEAVE", 0.0, (f"z {z:.2f}<={self.z_leave}",), 0.0)
        if n >= 40 and z <= self.z_floor:
            r.append(f"z {z:.2f}")
        # 5. Cold streak.
        if self.cold_run >= self.cold_shots:
            return TableDecision("THROTTLE", 0.5, ("cold streak",), 0.0)
        # 6. Score: how good is this table right now.
        score = (
            0.35 * min(1.0, fish_count / 12.0)
            + 0.25 * min(1.0, max(0.0, own_hit_rate))
            + 0.20 * min(1.0, max(0.0, 1.0 - contested_frac))
            + 0.20 * min(1.0, max(0.0, jackpot_ratio))
        )
        if r:
            return TableDecision("THROTTLE", 0.5, tuple(r), score)
        return TableDecision("PLAY", 1.0, ("ok",), score)

    def note_shot(self, won: bool):
        self.cold_run = 0 if won else self.cold_run + 1

    def note_read(self, confirmed: bool):
        """A confirmed balance change proves the table is live even when the
        shot did not resolve as a kill; without this the cold counter only
        ever climbs and the table is pinned at THROTTLE."""
        if confirmed:
            self.cold_run = max(0, self.cold_run - 1)
