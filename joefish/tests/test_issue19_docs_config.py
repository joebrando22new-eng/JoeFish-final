"""Issue 19 tests: verify README key table, .env.example, and env var overrides."""
from pathlib import Path
import re
import sys

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import app as app_mod
from config_valid import DEFAULTS
import paths as paths_mod


def _flatten_keys(d: dict, prefix: str = "") -> set[str]:
    out = set()
    for k, v in d.items():
        full = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            out.update(_flatten_keys(v, full))
        else:
            out.add(full)
    return out


def test_every_config_key_has_default_and_readme_row():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    cfg_keys = _flatten_keys(cfg)
    default_keys = _flatten_keys(DEFAULTS)
    assert cfg_keys == default_keys

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"^\|\s*`([^`]+)`\s*\|", readme, flags=re.M))
    missing = cfg_keys - documented
    assert not missing, f"Undocumented config keys in README.md: {sorted(missing)}"


def test_env_example_and_documentation():
    env_file = ROOT / ".env.example"
    assert env_file.is_file()
    env_text = env_file.read_text(encoding="utf-8")
    env_keys = {}
    for line in env_text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        k, v = s.split("=", 1)
        env_keys[k.strip()] = v.strip()

    assert set(env_keys) >= {
        "JOEFISH_HOST",
        "JOEFISH_PORT",
        "JOEFISH_DATA_DIR",
        "TESSERACT_CMD",
        "PLAYWRIGHT_BROWSERS_PATH",
    }
    # The Brain/Coach advisors were deleted; nothing reads VENICE_* any more.
    assert "VENICE_API_KEY" not in env_keys
    assert "VENICE_MODEL" not in env_keys

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    documented = set(re.findall(r"^\|\s*`([^`]+)`\s*\|", readme, flags=re.M))
    missing = set(env_keys) - documented
    assert not missing, f"Undocumented env vars in README.md: {sorted(missing)}"


def test_env_overrides(tmp_path, monkeypatch):
    import pytesseract

    data_dst = tmp_path / "custom_data"
    monkeypatch.setenv("JOEFISH_DATA_DIR", str(data_dst))
    resolved = paths_mod.data_dir()
    assert resolved == data_dst
    assert (data_dst / "config.yaml").is_file()

    monkeypatch.setattr(
        pytesseract.pytesseract, "tesseract_cmd", pytesseract.pytesseract.tesseract_cmd
    )
    fake_tess = tmp_path / "tesseract_fake"
    fake_tess.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("TESSERACT_CMD", str(fake_tess))
    assert paths_mod.configure_tesseract() == str(fake_tess)

    monkeypatch.setenv("JOEFISH_HOST", "127.0.0.1")
    monkeypatch.setenv("JOEFISH_PORT", "8765")
    assert app_mod._resolve_bind() == ("127.0.0.1", 8765)
