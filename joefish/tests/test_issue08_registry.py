"""Issue 8 tests: registry.py fail-closed loading and three table profiles."""
from pathlib import Path
import pytest
import yaml

from engine import Engine
import registry

ROOT = Path(__file__).resolve().parent.parent


def test_registry_loads_three_tables_with_exact_priors():
    tables = registry.load(ROOT / "tables")
    assert {"golden_toad", "monster_awaken", "kirin_storm"}.issubset(set(tables.keys()))
    assert tables["circus_jackpot"]["status"] == "shadow"
    assert tables["circus_jackpot"]["min_seats"] == 1
    assert len(tables) == 4
    assert tables["golden_toad"]["target_band"] == [20, 60]
    assert tables["golden_toad"]["classes"]["boss"] == 300
    assert tables["monster_awaken"]["status"] == "shadow"
    assert tables["kirin_storm"]["status"] == "avoid"


def test_broken_profile_band_60_20_aborts_startup(tmp_path):
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "_base.yaml").write_text(
        (ROOT / "tables" / "_base.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    broken = yaml.safe_load((ROOT / "tables" / "golden_toad.yaml").read_text(encoding="utf-8"))
    broken["target_band"] = [60, 20]
    (tdir / "golden_toad.yaml").write_text(yaml.safe_dump(broken, sort_keys=False), encoding="utf-8")

    with pytest.raises(ValueError) as exc:
        registry.load(tdir)
    assert "target_band 60..20" in str(exc.value)

    eng = Engine(base_dir=tmp_path)
    with pytest.raises(ValueError) as exc2:
        eng.start(dry_run=True, adapter="browser", spec={"url": "https://dragonfury.club"}, slug="golden_toad")
    assert "target_band 60..20" in str(exc2.value)


def test_engine_refuses_to_start_without_selected_profile(tmp_path):
    eng = Engine(base_dir=tmp_path)
    with pytest.raises(ValueError):
        eng.start(dry_run=True, adapter="browser", spec={"url": "https://dragonfury.club"}, slug=None)
    with pytest.raises(ValueError):
        eng.start(dry_run=True, adapter="browser", spec={"url": "https://dragonfury.club"}, slug="")
