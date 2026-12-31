"""Issue 38: the panel exposes the F8 panic path and the firing flag."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))


def test_panic_endpoint_ok():
    from fastapi.testclient import TestClient
    import panel

    r = TestClient(panel.app).post("/api/panic")
    assert r.status_code == 200 and r.json().get("ok") is True


def test_status_exposes_firing_flag():
    from fastapi.testclient import TestClient
    import panel

    s = TestClient(panel.app).get("/api/status").json()
    assert s.get("firing") is False
