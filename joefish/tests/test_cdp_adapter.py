from __future__ import annotations

import base64
import json
import socket
import struct
import threading

import pytest

import adapters.cdp as cdp


def _frame(opcode, payload):
    header = bytearray([0x80 | opcode])
    n = len(payload)
    if n < 126:
        header.append(n)
    else:
        header.append(126)
        header += struct.pack(">H", n)
    return bytes(header) + payload


class _Stub:
    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    def send_text(self, text):
        self.sent.append(json.loads(text))

    def recv_text(self):
        msg = self.replies.pop(0)
        if msg is None:
            return None
        # auto-match id to last sent if reply has id
        d = json.loads(msg)
        if self.sent and "id" in d and "id" in self.sent[-1]:
            d["id"] = self.sent[-1]["id"]
        return json.dumps(d)


def _adapter():
    a = cdp.CdpAdapter.__new__(cdp.CdpAdapter)
    a._ref, a._timeout, a._id, a._lock = (768, 1024), 2.0, 0, threading.RLock()
    a._ws = None
    a._img = None
    a._ts = 0.0
    a._match = None
    a._port = 9222
    a.rect = [0, 0, 768, 1024]
    a.vw, a.vh = 768, 1024
    a._dead = False
    a._focus = False
    a._focus_at = 0.0
    a._target = None
    return a


def test_frame_roundtrip_over_socket():
    left, right = socket.socketpair()
    ws = cdp._Ws.wrap(left)
    right.sendall(_frame(0x1, b'{"hello":1}'))
    assert json.loads(ws.recv_text()) == {"hello": 1}
    ws.send_text("ping")
    head = right.recv(2)
    assert head[0] == 0x81 and head[1] & 0x80, "client frames must be masked text"
    n = head[1] & 0x7F
    mask = right.recv(4)
    body = right.recv(n)
    assert bytes(b ^ mask[i % 4] for i, b in enumerate(body)) == b"ping"
    left.close()
    right.close()


def test_call_skips_events_and_matches_id():
    a = _adapter()
    a._ws = _Stub([
        json.dumps({"method": "Page.frameNavigated", "params": {}}),
        json.dumps({"id": 1, "result": {"ok": True}}),
    ])
    assert a._call("Page.enable") == {"ok": True}
    assert a._ws.sent[0]["method"] == "Page.enable"


def test_call_raises_on_error_payload():
    a = _adapter()
    a._ws = _Stub([json.dumps({"id": 1, "error": {"message": "nope"}})])
    with pytest.raises(cdp.CdpError, match="nope"):
        a._call("Page.enable")


def test_call_raises_on_closed_socket():
    a = _adapter()
    a._ws = _Stub([None])
    with pytest.raises(cdp.CdpError, match="closed"):
        a._call("Page.enable")


def test_screenshot_decodes_and_rejects_empty():
    a = _adapter()
    a._ws = _Stub([json.dumps({"id": 1, "result": {"data": base64.b64encode(b"png").decode()}})])
    assert a._screenshot_sync() == b"png"
    a._ws = _Stub([json.dumps({"id": 1, "result": {}})])
    with pytest.raises(RuntimeError, match="empty"):
        a._screenshot_sync()


def test_aim_gain_is_unit():
    assert _adapter().aim_gain == (1.0, 1.0)


def test_pick_target_prefers_match_and_skips_non_pages():
    targets = [
        {"type": "service_worker", "url": "x", "webSocketDebuggerUrl": "w0"},
        {"type": "page", "url": "https://other", "webSocketDebuggerUrl": "w1"},
        {"type": "page", "url": "https://host/circus_jackpot", "webSocketDebuggerUrl": "w2"},
    ]
    assert cdp.pick_target(targets, "circus")["webSocketDebuggerUrl"] == "w2"
    assert cdp.pick_target(targets, None)["webSocketDebuggerUrl"] == "w1"
    assert cdp.pick_target([], "circus") is None
