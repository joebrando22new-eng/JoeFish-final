"""Fail-closed configuration defaults and validation for config.yaml."""
from copy import deepcopy
from typing import Any

CONFIG_VERSION = 1

DEFAULTS: dict[str, Any] = {
    "config_version": 1,
    "url": "https://dragonfury.club",
    "profile_dir": "./chrome-profile",
    "cdp_url": "",
    "auto_hook": True,
    "window_title": "",
    "adapter": "browser",
    "viewport": [1366, 768],
    "fps": 30,
    "wager_up_key": "+",
    "wager_down_key": "-",
    "bullet_speed_px_s": 2200,
    "still_px": 6,
    "hysteresis": 0.18,
    "reaction_ms": 90,
    "stale_ms": 500,
    "shot_hold_s": 0.08,
    "tremor": {
        "sigma_px": 1.4,
        "saccade_p": 0.05,
    },
    "budget": {
        "max_level": 10,
        "refill_shots": 30,
        "floor_frac": 0.35,
        "ceiling_frac": 1.0,
    },
    "goal": {
        "target": 1000,
        "fraction": 0.07,
        "ratchet": 0.30,
        "deposit": 20,
        "max_attempts": 25,
        "max_spend": 500,
        "cooldown_s": 45,
        "auto_switch": False,
    },
    "jackpot": {
        "chase_ratio": 2.0,
        "grand_ratio": 0.8,
    },
    "start_balance": 20,
    "ev_floor": 0.5,
    "min_gap_ms": 90,
    "max_per_sec": 8,
    "latency_budget_ms": 150,
    "burst_ms": 250,
    "freshness_ms": 1500,
    "wager_cap_frac": 0.20,
    "allow_unprofiled": False,
    "auto_field": False,
    "self_tune": False,
    "capture": {"mode": "", "rect": None, "ref": [768, 1024], "normalize": True},
    "cdp": {"port": 9222, "url_match": "", "timeout": 3.0},
}

ADAPTERS = ("browser", "window", "adb", "cdp")


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _validate_capture(cap, adapter, e):
    if not isinstance(cap, dict):
        e.append("capture must be a mapping")
        return
    mode = cap.get("mode") or adapter
    if mode not in ADAPTERS:
        e.append(f"capture.mode {mode!r} not in {ADAPTERS}")
    if cap.get("mode") and adapter and cap["mode"] != adapter:
        e.append(f"capture.mode {cap['mode']!r} disagrees with adapter {adapter!r}")
    ref = cap.get("ref") or [768, 1024]
    if (
        not isinstance(ref, (list, tuple))
        or len(ref) != 2
        or not all(_is_int(v) and v >= 64 for v in ref)
    ):
        e.append(f"capture.ref invalid: {ref!r}")
        return
    if not isinstance(cap.get("normalize"), bool):
        e.append(f"capture.normalize must be bool: {cap.get('normalize')!r}")
    rect = cap.get("rect")
    if rect is None:
        return
    if (
        not isinstance(rect, (list, tuple))
        or len(rect) != 4
        or not all(_is_int(v) and v >= 0 for v in rect)
    ):
        e.append(f"capture.rect invalid: {rect!r}")
        return
    if rect[2] < 64 or rect[3] < 64:
        e.append(f"capture.rect too small: {rect[2]}x{rect[3]}")
    if abs((rect[2] / rect[3]) / (ref[0] / ref[1]) - 1.0) > 0.02:
        e.append(f"capture.rect aspect off reference by >2%: {rect[2]}x{rect[3]} vs {ref}")


def _validate_cdp(c, e):
    if not isinstance(c, dict):
        e.append("cdp must be a mapping")
        return
    port = c.get("port", 9222)
    if not _is_int(port) or not (1 <= port <= 65535):
        e.append(f"cdp.port invalid: {port!r}")
    if not isinstance(c.get("url_match", ""), str):
        e.append(f"cdp.url_match must be a string: {c.get('url_match')!r}")
    t = c.get("timeout", 3.0)
    if not _is_num(t) or not (0.2 <= t <= 30.0):
        e.append(f"cdp.timeout out of range 0.2..30: {t!r}")


def capture_warnings(cfg: dict) -> list[str]:
    """Non-fatal capture problems: the config loads, but capture will misbehave."""
    cap = cfg.get("capture") or {}
    mode = cap.get("mode") or cfg.get("adapter")
    w = []
    if mode == "window" and not cap.get("rect"):
        w.append("capture.rect is unset; frames publish uncropped at native window size")
    if mode == "window" and cap.get("normalize"):
        w.append("capture.normalize with no rect has no effect")
    return w


def migrate(cfg: dict) -> tuple[dict, list[str]]:
    """Stamp/upgrade an older config. Returns (cfg, notes)."""
    notes = []
    if not isinstance(cfg, dict):
        return {}, ["config must be a mapping"]
    v = cfg.get("config_version")
    if v is None:
        cfg["config_version"] = CONFIG_VERSION
        notes.append(f"config_version absent; stamped {CONFIG_VERSION}")
    elif _is_int(v) and v < CONFIG_VERSION:
        cfg["config_version"] = CONFIG_VERSION
        notes.append(f"config migrated {v} -> {CONFIG_VERSION}")
    elif _is_int(v) and v > CONFIG_VERSION:
        notes.append(f"config_version {v} is newer than {CONFIG_VERSION}; unknown keys preserved")
    return cfg, notes


def with_defaults(cfg: dict | None) -> dict:
    """Return a deep copy of DEFAULTS updated with cfg (1-level nested dict merge)."""
    out = deepcopy(DEFAULTS)
    if not isinstance(cfg, dict):
        return out
    cfg, _notes = migrate(dict(cfg))
    for k, v in cfg.items():
        cur = out.get(k)
        if isinstance(cur, dict) and isinstance(v, dict):
            cur.update(v)
            out[k] = cur
        else:
            out[k] = deepcopy(v)
    return out


def validate_config(cfg: dict) -> list[str]:
    """Validate every config key, type, and bound; return human-readable error strings."""
    e: list[str] = []
    if not isinstance(cfg, dict):
        return ["config must be a mapping"]

    for req in DEFAULTS:
        if req not in cfg:
            e.append(f"missing key {req}")
    if e:
        return e

    for sk in ("url", "profile_dir", "wager_up_key", "wager_down_key"):
        v = cfg.get(sk)
        if not isinstance(v, str) or not v.strip():
            e.append(f"{sk} must be a non-empty string")
    cdp = cfg.get("cdp_url")
    if not isinstance(cdp, str):
        e.append(f"cdp_url must be a string: {cdp!r}")
    if not isinstance(cfg.get("auto_hook"), bool):
        e.append(f"auto_hook must be a bool: {cfg.get('auto_hook')!r}")
    wt = cfg.get("window_title")
    if not isinstance(wt, str):
        e.append(f"window_title must be a string: {wt!r}")

    if cfg.get("adapter") not in ADAPTERS:
        e.append(f"adapter {cfg.get('adapter')!r} not in {ADAPTERS}")

    _validate_capture(cfg.get("capture"), cfg.get("adapter"), e)
    _validate_cdp(cfg.get("cdp"), e)

    vp = cfg.get("viewport")
    vp_pair = vp if isinstance(vp, (list, tuple)) and len(vp) == 2 else None
    if vp_pair is None or not all(_is_int(v) and v > 0 for v in vp_pair):
        e.append(f"viewport invalid: {vp!r}")

    fps = cfg.get("fps")
    if not isinstance(fps, int) or isinstance(fps, bool) or not (1 <= fps <= 240):
        e.append(f"fps out of range 1..240: {fps!r}")

    if not _is_num(cfg.get("bullet_speed_px_s")) or cfg["bullet_speed_px_s"] <= 0:
        e.append(f"bullet_speed_px_s must be > 0: {cfg.get('bullet_speed_px_s')!r}")
    if not _is_num(cfg.get("still_px")) or cfg["still_px"] < 0:
        e.append(f"still_px must be >= 0: {cfg.get('still_px')!r}")
    if not _is_num(cfg.get("hysteresis")) or not (0.0 <= cfg["hysteresis"] <= 1.0):
        e.append(f"hysteresis out of range 0..1: {cfg.get('hysteresis')!r}")
    if not _is_num(cfg.get("reaction_ms")) or cfg["reaction_ms"] < 0:
        e.append(f"reaction_ms must be >= 0: {cfg.get('reaction_ms')!r}")
    if not _is_num(cfg.get("stale_ms")) or cfg["stale_ms"] <= 0:
        e.append(f"stale_ms must be > 0: {cfg.get('stale_ms')!r}")
    if not _is_num(cfg.get("shot_hold_s")) or not (0.0 < cfg["shot_hold_s"] <= 0.5):
        e.append(f"shot_hold_s out of range (0, 0.5]: {cfg.get('shot_hold_s')!r}")

    trem = cfg.get("tremor")
    if not isinstance(trem, dict):
        e.append("tremor must be a mapping")
    else:
        for k in DEFAULTS["tremor"]:
            if k not in trem:
                e.append(f"missing tremor.{k}")
        if "sigma_px" in trem and (not _is_num(trem["sigma_px"]) or trem["sigma_px"] < 0):
            e.append(f"tremor.sigma_px must be >= 0: {trem['sigma_px']!r}")
        if "saccade_p" in trem and (
            not _is_num(trem["saccade_p"]) or not (0.0 <= trem["saccade_p"] <= 1.0)
        ):
            e.append(f"tremor.saccade_p out of range 0..1: {trem['saccade_p']!r}")

    bud = cfg.get("budget")
    if not isinstance(bud, dict):
        e.append("budget must be a mapping")
    else:
        for k in DEFAULTS["budget"]:
            if k not in bud:
                e.append(f"missing budget.{k}")
        if "max_level" in bud and (not _is_int(bud["max_level"]) or bud["max_level"] < 1):
            e.append(f"budget.max_level must be int >= 1: {bud['max_level']!r}")
        if "refill_shots" in bud and (
            not _is_int(bud["refill_shots"]) or bud["refill_shots"] < 1
        ):
            e.append(f"budget.refill_shots must be int >= 1: {bud['refill_shots']!r}")
        if "floor_frac" in bud and (
            not _is_num(bud["floor_frac"]) or not (0.0 <= bud["floor_frac"] <= 1.0)
        ):
            e.append(f"budget.floor_frac out of range 0..1: {bud['floor_frac']!r}")
        if "ceiling_frac" in bud and (
            not _is_num(bud["ceiling_frac"]) or not (0.0 < bud["ceiling_frac"] <= 1.0)
        ):
            e.append(f"budget.ceiling_frac out of range (0, 1]: {bud['ceiling_frac']!r}")
        if (
            "floor_frac" in bud
            and "ceiling_frac" in bud
            and _is_num(bud["floor_frac"])
            and _is_num(bud["ceiling_frac"])
            and bud["floor_frac"] > bud["ceiling_frac"]
        ):
            e.append("budget.floor_frac must be <= budget.ceiling_frac")

    goal = cfg.get("goal")
    if not isinstance(goal, dict):
        e.append("goal must be a mapping")
    else:
        for k in DEFAULTS["goal"]:
            if k not in goal:
                e.append(f"missing goal.{k}")
        if "target" in goal and (not _is_num(goal["target"]) or goal["target"] <= 0):
            e.append(f"goal.target must be > 0: {goal['target']!r}")
        if "fraction" in goal and (
            not _is_num(goal["fraction"]) or not (0.0 < goal["fraction"] <= 1.0)
        ):
            e.append(f"goal.fraction out of range (0, 1]: {goal['fraction']!r}")
        if "ratchet" in goal and (
            not _is_num(goal["ratchet"]) or not (0.0 <= goal["ratchet"] <= 1.0)
        ):
            e.append(f"goal.ratchet out of range 0..1: {goal['ratchet']!r}")
        if "deposit" in goal and (not _is_num(goal["deposit"]) or goal["deposit"] < 0):
            e.append(f"goal.deposit must be >= 0: {goal['deposit']!r}")
        if "max_attempts" in goal and (
            not _is_int(goal["max_attempts"]) or goal["max_attempts"] < 1
        ):
            e.append(f"goal.max_attempts must be int >= 1: {goal['max_attempts']!r}")
        if "max_spend" in goal and (not _is_num(goal["max_spend"]) or goal["max_spend"] < 0):
            e.append(f"goal.max_spend must be >= 0: {goal['max_spend']!r}")
        if "cooldown_s" in goal and (
            not _is_num(goal["cooldown_s"]) or goal["cooldown_s"] < 0
        ):
            e.append(f"goal.cooldown_s must be >= 0: {goal['cooldown_s']!r}")
        if "auto_switch" in goal and not isinstance(goal["auto_switch"], bool):
            e.append(f"goal.auto_switch must be bool: {goal['auto_switch']!r}")

    jp = cfg.get("jackpot")
    if not isinstance(jp, dict):
        e.append("jackpot must be a mapping")
    else:
        for k in DEFAULTS["jackpot"]:
            if k not in jp:
                e.append(f"missing jackpot.{k}")
        if "chase_ratio" in jp and (
            not _is_num(jp["chase_ratio"]) or jp["chase_ratio"] <= 0
        ):
            e.append(f"jackpot.chase_ratio must be > 0: {jp['chase_ratio']!r}")
        if "grand_ratio" in jp and (
            not _is_num(jp["grand_ratio"]) or jp["grand_ratio"] <= 0
        ):
            e.append(f"jackpot.grand_ratio must be > 0: {jp['grand_ratio']!r}")

    if not _is_num(cfg.get("start_balance")) or cfg["start_balance"] < 0:
        e.append(f"start_balance must be >= 0: {cfg.get('start_balance')!r}")
    if not _is_num(cfg.get("ev_floor")) or not (0.0 < cfg["ev_floor"] <= 10.0):
        e.append(f"ev_floor out of range (0, 10]: {cfg.get('ev_floor')!r}")
    if not _is_num(cfg.get("min_gap_ms")) or cfg["min_gap_ms"] < 0:
        e.append(f"min_gap_ms must be >= 0: {cfg.get('min_gap_ms')!r}")
    if not _is_int(cfg.get("max_per_sec")) or not (1 <= cfg["max_per_sec"] <= 100):
        e.append(f"max_per_sec out of range 1..100: {cfg.get('max_per_sec')!r}")
    if not _is_num(cfg.get("wager_cap_frac")) or not (0.01 <= cfg["wager_cap_frac"] <= 2.0):
        e.append(f"wager_cap_frac out of range 0.01..2.0: {cfg.get('wager_cap_frac')!r}")
    if not _is_num(cfg.get("latency_budget_ms")) or cfg["latency_budget_ms"] < 0:
        e.append(f"latency_budget_ms must be >= 0: {cfg.get('latency_budget_ms')!r}")
    if not _is_num(cfg.get("burst_ms")) or cfg["burst_ms"] < 0:
        e.append(f"burst_ms must be >= 0: {cfg.get('burst_ms')!r}")
    if not _is_num(cfg.get("freshness_ms")) or cfg["freshness_ms"] <= 0:
        e.append(f"freshness_ms must be > 0: {cfg.get('freshness_ms')!r}")
    if not isinstance(cfg.get("allow_unprofiled"), bool):
        e.append(f"allow_unprofiled must be bool: {cfg.get('allow_unprofiled')!r}")
    for bk in ("auto_field", "self_tune"):
        if not isinstance(cfg.get(bk), bool):
            e.append(f"{bk} must be bool: {cfg.get(bk)!r}")

    return e


def ensure_valid_config(cfg: dict) -> dict:
    """Validate cfg and raise ValueError on any invalid or missing key."""
    errs = validate_config(cfg)
    if errs:
        raise ValueError("; ".join(errs))
    return cfg
