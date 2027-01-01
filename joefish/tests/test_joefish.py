"""Comprehensive verification suite covering JoeFi$h Hard Rules (1-7) and Acceptance (1-10)."""
import asyncio
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from adapters.base import Adapter, Frame
from adapters.browser import BrowserAdapter
from aim import Aimer
from budget import Budget
from controls import Controls
import costcal
from detect import Detector, Track
from engine import Engine
from game.golden_toad import GAME
import readverify
from readverify import Verifier
from habits import HabitBook
from learn import Model, features
from ledger import Ledger
from observe import Observer
import onfield
import overlay_import
from policy import TargetPolicy
from profiler import Profiler
import profiles
import returns
from tremor import Tremor
import values as values_mod


def _make_playfield(W=1366, H=625):
    img = np.zeros((H, W, 3), dtype=np.uint8)
    img[:, :] = (40, 25, 10)  # deep ocean dark BGR
    return img


def _draw_fish_with_value(img, x, y, w=64, h=42, numeral="150"):
    # Gold fish body
    cv2.ellipse(img, (x + w // 2, y + h // 2), (w // 2, h // 2), 0, 0, 360, (30, 200, 240), -1)
    # Small gold numeral above sprite
    if numeral:
        cv2.putText(
            img,
            str(numeral),
            (x + 8, max(20, y - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (40, 225, 255),
            2,
            cv2.LINE_AA,
        )


def _draw_hud_text(img, rect, text):
    x, y, w, h = rect
    cv2.rectangle(img, (x, y), (x + w, y + h), (20, 20, 20), -1)
    cv2.putText(
        img,
        str(text),
        (x + 6, y + h - 7),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        (255, 255, 255),
        2,
        cv2.LINE_AA,
    )


# ---------------------------------------------------------------------------
# Hard Rule 1: Pixels & synthetic input only. Never read the DOM.
# ---------------------------------------------------------------------------
def test_browser_adapter_no_dom_reads():
    src = (ROOT / "src" / "adapters" / "browser.py").read_text(encoding="utf-8")
    assert "query_selector" not in src
    assert "page.evaluate" not in src
    ba = BrowserAdapter()
    ba.vw, ba.vh = 1366, 768
    assert ba._resolve([0, 115, 1366, 625]) == [0, 115, 1366, 625]
    assert ba._resolve(None) == [0, 0, 1366, 768]


# ---------------------------------------------------------------------------
# Hard Rule 2: Region-relative logical pixels translated by adapter
# ---------------------------------------------------------------------------
def test_browser_adapter_region_translation():
    sent = []

    class FakeCDP:
        async def send(self, method, params):
            sent.append((method, params))

    ba = BrowserAdapter()
    ba.rect = [0, 115, 1366, 625]
    ba.cdp = FakeCDP()

    asyncio.run(ba.press(168, 575))
    asyncio.run(ba.release(168, 575))
    assert sent[0][0] == "Input.dispatchMouseEvent"
    assert sent[0][1]["x"] == 168
    assert sent[0][1]["y"] == 690  # 575 + 115
    assert sent[1][1]["type"] == "mouseReleased"


# ---------------------------------------------------------------------------
# Hard Rule 3 & 4: Field-read values beat table values beat tier guesses + provenance
# ---------------------------------------------------------------------------
def test_value_hierarchy_and_provenance():
    prof = profiles.load(ROOT / "profiles" / "golden_toad.yaml")
    vals = {
        k: (float(v["value"]), int(v["shots_est"]), v.get("provenance", "exact"))
        for k, v in prof["values"].items()
    }
    model = Model(str(ROOT / "tests" / "_tmp_model_unused"))
    obs = Observer(tuple(prof["cannon_anchor"]), 1366, 625, prof["foreign_cannons"])
    book = HabitBook(str(ROOT / "tests" / "_tmp_habits_unused.json"))
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    aim = Aimer(cfg, vals, model, obs, lambda: 1.0, tuple(prof["cannon_anchor"]), 1366, 625, book)

    # 1. Field-read value beats table value
    t_field = Track(1, "small_fish", (400, 200, 460, 240), field_value=150, field_provenance="measured")
    v, prov = aim.value_with_provenance(t_field)
    assert v == 150.0 and prov == "measured"

    # 2. Table value beats tier guess
    t_table = Track(2, "golden_koi", (400, 200, 460, 240))
    v, prov = aim.value_with_provenance(t_table)
    assert v == 80.0 and prov == "exact"

    # 3. Unknown class falls back to inferred tier guess
    t_guess = Track(3, "unknown_species", (400, 200, 460, 240))
    v, prov = aim.value_with_provenance(t_guess)
    assert prov == "inferred"

    # 4. Printed numeral attached from actual pixels via OCR
    frame = _make_playfield()
    _draw_fish_with_value(frame, 500, 260, numeral="150")
    t_ocr = Track(4, "small_fish", (500, 260, 564, 302))
    onfield.attach(frame, [t_ocr], radius=60)
    assert t_ocr.field_value == 150
    assert t_ocr.field_provenance == "measured"


# ---------------------------------------------------------------------------
# Hard Rule 5: Read validation gates (Verifier dual decoder, anchor, jump, delta)
# ---------------------------------------------------------------------------
def test_ocr_validation_gates():
    assert readverify.parse(["1", "2", "5"]) == 125.0
    assert readverify.parse(["2", "K"]) == 2000.0
    assert np.isnan(readverify.parse([]))
    assert np.isnan(readverify.parse(["X"]))

    if str(ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(ROOT / "tools"))
    import make_digits

    rect = [150, 555, 110, 30]
    v = Verifier([1.0, 2.0], digits_dir=ROOT / "digits")

    def _frame_digits(num_str):
        img = _make_playfield()
        img[555:585, 150:260] = (18, 18, 18)
        for idx, ch in enumerate(num_str):
            img[558:582, 156 + idx * 19 : 156 + idx * 19 + 14] = make_digits.render_glyph(ch)
        return img

    # Anchor confirmation succeeds; repeated identical read refuses "unconfirmed 0.00"
    r0 = v.read(_frame_digits("500"), rect, 500.0, None, 1.0)
    assert r0.confirmed is True and r0.value == 500.0 and r0.reason == "anchor"
    r_same = v.read(_frame_digits("500"), rect, 500.0, 500.0, 1.0)
    assert r_same.confirmed is False and r_same.reason == "unconfirmed 0.00"

    # Implausible jump refused (>25x); large-but-plausible win confirms as payout; exact stake delta confirmed; blank crop refused
    r_jump = v.read(_frame_digits("99999"), rect, 500.0, 500.0, 1.0)
    assert r_jump.confirmed is False and r_jump.reason == "jump"
    r_win = v.read(_frame_digits("999"), rect, 500.0, 500.0, 1.0)
    assert r_win.confirmed is True and r_win.reason == "payout"
    r_delta = v.read(_frame_digits("499"), rect, 500.0, 500.0, 1.0)
    assert r_delta.confirmed is True and r_delta.value == 499.0 and r_delta.reason == "delta"
    r_blank = v.read(_make_playfield(), rect, 500.0, 500.0, 1.0)
    assert r_blank.confirmed is False and r_blank.reason.strip()


# ---------------------------------------------------------------------------
# Hard Rule 6 & Acceptance 8: F8 panic releases mouse BEFORE anything else stops
# ---------------------------------------------------------------------------
def test_f8_panic_releases_mouse_before_stopping(tmp_path):
    events = []

    class RecordingAdapter(Adapter):
        name = "fake"

        async def open(self, spec):
            self._img = _make_playfield()
            self._t = 0.0
            self.frames = 0

        async def frame(self, after=0.0, timeout=0.25):
            self.frames += 1
            await asyncio.sleep(0.01 if self.frames == 1 else 0.25)
            self._t = time.monotonic()
            return Frame(self._img.copy(), self._t)

        async def move(self, x, y, held=False):
            events.append(("move", x, y, held))

        async def press(self, x, y):
            events.append(("press", x, y))

        async def release(self, x, y):
            events.append(("release", x, y))

        async def tap(self, key):
            events.append(("tap", key))

        async def close(self):
            events.append(("close",))

        def bounds(self):
            return (0, 115, 1366, 625)

    # Copy config & golden_toad profile to tmp_path so test doesn't mutate repo files
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "golden_toad.yaml").write_text(
        (ROOT / "profiles" / "golden_toad.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "config.yaml").write_text(
        (ROOT / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )

    rec = RecordingAdapter()
    eng = Engine(base_dir=tmp_path, adapter_factory=lambda _: rec)
    eng.start(dry_run=False, adapter="browser", spec={"url": "https://dragonfury.club"}, slug="golden_toad")

    deadline = time.time() + 5.0
    while (eng._ctl is None or eng.status["state"] != "running" or rec.frames < 1) and time.time() < deadline:
        time.sleep(0.02)
    assert eng._ctl is not None
    time.sleep(0.05)

    # Simulate an in-flight bounded shot (button held inside aim_and_shot)
    press_fut = asyncio.run_coroutine_threadsafe(
        eng._ctl.aim_and_shot(100, 100, hold_s=30.0), eng.loop
    )
    deadline2 = time.time() + 2.0
    while not eng._ctl.firing and time.time() < deadline2:
        time.sleep(0.02)
    assert eng._ctl.firing is True

    # Trigger F8 panic
    eng.panic()
    if eng.thread is not None:
        eng.thread.join(timeout=5)

    assert not eng.running()
    rel_idx = next(i for i, e in enumerate(events) if e[0] == "release")
    close_idx = next(i for i, e in enumerate(events) if e[0] == "close")
    assert rel_idx < close_idx


# ---------------------------------------------------------------------------
# Hard Rule 7 & Acceptance 7: 3 foreign seats counted + 80-shot Wilson gate
# ---------------------------------------------------------------------------
def test_foreign_seats_counting_and_wilson_gate():
    prof = profiles.load(ROOT / "profiles" / "golden_toad.yaml")
    W, H = prof["rect"][2], prof["rect"][3]
    obs = Observer(tuple(prof["cannon_anchor"]), W, H, foreign_cannons=prof["foreign_cannons"])
    assert obs.others() == 0

    base = _make_playfield(W, H)
    obs.update(base, [], 1.0)

    # All three foreign corner seats fire a bright bullet near their respective cannons
    fired = base.copy()
    for pt in prof["foreign_cannons"].values():
        cv2.circle(fired, (int(pt[0]), int(pt[1]) + (10 if pt[1] < 100 else -10)), 4, (255, 255, 255), -1)
    events = obs.update(fired, [], 1.1)
    assert len(events) >= 3
    assert obs.others() == 3

    # Profiler 80-shot + Wilson lower bound gate
    p = Profiler(W, H)
    t = Track(1, "golden_koi", (500, 300, 580, 360))
    for i in range(79):
        p.on_shot(1, 1.0 + i * 0.2, t, -0.4, wager=2.0)
        if i % 2 == 0:
            p.on_kill(1)
    assert p.reputation(1) == 0.0
    assert p.habits(1) is None

    # 80th shot crosses gate
    p.on_shot(1, 1.0 + 79 * 0.2, t, -0.4, wager=2.0)
    assert p.reputation(1) > 0.35
    h = p.habits(1)
    assert h is not None and h["cadence_hz"] > 0


# ---------------------------------------------------------------------------
# Acceptance 3: Dry run fires virtually at printed-value fish & reports nonzero spm
# ---------------------------------------------------------------------------
def test_dry_run_fires_at_printed_fish_nonzero_spm(tmp_path):
    presses = []
    if str(ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(ROOT / "tools"))
    import make_digits

    class FishMovieAdapter(Adapter):
        name = "fake"

        async def open(self, spec):
            self.step = 0

        async def frame(self, after=0.0, timeout=0.25):
            await asyncio.sleep(0.02)
            self.step += 1
            img = _make_playfield()
            # Render 7-segment HUD balance: anchor 500 (< goal.target 1000) first, then -1 stake steps
            img[555:585, 150:260] = (18, 18, 18)
            bal_val = 500 if self.step <= 2 else max(100, 499 - eng.status["shots"])
            for idx, ch in enumerate(f"{bal_val:03d}"):
                img[558:582, 156 + idx * 19 : 156 + idx * 19 + 14] = make_digits.render_glyph(ch)
            # Move fish smoothly across middle of tank so MOG2 detects it
            x = 250 + (self.step * 18) % 700
            _draw_fish_with_value(img, x, 260, w=80, h=55, numeral="40")
            cv2.rectangle(img, (x, 310), (x + 76, 314), (0, 220, 40), -1)
            if self.step % 2 == 0:
                cv2.circle(img, (x + 40, 285), 4, (255, 255, 255), -1)
                for fx, fy in ((148, 25), (680, 25), (1188, 25), (1178, 565)):
                    cv2.circle(img, (fx, fy), 4, (255, 255, 255), -1)
            return Frame(img, time.monotonic())

        async def move(self, x, y, held=False):
            pass

        async def press(self, x, y):
            presses.append((x, y))

        async def release(self, x, y):
            pass

        async def tap(self, key):
            pass

        async def close(self):
            pass

        def bounds(self):
            return (0, 115, 1366, 625)

    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "golden_toad.yaml").write_text(
        (ROOT / "profiles" / "golden_toad.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    cfg["start_balance"] = 200
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

    eng = Engine(base_dir=tmp_path, adapter_factory=lambda _: FishMovieAdapter())
    eng.start(
        dry_run=True,
        adapter="browser",
        spec={"url": "https://dragonfury.club"},
        slug="golden_toad",
        anchor=500.0,
    )
    deadline = time.time() + 6.0
    while eng.status["shots"] < 3 and time.time() < deadline:
        time.sleep(0.05)
    eng.stop()
    if eng.thread is not None:
        eng.thread.join(timeout=5)

    assert eng.status["shots"] >= 3
    assert eng.status["spm"] > 0
    assert presses == []  # Dry run must never send real mouse press


# ---------------------------------------------------------------------------
# Acceptance 5: Measure cost writes cost_per_level for levels 1-3 and budget uses it
# ---------------------------------------------------------------------------
def test_measure_cost_and_budget_usage():
    class BalanceAdapter(Adapter):
        name = "fake"

        def __init__(self):
            self.bal = 100.0
            self.level = 1
            self.true_costs = {1: 0.2, 2: 0.5, 3: 1.0}

        async def frame(self, after=0.0, timeout=0.25):
            await asyncio.sleep(0.005)
            img = _make_playfield()
            _draw_hud_text(img, [150, 555, 110, 30], f"{self.bal:.2f}")
            return Frame(img, time.monotonic())

        async def move(self, x, y, held=False):
            pass

        async def press(self, x, y):
            self.bal = round(self.bal - self.true_costs[self.level], 4)

        async def release(self, x, y):
            pass

        async def tap(self, key):
            if key == "+":
                self.level += 1
            elif key == "-":
                self.level = max(1, self.level - 1)

    prof = profiles.load(ROOT / "profiles" / "golden_toad.yaml")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    adapter = BalanceAdapter()
    ctl = Controls(adapter, cfg, Tremor(0.0, 0.0))

    class DictHud:
        def get(self, k):
            return adapter.bal if k == "balance" else None

    costs = asyncio.run(costcal.measure(adapter, ctl, DictHud(), tuple(prof["cannon_anchor"]), samples=3))
    assert costs == {1: 0.2, 2: 0.5, 3: 1.0}

    prof["cost_per_level"] = costs
    b = Budget(cfg, 20.0, prof)
    b.set_wager(0.2)
    assert b.wager() == 0.2
    b.set_wager(0.5)
    assert b.wager() == 0.5
    b.set_wager(1.0)
    assert b.wager() == 1.0


# ---------------------------------------------------------------------------
# Acceptance 6: Overlay import returns rows, ladder, and warnings on poor capture
# ---------------------------------------------------------------------------
def test_overlay_import_good_and_poor_capture():
    # Poor capture (blank noise) -> warnings populated
    poor = np.zeros((400, 600, 3), dtype=np.uint8)
    res_poor = overlay_import.parse_overlay(poor)
    assert res_poor["rows"] == []
    assert "no rows found" in res_poor["warnings"]
    assert "no ladder found" in res_poor["warnings"]
    assert "ammo implausible" in res_poor["warnings"]

    # Clean synthetic paytable overlay -> parses rows and ladder
    clean = np.full((360, 760, 3), 255, dtype=np.uint8)
    cv2.putText(clean, "Turtle 30x", (30, 70), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    cv2.putText(clean, "Dragon 200x", (30, 140), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    cv2.putText(clean, "Bet   1   2   5   10", (30, 220), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    cv2.putText(clean, "Ammo   500", (30, 290), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    res = overlay_import.parse_overlay(clean)
    names = {r["name"]: r["value"] for r in res["rows"]}
    assert names.get("turtle") == 30
    assert names.get("dragon") == 200
    assert res["ladder"] == [1.0, 2.0, 5.0, 10.0]
    assert res["ammo"] == 500.0


# ---------------------------------------------------------------------------
# Acceptance 9: Reload restores model, habits, and cost data
# ---------------------------------------------------------------------------
def test_reload_restores_model_habits_and_cost(tmp_path):
    mpath = str(tmp_path / "model_gt")
    m1 = Model(mpath)
    x = np.ones(10, np.float32) * 0.5
    m1.update(x, "golden_koi", 1.0, wager=0.5)
    m1.update(x, "golden_koi", 0.0, wager=0.5)
    m1.save()

    m2 = Model(mpath)
    assert m2.n == 2 and m2.hits == 1
    assert np.allclose(m1.w, m2.w)
    assert m2.rate("golden_koi") == m1.rate("golden_koi")

    hpath = str(tmp_path / "habits_gt.json")
    h1 = HabitBook(hpath)
    h1.adopt({"cadence_hz": (6.0, 120.0), "class_mix": ({"golden_koi": 0.7}, 120.0)})
    h1.save()

    h2 = HabitBook(hpath)
    assert h2.get("cadence_hz") == pytest.approx(h1.get("cadence_hz"))
    assert h2.get("class_mix")["golden_koi"] == pytest.approx(h1.get("class_mix")["golden_koi"])

    # Profile cost_per_level reload
    p_path = tmp_path / "golden_toad.yaml"
    prof = profiles.load(ROOT / "profiles" / "golden_toad.yaml")
    prof["cost_per_level"] = {1: 0.1, 2: 0.2, 3: 0.5}
    p_path.write_text(yaml.safe_dump(prof, sort_keys=False), encoding="utf-8")
    reloaded = profiles.load(p_path)
    assert reloaded["cost_per_level"] == {1: 0.1, 2: 0.2, 3: 0.5}


# ---------------------------------------------------------------------------
# Acceptance 10: Ledger writes one summary per attempt and board computes z
# ---------------------------------------------------------------------------
def test_ledger_summary_and_returns_board_z(tmp_path):
    rpath = tmp_path / "returns.jsonl"
    vals = {"golden_koi": (80.0, 10), "small_fish": (2.0, 1)}
    model = Model(str(tmp_path / "m"))
    obs = Observer((168, 575), 1366, 625)

    for attempt in (1, 2):
        led = Ledger("dragonfury.club", 0.95, vals, attempt, path=str(rpath))
        for i in range(2000):
            t = Track(i, "small_fish", (400, 200, 440, 240))
            x = features(t, 1366, 625, (168, 575), 0.0, 1.0, 0.5, float(i))
            led.shot(t, 1.0, x)
            if i % 4 == 0:
                obs.bullets.append((420.0, 220.0, 0.0, 0.0, obs.our_id, float(i)))
            led.resolve(set(), (1366, 625), model, obs, float(i))
        led.dump()

    lines = [l for l in rpath.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) == 2

    b = returns.board(str(rpath))
    assert len(b) == 1
    row = b[0]
    assert row["sig"] == "dragonfury.club"
    assert row["attempts"] == 2
    assert row["shots"] == 4000
    assert row["z"] != 0.0
    assert row["verdict"] in ("drop", "hot", "as modelled")


# ---------------------------------------------------------------------------
# Acceptance 1, 2, 4: Panel serves UI, config, and Golden Toad profile pre-populated
# ---------------------------------------------------------------------------
def test_panel_endpoints_and_calibrate_profile():
    from fastapi.testclient import TestClient
    import panel

    client = TestClient(panel.app)
    assert client.get("/").status_code == 200
    cfg = client.get("/api/config").json()
    assert cfg["url"] == "https://dragonfury.club"
    assert cfg["viewport"] == [1366, 768]

    prof = client.get("/api/profile/golden_toad").json()
    assert prof["rect"] == [0, 115, 1366, 625]
    assert prof["cannon_anchor"] == [168, 575]
    assert prof["hud_fields"]["balance"] == [150, 555, 110, 30]
    assert prof["hud_fields"]["wager"] == [330, 555, 55, 32]

    assert client.get("/api/status").status_code == 200
    assert client.get("/api/learn").status_code == 200
    assert client.get("/api/habits").status_code == 200
    assert client.get("/api/returns").status_code == 200


# ---------------------------------------------------------------------------
# Installer & PyInstaller spec compliance (ANTIGRAVITY_RULES.md §4)
# ---------------------------------------------------------------------------
def test_installer_spec_and_frozen_seeding(tmp_path):
    import ast
    import paths as paths_mod

    spec_file = ROOT / "installer" / "joefish_agent.spec"
    assert spec_file.is_file()
    source = spec_file.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(spec_file))

    exe_calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "EXE"
    ]
    collect_calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "COLLECT"
    ]
    assert len(exe_calls) == 1
    assert len(collect_calls) == 0
    assert "onefile" not in {kw.arg for kw in exe_calls[0].keywords}
    assert "a.binaries" in source and "a.datas" in source

    # Verify Inno Setup script and Windows/Unix installers exist
    iss_file = ROOT / "installer" / "JoeFish_Setup.iss"
    assert (ROOT / "Install_JoeFish.bat").is_file()
    assert (ROOT / "install.sh").is_file()
    assert (ROOT / "installer" / "install_windows.ps1").is_file()
    assert iss_file.is_file()
    assert (ROOT / "installer" / "post_install.ps1").is_file()
    iss_src = iss_file.read_text(encoding="utf-8")
    assert "tables" in iss_src and "digits" in iss_src

    # Verify frozen data_dir seeding copies default config, profiles, tables, and digits without clobbering edits
    dst = tmp_path / "user_data"
    paths_mod._seed_data_dir(ROOT, dst)
    assert (dst / "config.yaml").is_file()
    assert (dst / "profiles" / "golden_toad.yaml").is_file()
    assert (dst / "tables" / "golden_toad.yaml").is_file()
    assert (dst / "digits" / "0.png").is_file()

    # Modify seeded config and ensure re-seeding preserves user changes
    (dst / "config.yaml").write_text("fps: 60\n", encoding="utf-8")
    paths_mod._seed_data_dir(ROOT, dst)
    assert (dst / "config.yaml").read_text(encoding="utf-8") == "fps: 60\n"

    # Verify post_install.ps1 uses bundled JoeFish-Agent.exe --install-browsers
    post_ps1 = (ROOT / "installer" / "post_install.ps1").read_text(encoding="utf-8")
    assert "JoeFish-Agent.exe" in post_ps1 and "--install-browsers" in post_ps1


def test_frozen_playwright_browsers_path_and_fallback(tmp_path, monkeypatch):
    import os
    import adapters.browser as browser_mod
    import paths as paths_mod

    # Simulate frozen PyInstaller runtime with empty _MEIPASS
    meipass = tmp_path / "_MEI_fake"
    meipass.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)

    # 1. Unset PLAYWRIGHT_BROWSERS_PATH -> resolves to persistent ms-playwright dir (not "0" / _MEI)
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    resolved = paths_mod.configure_playwright_browsers()
    assert resolved == str(paths_mod.default_playwright_browsers_dir())
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == resolved
    assert "_MEI_fake" not in resolved

    # 2. PLAYWRIGHT_BROWSERS_PATH="0" with no bundled .local-browsers -> overridden to persistent dir
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "0")
    assert paths_mod.configure_playwright_browsers() == resolved
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == resolved

    # 3. Explicit custom PLAYWRIGHT_BROWSERS_PATH -> respected
    custom = str(tmp_path / "custom-browsers")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", custom)
    assert paths_mod.configure_playwright_browsers() == custom

    # 4. BrowserAdapter._launch_context auto-installs missing Chromium, then launches
    fake_chrome = tmp_path / "chrome.exe"
    install_calls = []

    class FakeChromium:
        def __init__(self, exe_path):
            self.executable_path = str(exe_path)
            self.launched = []

        async def launch_persistent_context(self, profile_dir, **kwargs):
            self.launched.append((profile_dir, kwargs))
            return {"profile_dir": profile_dir, "kwargs": kwargs}

    class FakePW:
        def __init__(self, exe_path):
            self.chromium = FakeChromium(exe_path)
            self.stopped = False

        async def stop(self):
            self.stopped = True

    class FakeAsyncPW:
        async def start(self):
            return FakePW(fake_chrome)

    def fake_install():
        install_calls.append(True)
        fake_chrome.write_bytes(b"fake")
        return True, ""

    monkeypatch.setattr(browser_mod, "install_playwright_chromium", fake_install)
    monkeypatch.setattr(browser_mod, "async_playwright", lambda: FakeAsyncPW())

    ba = BrowserAdapter()
    ba.pw = FakePW(fake_chrome)
    logs = []
    ctx = asyncio.run(
        ba._launch_context(
            str(tmp_path / "prof"),
            {"headless": True, "viewport": {"width": 1366, "height": 768}, "args": []},
            browsers_dir=custom,
            log_fn=logs.append,
        )
    )
    assert len(install_calls) == 1
    assert ctx["profile_dir"] == str(tmp_path / "prof")
    assert "channel" not in ctx["kwargs"]
    assert any("installing browser" in m.lower() for m in logs)

    # 5. If auto-install fails (offline), BrowserAdapter falls back to system chrome/msedge channel
    missing_chrome = tmp_path / "missing_chrome.exe"

    class FallbackChromium:
        def __init__(self):
            self.executable_path = str(missing_chrome)
            self.attempts = []

        async def launch_persistent_context(self, profile_dir, **kwargs):
            ch = kwargs.get("channel")
            self.attempts.append(ch)
            if ch == "msedge":
                return {"channel": "msedge"}
            raise RuntimeError(f"channel {ch} unavailable")

    class FallbackPW:
        def __init__(self):
            self.chromium = FallbackChromium()

        async def stop(self):
            pass

    monkeypatch.setattr(browser_mod, "install_playwright_chromium", lambda: (False, "offline"))
    monkeypatch.setattr(
        browser_mod,
        "async_playwright",
        lambda: type("Starter", (), {"start": staticmethod(lambda: asyncio.sleep(0, result=FallbackPW()))})(),
    )

    ba2 = BrowserAdapter()
    ba2.pw = FallbackPW()
    ctx2 = asyncio.run(
        ba2._launch_context(
            str(tmp_path / "prof2"),
            {"headless": True, "viewport": {"width": 1366, "height": 768}, "args": []},
            browsers_dir=custom,
        )
    )
    assert ctx2 == {"channel": "msedge"}
    assert ba2.pw.chromium.attempts == ["chrome", "msedge"]


def test_browser_adapter_maximized_viewport_and_scaling(tmp_path, monkeypatch):
    """Headed mode launches maximized with no_viewport=True and maps live CSS viewport cleanly."""
    import base64
    from adapters import browser as browser_mod
    from adapters.browser import BrowserAdapter

    fake_chrome = tmp_path / "chrome.exe"
    fake_chrome.write_bytes(b"fake")

    events = []
    launched = []

    class FakeCDP:
        def __init__(self):
            self.sent = []
            self.handlers = {}

        def on(self, name, fn):
            self.handlers[name] = fn

        async def send(self, method, params=None):
            self.sent.append((method, params))
            events.append(method)
            if method == "Browser.getWindowForTarget":
                return {"windowId": 42}
            if method == "Page.getLayoutMetrics":
                return {"cssVisualViewport": {"clientWidth": 1280, "clientHeight": 580}}
            return {}

    class FakePage:
        def __init__(self):
            self.gotos = []

        async def goto(self, url, wait_until=None):
            self.gotos.append((url, wait_until))
            events.append("goto")

        async def screenshot(self, scale=None):
            img = np.full((580, 1280, 3), 90, dtype=np.uint8)
            ok, buf = cv2.imencode(".png", img)
            assert ok
            return buf.tobytes()

    class FakeContext:
        def __init__(self):
            self.page = FakePage()
            self.pages = [self.page]
            self.cdp = FakeCDP()

        async def new_cdp_session(self, page):
            return self.cdp

        async def close(self):
            pass

    class FakeChromium:
        def __init__(self):
            self.executable_path = str(fake_chrome)

        async def launch_persistent_context(self, profile_dir, **kwargs):
            launched.append((profile_dir, kwargs))
            return FakeContext()

    class FakePW:
        def __init__(self):
            self.chromium = FakeChromium()

        async def stop(self):
            pass

    class FakeStarter:
        async def start(self):
            return FakePW()

    monkeypatch.setattr(browser_mod, "async_playwright", lambda: FakeStarter())

    async def _run():
        ba = BrowserAdapter()
        await ba.open(
            {
                "url": "https://dragonfury.club",
                "profile_dir": str(tmp_path / "chrome-prof"),
                "viewport": [1366, 768],
                "rect": [0, 115, 1366, 625],
                "headless": False,
            }
        )
        # Headed mode uses no_viewport + --start-maximized (no fixed viewport clipping)
        assert len(launched) == 1
        kw = launched[0][1]
        assert kw.get("no_viewport") is True
        assert "viewport" not in kw
        assert "--start-maximized" in kw["args"]
        assert "--window-position=0,0" not in kw["args"]

        # CDP maximize runs before page.goto so the login screen initializes maximized
        assert ("Browser.setWindowBounds", {"windowId": 42, "bounds": {"windowState": "maximized"}}) in ba.ctx.cdp.sent
        assert events.index("Browser.setWindowBounds") < events.index("goto")
        assert (ba.css_w, ba.css_h) == (1280.0, 580.0)

        # Screencast frame from 1920x870 (1280x580 @ 1.5x DPI) crops cleanly to 1366x625
        raw_frame = np.zeros((870, 1920, 3), dtype=np.uint8)
        raw_frame[:, :] = (10, 80, 160)
        ok, jpg = cv2.imencode(".jpg", raw_frame)
        assert ok
        await ba._on_frame(
            {
                "data": base64.b64encode(jpg.tobytes()).decode(),
                "metadata": {"deviceWidth": 1280, "deviceHeight": 580},
                "sessionId": 7,
            }
        )
        assert ba.img is not None
        assert ba.img.shape == (625, 1366, 3)
        assert abs(ba.dpr - 1.5) < 1e-6

        # Mouse coordinates map proportionally from logical (1366x768) -> live CSS (1280x580)
        await ba.move(683, 269)  # logical (683, 384) = exact center of 1366x768
        mouse_calls = [p for m, p in ba.ctx.cdp.sent if m == "Input.dispatchMouseEvent"]
        assert len(mouse_calls) == 1
        assert abs(mouse_calls[0]["x"] - 640.0) < 0.01
        assert abs(mouse_calls[0]["y"] - 290.0) < 0.01

        # Screenshot normalizes live 1280x580 capture back to logical 1366x768 for Calibrate UI
        shot_bytes = await ba.screenshot()
        shot_arr = cv2.imdecode(np.frombuffer(shot_bytes, np.uint8), cv2.IMREAD_COLOR)
        assert shot_arr is not None
        assert shot_arr.shape == (768, 1366, 3)

        # Headless mode still uses explicit fixed viewport
        ba_hl = BrowserAdapter()
        await ba_hl.open(
            {
                "url": "https://dragonfury.club",
                "profile_dir": str(tmp_path / "chrome-hl"),
                "viewport": [1366, 768],
                "headless": True,
            }
        )
        kw_hl = launched[1][1]
        assert kw_hl["viewport"] == {"width": 1366, "height": 768}
        assert "no_viewport" not in kw_hl
        assert "--start-maximized" not in kw_hl["args"]

    asyncio.run(_run())
