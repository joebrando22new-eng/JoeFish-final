"""Chrome DevTools Protocol capture.

Renders the page off the compositor: survives occlusion, keeps working while
the window is behind the panel, has no browser chrome, and no DPI or crop
problem. Device metrics are pinned to the profile's reference size, so frames
arrive already normalised and aim_gain stays 1.0.

Requires Chrome started with --remote-debugging-port. A dropped or timed-out
connection is rebuilt on the next call, including the metrics override.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import struct
import threading
import time
import urllib.request
from urllib.parse import urlsplit

import cv2
import numpy as np

from .base import Adapter, Frame

DEFAULT_PORT = 9222
DEFAULT_TIMEOUT = 3.0


class CdpError(RuntimeError):
    pass


class _Ws:
    """Minimal RFC 6455 client: text frames only, masking, ping/pong."""

    def __init__(self, url, timeout=DEFAULT_TIMEOUT):
        parts = urlsplit(url)
        host = parts.hostname or "127.0.0.1"
        port = parts.port or 80
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        sock = socket.create_connection((host, port), timeout=timeout)
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall(
                (
                    f"GET {path} HTTP/1.1\r\n"
                    f"Host: {host}:{port}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    "Sec-WebSocket-Version: 13\r\n\r\n"
                ).encode()
            )
            buf = sock.makefile("rb")
            status = buf.readline()
            if b"101" not in status:
                raise CdpError(f"websocket handshake refused: {status.strip()!r}")
            while True:
                line = buf.readline()
                if line in (b"\r\n", b"\n", b""):
                    break
        except Exception:
            sock.close()
            raise
        self._sock, self._buf, self._frag = sock, buf, b""

    @classmethod
    def wrap(cls, sock):
        """Attach to an existing socket, skipping the handshake."""
        self = cls.__new__(cls)
        self._sock = sock
        self._buf = sock.makefile("rb")
        self._frag = b""
        return self

    def _read(self, n):
        data = self._buf.read(n)
        if data is None or len(data) < n:
            raise CdpError("cdp socket truncated")
        return data

    def _frame(self, opcode, payload):
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        self._sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send_text(self, text):
        self._frame(0x1, text.encode())

    def recv_text(self):
        while True:
            b0, b1 = self._read(2)
            opcode, fin = b0 & 0x0F, b0 & 0x80
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            payload = self._read(n) if n else b""
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                return None
            if opcode == 0x9:
                self._frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            self._frag += payload
            if not fin:
                continue
            text, self._frag = self._frag.decode("utf-8", "replace"), b""
            return text

    def close(self):
        try:
            self._frame(0x8, b"")
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass


def pick_target(targets, match=None):
    """First page target whose URL contains `match`; strict when a match is set."""
    pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    if not pages:
        return None
    if match:
        needle = str(match).lower()
        for target in pages:
            url = str(target.get("url", "")).lower()
            title = str(target.get("title", "")).lower()
            if needle in url or needle in title:
                return target
        return None
    return pages[0]


class CdpAdapter(Adapter):
    name = "cdp"
    # A focus probe per frame doubles command traffic for a boolean that
    # changes a few times a minute.
    FOCUS_TTL = 0.15

    def __init__(self):
        self._ws = None
        self._id = 0
        self._lock = threading.RLock()
        self._target = None
        self._dead = False
        self._focus = False
        self._focus_at = 0.0
        self._ref = (768, 1024)
        self._port = DEFAULT_PORT
        self._match = None
        self._timeout = DEFAULT_TIMEOUT
        self._img = None
        self._ts = 0.0
        self.rect = [0, 0, 768, 1024]
        self.vw = 768
        self.vh = 1024

    @property
    def aim_gain(self):
        return (1.0, 1.0)

    def _targets(self):
        url = f"http://127.0.0.1:{self._port}/json/list"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=self._timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise CdpError(
                f"no DevTools endpoint on 127.0.0.1:{self._port} - start Chrome with "
                f"--remote-debugging-port={self._port} ({exc})"
            ) from exc

    def _kill(self):
        self._dead = True
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None

    def _connect(self):
        target = pick_target(self._targets(), self._match)
        if target is None:
            raise CdpError(f"no page target matching {self._match!r}")
        if self._ws is not None:
            self._ws.close()
        self._target = target
        self._ws = _Ws(target["webSocketDebuggerUrl"], timeout=self._timeout)
        self._dead = False
        self._id = 0
        self._call("Page.enable")
        self._call("Emulation.setScrollbarsHidden", {"hidden": True})
        self._call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": self._ref[0],
                "height": self._ref[1],
                "deviceScaleFactor": 1,
                "mobile": False,
            },
        )

    def _call(self, method, params=None):
        with self._lock:
            if self._ws is None or self._dead:
                self._connect()
            self._id += 1
            mid = self._id
            try:
                self._ws.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
            except Exception as exc:
                self._kill()
                raise CdpError(f"{method}: {exc}") from exc
            while True:
                try:
                    raw = self._ws.recv_text()
                except Exception as exc:
                    self._kill()
                    raise CdpError(f"{method}: {exc}") from exc
                if raw is None:
                    self._kill()
                    raise CdpError(f"{method}: socket closed")
                try:
                    message = json.loads(raw)
                except ValueError:
                    self._kill()
                    raise CdpError(f"{method}: malformed frame") from None
                if message.get("id") != mid:
                    continue
                if "error" in message:
                    raise CdpError(f"{method}: {message['error'].get('message')}")
                return message.get("result", {})

    async def open(self, spec):
        cap = (spec or {}).get("capture") or {}
        cdp_cfg = spec.get("cdp") or cap.get("cdp") or {}
        ref = cap.get("ref") or spec.get("viewport") or [768, 1024]
        self._ref = tuple(int(v) for v in ref)
        self.vw, self.vh = int(self._ref[0]), int(self._ref[1])
        self.rect = [0, 0, self.vw, self.vh]
        self._port = int(cdp_cfg.get("port", DEFAULT_PORT))
        self._match = cdp_cfg.get("url_match") or spec.get("url") or None
        self._timeout = float(cdp_cfg.get("timeout", DEFAULT_TIMEOUT))
        await asyncio.to_thread(self._connect)

    def _screenshot_sync(self):
        result = self._call(
            "Page.captureScreenshot",
            {"format": "png", "fromSurface": True, "captureBeyondViewport": False},
        )
        data = base64.b64decode(result.get("data") or "")
        if not data:
            raise RuntimeError("CDP returned an empty screenshot")
        return data

    async def screenshot(self):
        return await asyncio.to_thread(self._screenshot_sync)

    async def frame(self, after=0.0, timeout=0.25):
        try:
            raw = await self.screenshot()
            arr = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            if arr is not None and arr.size:
                self._img = arr
                self._ts = time.monotonic()
        except Exception:
            pass
        return Frame(self._img, self._ts, 1.0)

    def focused(self):
        now = time.monotonic()
        if now - self._focus_at < self.FOCUS_TTL:
            return self._focus
        try:
            result = self._call(
                "Runtime.evaluate",
                {
                    "expression": "document.visibilityState==='visible'&&document.hasFocus()",
                    "returnByValue": True,
                },
            )
            self._focus = bool(result.get("result", {}).get("value"))
        except Exception:
            self._focus = False
        self._focus_at = now
        return self._focus

    def bounds(self):
        return tuple(self.rect)

    async def move(self, x, y, held=False):
        ox, oy = self.rect[0], self.rect[1]
        await asyncio.to_thread(self._call, "Input.dispatchMouseEvent", {
            "type": "mouseMoved", "x": float(x) + ox, "y": float(y) + oy,
            "button": "left", "buttons": 1 if held else 0,
        })

    async def press(self, x, y):
        ox, oy = self.rect[0], self.rect[1]
        await asyncio.to_thread(self._call, "Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": float(x) + ox, "y": float(y) + oy,
            "button": "left", "buttons": 1, "clickCount": 1,
        })

    async def release(self, x, y):
        ox, oy = self.rect[0], self.rect[1]
        await asyncio.to_thread(self._call, "Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": float(x) + ox, "y": float(y) + oy,
            "button": "left", "buttons": 0, "clickCount": 1,
        })

    async def tap(self, key):
        vk = 0
        if str(key).isdigit():
            vk = 48 + int(key)
        elif key == "+":
            vk = 187
        elif key == "-":
            vk = 189
        for t in ("keyDown", "keyUp"):
            await asyncio.to_thread(self._call, "Input.dispatchKeyEvent", {
                "type": t, "key": str(key), "text": str(key) if len(str(key)) == 1 else "", "windowsVirtualKeyCode": vk,
            })
            await asyncio.sleep(0.03)

    async def click(self, x, y):
        await self.move(x, y)
        await self.press(x, y)
        await asyncio.sleep(0.04)
        await self.release(x, y)

    async def close(self):
        def _do_close():
            with self._lock:
                if self._ws is not None:
                    try:
                        self._call("Emulation.clearDeviceMetricsOverride")
                    except Exception:
                        pass
                    self._ws.close()
                    self._ws = None
        try:
            await asyncio.to_thread(_do_close)
        except Exception:
            pass
