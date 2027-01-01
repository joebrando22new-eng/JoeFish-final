"""FastAPI control panel backend for JoeFi$h."""
import asyncio
import base64
import inspect
import json
import os
import queue
import time
from contextlib import asynccontextmanager
from pathlib import Path
import cv2
import numpy as np
import yaml
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from adapters.adb import AdbAdapter
from adapters.window import WindowAdapter
from attempts import AttemptRunner
from config_valid import capture_warnings, ensure_valid_config, with_defaults
import discover
from engine import Engine
from hotkeys import install
import overlay_import
from paths import bundle_dir, configure_playwright_browsers, configure_tesseract, data_dir
import profiles
import registry
from returns import board as return_board

configure_tesseract()
configure_playwright_browsers()
BASE_DIR = data_dir()
UI = bundle_dir() / "ui"

PANEL_TOKEN = os.environ.get("JF_PANEL_TOKEN", "")

@asynccontextmanager
async def lifespan(_app):
    install(eng)
    yield


_fastapi_kwargs = (
    {"telemetry": {"tracing": False, "metrics": False, "logs": False, "operation_spans": False}}
    if "telemetry" in inspect.signature(FastAPI).parameters
    else {}
)
app = FastAPI(lifespan=lifespan, **_fastapi_kwargs)
eng = Engine(base_dir=BASE_DIR)
app.mount("/ui", StaticFiles(directory=str(UI)), name="ui")
DISCOVERY, RUNNER = {}, None


@app.middleware("http")
async def guard_local_only(request, call_next):
    host = (request.client.host if request.client else "") or ""
    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        return JSONResponse({"ok": False, "error": f"remote client {host!r} rejected"}, status_code=403)
    if PANEL_TOKEN and request.method in ("POST", "PUT", "DELETE"):
        if request.headers.get("x-jf-token") != PANEL_TOKEN:
            return JSONResponse({"ok": False, "error": "bad or missing X-JF-Token"}, status_code=401)
    return await call_next(request)


def load(p):
    with open(BASE_DIR / p, encoding="utf-8") as f:
        return yaml.safe_load(f)


def save(p, d):
    with open(BASE_DIR / p, "w", encoding="utf-8") as f:
        yaml.safe_dump(d, f, sort_keys=False)


def decode(b64):
    return cv2.imdecode(np.frombuffer(base64.b64decode(b64), np.uint8), cv2.IMREAD_COLOR)




@app.get("/")
def index():
    return FileResponse(str(UI / "index.html"))


@app.get("/api/config")
def get_cfg():
    cfg = load("config.yaml")
    cfg["_capture_warnings"] = capture_warnings(with_defaults(cfg))
    return cfg


@app.put("/api/config")
def put_cfg(patch: dict = Body(...)):
    cfg = load("config.yaml")
    ignored = []
    for k, v in patch.items():
        if k in cfg:
            if isinstance(cfg[k], dict) and isinstance(v, dict):
                unknown = [f"{k}.{nk}" for nk in v if nk not in cfg[k]]
                if unknown:
                    ignored.extend(unknown)
                cfg[k] = {**cfg[k], **{nk: nv for nk, nv in v.items() if nk in cfg[k]}}
            else:
                cfg[k] = v
        else:
            # Unknown top-level keys were silently dropped before, so a UI knob
            # with no backing config key (e.g. coach.*) saved as a no-op.
            ignored.append(k)
    try:
        cfg = ensure_valid_config(with_defaults(cfg))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    save("config.yaml", cfg)
    out = {"ok": True}
    if ignored:
        out["ignored"] = ignored
        out["warning"] = "unknown config keys were not applied"
    return out


def _tables_dir():
    tdir = BASE_DIR / "tables"
    return tdir if tdir.exists() else (bundle_dir() / "tables")


def _merged_profile(slug: str):
    tables = registry.load(_tables_dir())
    tbl = tables.get(slug, {})
    geom_path = BASE_DIR / "profiles" / f"{slug}.yaml"
    if not geom_path.exists():
        geom_path = bundle_dir() / "profiles" / f"{slug}.yaml"
    geom = {}
    if geom_path.exists():
        with open(geom_path, encoding="utf-8") as f:
            geom = yaml.safe_load(f) or {}
    if not tbl and not geom:
        raise HTTPException(status_code=404, detail=f"unknown profile {slug}")
    return {**geom, **tbl}


@app.get("/api/profile/{slug}")
def get_profile(slug: str):
    return _merged_profile(slug)


@app.put("/api/profile/{slug}")
def put_profile(slug: str, patch: dict = Body(...)):
    p = f"profiles/{slug}.yaml"
    prof = load(p)
    for k, v in patch.items():
        if v is not None:
            prof[k] = v
    save(p, prof)
    return {"ok": True}


@app.get("/api/profiles")
def profile_list():
    tables = registry.load(_tables_dir())
    geom_by_slug = {row["slug"]: row for row in profiles.listing()}
    out = []
    for slug, tbl in tables.items():
        g = geom_by_slug.get(slug, {})
        out.append(
            {
                "slug": slug,
                "display": tbl.get("display", slug),
                "status": tbl.get("status"),
                "platform": tbl.get("platform"),
                "signature": g.get("signature") or f"{tbl.get('platform', 'local')}/{slug}",
                "adapter": g.get("adapter") or "browser",
                "classes": len(tbl.get("classes") or {}) or g.get("classes", 0),
                "target_band": tbl.get("target_band"),
                "stake_ladder": tbl.get("stake_ladder"),
            }
        )
    return out


@app.get("/api/windows")
def list_windows():
    try:
        return {"ok": True, "windows": WindowAdapter.list_windows()}
    except Exception as exc:
        return {"ok": False, "windows": [], "error": f"{type(exc).__name__}: {exc}"}


async def _probe_attach(spec):
    a = WindowAdapter()
    await a.open(spec)
    try:
        img = await a.screenshot()
        return {
            "bytes": len(img),
            "bounds": list(a.bounds()),
            "gain": list(a.aim_gain),
            "status": a.status(),
        }
    finally:
        await a.close()


@app.post("/api/attach")
def attach(body: dict = Body(...)):
    spec = {
        "hwnd": body.get("hwnd"),
        "window_title": body.get("title") or "",
        "capture": (load("config.yaml").get("capture") or {}),
        "fps": 30,
    }
    try:
        return {"ok": True, **asyncio.run(_probe_attach(spec))}
    except Exception as exc:
        return {"ok": False, "stage": "attach", "error": f"{type(exc).__name__}: {exc}"}


@app.get("/api/devices")
def list_devices():
    try:
        return AdbAdapter.devices()
    except Exception:
        return []


@app.post("/api/capture")
def capture():
    s = eng.capture()
    return s or {"error": "start the engine first"}


@app.post("/api/discover")
def do_discover():
    if not eng.running():
        return {"error": "start the engine first"}
    frames = []
    for _ in range(24):
        s = eng.capture()
        if s:
            frames.append(decode(s["image"]))
        time.sleep(0.07)
    if not frames:
        return {"error": "no frames"}
    f0 = frames[len(frames) // 2]
    cannon = discover.cannon(f0, frames)
    cl = discover.clusters(frames)
    DISCOVERY.update(
        {
            "clusters": cl,
            "cannon": cannon,
            "speed": discover.bullet_speed(frames, cannon, 15),
        }
    )
    return {
        "cannon": cannon,
        "speed": DISCOVERY["speed"],
        "readouts": discover.readouts(f0),
        "clusters": [
            {
                **{k: v for k, v in c.items() if k != "thumb"},
                "thumb": base64.b64encode(cv2.imencode(".jpg", c["thumb"])[1]).decode(),
            }
            for c in cl
        ],
    }


@app.post("/api/cluster/split")
def csplit(body: dict = Body(...)):
    for i, c in enumerate(DISCOVERY.get("clusters", [])):
        if c["id"] == body["id"]:
            kids = discover.split(c)
            if kids:
                DISCOVERY["clusters"][i : i + 1] = kids
            return {"ok": bool(kids)}
    return {"ok": False}


@app.post("/api/cluster/merge")
def cmerge(body: dict = Body(...)):
    a = next((c for c in DISCOVERY.get("clusters", []) if c["id"] == body["a"]), None)
    b = next((c for c in DISCOVERY.get("clusters", []) if c["id"] == body["b"]), None)
    if not a or not b:
        return {"ok": False}
    DISCOVERY["clusters"] = [
        c for c in DISCOVERY["clusters"] if c["id"] not in (body["a"], body["b"])
    ]
    DISCOVERY["clusters"].append(discover.merge(a, b))
    return {"ok": True}


@app.post("/api/cluster/drop")
def cdrop(body: dict = Body(...)):
    DISCOVERY["clusters"] = [
        c for c in DISCOVERY.get("clusters", []) if c["id"] != body["id"]
    ]
    return {"ok": True}


@app.post("/api/overlay")
def overlay(lang: str = "eng"):
    s = eng.capture()
    return (
        overlay_import.parse_overlay(decode(s["image"]), lang)
        if s
        else {"error": "no capture"}
    )


@app.post("/api/profile/{slug}/apply")
def apply_overlay(slug: str, body: dict = Body(...)):
    p = f"profiles/{slug}.yaml"
    prof = load(p)
    if body.get("rows"):
        prof["values"] = {
            r["name"]: {
                "value": r["value"],
                "shots_est": r["shots_est"],
                "provenance": "measured",
            }
            for r in body["rows"]
        }
    for k in ("ladder", "ammo", "refill_cost", "modeled_rtp"):
        if body.get(k):
            prof[{"ladder": "wager_ladder", "ammo": "max_ammo"}.get(k, k)] = body[k]
    save(p, prof)
    return {"ok": True}


@app.post("/api/costcal/{slug}")
def run_costcal(slug: str):
    if not eng.running():
        return {"error": "start the engine first"}
    prof = _merged_profile(slug)
    costs = eng.measure_cost(tuple(prof["cannon_anchor"]))
    if not costs:
        return {"error": "cost calibration produced no deltas", "costs": {}}
    geom_path = BASE_DIR / "profiles" / f"{slug}.yaml"
    geom = load(f"profiles/{slug}.yaml") if geom_path.exists() else {}
    geom["cost_per_level"] = costs
    geom["cost_provenance"] = "measured"
    save(f"profiles/{slug}.yaml", geom)
    return {"costs": costs, "provenance": "measured"}


@app.post("/api/start")
def start(body: dict = Body(...)):
    if eng.running():
        return {"ok": False, "error": "already running"}
    cfg = with_defaults(load("config.yaml"))
    warns = capture_warnings(cfg)
    adapter = body.get("adapter") or cfg.get("adapter")
    cap = cfg.get("capture") or {}
    if adapter == "window" and not cap.get("rect"):
        return {
            "ok": False,
            "stage": "capture",
            "error": "capture.rect is null for window mode; run calibrate_canvas.py to set it (aim will be wrong without crop/gain)",
            "warnings": warns,
        }
    spec = dict(body.get("spec") or {})
    spec.setdefault("cdp", cfg.get("cdp") or {})
    spec.setdefault("capture", cap)
    try:
        eng.start(bool(body.get("dry")), adapter, spec, body["slug"], anchor=body.get("anchor"))
    except Exception as exc:
        return {"ok": False, "stage": "start", "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "warnings": warns}


@app.post("/api/stop")
def stop():
    eng.stop()
    return {"ok": True}


@app.post("/api/panic")
def panic():
    # Hard Rule #6: release the mouse BEFORE stopping anything else.
    eng.panic()
    return {"ok": True}


@app.get("/api/status")
def status():
    out = dict(eng.status)
    out["running"] = eng.running()
    out["firing"] = bool(eng._ctl.firing) if eng._ctl is not None else False
    out["paused"] = eng.paused
    a = getattr(eng, "adapter", None)
    if a is not None and hasattr(a, "status"):
        try:
            out["capture"] = a.status()
        except Exception:
            pass
    if eng._ctl is not None:
        out["gain_fallback"] = bool(getattr(eng._ctl, "gain_fallback", False))
    out["overfire"] = bool(getattr(eng, "overfire_latched", False))
    try:
        out["capture_warnings"] = capture_warnings(with_defaults(load("config.yaml")))
    except Exception:
        pass
    out["focused"] = bool(getattr(eng, "_focused", False)) if hasattr(eng, "_focused") else None
    logs = []
    while not eng.events.empty():
        logs.append(eng.events.get_nowait())
    if logs:
        out["log"] = logs
    return out


@app.get("/api/stream")
def stream():
    def gen():
        while True:
            try:
                buf = eng.frames.get(timeout=1.0)
            except queue.Empty:
                continue
            yield (
                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                + str(len(buf)).encode()
                + b"\r\n\r\n"
                + buf
                + b"\r\n"
            )

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/returns")
def returns():
    return return_board(str(BASE_DIR / "returns.jsonl"))


@app.get("/api/notes")
def notes():
    try:
        with open(BASE_DIR / "notes.jsonl", encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()][-40:]
    except FileNotFoundError:
        rows = []
    return list(reversed(rows))


@app.get("/api/learn")
def learn_state():
    if not eng.model:
        return {"read": [], "n": 0, "hits": 0, "others": 0}
    return {
        "read": eng.model.read(),
        "n": eng.model.n,
        "hits": eng.model.hits,
        "others": eng.observer.others() if eng.observer else 0,
    }


@app.get("/api/refusals")
def refusals(limit: int = 50):
    lim = max(1, min(int(limit), 200))
    rows = []
    lg = getattr(eng, "ledger", None)
    if lg is not None:
        try:
            src = lg.refusals() if callable(getattr(lg, "refusals", None)) else getattr(lg, "refusals", [])
            rows = list(src)[-lim:]
        except Exception:
            rows = []
    return {"refusals": rows, "count": len(rows)}


@app.get("/api/veto_trace")
def veto_trace():
    return {"points": list(eng._veto_trace)}


@app.get("/api/habits")
def habits_state():
    if not eng.book:
        return {"habits": [], "board": []}
    return {
        "habits": eng.book.table(),
        "board": eng.profiler.leaderboard()[:8] if eng.profiler else [],
    }


@app.post("/api/attempts/start")
def attempts_start(body: dict = Body(...)):
    global RUNNER
    if RUNNER and RUNNER.running():
        return {"ok": False, "error": "busy"}
    RUNNER = AttemptRunner(eng, load("config.yaml"), on_event=eng.log)
    RUNNER.start(body["adapter"], body["spec"], body["slug"])
    return {"ok": True}


@app.post("/api/attempts/stop")
def attempts_stop():
    if RUNNER:
        RUNNER.stop()
    return {"ok": True}


@app.get("/api/can_redeem")
def can_redeem(amount: float = 0.0, slug: str = "golden_toad"):
    if eng.ceiling is not None:
        ok, reason = eng.can_redeem(amount)
        return {"ok": ok, "reason": reason}
    from ceiling import Ceiling

    prof = registry.load(_tables_dir()).get(slug)
    if not prof:
        return {"ok": False, "reason": f"unknown profile {slug}"}
    c = Ceiling(
        float(prof["ceiling_per_24h"]),
        int(prof.get("ceiling_slots", 1)),
        prof.get("session_reset_at"),
    )
    ok, reason = c.can_redeem(float(amount), time.time())
    return {"ok": ok, "reason": reason}


@app.post("/api/redeem")
def record_redeem(body: dict = Body(...)):
    amount = float(body.get("amount", 0.0))
    now = time.time()
    ok, reason = eng.can_redeem(amount, now)
    if not ok:
        return {"ok": False, "reason": reason}
    eng.ceiling.record(amount, now)
    return {"ok": True, "reason": "ok"}


@app.get("/api/attempts")
def attempts_state():
    return {
        "running": bool(RUNNER and RUNNER.running()),
        "attempt": RUNNER.attempt if RUNNER else 0,
        "spent": RUNNER.spent if RUNNER else 0,
        "hit": RUNNER.hit if RUNNER else False,
    }
