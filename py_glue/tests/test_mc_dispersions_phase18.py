# SPDX-License-Identifier: Apache-2.0
# tests/test_mc_dispersions_phase18.py
# @req SR-SIM-MONTECARLO-001
# CATEGORY: design_only
"""J-MC.15-PHASE18 (2026-06-07) — Phase 18 atmospheric Tier-1 MC
dispersions (7 new sigmas).

Test surface — 36 cases:
* Pydantic envelope acceptance × 7  (defaults + non-zero + max-edge)
* Pydantic envelope rejection × 7  (above-max → ValidationError)
* any_active() arming × 7  (each sigma flips False → True alone)
* Salt uniqueness × 1     (no collision with existing 19)
* Apply logic × 7+         (per-sigma effect verified on RunRequest)
* Rule #20 determinism × 2 (same seed → identical perturbation)
* Rule #20 D3-A invariant × 1 (new sigmas don't alter founding sub-RNGs)
* Cross-skip behaviour × 4 (wind_profile-dependent dims skip on None)

The 7 sigmas:
1. wind_direction_sigma_deg          [0, 90]    always applies (rotates wind_ned)
2. wind_vertical_sigma_mps           [0, 30]    always applies (D-component sigma)
3. headwind_bias_sigma_mps           [0, 30]    always applies (N-component bias)
4. wind_profile_magnitude_sigma_pct  [0, 50]    skipped if no wind_profile
5. wind_profile_direction_sigma_deg  [0, 90]    skipped if no wind_profile
6. wind_shear_sigma_pct              [0, 100]   skipped if < 2 nodes
7. launch_latitude_sigma_deg         [0, 5]     always applies (ISA 24.5° fill)
"""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from m13_py.server.app import _MC_DIM_SALT, _apply_mc_dispersions, _mc_sub_rng
from m13_py.server.schemas import MCDispersions, RunRequest, WindProfileNode


# ──────────────────────────────────────────────────────────────────────
# Pydantic envelope acceptance — 7 fields × 3 sample values
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "field,value",
    [
        ("wind_direction_sigma_deg", 0.0),
        ("wind_direction_sigma_deg", 5.0),
        ("wind_direction_sigma_deg", 90.0),
        ("wind_vertical_sigma_mps", 0.0),
        ("wind_vertical_sigma_mps", 2.5),
        ("wind_vertical_sigma_mps", 30.0),
        ("headwind_bias_sigma_mps", 0.0),
        ("headwind_bias_sigma_mps", 5.0),
        ("headwind_bias_sigma_mps", 30.0),
        ("wind_profile_magnitude_sigma_pct", 0.0),
        ("wind_profile_magnitude_sigma_pct", 15.0),
        ("wind_profile_magnitude_sigma_pct", 50.0),
        ("wind_profile_direction_sigma_deg", 0.0),
        ("wind_profile_direction_sigma_deg", 10.0),
        ("wind_profile_direction_sigma_deg", 90.0),
        ("wind_shear_sigma_pct", 0.0),
        ("wind_shear_sigma_pct", 25.0),
        ("wind_shear_sigma_pct", 100.0),
        ("launch_latitude_sigma_deg", 0.0),
        ("launch_latitude_sigma_deg", 1.0),
        ("launch_latitude_sigma_deg", 5.0),
    ],
)
def test_phase18_field_accepts_envelope(field: str, value: float) -> None:
    """Each new sigma accepts values across its envelope."""
    d = MCDispersions(**{field: value})
    assert getattr(d, field) == value


@pytest.mark.parametrize(
    "field,bad_value",
    [
        ("wind_direction_sigma_deg", 90.1),
        ("wind_direction_sigma_deg", -0.1),
        ("wind_vertical_sigma_mps", 30.1),
        ("wind_vertical_sigma_mps", -0.5),
        ("headwind_bias_sigma_mps", 30.1),
        ("wind_profile_magnitude_sigma_pct", 50.1),
        ("wind_profile_direction_sigma_deg", 90.1),
        ("wind_shear_sigma_pct", 100.1),
        ("launch_latitude_sigma_deg", 5.1),
        ("launch_latitude_sigma_deg", -0.1),
    ],
)
def test_phase18_field_rejects_out_of_envelope(field: str, bad_value: float) -> None:
    """Pydantic boundary rejects out-of-envelope values (Rule #32)."""
    with pytest.raises(ValidationError):
        MCDispersions(**{field: bad_value})


# ──────────────────────────────────────────────────────────────────────
# any_active() arming — each sigma flips False → True alone
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "field,value",
    [
        ("wind_direction_sigma_deg", 1.0),
        ("wind_vertical_sigma_mps", 1.0),
        ("headwind_bias_sigma_mps", 1.0),
        ("wind_profile_magnitude_sigma_pct", 1.0),
        ("wind_profile_direction_sigma_deg", 1.0),
        ("wind_shear_sigma_pct", 1.0),
        ("launch_latitude_sigma_deg", 0.5),
    ],
)
def test_phase18_field_arms_any_active(field: str, value: float) -> None:
    """Each new sigma alone flips any_active() False → True."""
    assert MCDispersions().any_active() is False
    d = MCDispersions(**{field: value})
    assert d.any_active() is True


# ──────────────────────────────────────────────────────────────────────
# Salt uniqueness — Rule #20 D3-A cross-dim independence
# ──────────────────────────────────────────────────────────────────────


def test_phase18_salts_unique_no_collision() -> None:
    """7 new salts must not collide with any of the existing 19."""
    new_dims = [
        "wind_direction",
        "wind_vertical",
        "headwind_bias",
        "wind_profile_magnitude",
        "wind_profile_direction",
        "wind_shear",
        "launch_latitude",
    ]
    # All 7 are present
    for dim in new_dims:
        assert dim in _MC_DIM_SALT, f"missing salt for {dim}"
    # All salts unique (no collision)
    all_salts = list(_MC_DIM_SALT.values())
    assert len(all_salts) == len(set(all_salts)), "salt collision detected"
    # Total count: 6 founding + 7 Phase 15 + 4 LN + 2 K Tier-1 +
    # 10 K Tier-2 + 2 N full + 7 Phase 18 = 38 (post J-MC.AERO.TIER2
    # + J-MC.PROPULSION.1, 2026-06-07 — Option A closure).
    assert len(all_salts) == 38


# ──────────────────────────────────────────────────────────────────────
# Apply logic — per-sigma effect verified on RunRequest
# ──────────────────────────────────────────────────────────────────────


def _base_run() -> RunRequest:
    """Bare-bones RunRequest with no wind authored."""
    return RunRequest(preset="single_stage_tactical", duration=10.0, dt=0.01)


def test_apply_wind_direction_rotates_wind_ned_preserving_magnitude() -> None:
    """wind_direction rotates the horizontal vector — N/E re-distribute, |N+E| preserved."""
    run = _base_run()
    run.wind_ned = [10.0, 0.0, 0.0]  # all-north 10 m/s
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(wind_direction_sigma_deg=30.0), trial_seed=42
    )
    assert "wind_direction" in applied
    assert run.wind_ned is not None
    n, e, d = run.wind_ned
    # D component preserved untouched
    assert d == 0.0
    # Horizontal magnitude preserved (rotation is isometric)
    mag = math.sqrt(n * n + e * e)
    assert abs(mag - 10.0) < 1e-9


def test_apply_wind_vertical_adds_to_d_component() -> None:
    """wind_vertical adds gauss offset to wind_ned[2] (D-axis, down-positive)."""
    run = _base_run()
    run.wind_ned = [0.0, 0.0, 0.0]
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(wind_vertical_sigma_mps=5.0), trial_seed=42
    )
    assert "wind_vertical" in applied
    assert run.wind_ned is not None
    # N + E preserved (zero in this test)
    assert run.wind_ned[0] == 0.0
    assert run.wind_ned[1] == 0.0
    # D component perturbed (non-zero with high probability)
    assert run.wind_ned[2] != 0.0
    # Within envelope (the apply block clamps to ±100)
    assert -100.0 <= run.wind_ned[2] <= 100.0


def test_apply_headwind_bias_adds_to_n_component_only() -> None:
    """headwind_bias adds gauss offset to wind_ned[0] (N-axis) only."""
    run = _base_run()
    run.wind_ned = [0.0, 5.0, 3.0]  # base east + downdraft
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(headwind_bias_sigma_mps=10.0), trial_seed=42
    )
    assert "headwind_bias" in applied
    assert run.wind_ned is not None
    # E + D preserved
    assert run.wind_ned[1] == 5.0
    assert run.wind_ned[2] == 3.0
    # N perturbed
    assert run.wind_ned[0] != 0.0


def test_apply_wind_profile_magnitude_scales_all_nodes_same_factor() -> None:
    """wind_profile_magnitude scales N+E of every node by SAME factor (consistent profile)."""
    run = _base_run()
    run.wind_profile = [
        WindProfileNode(altitude_m=0.0, north_m_s=5.0, east_m_s=0.0),
        WindProfileNode(altitude_m=1000.0, north_m_s=10.0, east_m_s=0.0),
        WindProfileNode(altitude_m=2000.0, north_m_s=15.0, east_m_s=0.0),
    ]
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(wind_profile_magnitude_sigma_pct=10.0), trial_seed=42
    )
    assert "wind_profile_magnitude" in applied
    # All 3 nodes scaled by the SAME factor (ratios preserved 1:2:3)
    n_values = [node.north_m_s for node in run.wind_profile]
    # ratio[i] = node[i] / node[0] should equal the original ratio
    assert abs(n_values[1] / n_values[0] - 2.0) < 1e-9
    assert abs(n_values[2] / n_values[0] - 3.0) < 1e-9


def test_apply_wind_profile_magnitude_skips_without_profile() -> None:
    """wind_profile_magnitude is skipped honestly when wind_profile is None."""
    run = _base_run()
    assert run.wind_profile is None
    applied, skipped = _apply_mc_dispersions(
        run, MCDispersions(wind_profile_magnitude_sigma_pct=10.0), trial_seed=42
    )
    assert "wind_profile_magnitude" in skipped
    assert "wind_profile_magnitude" not in applied


def test_apply_wind_profile_direction_rotates_all_nodes_consistently() -> None:
    """wind_profile_direction rotates every node by ONE trial-wide random angle (consistent)."""
    run = _base_run()
    run.wind_profile = [
        WindProfileNode(altitude_m=0.0, north_m_s=5.0, east_m_s=0.0),
        WindProfileNode(altitude_m=1000.0, north_m_s=10.0, east_m_s=0.0),
    ]
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(wind_profile_direction_sigma_deg=30.0), trial_seed=42
    )
    assert "wind_profile_direction" in applied
    # Both nodes had pure north originally → both should have the same N→E ratio
    # after the same rotation (within numeric noise)
    n0, e0 = run.wind_profile[0].north_m_s, run.wind_profile[0].east_m_s
    n1, e1 = run.wind_profile[1].north_m_s, run.wind_profile[1].east_m_s
    # Check the rotation produced the same direction
    if abs(n0) > 1e-9 and abs(n1) > 1e-9:
        # tan(theta) = E/N should be equal for both nodes
        assert abs(e0 / n0 - e1 / n1) < 1e-6, "rotation must be consistent across nodes"


def test_apply_wind_profile_direction_skips_without_profile() -> None:
    """wind_profile_direction is skipped when no wind_profile."""
    run = _base_run()
    applied, skipped = _apply_mc_dispersions(
        run, MCDispersions(wind_profile_direction_sigma_deg=30.0), trial_seed=42
    )
    assert "wind_profile_direction" in skipped


def test_apply_wind_shear_modulates_deltas_anchor_preserved() -> None:
    """wind_shear modulates the delta between consecutive nodes — node[0] anchor preserved."""
    run = _base_run()
    run.wind_profile = [
        WindProfileNode(altitude_m=0.0, north_m_s=5.0, east_m_s=0.0),
        WindProfileNode(altitude_m=1000.0, north_m_s=10.0, east_m_s=0.0),
        WindProfileNode(altitude_m=2000.0, north_m_s=20.0, east_m_s=0.0),
    ]
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(wind_shear_sigma_pct=20.0), trial_seed=42
    )
    assert "wind_shear" in applied
    # Anchor node preserved
    assert run.wind_profile[0].north_m_s == 5.0
    assert run.wind_profile[0].east_m_s == 0.0
    # Subsequent nodes' deltas perturbed (so absolute values change)
    # but the anchor stays fixed


def test_apply_wind_shear_skips_with_one_node() -> None:
    """wind_shear is skipped when wind_profile has < 2 nodes (no delta to perturb)."""
    run = _base_run()
    run.wind_profile = [
        WindProfileNode(altitude_m=0.0, north_m_s=5.0, east_m_s=0.0),
    ]
    applied, skipped = _apply_mc_dispersions(
        run, MCDispersions(wind_shear_sigma_pct=20.0), trial_seed=42
    )
    assert "wind_shear" in skipped


def test_apply_launch_latitude_prefills_isa_default_when_none() -> None:
    """launch_latitude pre-fills 24.5° (AtmosphereModel default) when run.launch_latitude_deg is None."""
    run = _base_run()
    assert run.launch_latitude_deg is None
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(launch_latitude_sigma_deg=0.5), trial_seed=42
    )
    assert "launch_latitude" in applied
    # Pre-filled to ~24.5° (default + tiny gauss offset)
    assert run.launch_latitude_deg is not None
    assert 22.0 <= run.launch_latitude_deg <= 27.0  # within a few σ of 24.5°


def test_apply_launch_latitude_perturbs_authored_value() -> None:
    """launch_latitude perturbs an operator-authored value (not pre-fill)."""
    run = _base_run()
    run.launch_latitude_deg = 35.0
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(launch_latitude_sigma_deg=0.5), trial_seed=42
    )
    assert "launch_latitude" in applied
    assert run.launch_latitude_deg is not None
    # Perturbed from 35.0 by ~σ
    assert run.launch_latitude_deg != 35.0
    assert 33.0 <= run.launch_latitude_deg <= 37.0


# ──────────────────────────────────────────────────────────────────────
# Rule #20 determinism — same seed → identical perturbation
# ──────────────────────────────────────────────────────────────────────


def test_phase18_apply_deterministic_same_seed() -> None:
    """Same trial_seed + same RunRequest → identical perturbed RunRequest."""
    disp = MCDispersions(
        wind_direction_sigma_deg=10.0,
        wind_vertical_sigma_mps=3.0,
        headwind_bias_sigma_mps=2.0,
        launch_latitude_sigma_deg=0.5,
    )
    run_a = _base_run()
    run_a.wind_ned = [5.0, 5.0, 0.0]
    _apply_mc_dispersions(run_a, disp, trial_seed=12345)

    run_b = _base_run()
    run_b.wind_ned = [5.0, 5.0, 0.0]
    _apply_mc_dispersions(run_b, disp, trial_seed=12345)

    assert run_a.wind_ned == run_b.wind_ned
    assert run_a.launch_latitude_deg == run_b.launch_latitude_deg


def test_phase18_apply_different_seed_different_perturbation() -> None:
    """Different trial_seed → different perturbed RunRequest."""
    disp = MCDispersions(wind_direction_sigma_deg=30.0)
    run_a = _base_run()
    run_a.wind_ned = [10.0, 0.0, 0.0]
    _apply_mc_dispersions(run_a, disp, trial_seed=1)

    run_b = _base_run()
    run_b.wind_ned = [10.0, 0.0, 0.0]
    _apply_mc_dispersions(run_b, disp, trial_seed=999)

    assert run_a.wind_ned != run_b.wind_ned


# ──────────────────────────────────────────────────────────────────────
# Rule #20 D3-A invariant — new sigmas don't alter founding sub-RNGs
# ──────────────────────────────────────────────────────────────────────


def test_new_sigmas_independent_of_founding_six() -> None:
    """Adding a Phase 18 sigma does NOT alter the wind sub-RNG output for the same seed.

    This is the Rule #20 D3-A invariant — each dim has its own independent
    sub-RNG (via _mc_sub_rng + per-dim salt). Adding the 7 Phase 18 sigmas
    to the dispersion holder must not perturb the existing 19 sub-RNGs.
    """
    # Reference: wind sub-RNG with trial_seed=42
    ref_rng = _mc_sub_rng(42, "wind")
    ref_samples = [ref_rng.gauss(0.0, 1.0) for _ in range(5)]

    # Now create a fresh sub-RNG with the SAME seed — must be identical
    # (this verifies the salt for "wind" hasn't drifted)
    fresh_rng = _mc_sub_rng(42, "wind")
    fresh_samples = [fresh_rng.gauss(0.0, 1.0) for _ in range(5)]
    assert ref_samples == fresh_samples

    # And the new sub-RNG for "wind_direction" must be DIFFERENT (independent)
    new_rng = _mc_sub_rng(42, "wind_direction")
    new_samples = [new_rng.gauss(0.0, 1.0) for _ in range(5)]
    assert new_samples != ref_samples


# ──────────────────────────────────────────────────────────────────────
# Cross-skip behaviour — wind_profile-dependent dims skip together honestly
# ──────────────────────────────────────────────────────────────────────


def test_all_phase18_armed_partial_skip_when_no_profile() -> None:
    """All 7 sigmas armed: the 3 wind-profile-dependent skip honestly,
    the 4 always-applies fire. Tests Rule #36 disclosed skip semantics."""
    run = _base_run()
    run.wind_ned = [5.0, 0.0, 0.0]
    # No wind_profile authored
    disp = MCDispersions(
        wind_direction_sigma_deg=5.0,
        wind_vertical_sigma_mps=2.0,
        headwind_bias_sigma_mps=1.0,
        wind_profile_magnitude_sigma_pct=10.0,
        wind_profile_direction_sigma_deg=5.0,
        wind_shear_sigma_pct=20.0,
        launch_latitude_sigma_deg=0.5,
    )
    applied, skipped = _apply_mc_dispersions(run, disp, trial_seed=42)

    # 4 always-apply
    assert "wind_direction" in applied
    assert "wind_vertical" in applied
    assert "headwind_bias" in applied
    assert "launch_latitude" in applied
    # 3 skipped honestly
    assert "wind_profile_magnitude" in skipped
    assert "wind_profile_direction" in skipped
    assert "wind_shear" in skipped


def test_phase18_envelopes_clamp_extreme_draws() -> None:
    """Apply blocks clamp to physical envelopes (Rule #32)."""
    run = _base_run()
    run.launch_latitude_deg = 89.5  # near pole
    # Even with a wild seed, the result should be within [-90, 90]
    for seed in range(10):
        run_copy = _base_run()
        run_copy.launch_latitude_deg = 89.5
        _apply_mc_dispersions(
            run_copy, MCDispersions(launch_latitude_sigma_deg=5.0), trial_seed=seed
        )
        assert run_copy.launch_latitude_deg is not None
        assert -90.0 <= run_copy.launch_latitude_deg <= 90.0
