"""P1e acceptance gate — selected GNC backends produce different source sets.

Validates the Dependency Engine end-to-end: the same rocket with
different GNC selections resolves to different flight_optional sets
and different total_sources counts.  This is the host-side proof that
signed FlightGncPackage selections can produce different firmware binaries.

The acceptance criterion from PENDING_PLAN.md:
    "5 combos (Qabthah1+LQR, ZO+INDI, tail_single_s+ThreeLoop, ...)
     build firmware with different source sets.  Same rocket with
     different controllers produces different binary sizes."

@req SR-DEP-RESOLVER-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

from dependency_resolver import ResolvedBuild, discover_manifests, resolve  # noqa: E402
from generate_cmake import generate_cmake_fragment  # noqa: E402

SCAN_ROOT = REPO_ROOT / "core_cpp" / "src"

_GNC_ID_TO_MANIFEST = {
    "pid-cascade": "_flight_essential",
    "three-loop": "three_loop_autopilot",
    "lqr": "lqr_controller",
    "dynamic-inversion": "indi_autopilot",
    "linear-mpc": "linear_mpc_controller",
    "sliding-mode-control": "sliding_mode_controller",
    "h-infinity": "h_infinity_controller",
    "pn": "optimal_pn_guidance",
    "optimal-pn": "optimal_pn_guidance",
    "pure-pursuit": "pure_pursuit_guidance",
    "truth": "_flight_essential",
    "noisy": "_flight_essential",
    "ekf15": "ekf15",
    "ekf22": "ekf22",
    "ukf15": "ukf15",
    "ckf15": "ckf15",
    "fins": "allocation",
    "blended": "allocation",
    "passthrough": "_flight_essential",
}


def _resolve_manifest_id(short_id: str, by_id: dict) -> str | None:
    mapped = _GNC_ID_TO_MANIFEST.get(short_id)
    if mapped == "_flight_essential":
        return None
    if mapped and mapped in by_id:
        return mapped
    return by_id.get(short_id)


def _resolve_combo(
    control: str, guidance: str, nav: str, allocation: str, profile: str = "mcu"
) -> ResolvedBuild:
    manifests = discover_manifests(SCAN_ROOT)
    by_id = {m["algorithm"]: m for m in manifests}

    algo_ids = []
    for short in [control, guidance, nav, allocation]:
        full = _resolve_manifest_id(short, by_id)
        if full is not None:
            algo_ids.append(full)

    return resolve(algo_ids, profile, manifests)


COMBOS = [
    ("lqr", "pn", "ekf15", "fins"),
    ("three-loop", "pn", "ekf15", "fins"),
    ("dynamic-inversion", "optimal-pn", "ekf15", "fins"),
    ("sliding-mode-control", "pure-pursuit", "ekf15", "blended"),
    ("h-infinity", "impact-angle", "ekf15", "fins"),
]


class TestP1eAcceptance:
    """Five GNC combinations produce different selected source sets."""

    @pytest.fixture(scope="class")
    def results(self) -> list[tuple[tuple[str, ...], ResolvedBuild]]:
        return [(combo, _resolve_combo(*combo)) for combo in COMBOS]

    def test_all_combos_resolve_successfully(self, results):
        for combo, r in results:
            assert r.total_sources > 0, f"{combo} resolved 0 sources"

    def test_combos_produce_different_source_counts(self, results):
        counts = [r.total_sources for _, r in results]
        assert len(set(counts)) >= 2, (
            f"Expected at least 2 distinct source counts from 5 combos, "
            f"got counts={counts}"
        )

    def test_combos_produce_different_optional_sets(self, results):
        opt_sets = [frozenset(r.flight_optional) for _, r in results]
        assert len(set(opt_sets)) >= 3, (
            f"Expected at least 3 distinct flight_optional sets from 5 combos, "
            f"got {len(set(opt_sets))} distinct"
        )

    def test_lqr_has_more_sources_than_three_loop(self, results):
        lqr = next(r for c, r in results if c[0] == "lqr")
        tl = next(r for c, r in results if c[0] == "three-loop")
        assert lqr.total_sources > tl.total_sources, (
            f"LQR ({lqr.total_sources} srcs) should have more sources "
            f"than three-loop ({tl.total_sources} srcs) due to DARE + scheduler"
        )

    def test_lqr_includes_gain_table(self, results):
        lqr_result = next(r for c, r in results if c[0] == "lqr")
        all_srcs = " ".join(lqr_result.flight_essential + lqr_result.flight_optional)
        assert "gain_table" in all_srcs, (
            "LQR combo should include gain_table in resolved sources"
        )

    def test_cmake_fragments_differ(self, results):
        manifests = discover_manifests(SCAN_ROOT)
        by_id = {m["algorithm"]: m for m in manifests}

        fragments = []
        for combo, resolved in results:
            algo_ids = []
            for short in combo:
                full = _resolve_manifest_id(short, by_id)
                if full is not None:
                    algo_ids.append(full)
            frag = generate_cmake_fragment(resolved, algo_ids, "mcu")
            fragments.append(frag)

        assert len(set(fragments)) == len(COMBOS), (
            f"Expected {len(COMBOS)} distinct CMake fragments"
        )

    def test_source_count_matches_sum(self, results):
        for combo, r in results:
            expected = len(r.flight_essential) + len(r.flight_optional)
            assert r.total_sources == expected, (
                f"{combo}: total_sources={r.total_sources} != "
                f"fe({len(r.flight_essential)}) + fo({len(r.flight_optional)}) = {expected}"
            )
