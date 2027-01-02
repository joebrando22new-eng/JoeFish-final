import glob, os, sys, yaml, pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PROFILES = sorted(glob.glob(os.path.join(ROOT, "profiles", "*.yaml")))

TAXONOMY = {"small","min","mid","big","gold","crimson","boss","dragon","silver_dragon","golden_dragon","toad","toad_statue"}
STATUS = {"shadow","live","deprecated","blocked"}
PLATFORM = {"browser","desktop","mobile"}
ORIENTATION = {"landscape","portrait"}
VOLATILITY = {"low","medium","high","extreme", None}
PROVENANCE = {"published","derived","inferred","unset"}

def load_via_loader(path):
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from profiles import load
    return load(path)

def is_legacy_engine_profile(data):
    # existing engine profiles use game-specific value keys and engine fields
    return data.get("profile_schema") == "engine-legacy" or ("signature" in data and "cannon_anchor" in data and "values_taxonomy" in data)

@pytest.mark.parametrize("path", PROFILES, ids=lambda p: os.path.basename(p))
def test_profile_valid(path):
    data = load_via_loader(path)
    assert isinstance(data, dict)
    assert data.get("status") in STATUS
    assert data.get("platform") in PLATFORM
    assert data.get("orientation") in ORIENTATION
    assert data.get("volatility") in VOLATILITY

    legacy = is_legacy_engine_profile(data)
    # values: strict taxonomy for prompt-schema profiles; taxonomy map for legacy
    values = data.get("values") or {}
    assert isinstance(values, dict)
    if legacy:
        tax = data.get("values_taxonomy") or {}
        assert isinstance(tax, dict) and len(tax) > 0
        for k, v in tax.items():
            assert k in TAXONOMY, f"unknown class {k} in {path}"
            assert isinstance(v, dict)
            assert v.get("provenance") in PROVENANCE
            if v.get("value") is None:
                assert v.get("provenance") == "unset"
        check_values = tax
    else:
        for k, v in values.items():
            assert k in TAXONOMY, f"unknown class {k} in {path}"
            assert isinstance(v, dict), f"value for {k} must be dict"
            assert v.get("provenance") in PROVENANCE, f"bad provenance for {k} in {path}"
            if v.get("value") is None:
                assert v.get("provenance") == "unset", f"null value must be unset: {k} in {path}"
        check_values = values

    # modeled_rtp
    rtp = data.get("modeled_rtp")
    assert rtp is None or (isinstance(rtp, (int, float)) and 0 < float(rtp) < 1), f"bad modeled_rtp in {path}"
    if rtp is None:
        # must not be silently missing - basis must explain
        assert data.get("rtp_basis")

    allow = data.get("allow") or []
    for a in allow:
        assert a in check_values.keys(), f"allow entry {a} not in values keys ({path})"
    boosts = data.get("jackpot_boost") or {}
    for b in boosts.keys():
        assert b in check_values.keys(), f"jackpot_boost key {b} not in values keys ({path})"

    sources = data.get("source_urls")
    assert isinstance(sources, list) and len(sources) > 0, f"source_urls missing/empty in {path}"
    for s in sources:
        assert isinstance(s, dict)
        assert s.get("url")
        assert s.get("retrieved")

    assert "hud_fields" in data

def test_circus_jackpot_regression():
    path = os.path.join(ROOT, "profiles", "circus_jackpot.yaml")
    data = load_via_loader(path)
    assert data.get("slug") == "circus_jackpot"
    assert data.get("status") in STATUS
    # engine fields still present
    assert "cannon_anchor" in data
    assert "values" in data
