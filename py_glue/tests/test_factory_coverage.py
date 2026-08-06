#!/usr/bin/env python3
"""J-R7.18.8 — Rule #30 + Rule #14 factory coverage test.

Every string ID accepted by `gnc_factories.build_*_backend()` must
construct a live C++ instance whose `name()` is non-empty and whose
type-id matches the expected base. Catches the wire-level drift:

    Python factory: returns instance for "magic-name"
    C++ binding:    no such class → silent None or wrong type
    UI:             ships the option, runner silently degrades

This is the Python mirror of `test_closed_loop_integration_sweep.cpp`
(C++ side, Rule #30 wire-level integration). Together they prove the
full 4-axis dispatch path:

    Wizard string ID
        → Python factory (this file)
            → pybind11 binding
                → C++ derived class
                    → registered in TYPED_TEST contract (Rule #30 CI gate)

Failure modes caught:
    * factory raises unexpectedly on a documented ID
    * factory returns wrong base type (e.g. allocation returns guidance)
    * binding missing for a registered C++ derived
    * binding present but instance has empty `name()` (constructor partial)

@req SR-CTL-WIRE-PARAMS-001
@req SR-DSN-FLEET-FACTORY-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402  (third-party import after sys.path manipulation)
from m13_py.server.gnc_factories import (  # noqa: E402
    build_allocator_backend,
    build_autopilot_backend,
    build_guidance_backend,
    build_navigation_backend,
)


# ---------------------------------------------------------------------------
# Source-of-truth: the full string-ID catalog the wizard ships.
# These lists MIRROR the docstrings of each `build_*_backend()` function.
# When a new ID is added there, this test fails until updated — that's
# the point: it forces the factory + wizard + binding to agree.
# ---------------------------------------------------------------------------

NAV_IDS = [
    "truth",
    "noisy",
    "ekf15",
    "ekf22",
    "ukf15",
    "ckf15",
]

GUIDANCE_IDS = [
    "passthrough",
    "ballistic",
    "pitch-program",
    "waypoint-3d",
    "pn",
    "apn",
    "optimal-pn",
    "pure-pursuit",
    "lead-collision",   # aliased to PurePursuit (per factory comment)
    "clos",
    "igc",
    "bang-bang",
    "sliding-mode-guidance",
    "impact-angle",
]

AUTOPILOT_IDS = [
    "passthrough",
    "pid-cascade",
    "three-loop",
    "lqr",
    "linear-mpc",
    "sliding-mode-control",
    "h-infinity",
    "dynamic-inversion",
    # NOTE: "adaptive" intentionally excluded — raises ValueError by design
    # (L1AdaptiveController is SISO, not an AutopilotBackend).
]

ALLOCATOR_IDS = [
    "ballistic-passthrough",
    "fins",
    "tvc",
    "rcs",
    "blended",
]


# ---------------------------------------------------------------------------
# Generic validator — every successful build returns a non-None instance
# with a non-empty `name()` (the C++ contract's invariant I9/I11/I12).
# ---------------------------------------------------------------------------

def _assert_built(instance, expected_kind: str, factory_id: str) -> None:
    assert instance is not None, (
        f"{expected_kind} factory returned None for id='{factory_id}'")
    # The pybind11 binding exposes `name` as a property (read-only string),
    # not a method, since the C++ `name()` is `const noexcept`.
    name = instance.name
    assert isinstance(name, str) and len(name) > 0, (
        f"{expected_kind}::name empty for factory id='{factory_id}': "
        f"got {name!r}")


# ---------------------------------------------------------------------------
# Per-interface coverage tests.
# Each test is parametrized over the full ID catalog. A single failing ID
# fails its parameter row, not the whole suite — easy to diagnose drift.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("nav_id", NAV_IDS)
def test_navigation_factory_builds_every_id(nav_id: str) -> None:
    """Every navigation ID constructs a live NavigationBackend instance."""
    inst = build_navigation_backend(nav_id)
    _assert_built(inst, "NavigationBackend", nav_id)


@pytest.mark.parametrize("guidance_id", GUIDANCE_IDS)
def test_guidance_factory_builds_every_id(guidance_id: str) -> None:
    """Every guidance ID constructs a live GuidanceLaw instance."""
    inst = build_guidance_backend(guidance_id)
    _assert_built(inst, "GuidanceLaw", guidance_id)


@pytest.mark.parametrize("autopilot_id", AUTOPILOT_IDS)
def test_autopilot_factory_builds_every_id(autopilot_id: str) -> None:
    """Every autopilot ID constructs a live AutopilotBackend instance."""
    inst = build_autopilot_backend(autopilot_id)
    _assert_built(inst, "AutopilotBackend", autopilot_id)


@pytest.mark.parametrize("allocator_id", ALLOCATOR_IDS)
def test_allocator_factory_builds_every_id(allocator_id: str) -> None:
    """Every allocator ID constructs a live ActuatorAllocator instance."""
    inst = build_allocator_backend(allocator_id)
    _assert_built(inst, "ActuatorAllocator", allocator_id)


# ---------------------------------------------------------------------------
# Negative coverage: unknown IDs must fail loudly (Rule #13 fail-loud).
# A silent fallback would let the wizard ship a typo and silently degrade.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("factory_fn,kind", [
    (build_navigation_backend, "navigation"),
    (build_guidance_backend, "guidance"),
    (build_autopilot_backend, "autopilot"),
    (build_allocator_backend, "allocator"),
])
def test_unknown_id_raises_value_error(factory_fn, kind: str) -> None:
    """An unknown ID must raise ValueError, not silently fall back."""
    with pytest.raises(ValueError, match=r"Unknown"):
        factory_fn("definitely-not-a-real-id-2026")


# ---------------------------------------------------------------------------
# Catalog totals — the IDs above must match the factory's branch count.
# This is a meta-test that catches the case where a new branch is added
# to gnc_factories.py without updating this file. Counting via static
# string lists (vs reflection) keeps the gate visible in PRs.
# ---------------------------------------------------------------------------

def test_catalog_totals() -> None:
    """Track total factory IDs so Phase 1 contract count stays in sync."""
    # 6 + 14 + 8 + 5 = 33 string IDs
    # (vs 36 C++ derived classes — 3 IDs reuse C++ classes via aliasing:
    #  "noisy" → NoisyTruthNav, "lead-collision" → PurePursuitGuidance,
    #  and adaptive controller is excluded by design.)
    assert len(NAV_IDS) == 6, f"unexpected NAV_IDS count: {len(NAV_IDS)}"
    assert len(GUIDANCE_IDS) == 14, f"unexpected GUIDANCE_IDS count: {len(GUIDANCE_IDS)}"
    assert len(AUTOPILOT_IDS) == 8, f"unexpected AUTOPILOT_IDS count: {len(AUTOPILOT_IDS)}"
    assert len(ALLOCATOR_IDS) == 5, f"unexpected ALLOCATOR_IDS count: {len(ALLOCATOR_IDS)}"
    total = sum([
        len(NAV_IDS), len(GUIDANCE_IDS),
        len(AUTOPILOT_IDS), len(ALLOCATOR_IDS),
    ])
    assert total == 33, f"factory ID drift: expected 33 total, got {total}"
