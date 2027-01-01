"""Multi-attempt bankroll campaign runner with budget caps, cooldowns, and optional table switch."""
import threading
import time
from returns import best_table, board


class AttemptRunner:
    def __init__(self, engine, cfg, on_event=None):
        self.eng, self.cfg = engine, cfg["goal"]
        self.on_event = on_event or (lambda m: None)
        self.thread, self.stop_evt = None, threading.Event()
        self.attempt, self.spent, self.hit, self.slug = 0, 0.0, False, None

    def start(self, adapter, spec, slug):
        if self.running():
            return False
        self.stop_evt.clear()
        self.slug = slug
        self.thread = threading.Thread(
            target=self._run, args=(adapter, spec, slug), daemon=True
        )
        self.thread.start()
        return True

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def stop(self):
        self.stop_evt.set()
        self.eng.stop()

    def _run(self, adapter, spec, slug):
        while not self.stop_evt.is_set() and self.attempt < self.cfg["max_attempts"]:
            if self.spent + self.cfg["deposit"] > self.cfg["max_spend"] + 1e-9:
                self.on_event("attempt budget exhausted")
                break
            self.attempt += 1
            self.spent += self.cfg["deposit"]
            self.on_event(f"attempt {self.attempt} (${self.spent:.2f})")
            self.eng.start(
                dry_run=False,
                adapter=adapter,
                spec=spec,
                slug=self.slug,
                attempt=self.attempt,
            )
            deadline = time.monotonic() + 3600.0
            while (
                self.eng.thread is not None
                and self.eng.thread.is_alive()
                and not self.stop_evt.is_set()
                and time.monotonic() < deadline
            ):
                self.eng.thread.join(timeout=0.25)
            if self.eng.hit_target:
                self.hit = True
                self.on_event(f"target hit attempt {self.attempt}")
                break
            if self.stop_evt.is_set():
                break
            if self.cfg.get("auto_switch"):
                mine = next((r for r in board() if r["sig"] == self.slug), None)
                if mine and mine["verdict"] == "drop":
                    nxt = best_table(exclude={self.slug})
                    if nxt:
                        self.on_event(f"switching to {nxt}")
                        self.slug = nxt
            for _ in range(int(self.cfg["cooldown_s"] * 10)):
                if self.stop_evt.is_set():
                    break
                time.sleep(0.1)
        self.on_event("runner finished")
