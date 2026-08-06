"""Qualified FlightGncPackage backend id → source-manifest tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
sys.path.insert(0, str(REPO_ROOT / "py_glue"))

from dependency_resolver import discover_manifests
from m13_py.server.flight_source_registry import (
    FLIGHT_PACKAGE_ALLOCATION_IDS,
    FLIGHT_PACKAGE_CONTROL_IDS,
    FLIGHT_PACKAGE_GUIDANCE_IDS,
    FLIGHT_PACKAGE_NAVIGATION_IDS,
    GNC_ID_TO_MANIFEST,
    resolve_manifest_id,
)

SCAN_ROOT = REPO_ROOT / "core_cpp" / "src"


@pytest.fixture(scope="module")
def manifests_by_id():
    manifests = discover_manifests(SCAN_ROOT)
    return {manifest["algorithm"]: manifest for manifest in manifests}


def test_every_qualified_id_has_a_real_or_flight_essential_source(
    manifests_by_id,
) -> None:
    qualified = (
        FLIGHT_PACKAGE_NAVIGATION_IDS
        | FLIGHT_PACKAGE_CONTROL_IDS
        | FLIGHT_PACKAGE_GUIDANCE_IDS
        | FLIGHT_PACKAGE_ALLOCATION_IDS
    )
    assert set(GNC_ID_TO_MANIFEST) == qualified
    for backend_id in sorted(qualified):
        mapped = GNC_ID_TO_MANIFEST[backend_id]
        resolved = resolve_manifest_id(backend_id, manifests_by_id)
        if mapped == "_flight_essential":
            assert resolved is None
        else:
            assert resolved == mapped
            assert mapped in manifests_by_id


@pytest.mark.parametrize(
    "backend_id",
    ["truth", "noisy", "chain", "factor-graph", "mht", "sdre", "lambert"],
)
def test_sim_or_unqualified_ids_have_no_flight_source_mapping(
    manifests_by_id,
    backend_id: str,
) -> None:
    assert backend_id not in GNC_ID_TO_MANIFEST
    assert resolve_manifest_id(backend_id, manifests_by_id) is None


def test_shared_translation_units_are_mapped_to_the_actual_owner(
    manifests_by_id,
) -> None:
    assert resolve_manifest_id("lqr", manifests_by_id) == "lqr_controller"
    assert resolve_manifest_id("pn", manifests_by_id) is None
    assert resolve_manifest_id("apn", manifests_by_id) is None
    assert resolve_manifest_id("optimal-pn", manifests_by_id) == "optimal_pn_guidance"
    assert resolve_manifest_id("pure-pursuit", manifests_by_id) == "pure_pursuit_guidance"
    assert resolve_manifest_id("lead-collision", manifests_by_id) == "pure_pursuit_guidance"
