"""Synthetic input controller wrapping an Adapter with tremor and pacing."""
import asyncio
import time

KEYS = {
    **{
        str(d): {"key": str(d), "code": f"Digit{d}", "windowsVirtualKeyCode": 48 + d}
        for d in range(1, 10)
    },
    "+": {"key": "+", "code": "Equal", "windowsVirtualKeyCode": 187},
    "-": {"key": "-", "code": "Minus", "windowsVirtualKeyCode": 189},
}

MAX_HOLD_S = 0.25  # hard ceiling: a single game shot never needs a longer press


class Controls:
    def __init__(self, adapter, cfg, tremor):
        self.a, self.cfg, self.tremor = adapter, cfg, tremor
        self.firing, self.last = False, (0.0, 0.0)
        self._last_ref = (0.0, 0.0)
        self.gain_fallback = False
        self._shot_lock = asyncio.Lock()
        self._in_shot = False
        self._halt = False
        self.shots_pressed = 0
        self.press_failures = 0
        self.release_failures = 0

    def _gain(self):
        """Per-axis frame-to-reference scale from the adapter, clamped sane."""
        try:
            gx, gy = self.a.aim_gain
            gx, gy = float(gx), float(gy)
        except Exception:
            self.gain_fallback = True
            return 1.0, 1.0
        if not (gx > 0 and gy > 0):
            self.gain_fallback = True
            return 1.0, 1.0
        self.gain_fallback = False
        return gx, gy

    async def aim(self, x, y, still_px=None, _owner=False):
        # Never move the cursor while a shot is mid-press: some cabinets re-fire on move.
        # The shot's own aim passes _owner=True; every other caller is blocked.
        if self._in_shot and not _owner:
            return
        thresh = self.cfg["still_px"] if still_px is None else still_px
        # The threshold compares reference-space coords, so it stays meaningful
        # across capture modes; only the move itself is scaled to physical px.
        if abs(x - self._last_ref[0]) < thresh and abs(y - self._last_ref[1]) < thresh:
            return
        ox, oy = self.tremor.offset()
        gx, gy = self._gain()
        self._last_ref = (x, y)
        self.last = (x * gx + ox, y * gy + oy)
        await self.a.move(self.last[0], self.last[1], held=self.firing)

    async def aim_and_shot(self, x, y, hold_s=0.08, still_px=None, *, _lock=True):
        """Atomically aim, press, hold for exactly `hold_s`, release. Returns True on press.

        This is the ONLY way the bot should fire. It cannot leave the button down:
        release is unconditional in `finally`, and `fire_off()` from any task
        aborts a held press via `_halt`.

        `_lock=False` is for callers that already hold `_shot_lock` (calibration);
        `asyncio.Lock` is not reentrant, so they must not re-acquire it.
        """
        if _lock:
            async with self._shot_lock:
                return await self._aim_and_shot_locked(x, y, hold_s, still_px)
        return await self._aim_and_shot_locked(x, y, hold_s, still_px)

    async def _aim_and_shot_locked(self, x, y, hold_s=0.08, still_px=None):
        ok = False
        try:
            self._in_shot = True
            await self.aim(x, y, still_px, _owner=True)
            self._halt = False
            await self.a.press(*self.last)
            self.firing = True
            ok = True
            self.shots_pressed += 1
            end = time.monotonic() + max(0.0, min(float(hold_s), MAX_HOLD_S))
            while time.monotonic() < end and not self._halt:
                await asyncio.sleep(min(0.01, max(0.0, end - time.monotonic())))
        except Exception:
            self.press_failures += 1
            raise
        finally:
            if self.firing:
                try:
                    await self.a.release(*self.last)
                except Exception:
                    # Release is best effort and must not propagate: the shot
                    # already charged the player and its spend must still be
                    # accounted (a release blip must not fake a "press failed"
                    # refusal). Counted for diagnostics.
                    self.release_failures += 1
                finally:
                    self.firing = False
            self._in_shot = False
        return ok

    async def fire_off(self):
        """Safety release. Sets _halt so an in-flight aim_and_shot exits its hold loop.

        Never raises: this is the last line of Hard Rule #6 (release before
        anything else stops), so a failing adapter release must not skip the
        caller's teardown, leave `firing` latched, or mask the real error.
        Failures are counted for the panic/diagnostics path.
        """
        self._halt = True
        try:
            if self.firing:
                try:
                    await self.a.release(*self.last)
                except Exception:
                    self.release_failures += 1
        finally:
            self.firing = False

    async def tap(self, key):
        await self.a.tap(key)

    async def click(self, x, y):
        await self.a.click(x, y)

    async def pace(self, book, rng, mult=1.0):
        # Pace AFTER the release, never while the button is down. mult is the
        # field-memory boost (known-good bucket): it shortens the cadence
        # sleep only, clamped to [0.5, 2.0] so no caller can stall or spin.
        mult = max(0.5, min(2.0, float(mult)))
        if rng.random() < book.get("hold_frac"):
            await asyncio.sleep(rng.uniform(0.3, 0.8))
        await asyncio.sleep(max(0.0, 1.0 / max(0.6, book.get("cadence_hz")) - 0.04) / mult)
