"""Validate algorithm dependency manifests (*.deps.yaml)."""

import pathlib
import yaml
import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
MANIFEST_GLOB = "**/*.deps.yaml"

REQUIRED_KEYS = {"algorithm", "kind", "category", "sources", "applicable_profiles", "dal"}
LEGAL_CATEGORIES = {"flight_essential", "flight_optional", "design_only"}


def _load_manifests():
    paths = sorted(REPO_ROOT.glob(MANIFEST_GLOB))
    return [(p, yaml.safe_load(p.read_text())) for p in paths]


MANIFESTS = _load_manifests()


@pytest.mark.parametrize(
    "path,data",
    MANIFESTS,
    ids=[m[0].stem for m in MANIFESTS],
)
def test_all_manifests_parse_as_yaml(path, data):
    assert isinstance(data, dict), f"{path} did not parse as a YAML mapping"


@pytest.mark.parametrize(
    "path,data",
    MANIFESTS,
    ids=[m[0].stem for m in MANIFESTS],
)
def test_all_manifests_have_required_keys(path, data):
    missing = REQUIRED_KEYS - data.keys()
    assert not missing, f"{path.name} missing keys: {missing}"


@pytest.mark.parametrize(
    "path,data",
    MANIFESTS,
    ids=[m[0].stem for m in MANIFESTS],
)
def test_categories_are_legal(path, data):
    cat = data["category"]
    assert cat in LEGAL_CATEGORIES, f"{path.name}: category '{cat}' not in {LEGAL_CATEGORIES}"


def test_ukf15_excluded_from_mcu():
    ukf = [d for _, d in MANIFESTS if d["algorithm"] == "ukf15"]
    assert len(ukf) == 1, "Expected exactly one ukf15 manifest"
    excluded = ukf[0].get("excluded_from_profiles", [])
    assert "mcu" in excluded, "ukf15 must exclude mcu profile"


def test_manifest_count():
    # Smoke floor only — guards against the glob silently returning nothing
    # (tree moved / renamed). The exact inventory drifts as algorithms are
    # added, consolidated, or renamed; the *authoritative* invariant ("every
    # algorithm source has a manifest / consumer") is enforced by
    # tools/source_category_check.py + tools/check_algorithm_reach.py, not by a
    # hardcoded count here. Do not tighten this to an exact value.
    assert len(MANIFESTS) >= 100, f"Expected >=100 manifests, found {len(MANIFESTS)}"
