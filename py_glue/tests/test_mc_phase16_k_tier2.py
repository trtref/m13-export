# SPDX-License-Identifier: Apache-2.0
"""Phase 16 K Tier-2 — 10 new aero MC dispersions wire tests.

Verifies:
  - 10 new MCDispersions sigma fields accepted with their envelopes
  - 10 new RunRequest multiplier fields default to identity (1.0 / 0.0)
  - 10 _apply_mc_dispersions blocks perturb the matching RunRequest field
  - 10 SALT entries are unique (Rule #20 decorrelation)
  - σ=0 ⇒ multipliers stay at default (Rule #20 bit-exact baseline)
  - Deterministic per trial_seed (Rule #20)
  - Each perturbation clamped to its physical envelope

The full `_make_aero` builder wiring is closed by
J-MC.AERO.TIER2.WIRE; the apply blocks below pin the request-level
portion while the downstream behavioral suites pin C++ consumption.

@req SR-SIM-MONTECARLO-001 Rule #16 Rule #20 Rule #36 J-MC.AERO.TIER2
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server.schemas import MCDispersions, RunRequest


# All 10 Tier-2 sigma fields + their target RunRequest multiplier fields.
TIER2_DIMS = [
    ("cy_beta_sigma_pct", "cy_multiplier", "cy_beta"),
    ("cl_p_sigma_pct", "clp_multiplier", "cl_p"),
    ("cn_r_sigma_pct", "cnr_multiplier", "cn_r"),
    ("cn_delta_sigma_pct", "cn_delta_multiplier", "cn_delta"),
    ("cm_delta_sigma_pct", "cm_delta_multiplier", "cm_delta"),
    # cp_shift is special: additive offset (m), not multiplicative factor
    ("magnus_sigma_pct", "magnus_multiplier", "magnus"),
    ("base_drag_sigma_pct", "base_drag_multiplier", "base_drag"),
    ("compressibility_sigma_pct", "compressibility_multiplier", "compressibility"),
    ("fin_effectiveness_sigma_pct", "fin_effectiveness_multiplier", "fin_effectiveness"),
]


def _run_request(**kwargs) -> RunRequest:
    """Keep unit tests on the explicit legacy flat-frame contract."""
    return RunRequest(
        preset="aim9_lite",
        integration_frame="flat_ned",
        **kwargs,
    )


# ──── MCDispersions schema acceptance ────────────────────────────────

@pytest.mark.parametrize("sigma_field, _mult_field, _canonical", TIER2_DIMS + [
    ("cp_shift_sigma_m", "cp_shift_m", "cp_shift"),
])
def test_mc_dispersions_accepts_tier2_sigma(sigma_field: str, _mult_field: str, _canonical: str) -> None:
    # Use a small in-envelope value for all dims (cp_shift_sigma_m caps at 0.5).
    val = 0.1
    d = MCDispersions(**{sigma_field: val})
    assert getattr(d, sigma_field) == val


def test_mc_dispersions_defaults_zero_for_all_tier2() -> None:
    d = MCDispersions()
    for sigma_field, _, _ in TIER2_DIMS:
        assert getattr(d, sigma_field) == 0.0, f"{sigma_field} default not 0"
    assert d.cp_shift_sigma_m == 0.0


@pytest.mark.parametrize("sigma_field, _mult, _can", TIER2_DIMS)
def test_mc_dispersions_tier2_rejects_above_envelope(sigma_field: str, _mult: str, _can: str) -> None:
    with pytest.raises(ValidationError):
        MCDispersions(**{sigma_field: 100.0})  # all 9 multiplier sigmas cap at 50


def test_mc_dispersions_cp_shift_sigma_m_rejects_above_envelope() -> None:
    with pytest.raises(ValidationError):
        MCDispersions(cp_shift_sigma_m=1.0)  # caps at 0.5 m


# ──── RunRequest multiplier defaults ─────────────────────────────────

@pytest.mark.parametrize("_sigma_field, mult_field, _canonical", TIER2_DIMS)
def test_run_request_tier2_multipliers_default_to_one(_sigma_field: str, mult_field: str, _canonical: str) -> None:
    r = _run_request()
    assert getattr(r, mult_field) == 1.0, f"{mult_field} default not 1.0"


def test_run_request_cp_shift_m_defaults_to_zero() -> None:
    r = _run_request()
    assert r.cp_shift_m == 0.0


@pytest.mark.parametrize("_sigma_field, mult_field, _canonical", TIER2_DIMS)
def test_run_request_tier2_multipliers_envelope(_sigma_field: str, mult_field: str, _canonical: str) -> None:
    """Each multiplier accepts [0.1, 10.0]; out-of-band rejected."""
    r = _run_request(**{mult_field: 5.0})
    assert getattr(r, mult_field) == 5.0
    with pytest.raises(ValidationError):
        _run_request(**{mult_field: 15.0})


# ──── _apply_mc_dispersions perturbation ─────────────────────────────

@pytest.mark.parametrize("sigma_field, mult_field, canonical", TIER2_DIMS)
def test_apply_mc_tier2_perturbs_multiplier(sigma_field: str, mult_field: str, canonical: str) -> None:
    from m13_py.server.app import _apply_mc_dispersions

    run = _run_request()
    disp = MCDispersions(**{sigma_field: 5.0})
    applied, skipped = _apply_mc_dispersions(run, disp, trial_seed=42)
    assert canonical in applied
    assert canonical not in skipped
    # Multiplier should have shifted from 1.0
    assert getattr(run, mult_field) != 1.0, f"{mult_field} not perturbed"


def test_apply_mc_cp_shift_perturbs_offset() -> None:
    from m13_py.server.app import _apply_mc_dispersions

    run = _run_request()
    disp = MCDispersions(cp_shift_sigma_m=0.05)
    applied, _ = _apply_mc_dispersions(run, disp, trial_seed=42)
    assert "cp_shift" in applied
    assert run.cp_shift_m != 0.0


@pytest.mark.parametrize("sigma_field, mult_field, _can", TIER2_DIMS)
def test_apply_mc_tier2_zero_sigma_is_no_op(sigma_field: str, mult_field: str, _can: str) -> None:
    """σ=0 ⇒ multiplier stays at default (Rule #20 bit-exact)."""
    from m13_py.server.app import _apply_mc_dispersions

    run = _run_request()
    disp = MCDispersions()  # all zeros
    _apply_mc_dispersions(run, disp, trial_seed=42)
    assert getattr(run, mult_field) == 1.0, f"{mult_field} drifted from 1.0"


def test_apply_mc_tier2_deterministic() -> None:
    """Rule #20: same trial_seed ⇒ identical perturbation across all 10 dims."""
    from m13_py.server.app import _apply_mc_dispersions

    def perturb_all(seed: int) -> dict:
        run = _run_request()
        disp = MCDispersions(
            cy_beta_sigma_pct=5.0,
            cl_p_sigma_pct=5.0,
            cn_r_sigma_pct=5.0,
            cn_delta_sigma_pct=5.0,
            cm_delta_sigma_pct=5.0,
            cp_shift_sigma_m=0.05,
            magnus_sigma_pct=5.0,
            base_drag_sigma_pct=5.0,
            compressibility_sigma_pct=5.0,
            fin_effectiveness_sigma_pct=5.0,
        )
        _apply_mc_dispersions(run, disp, trial_seed=seed)
        return {f: getattr(run, f) for _, f, _ in TIER2_DIMS} | {"cp_shift_m": run.cp_shift_m}

    a = perturb_all(42)
    b = perturb_all(42)
    c = perturb_all(43)
    assert a == b, "Same seed must produce identical multipliers"
    # Different seed should differ on at least one dim
    assert a != c, "Different seeds should diverge"


def test_apply_mc_tier2_clamped_to_multiplier_envelope() -> None:
    """All multiplier dispersions clamped within [0.5, 1.5] per-trial factor."""
    from m13_py.server.app import _apply_mc_dispersions

    for seed in range(1, 30):
        run = _run_request()
        disp = MCDispersions(cy_beta_sigma_pct=50.0)  # max sigma
        _apply_mc_dispersions(run, disp, trial_seed=seed)
        assert 0.5 <= run.cy_multiplier <= 1.5, f"cy_multiplier {run.cy_multiplier} out of clamp (seed={seed})"


# ──── _MC_DIM_SALT uniqueness (Rule #20 decorrelation) ───────────────

def test_mc_dim_salt_includes_all_tier2_dims() -> None:
    from m13_py.server.app import _MC_DIM_SALT

    expected_dims = [c for _, _, c in TIER2_DIMS] + ["cp_shift"]
    for dim in expected_dims:
        assert dim in _MC_DIM_SALT, f"Missing _MC_DIM_SALT entry: {dim}"


def test_mc_dim_salt_tier2_values_unique() -> None:
    """All SALT values must be unique (Rule #20 decorrelation)."""
    from m13_py.server.app import _MC_DIM_SALT

    values = list(_MC_DIM_SALT.values())
    assert len(values) == len(set(values)), "Duplicate SALT values detected"
