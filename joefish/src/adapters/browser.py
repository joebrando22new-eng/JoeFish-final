"""Browser adapter using CDP screencast frames and synthetic CDP input only (zero DOM reads)."""
import asyncio
import base64
import json
import os
import urllib.request
from pathlib import Path
import sys
import cv2
import numpy as np
from playwright.async_api import async_playwright

from .base import Adapter, Frame
from controls import KEYS
from paths import configure_playwright_browsers, install_playwright_chromium


class BrowserAdapter(Adapter):
    name = "browser"
    vw = 0
    vh = 0
    css_w = 0.0
    css_h = 0.0

    async def open(self, spec):
        vp = spec.get("viewport") or [1366, 768]
        self.vw, self.vh = int(vp[0]), int(vp[1])
        self.css_w, self.css_h = float(self.vw), float(self.vh)
        headless = bool(spec.get("headless", False))
        fixed_viewport = bool(spec.get("fixed_viewport", False))
        args = [
            "--disable-blink-features=AutomationControlled",
        ]
        if not headless and not fixed_viewport:
            args.append("--start-maximized")
        else:
            args.append("--window-position=0,0")
        if sys.platform == "win32":
            args.extend(["--use-gl=angle", "--use-angle=d3d11"])

        browsers_dir = configure_playwright_browsers()
        profile_dir = spec.get("profile_dir", "./chrome-profile")
        launch_kwargs = {
            "headless": headless,
            "args": args,
        }
        if headless or fixed_viewport:
            launch_kwargs["viewport"] = {"width": self.vw, "height": self.vh}
        else:
            launch_kwargs["no_viewport"] = True
        if spec.get("executable_path"):
            launch_kwargs["executable_path"] = spec["executable_path"]
        if spec.get("channel"):
            launch_kwargs["channel"] = spec["channel"]

        self.pw = await async_playwright().start()
        self._external = False
        self.browser = None
        self.ctx = None
        self.page = None

        cdp_url = (spec.get("cdp_url") or "").strip()
        auto_hook = bool(spec.get("auto_hook", True))
        hooked = False
        if cdp_url or auto_hook:
            hooked = await self._try_hook(cdp_url, spec, log_fn=spec.get("on_log"))

        if not hooked:
            self.ctx = await self._launch_context(
                profile_dir,
                launch_kwargs,
                browsers_dir=browsers_dir,
                log_fn=spec.get("on_log"),
            )
            self.page = self.ctx.pages[0] if self.ctx.pages else await self.ctx.new_page()
            self._external = False
            self.dpr = 1.0
            self.cdp = await self.ctx.new_cdp_session(self.page)
            if not headless and not fixed_viewport:
                await self._maximize_window()
            await self.page.goto(spec["url"], wait_until="domcontentloaded")

        await self._sync_viewport_metrics()
        # When hooked to an existing Chrome window, the live viewport may differ
        # from the configured viewport. Adapt the coordinate space so profile
        # rect/clicks map to the actual page.
        if self._external and self.css_w > 0 and self.css_h > 0:
            if abs(self.css_w - self.vw) > 2 or abs(self.css_h - self.vh) > 2:
                old_vw, old_vh = float(self.vw), float(self.vh)
                new_vw, new_vh = float(self.css_w), float(self.css_h)
                rect = self._resolve(spec.get("rect"))
                sx = new_vw / old_vw if old_vw > 0 else 1.0
                sy = new_vh / old_vh if old_vh > 0 else 1.0
                rect = [int(round(rect[0] * sx)), int(round(rect[1] * sy)),
                        int(round(rect[2] * sx)), int(round(rect[3] * sy))]
                spec["_resolved_rect"] = rect
                self.vw, self.vh = int(new_vw), int(new_vh)
                print(f"hooked viewport {old_vw:.0f}x{old_vh:.0f} -> {new_vw:.0f}x{new_vh:.0f}; scaled rect to {rect}", flush=True)
        self.rect = self._resolve(spec.get("_resolved_rect") or spec.get("rect"))
        self.img, self.ts = None, 0.0
        self._cast_restart = 0.0
        self.cdp.on("Page.screencastFrame", self._on_frame)
        await self._start_screencast()

    async def _try_hook(self, cdp_url, spec, log_fn=None):
        """Attach to an already-running Chrome over CDP. Returns True on success."""
        candidates = [cdp_url] if cdp_url else []
        if not cdp_url:
            for port in (9222, 9223, 9333):
                candidates.append(f"http://127.0.0.1:{port}")
        for url in candidates:
            if not url:
                continue
            try:
                if not await asyncio.to_thread(self._cdp_alive, url):
                    continue
                browser = await self.pw.chromium.connect_over_cdp(url, timeout=5000)
                page = self._pick_page(browser, spec.get("url") or "")
                if page is None:
                    try:
                        await browser.close()
                    except Exception:
                        pass
                    continue
                self.browser = browser
                self.ctx = page.context
                self.page = page
                self._external = True
                self.dpr = 1.0
                self.cdp = await self.ctx.new_cdp_session(self.page)
                try:
                    await self.page.bring_to_front()
                except Exception:
                    pass
                # If the hooked page is not already on the target URL, navigate it.
                target = (spec.get("url") or "").strip()
                if target:
                    cur = ""
                    try:
                        cur = self.page.url or ""
                    except Exception:
                        cur = ""
                    if target not in cur:
                        try:
                            await self.page.goto(target, wait_until="domcontentloaded")
                        except Exception:
                            pass
                msg = f"hooked existing Chrome via CDP {url} -> {getattr(self.page, 'url', '')}"
                print(msg, flush=True)
                if callable(log_fn):
                    log_fn(msg)
                return True
            except Exception as exc:
                if callable(log_fn):
                    log_fn(f"CDP hook failed for {url}: {exc}")
                continue
        return False

    @staticmethod
    def _cdp_alive(url):
        try:
            req = urllib.request.Request(url.rstrip("/") + "/json/version", method="GET")
            with urllib.request.urlopen(req, timeout=1.0) as r:
                data = json.loads(r.read().decode("utf-8", errors="ignore") or "{}")
            return isinstance(data, dict) and bool(data.get("webSocketDebuggerUrl") or data.get("Browser"))
        except Exception:
            return False

    @staticmethod
    def _pick_page(browser, target_url):
        pages = []
        for ctx in getattr(browser, "contexts", []) or []:
            pages.extend(getattr(ctx, "pages", []) or [])
        if not pages:
            return None
        target = (target_url or "").lower()
        # Prefer exact/substring URL match.
        for p in pages:
            try:
                u = (p.url or "").lower()
            except Exception:
                u = ""
            if target and (target in u or u in target or (target.split("//")[-1].split("/")[0] and target.split("//")[-1].split("/")[0] in u)):
                return p
        # Prefer a non-blank page.
        for p in pages:
            try:
                u = (p.url or "").lower()
            except Exception:
                u = ""
            if u and u not in ("about:blank", "chrome://newtab/", "chrome://new-tab-page/"):
                return p
        return pages[0]

    async def _start_screencast(self):
        try:
            await self.cdp.send(
                "Page.startScreencast",
                {"format": "jpeg", "quality": 85, "everyNthFrame": 1},
            )
        except Exception:
            pass

    async def _maximize_window(self):
        """Best-effort CDP maximize so saved profile bounds never clip the page."""
        try:
            win = await self.cdp.send("Browser.getWindowForTarget")
            wid = (win or {}).get("windowId")
            if wid is not None:
                await self.cdp.send(
                    "Browser.setWindowBounds",
                    {"windowId": wid, "bounds": {"windowState": "maximized"}},
                )
        except Exception:
            pass

    async def _sync_viewport_metrics(self):
        """Read live CSS viewport dimensions via CDP (zero DOM reads)."""
        try:
            metrics = await self.cdp.send("Page.getLayoutMetrics")
            vp = (
                (metrics or {}).get("cssVisualViewport")
                or (metrics or {}).get("cssLayoutViewport")
                or (metrics or {}).get("layoutViewport")
                or {}
            )
            cw = float(vp.get("clientWidth") or 0)
            ch = float(vp.get("clientHeight") or 0)
            if cw > 0 and ch > 0:
                self.css_w, self.css_h = cw, ch
        except Exception:
            pass

    async def _launch_context(self, profile_dir, launch_kwargs, browsers_dir="", log_fn=None):
        """Launch persistent Chromium context, auto-installing Chromium or falling back to Chrome/Edge."""
        if "executable_path" in launch_kwargs or "channel" in launch_kwargs:
            return await self.pw.chromium.launch_persistent_context(profile_dir, **launch_kwargs)

        exe = self.pw.chromium.executable_path
        if exe and Path(exe).is_file():
            return await self.pw.chromium.launch_persistent_context(profile_dir, **launch_kwargs)

        msg = f"Playwright Chromium not found in {browsers_dir}; installing browser (first run)..."
        print(msg, flush=True)
        if callable(log_fn):
            log_fn(msg)

        await self.pw.stop()
        ok, install_msg = await asyncio.to_thread(install_playwright_chromium)
        self.pw = await async_playwright().start()

        exe = self.pw.chromium.executable_path
        if ok and exe and Path(exe).is_file():
            return await self.pw.chromium.launch_persistent_context(profile_dir, **launch_kwargs)

        last_err = None
        for channel in ("chrome", "msedge"):
            try:
                if callable(log_fn):
                    log_fn(f"Falling back to system browser channel: {channel}")
                return await self.pw.chromium.launch_persistent_context(
                    profile_dir, **launch_kwargs, channel=channel
                )
            except Exception as exc:
                last_err = exc

        await self.pw.stop()
        cache_dir = browsers_dir or os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
        detail = install_msg or (str(last_err) if last_err else "Chromium executable missing")
        raise RuntimeError(
            f"Chromium browser not found in {cache_dir} and auto-install failed. "
            f"Run 'JoeFish-Agent.exe --install-browsers' (or 'playwright install chromium') "
            f"with internet access, or install Google Chrome / Microsoft Edge. Details: {detail}"
        )

    def _resolve(self, fixed):
        """Resolve playfield region purely from profile geometry or viewport; never reads the DOM."""
        if fixed and len(fixed) == 4:
            return [int(v) for v in fixed]
        return [0, 0, self.vw, self.vh]

    async def _on_frame(self, ev):
        try:
            raw = cv2.imdecode(
                np.frombuffer(base64.b64decode(ev["data"]), np.uint8),
                cv2.IMREAD_COLOR,
            )
            if raw is not None and raw.size:
                raw_h, raw_w = raw.shape[:2]
                meta = ev.get("metadata") or {}
                mw = float(meta.get("deviceWidth") or 0)
                mh = float(meta.get("deviceHeight") or 0)
                if mw > 0 and mh > 0:
                    self.css_w, self.css_h = mw, mh
                css_w = float(getattr(self, "css_w", self.vw) or self.vw)
                if css_w > 0:
                    self.dpr = raw_w / css_w
                elif self.vw > 0:
                    self.dpr = raw_w / float(self.vw)
                sx = (raw_w / float(self.vw)) if self.vw > 0 else self.dpr
                sy = (raw_h / float(self.vh)) if self.vh > 0 else sx
                x = int(round(self.rect[0] * sx))
                y = int(round(self.rect[1] * sy))
                w = max(1, int(round(self.rect[2] * sx)))
                h = max(1, int(round(self.rect[3] * sy)))
                x = max(0, min(x, raw_w - 1))
                y = max(0, min(y, raw_h - 1))
                crop = raw[y : y + h, x : x + w]
                if crop.size:
                    self.img = cv2.resize(
                        crop, (self.rect[2], self.rect[3]), interpolation=cv2.INTER_AREA
                    )
                    self.ts = asyncio.get_running_loop().time()
        except Exception:
            pass
        finally:
            try:
                await self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
            except Exception:
                pass

    async def frame(self, after=0.0, timeout=0.25):
        end = asyncio.get_running_loop().time() + timeout
        while self.ts <= after and asyncio.get_running_loop().time() < end:
            await asyncio.sleep(0.004)
        # The screencast stream can die silently (navigation/reload, or a
        # stalled session that errors "already active" on restart): if no
        # frame has arrived for over a second, grab a fresh screenshot and
        # serve that instead of a stale image forever.
        now = asyncio.get_running_loop().time()
        if now - self.ts > 1.0 and now - getattr(self, "_cast_restart", 0.0) > 1.0:
            self._cast_restart = now
            await self._start_screencast()
            try:
                raw = await self.page.screenshot(scale="css")
                arr = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                if arr is not None and arr.size:
                    raw_h, raw_w = arr.shape[:2]
                    sx = (raw_w / float(self.vw)) if self.vw > 0 else 1.0
                    sy = (raw_h / float(self.vh)) if self.vh > 0 else sx
                    x = max(0, min(int(round(self.rect[0] * sx)), raw_w - 1))
                    y = max(0, min(int(round(self.rect[1] * sy)), raw_h - 1))
                    w = max(1, int(round(self.rect[2] * sx)))
                    h = max(1, int(round(self.rect[3] * sy)))
                    crop = arr[y : y + h, x : x + w]
                    if crop.size:
                        self.img = cv2.resize(
                            crop, (self.rect[2], self.rect[3]), interpolation=cv2.INTER_AREA
                        )
                        self.ts = asyncio.get_running_loop().time()
                        if self.vw > 0:
                            self.dpr = raw_w / float(self.vw)
            except Exception:
                pass
        return Frame(self.img, self.ts, self.dpr)

    async def _mouse(self, kind, x, y, held=False):
        ox, oy = self.rect[0], self.rect[1]
        lx = float(x) + float(ox)
        ly = float(y) + float(oy)
        css_w = float(getattr(self, "css_w", self.vw) or self.vw)
        css_h = float(getattr(self, "css_h", self.vh) or self.vh)
        mx = (lx * css_w / float(self.vw)) if self.vw > 0 else lx
        my = (ly * css_h / float(self.vh)) if self.vh > 0 else ly
        await self.cdp.send(
            "Input.dispatchMouseEvent",
            {
                "type": kind,
                "x": mx,
                "y": my,
                "button": "left",
                "buttons": 1 if (held or kind != "mouseMoved") else 0,
                "clickCount": 1,
            },
        )

    async def move(self, x, y, held=False):
        await self._mouse("mouseMoved", x, y, held)

    async def press(self, x, y):
        await self._mouse("mousePressed", x, y)

    async def release(self, x, y):
        await self._mouse("mouseReleased", x, y)

    async def tap(self, key):
        d = KEYS.get(key, {"key": key, "code": key, "windowsVirtualKeyCode": 0})
        for t in ("keyDown", "keyUp"):
            await self.cdp.send("Input.dispatchKeyEvent", {"type": t, **d})
            await asyncio.sleep(0.03)

    def bounds(self):
        return tuple(self.rect)

    async def screenshot(self):
        raw_png = await self.page.screenshot(scale="css")
        vw = int(getattr(self, "vw", 0) or 0)
        vh = int(getattr(self, "vh", 0) or 0)
        if not raw_png or vw <= 0 or vh <= 0:
            return raw_png
        arr = cv2.imdecode(np.frombuffer(raw_png, np.uint8), cv2.IMREAD_COLOR)
        if arr is None or not arr.size:
            return raw_png
        if arr.shape[1] == vw and arr.shape[0] == vh:
            return raw_png
        resized = cv2.resize(arr, (vw, vh), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".png", resized)
        return buf.tobytes() if ok else raw_png

    async def click(self, x, y):
        await self.move(x, y)
        await self.press(x, y)
        await asyncio.sleep(0.04)
        await self.release(x, y)

    async def close(self):
        if getattr(self, "_external", False):
            # Hooked to the user's real Chrome: stop our screencast, detach.
            for fn in (
                lambda: self.cdp.send("Page.stopScreencast"),
            ):
                try:
                    await fn()
                except Exception:
                    pass
            try:
                if getattr(self, "browser", None) is not None:
                    await self.browser.close()  # disconnects CDP, does not kill Chrome
            except Exception:
                pass
            try:
                if getattr(self, "pw", None) is not None:
                    await self.pw.stop()
            except Exception:
                pass
            return
        for fn in (
            lambda: self.cdp.send("Page.stopScreencast"),
            self.ctx.close,
            self.pw.stop,
        ):
            try:
                await fn()
            except Exception:
                pass
