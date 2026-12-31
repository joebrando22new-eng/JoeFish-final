"""Measure real cost per wager level from the verified balance delta."""
import asyncio


async def _read_balance(
    adapter,
    reader,
    box=None,
    anchor=None,
    last_accepted=None,
    stake_hint=0.0,
    reads=6,
):
    """Obtain a confirmed balance reading from Verifier (or dict-like test double)."""
    if not hasattr(reader, "read"):
        return reader.get("balance") if hasattr(reader, "get") else None
    last_ts = 0.0
    for _ in range(reads):
        fr = await adapter.frame(after=last_ts, timeout=0.25)
        if fr.image is not None:
            last_ts = fr.ts
            r = reader.read(fr.image, box, anchor, last_accepted, stake_hint)
            if r.confirmed:
                return r.value
        await asyncio.sleep(0.03)
    return None


async def measure(
    adapter,
    ctl,
    reader,
    cannon,
    samples=4,
    levels=(1, 2, 3),
    box=None,
    anchor=None,
    ladder=None,
):
    """Measure per-level shot cost from verified balance deltas.

    Returns dict mapping int level -> measured cost per shot. The whole
    sweep holds the shot lock: calibration taps the wager keys and fires,
    so nothing else may fire or re-stake mid-measurement.
    """
    costs = {}
    last_accepted = None
    cur_anchor = anchor
    if hasattr(reader, "read") and cur_anchor is not None:
        confirmed = await _read_balance(
            adapter, reader, box=box, anchor=cur_anchor, last_accepted=None, stake_hint=0.0
        )
        if confirmed is not None:
            last_accepted = confirmed

    lock = getattr(ctl, "_shot_lock", None)
    if lock is None:
        return await _measure_locked(
            adapter, ctl, reader, cannon, samples, levels, box, cur_anchor, ladder, last_accepted
        )
    async with lock:
        return await _measure_locked(
            adapter, ctl, reader, cannon, samples, levels, box, cur_anchor, ladder, last_accepted
        )


async def _measure_locked(
    adapter, ctl, reader, cannon, samples, levels, box, cur_anchor, ladder, last_accepted
):
    costs = {}
    for level in levels:
        for _ in range(level - 1):
            await ctl.tap("+")
            await asyncio.sleep(0.12)
        stake_hint = (
            float(ladder[level - 1])
            if ladder is not None and 0 <= level - 1 < len(ladder)
            else 0.0
        )
        deltas = []
        for _ in range(samples):
            if hasattr(reader, "read"):
                before = last_accepted
                if before is None and cur_anchor is not None:
                    before = await _read_balance(
                        adapter,
                        reader,
                        box=box,
                        anchor=cur_anchor,
                        last_accepted=None,
                        stake_hint=stake_hint,
                    )
            else:
                before = await _read_balance(adapter, reader)
            shot = getattr(ctl, "aim_and_shot", None)
            if shot is not None:
                await shot(cannon[0], cannon[1], hold_s=0.16, _lock=False)
            else:  # test doubles without the bounded path
                await ctl.aim(*cannon)
                await ctl.fire_on()
                await asyncio.sleep(0.16)
                await ctl.fire_off()
            await asyncio.sleep(0.30)
            after = await _read_balance(
                adapter,
                reader,
                box=box,
                anchor=cur_anchor,
                last_accepted=before,
                stake_hint=stake_hint,
            )
            if before is not None and after is not None and after < before:
                deltas.append(before - after)
                last_accepted = after
                cur_anchor = after
        if deltas:
            deltas.sort()
            costs[int(level)] = round(deltas[len(deltas) // 2], 4)
        for _ in range(level - 1):
            await ctl.tap("-")
            await asyncio.sleep(0.12)
    return costs
