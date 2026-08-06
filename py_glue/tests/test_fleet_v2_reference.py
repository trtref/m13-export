"""
Schema validation for the R3.13 reference fleet metadata.

Validates that ``data/fleet_v2_reference.yaml`` contains 10 entries
covering the missile classes called out in the R3.13 plan, and that
every entry obeys the published-metadata schema.

@req SR-DSN-FLEET-001, SR-DSN-FLEET-002
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Set

import pytest
import yaml


# Schema enforced on every fleet entry.
REQUIRED_FIELDS: Set[str] = {
    "id",
    "name",
    "family",
    "nation",
    "operator_class",
    "length_m",
    "diameter_m",
    "mass_launch_kg",
    "range_min_km",
    "range_max_km",
    "speed_max_mach",
    "propulsion",
    "stabilization",
    "guidance_capabilities",
    "seeker_kind",
    "launch_mode",
    "stages",
    "typical_engagement_km",
    "typical_target_g",
    "aero_data_provided",
    "thrust_curve_provided",
    "notes",
}


# Minimum 10 reference rockets per R3.13.  Their `id` values must match
# the YAML.
EXPECTED_IDS: Set[str] = {
    "aim9x_sidewinder",
    "pac3_patriot",
    "sm6_dual_ii",
    "fim92_stinger",
    "tow2b_aero",
    "agm114r_hellfire",
    "tomahawk_block_v",
    "iskander_m",
    "kornet_em",
    "spike_lr2",
}


# Allowed values per categorical field.
ALLOWED_GUIDANCE: Set[str] = {
    "passthrough",
    "pitch-program",
    "waypoint-3d",
    "pn",
    "apn",
    "optimal-pn",
    "pure-pursuit",
    "lead-collision",
    "clos",
    "igc",
    "bang-bang",
    "sliding-mode-guidance",
    "impact-angle",
    "lambert",
}


@pytest.fixture(scope="module")
def fleet() -> Dict[str, Any]:
    """Load the YAML once for the whole test module."""
    here = Path(__file__).resolve().parent
    repo = here.parent.parent
    fleet_path = repo / "data" / "fleet_v2_reference.yaml"
    with fleet_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# ---------------------------------------------------------------------------
# Schema-level checks.
# ---------------------------------------------------------------------------


def test_top_level_schema(fleet: Dict[str, Any]) -> None:
    assert fleet["schema_version"] == "2.0"
    assert "rockets" in fleet
    assert isinstance(fleet["rockets"], list)


def test_at_least_ten_rockets(fleet: Dict[str, Any]) -> None:
    assert len(fleet["rockets"]) >= 10, (
        f"Expected ≥ 10 reference rockets per R3.13, got {len(fleet['rockets'])}"
    )


def test_expected_ids_present(fleet: Dict[str, Any]) -> None:
    found_ids = {r["id"] for r in fleet["rockets"]}
    missing = EXPECTED_IDS - found_ids
    assert not missing, f"Missing reference rocket IDs: {missing}"


def test_no_duplicate_ids(fleet: Dict[str, Any]) -> None:
    ids = [r["id"] for r in fleet["rockets"]]
    assert len(ids) == len(set(ids)), "Duplicate rocket IDs"


# ---------------------------------------------------------------------------
# Per-entry schema checks.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rocket_id", sorted(EXPECTED_IDS))
def test_rocket_has_required_fields(
    fleet: Dict[str, Any], rocket_id: str
) -> None:
    rocket = next(r for r in fleet["rockets"] if r["id"] == rocket_id)
    missing = REQUIRED_FIELDS - rocket.keys()
    assert not missing, (
        f"Rocket '{rocket_id}' missing fields: {missing}"
    )


@pytest.mark.parametrize("rocket_id", sorted(EXPECTED_IDS))
def test_rocket_geometry_positive(
    fleet: Dict[str, Any], rocket_id: str
) -> None:
    r = next(x for x in fleet["rockets"] if x["id"] == rocket_id)
    assert r["length_m"] > 0
    assert r["diameter_m"] > 0
    assert r["mass_launch_kg"] > 0


@pytest.mark.parametrize("rocket_id", sorted(EXPECTED_IDS))
def test_rocket_range_consistent(
    fleet: Dict[str, Any], rocket_id: str
) -> None:
    r = next(x for x in fleet["rockets"] if x["id"] == rocket_id)
    assert r["range_min_km"] >= 0
    assert r["range_max_km"] >= r["range_min_km"]
    assert r["speed_max_mach"] > 0


@pytest.mark.parametrize("rocket_id", sorted(EXPECTED_IDS))
def test_guidance_capabilities_valid(
    fleet: Dict[str, Any], rocket_id: str
) -> None:
    r = next(x for x in fleet["rockets"] if x["id"] == rocket_id)
    caps = r["guidance_capabilities"]
    assert isinstance(caps, list)
    assert len(caps) >= 1
    invalid = set(caps) - ALLOWED_GUIDANCE
    assert not invalid, (
        f"Rocket '{rocket_id}' has invalid guidance caps: {invalid}"
    )


@pytest.mark.parametrize("rocket_id", sorted(EXPECTED_IDS))
def test_stages_in_range(fleet: Dict[str, Any], rocket_id: str) -> None:
    r = next(x for x in fleet["rockets"] if x["id"] == rocket_id)
    assert 1 <= r["stages"] <= 5


@pytest.mark.parametrize("rocket_id", sorted(EXPECTED_IDS))
def test_typical_engagement_within_range(
    fleet: Dict[str, Any], rocket_id: str
) -> None:
    r = next(x for x in fleet["rockets"] if x["id"] == rocket_id)
    assert r["range_min_km"] <= r["typical_engagement_km"] <= r["range_max_km"]


@pytest.mark.parametrize("rocket_id", sorted(EXPECTED_IDS))
def test_aero_data_honesty(
    fleet: Dict[str, Any], rocket_id: str
) -> None:
    """All 10 reference rockets are metadata-only — explicit flag."""
    r = next(x for x in fleet["rockets"] if x["id"] == rocket_id)
    assert r["aero_data_provided"] is False
    assert r["thrust_curve_provided"] is False


# ---------------------------------------------------------------------------
# Aggregate diversity checks (R3.13 gap was uniform fleet).
# ---------------------------------------------------------------------------


def test_diverse_families(fleet: Dict[str, Any]) -> None:
    families = {r["family"] for r in fleet["rockets"]}
    # Expect ≥ 5 distinct mission families.
    assert len(families) >= 5, (
        f"Reference fleet too uniform; only {len(families)} families: "
        f"{families}"
    )


def test_diverse_propulsion(fleet: Dict[str, Any]) -> None:
    props = {r["propulsion"] for r in fleet["rockets"]}
    # Expect at least solid + turbofan to cover propulsion diversity.
    assert any("turbofan" in p for p in props)
    assert any(p.startswith("solid") for p in props)


def test_diverse_seekers(fleet: Dict[str, Any]) -> None:
    seekers = {r["seeker_kind"] for r in fleet["rockets"]}
    # Expect IR, RF, laser, and "none" (CLOS) — at least 4 distinct.
    assert len(seekers) >= 4


def test_diverse_launch_modes(fleet: Dict[str, Any]) -> None:
    modes = {r["launch_mode"] for r in fleet["rockets"]}
    # Air, ground, ship, shoulder, tripod, TEL — diverse.
    assert len(modes) >= 4


def test_atgm_subset_supports_clos(fleet: Dict[str, Any]) -> None:
    atgms = [r for r in fleet["rockets"] if r["family"].startswith("anti_tank")]
    assert len(atgms) >= 2
    for r in atgms:
        assert "clos" in r["guidance_capabilities"], (
            f"ATGM '{r['id']}' should support CLOS"
        )
