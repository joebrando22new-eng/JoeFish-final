"""Desktop window adapter using PrintWindow/mss capture and Win32/pynput synthetic input."""
import asyncio
import ctypes
import sys
import cv2
import numpy as np

from .base import Adapter, Frame

PW = 3


class WindowAdapter(Adapter):
    name = "window"
    # A frame darker than this on average is a failed grab, not a dark game.
    _BLACK_MEAN = 3.0

    async def open(self, spec):
        # Per-monitor DPI awareness, so PrintWindow addresses physical pixels
        # instead of being shrunk by the compositor on a scaled display.
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        self.title = spec["window_title"]
        # capture block (preferred) or legacy rect
        self._load_capture(spec)
        legacy_rect = spec.get("rect")
        if self._capture_rect is None and legacy_rect:
            self.rect = list(legacy_rect)
        else:
            self.rect = None
        self.hwnd = spec.get("hwnd") or self._find(self.title)
        if not self.hwnd and sys.platform != "win32":
            raise RuntimeError(f"window not found: {self.title}")
        self.img, self.ts, self._stop = None, 0.0, False
        self._task = asyncio.create_task(self._pump(spec.get("fps", 30)))

    @staticmethod
    def list_windows():
        out = []
        if sys.platform == "win32":
            import win32gui

            def cb(h, _):
                if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h):
                    out.append({"hwnd": h, "title": win32gui.GetWindowText(h)})

            win32gui.EnumWindows(cb, None)
        else:
            try:
                import pygetwindow as gw

                out = [
                    {"hwnd": None, "title": w.title}
                    for w in gw.getAllWindows()
                    if w.title
                ]
            except Exception:
                pass
        return out

    def _find(self, title):
        for w in self.list_windows():
            if title.lower() in w["title"].lower():
                return w["hwnd"]
        return None

    def _window_bounds(self):
        if sys.platform == "win32" and self.hwnd:
            import win32gui

            l, t, r, b = win32gui.GetClientRect(self.hwnd)
            ox, oy = win32gui.ClientToScreen(self.hwnd, (0, 0))
            return (ox, oy, r - l, b - t)
        try:
            import pygetwindow as gw

            w = gw.getWindowsWithTitle(self.title)[0]
            return (w.left, w.top, w.width, w.height)
        except Exception:
            return (0, 0, 0, 0)

    def bounds(self):
        wx, wy, ww, wh = self._window_bounds()
        if self.rect:
            return (wx + self.rect[0], wy + self.rect[1], self.rect[2], self.rect[3])
        return (wx, wy, ww, wh)

    def focused(self):
        try:
            if sys.platform == "win32" and self.hwnd:
                import win32gui

                return win32gui.GetForegroundWindow() == self.hwnd
            import pygetwindow as gw

            return gw.getWindowsWithTitle(self.title)[0].isActive
        except Exception:
            return True

    def _grab_printwindow(self):
        x, y, w, h = self._window_bounds()
        if not w or not h:
            return None
        if sys.platform == "win32" and self.hwnd:
            import win32gui
            import win32ui

            hdc = win32gui.GetDC(self.hwnd)
            dc = win32ui.CreateDCFromHandle(hdc)
            mem = dc.CreateCompatibleDC()
            bmp = win32ui.CreateBitmap()
            bmp.CreateCompatibleBitmap(dc, w, h)
            mem.SelectObject(bmp)
            ok = ctypes.windll.user32.PrintWindow(self.hwnd, mem.GetSafeHdc(), PW)
            arr = np.frombuffer(bmp.GetBitmapBits(True), np.uint8).reshape(h, w, 4)
            win32gui.DeleteObject(bmp.GetHandle())
            mem.DeleteDC()
            dc.DeleteDC()
            win32gui.ReleaseDC(self.hwnd, hdc)
            if not ok:
                return None
            img = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
        else:
            import mss

            with mss.mss() as sct:
                raw = np.array(sct.grab({"left": x, "top": y, "width": w, "height": h}))
            img = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
        if self.rect:
            rx, ry, rw, rh = self.rect
            crop = img[ry : ry + rh, rx : rx + rw]
            return crop if crop.size else img
        return img

    def _frame_ok(self, img) -> bool:
        """True when the grab produced something worth publishing."""
        if img is None:
            return False
        try:
            if getattr(img, "ndim", 0) < 2 or img.shape[0] < 8 or img.shape[1] < 8:
                return False
            band = img[..., :3] if img.ndim == 3 and img.shape[2] >= 3 else img
            return float(band.mean()) >= self._BLACK_MEAN
        except Exception:
            return True

    def _hwnd_value(self):
        for name in ("_hwnd", "hwnd", "_handle", "handle"):
            value = getattr(self, name, None)
            if isinstance(value, int) and value:
                return value
        return None

    def _screen_rect(self):
        """Client rect in physical screen pixels, or None."""
        hwnd = self._hwnd_value()
        if hwnd is None:
            return None
        try:
            from ctypes import wintypes

            rect = wintypes.RECT()
            if not ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rect)):
                return None
            origin = wintypes.POINT(0, 0)
            if not ctypes.windll.user32.ClientToScreen(hwnd, ctypes.byref(origin)):
                return None
            width = rect.right - rect.left
            height = rect.bottom - rect.top
            if width < 8 or height < 8:
                return None
            return {"left": origin.x, "top": origin.y, "width": width, "height": height}
        except Exception:
            return None

    def _grab_screen(self):
        """Desktop grab of the client rect. Works when PrintWindow is refused."""
        rect = self._screen_rect()
        if rect is None:
            return None
        try:
            import mss
        except Exception:
            return None
        try:
            with mss.mss() as sct:
                shot = sct.grab(rect)
            arr = np.asarray(shot)
        except Exception:
            return None
        if not (arr.ndim == 3 and arr.shape[2] == 4):
            return None
        img = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
        if self.rect:
            rx, ry, rw, rh = self.rect
            crop = img[ry : ry + rh, rx : rx + rw]
            return crop if crop.size else img
        return img

    def _load_capture(self, spec):
        cap = (spec or {}).get("capture") or {}
        rect = cap.get("rect")
        self._capture_rect = tuple(int(v) for v in rect) if rect else None
        ref = cap.get("ref") or [768, 1024]
        self._ref = tuple(int(v) for v in ref)
        self._normalize = bool(cap.get("normalize", True))
        self._gain = (1.0, 1.0)

    @property
    def aim_gain(self):
        return self._gain

    def _crop_capture(self, img):
        cap_rect = getattr(self, "_capture_rect", None)
        if img is None or cap_rect is None:
            return img
        x, y, w, h = cap_rect
        ref = getattr(self, "_ref", (768, 1024))
        expected = ref[0] / ref[1]
        if expected > 0 and abs((w / h) / expected - 1.0) > 0.02:
            raise RuntimeError(f"capture rect {cap_rect} aspect is off reference")
        x = max(0, x); y = max(0, y)
        out = img[y:y + h, x:x + w]
        if out.size == 0:
            raise RuntimeError(
                f"capture rect {cap_rect} falls outside the "
                f"{img.shape[1]}x{img.shape[0]} frame"
            )
        self._gain = (w / ref[0], h / ref[1]) if ref[0] and ref[1] else (1.0, 1.0)
        if getattr(self, "_normalize", True):
            out = cv2.resize(out, self._ref, interpolation=cv2.INTER_AREA)
        return out

    def _grab(self):
        """PrintWindow first, desktop grab as fallback.

        PrintWindow returns 0 and leaves the DC black for hardware-composited
        and protected surfaces, so the return value and the frame's brightness
        are both verified before anything is published.
        """
        frame = None
        try:
            frame = self._grab_printwindow()
        except Exception:
            frame = None
        if self._frame_ok(frame):
            return self._crop_capture(frame)

        fallback = None
        try:
            fallback = self._grab_screen()
        except Exception:
            fallback = None
        if self._frame_ok(fallback):
            return self._crop_capture(fallback)

        out = fallback if fallback is not None else frame
        return self._crop_capture(out) if out is not None else out

    async def _pump(self, fps):
        while not self._stop:
            img = self._grab()
            if img is not None:
                self.img = img
                self.ts = asyncio.get_running_loop().time()
            await asyncio.sleep(1 / fps)

    async def frame(self, after=0.0, timeout=0.25):
        end = asyncio.get_running_loop().time() + timeout
        while self.ts <= after and asyncio.get_running_loop().time() < end:
            await asyncio.sleep(0.004)
        return Frame(self.img, self.ts)

    async def move(self, x, y, held=False):
        ax, ay, _, _ = self.bounds()
        if sys.platform == "win32":
            import win32api

            win32api.SetCursorPos((int(ax + x), int(ay + y)))
        else:
            import pynput

            pynput.mouse.Controller().position = (ax + x, ay + y)

    async def press(self, x, y):
        await self.move(x, y)
        if sys.platform == "win32":
            ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)
        else:
            import pynput

            pynput.mouse.Controller().press(pynput.mouse.Button.left)

    async def release(self, x, y):
        if sys.platform == "win32":
            ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)
        else:
            import pynput

            pynput.mouse.Controller().release(pynput.mouse.Button.left)

    async def tap(self, key):
        if sys.platform == "win32":
            import win32api
            import win32con

            code = {"+": 0xBB, "-": 0xBD}.get(key) or (0x30 + int(key))
            win32api.keybd_event(code, 0, 0, 0)
            await asyncio.sleep(0.03)
            win32api.keybd_event(code, 0, win32con.KEYEVENTF_KEYUP, 0)
        else:
            import pynput

            pynput.keyboard.Controller().tap(key)

    async def click(self, x, y):
        await self.move(x, y)
        await self.press(x, y)
        await asyncio.sleep(0.04)
        await self.release(x, y)

    async def screenshot(self):
        img = self._grab()
        if img is None:
            raise RuntimeError(
                "window grab returned nothing (PrintWindow and desktop fallback both failed)"
            )
        return cv2.imencode(".png", img)[1].tobytes()

    async def close(self):
        self._stop = True
