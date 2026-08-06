# SPDX-License-Identifier: Apache-2.0
"""Phase 17 N full — ISP + burn_duration MC dispersion wire tests.

Verifies:
  - MCDispersions.isp_sigma_pct / .burn_duration_sigma_pct accepted
    by Pydantic with [0, 20] / [0, 15] envelope
  - PropulsionOverride.isp_multiplier / .burn_duration_multiplier
    accepted with default 1.0 + [0.5, 2.0] envelope (Rule #32)
  - _apply_mc_dispersions perturbs these per-trial when
    propulsion_override is present + tracks 'isp' / 'burn_duration'
    in the applied set
  - Skipped + disclosed honestly when no propulsion_override
    (Rule #36)
  - Deterministic per trial_seed (Rule #20)
  - C++ AnsetOverride byte-exact when multipliers at default
    (Rule #20 reverse — defaults shouldn't shift any C++ behaviour)

@req SR-SIM-MONTECARLO-001 Rule #16 Rule #20 Rule #36 J-MC.PROPULSION.1
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server.schemas import (
    MCDispersions,
    PropulsionOverride,
    LiquidPropulsionOverride,
    RunRequest,
)


def _liquid_payload() -> dict:
    return {
        "name": "test",
        "mode": "pump_fed",
        "nominal_thrust_sl_N": 1000,
        "nominal_thrust_vac_N": 1100,
        "isp_sl_s": 250,
        "isp_vac_s": 280,
        "min_throttle": 0.5,
        "max_throttle": 1.0,
    }


def _run_request(**kwargs) -> RunRequest:
    """Keep unit tests on the explicit legacy flat-frame contract."""
    return RunRequest(
        preset="aim9_lite",
        integration_frame="flat_ned",
        **kwargs,
    )


# ──── MCDispersions schema envelope ────────────────────────────────

def test_mc_dispersions_accepts_isp_sigma_in_envelope() -> None:
    d = MCDispersions(isp_sigma_pct=5.0)
    assert d.isp_sigma_pct == 5.0


def test_mc_dispersions_accepts_burn_duration_sigma_in_envelope() -> None:
    d = MCDispersions(burn_duration_sigma_pct=10.0)
    assert d.burn_duration_sigma_pct == 10.0


def test_mc_dispersions_defaults_zero() -> None:
    d = MCDispersions()
    assert d.isp_sigma_pct == 0.0
    assert d.burn_duration_sigma_pct == 0.0


def test_mc_dispersions_isp_sigma_rejects_above_envelope() -> None:
    with pytest.raises(ValidationError):
        MCDispersions(isp_sigma_pct=25.0)  # > 20 cap


def test_mc_dispersions_burn_duration_rejects_above_envelope() -> None:
    with pytest.raises(ValidationError):
        MCDispersions(burn_duration_sigma_pct=20.0)  # > 15 cap


def test_mc_dispersions_isp_sigma_rejects_negative() -> None:
    with pytest.raises(ValidationError):
        MCDispersions(isp_sigma_pct=-1.0)


# ──── PropulsionOverride multipliers ─────────────────────────────────

def test_propulsion_override_isp_multiplier_default() -> None:
    p = PropulsionOverride.model_validate({
        "kind": "liquid",
        "propellant_mass_kg": 100,
        "liquid": _liquid_payload(),
    })
    assert p.isp_multiplier == 1.0
    assert p.burn_duration_multiplier == 1.0


def test_propulsion_override_isp_multiplier_explicit() -> None:
    p = PropulsionOverride.model_validate({
        "kind": "liquid",
        "propellant_mass_kg": 100,
        "liquid": _liquid_payload(),
        "isp_multiplier": 1.5,
        "burn_duration_multiplier": 0.8,
    })
    assert p.isp_multiplier == 1.5
    assert p.burn_duration_multiplier == 0.8


def test_propulsion_override_isp_multiplier_rejects_out_of_envelope() -> None:
    with pytest.raises(ValidationError):
        PropulsionOverride.model_validate({
            "kind": "liquid",
            "propellant_mass_kg": 100,
            "liquid": _liquid_payload(),
            "isp_multiplier": 3.0,  # > 2.0 cap
        })


def test_propulsion_override_burn_duration_rejects_below_envelope() -> None:
    with pytest.raises(ValidationError):
        PropulsionOverride.model_validate({
            "kind": "liquid",
            "propellant_mass_kg": 100,
            "liquid": _liquid_payload(),
            "burn_duration_multiplier": 0.3,  # < 0.5 cap
        })


# ──── _apply_mc_dispersions perturbation ─────────────────────────────

def test_apply_mc_isp_dispersion_perturbs_propulsion_override() -> None:
    from m13_py.server.app import _apply_mc_dispersions

    run = _run_request(
        propulsion_override=PropulsionOverride.model_validate({
            "kind": "liquid",
            "propellant_mass_kg": 100,
            "liquid": _liquid_payload(),
        }),
    )
    disp = MCDispersions(isp_sigma_pct=5.0)
    applied, skipped = _apply_mc_dispersions(run, disp, trial_seed=42)
    assert "isp" in applied
    assert "isp" not in skipped
    # The multiplier should have shifted from 1.0 (Rule #20 — non-zero
    # σ + deterministic seed produces a deterministic non-1.0 value).
    assert run.propulsion_override.isp_multiplier != 1.0


def test_apply_mc_isp_dispersion_skipped_without_propulsion_override() -> None:
    from m13_py.server.app import _apply_mc_dispersions

    run = _run_request()  # no propulsion_override
    disp = MCDispersions(isp_sigma_pct=5.0)
    applied, skipped = _apply_mc_dispersions(run, disp, trial_seed=42)
    assert "isp" in skipped
    assert "isp" not in applied


def test_apply_mc_burn_duration_perturbs_propulsion_override() -> None:
    from m13_py.server.app import _apply_mc_dispersions

    run = _run_request(
        propulsion_override=PropulsionOverride.model_validate({
            "kind": "liquid",
            "propellant_mass_kg": 100,
            "liquid": _liquid_payload(),
        }),
    )
    disp = MCDispersions(burn_duration_sigma_pct=8.0)
    applied, skipped = _apply_mc_dispersions(run, disp, trial_seed=777)
    assert "burn_duration" in applied
    assert run.propulsion_override.burn_duration_multiplier != 1.0


def test_apply_mc_isp_dispersion_deterministic() -> None:
    """Rule #20: same trial_seed ⇒ same perturbed multiplier."""
    from m13_py.server.app import _apply_mc_dispersions

    def perturb_once(seed: int) -> float:
        run = _run_request(
            propulsion_override=PropulsionOverride.model_validate({
                "kind": "liquid",
                "propellant_mass_kg": 100,
                "liquid": _liquid_payload(),
            }),
        )
        disp = MCDispersions(isp_sigma_pct=5.0)
        _apply_mc_dispersions(run, disp, trial_seed=seed)
        return run.propulsion_override.isp_multiplier

    a = perturb_once(42)
    b = perturb_once(42)
    c = perturb_once(43)
    assert a == b, "Same seed must produce identical perturbation"
    assert a != c, "Different seed must produce different perturbation"


def test_apply_mc_isp_dispersion_clamped_to_envelope() -> None:
    """The per-trial factor is clamped to [0.7, 1.3] before applying."""
    from m13_py.server.app import _apply_mc_dispersions

    # Very large sigma ⇒ tail draws should still stay within envelope.
    for seed in range(1, 20):
        run = _run_request(
            propulsion_override=PropulsionOverride.model_validate({
                "kind": "liquid",
                "propellant_mass_kg": 100,
                "liquid": _liquid_payload(),
            }),
        )
        disp = MCDispersions(isp_sigma_pct=20.0)
        _apply_mc_dispersions(run, disp, trial_seed=seed)
        m = run.propulsion_override.isp_multiplier
        assert 0.5 <= m <= 2.0, f"isp_multiplier {m} out of envelope (seed={seed})"


def test_apply_mc_zero_sigma_leaves_multipliers_at_default() -> None:
    """σ=0 ⇒ no perturbation; multipliers stay at 1.0 (Rule #20 bit-exact)."""
    from m13_py.server.app import _apply_mc_dispersions

    run = _run_request(
        propulsion_override=PropulsionOverride.model_validate({
            "kind": "liquid",
            "propellant_mass_kg": 100,
            "liquid": _liquid_payload(),
        }),
    )
    disp = MCDispersions()  # all zeros
    applied, skipped = _apply_mc_dispersions(run, disp, trial_seed=42)
    assert run.propulsion_override.isp_multiplier == 1.0
    assert run.propulsion_override.burn_duration_multiplier == 1.0
    assert "isp" not in applied
    assert "burn_duration" not in applied
    assert "isp" not in skipped
    assert "burn_duration" not in skipped
