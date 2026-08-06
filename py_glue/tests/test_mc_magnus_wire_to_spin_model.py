# SPDX-License-Identifier: Apache-2.0
"""J-MC.AERO.TIER2.MAGNUS-WIRE wire-level integration tests (2026-06-07).

Closes the «captured-but-inert» honest gap left by Phase 16 K Tier-2
(J-FAULT.16.K-TIER2 + J-MC.AERO.TIER2.WIRE): the
`AerodynamicsConfig.Magnus_multiplier` field exists and ships through
the aero path, but Magnus moment is computed in SpinStabilizationModel,
not in AerodynamicsModel. Pre-J-MC.AERO.TIER2.MAGNUS-WIRE the
RunRequest.magnus_multiplier value was lost at this hop — every MC
trial that perturbed it produced bit-exact identical Magnus output.

Post-fix the wire is:
  RunRequest.magnus_multiplier
    → app.run_sim
    → build_simulator_with_aero_report(user_magnus_multiplier=...)
    → _build_spin_model(magnus_multiplier=...)
    → SpinStabilizationSpec.magnus_multiplier
    → SpinStabilizationModel::evaluate() scales (C_Y_p, C_Z_p) by
      this multiplier before calling magnus_force_body()

This file verifies each hop independently and the end-to-end
behavioral scaling.

@req SR-SIM-MONTECARLO-001 SR-AER-SPIN-005 Rule #16 Rule #20 Rule #36
"""
from __future__ import annotations

import inspect
import math
from pathlib import Path

import numpy as np
import pytest


# ── Layer 1: C++ SpinStabilizationSpec pybind exposure ─────────────


def test_pybind_spin_spec_exposes_magnus_multiplier() -> None:
    """Layer 1 contract: pybind exposes the new field so callers can set
    it from Python."""
    import m13_py
    spec = m13_py.spin.SpinStabilizationSpec()
    # Default is 1.0 (bit-exact identity).
    assert spec.magnus_multiplier == pytest.approx(1.0, rel=1e-12)
    # Field is writeable.
    spec.magnus_multiplier = 2.5
    assert spec.magnus_multiplier == pytest.approx(2.5, rel=1e-12)


def test_pybind_spin_spec_default_keeps_legacy_bit_exact() -> None:
    """A freshly constructed spec uses 1.0 → bit-exact pre-fix."""
    import m13_py
    spec = m13_py.spin.SpinStabilizationSpec()
    assert spec.magnus_multiplier == 1.0


# ── Layer 2: SpinStabilizationModel ctor envelope enforcement ──────


@pytest.mark.parametrize("bad_value", [-1.0, 0.0, 0.05, 11.0, 100.0])
def test_pybind_spin_model_rejects_out_of_envelope_multiplier(bad_value: float) -> None:
    """C++ ctor enforces [0.1, 10.0] envelope (Rule #13 fail loud)."""
    import m13_py
    spec = m13_py.spin.SpinStabilizationSpec()
    spec.body_diameter_m = 0.10
    spec.I_x_kg_m2 = 0.05
    spec.I_y_kg_m2 = 0.5
    spec.magnus_multiplier = bad_value
    with pytest.raises((ValueError, RuntimeError)):
        m13_py.spin.SpinStabilizationModel(spec)


@pytest.mark.parametrize("good_value", [0.1, 0.5, 1.0, 1.5, 5.0, 10.0])
def test_pybind_spin_model_accepts_in_envelope_multiplier(good_value: float) -> None:
    """Boundary + interior values all accepted."""
    import m13_py
    spec = m13_py.spin.SpinStabilizationSpec()
    spec.body_diameter_m = 0.10
    spec.I_x_kg_m2 = 0.05
    spec.I_y_kg_m2 = 0.5
    spec.magnus_multiplier = good_value
    model = m13_py.spin.SpinStabilizationModel(spec)
    assert model.spec.magnus_multiplier == pytest.approx(good_value, rel=1e-12)


# ── Layer 1 behavior: Magnus force scales with the multiplier ──────


def _build_spin_model(multiplier: float):
    import m13_py
    spec = m13_py.spin.SpinStabilizationSpec()
    spec.name = "test"
    spec.body_diameter_m = 0.10
    spec.reference_area_m2 = 0.0  # auto-derived
    spec.I_x_kg_m2 = 0.05
    spec.I_y_kg_m2 = 0.50
    spec.magnus_coeff_y_per_rad = 0.20
    spec.magnus_coeff_z_per_rad = 0.20
    spec.pitching_moment_coeff_alpha = 2.5
    spec.rolling_damping_coeff = -0.05
    spec.magnus_multiplier = multiplier
    return m13_py.spin.SpinStabilizationModel(spec)


def _nominal_inputs():
    import m13_py
    inp = m13_py.spin.SpinStabilizationInputs()
    inp.omega_spin_rad_s = 50.0 * 2.0 * math.pi  # 50 rev/s
    inp.sideslip_rad = 0.05
    inp.airspeed_m_s = 270.0
    inp.dynamic_pressure_pa = 0.5 * 1.225 * 270.0 * 270.0
    inp.applied_torque_y_Nm = 0.0
    inp.applied_torque_z_Nm = 0.0
    return inp


def test_magnus_multiplier_scales_y_force_linearly() -> None:
    """multiplier=2.0 ⇒ |F_Y| doubles within ULP (linear scaling)."""
    base = _build_spin_model(1.0)
    high = _build_spin_model(2.0)
    inp = _nominal_inputs()
    inp.sideslip_rad = 0.0  # Y-component depends only on multiplier
    s_base = base.evaluate(inp)
    s_high = high.evaluate(inp)
    assert s_base.magnus_force_body_N[1] != 0.0
    assert s_high.magnus_force_body_N[1] == pytest.approx(
        2.0 * s_base.magnus_force_body_N[1], rel=1e-12,
    )


def test_magnus_multiplier_scales_z_force_linearly() -> None:
    """multiplier=3.0 ⇒ |F_Z| triples within ULP (linear scaling with
    sideslip)."""
    base = _build_spin_model(1.0)
    high = _build_spin_model(3.0)
    inp = _nominal_inputs()
    s_base = base.evaluate(inp)
    s_high = high.evaluate(inp)
    assert s_base.magnus_force_body_N[2] != 0.0
    assert s_high.magnus_force_body_N[2] == pytest.approx(
        3.0 * s_base.magnus_force_body_N[2], rel=1e-12,
    )


def test_magnus_multiplier_default_is_bit_exact_identity() -> None:
    """Default model + an explicit multiplier=1.0 model produce
    byte-for-byte identical Magnus output (Rule #20)."""
    import m13_py
    spec_default = m13_py.spin.SpinStabilizationSpec()
    spec_default.body_diameter_m = 0.10
    spec_default.I_x_kg_m2 = 0.05
    spec_default.I_y_kg_m2 = 0.5
    # No magnus_multiplier set → default 1.0
    default_model = m13_py.spin.SpinStabilizationModel(spec_default)
    explicit_model = _build_spin_model(1.0)
    inp = _nominal_inputs()
    s_def = default_model.evaluate(inp)
    s_exp = explicit_model.evaluate(inp)
    # Both magnus components must match.
    assert s_def.magnus_force_body_N[1] == s_exp.magnus_force_body_N[1]
    assert s_def.magnus_force_body_N[2] == s_exp.magnus_force_body_N[2]


def test_magnus_multiplier_does_not_affect_precession() -> None:
    """The multiplier scales ONLY Magnus force. Precession rate
    unchanged."""
    base = _build_spin_model(1.0)
    scaled = _build_spin_model(5.0)
    inp = _nominal_inputs()
    inp.applied_torque_y_Nm = 1.0
    s_base = base.evaluate(inp)
    s_scaled = scaled.evaluate(inp)
    # Precession unchanged
    assert s_base.precession_omega_body_rad_s[1] == s_scaled.precession_omega_body_rad_s[1]
    assert s_base.precession_omega_body_rad_s[2] == s_scaled.precession_omega_body_rad_s[2]
    # Spin decay unchanged
    assert s_base.spin_decay_rate_rad_s2 == s_scaled.spin_decay_rate_rad_s2


# ── Layer 2: _build_spin_model signature + behavior ────────────────


def test_build_spin_model_signature_has_magnus_multiplier_kwarg() -> None:
    """presets._build_spin_model accepts the magnus_multiplier kwarg."""
    from m13_py.server import presets
    sig = inspect.signature(presets._build_spin_model)
    assert "magnus_multiplier" in sig.parameters, (
        "_build_spin_model missing magnus_multiplier — the spin model "
        "won't see the Phase 16 K Tier-2 dispersion knob."
    )
    # Default is 1.0 (Rule #20 bit-exact).
    assert sig.parameters["magnus_multiplier"].default == 1.0


def test_build_spin_model_default_kwarg_keeps_legacy_bit_exact() -> None:
    """Calling _build_spin_model without magnus_multiplier kwarg keeps
    spec.magnus_multiplier at 1.0 (Rule #20)."""
    from m13_py.server import presets
    model = presets._build_spin_model(
        body_diameter_m=0.10,
        magnus_coefficient=0.20,
        rolling_damping_coefficient=-0.05,
    )
    assert model.spec.magnus_multiplier == 1.0


def test_build_spin_model_propagates_kwarg_to_spec() -> None:
    """Passing magnus_multiplier=X sets spec.magnus_multiplier = X."""
    from m13_py.server import presets
    model = presets._build_spin_model(
        body_diameter_m=0.10,
        magnus_coefficient=0.20,
        rolling_damping_coefficient=-0.05,
        magnus_multiplier=2.5,
    )
    assert model.spec.magnus_multiplier == pytest.approx(2.5, rel=1e-12)


# ── Layer 3: build_simulator_with_aero_report forwards to spin builder


def test_build_simulator_with_aero_report_forwards_magnus_multiplier_to_spin() -> None:
    """End-to-end: the simulator's spin model receives the multiplier
    from build_simulator_with_aero_report."""
    from m13_py.server import presets

    sim_baseline, _, _ = presets.build_simulator_with_aero_report(
        preset_name="aim9_lite",
        dt=0.01, duration=1.0, history_min_dt=0.1,
        stabilization_mode="spin",
        spin_body_diameter_m=0.127,
        spin_magnus_coefficient=0.30,
        spin_rolling_damping_coefficient=-0.001,
        # No user_magnus_multiplier → default 1.0
    )
    sim_scaled, _, _ = presets.build_simulator_with_aero_report(
        preset_name="aim9_lite",
        dt=0.01, duration=1.0, history_min_dt=0.1,
        stabilization_mode="spin",
        spin_body_diameter_m=0.127,
        spin_magnus_coefficient=0.30,
        spin_rolling_damping_coefficient=-0.001,
        user_magnus_multiplier=2.0,
    )
    # Both simulators must have a spin_model attached.
    assert sim_baseline.spin_model is not None
    assert sim_scaled.spin_model is not None
    # The spec on the scaled simulator must carry the multiplier.
    assert sim_baseline.spin_model.spec.magnus_multiplier == 1.0
    assert sim_scaled.spin_model.spec.magnus_multiplier == pytest.approx(2.0, rel=1e-12)


def test_build_simulator_with_aero_report_default_keeps_spin_magnus_bit_exact() -> None:
    """No user_magnus_multiplier kwarg → spec.magnus_multiplier=1.0
    (Rule #20 bit-exact)."""
    from m13_py.server import presets
    sim, _, _ = presets.build_simulator_with_aero_report(
        preset_name="aim9_lite",
        dt=0.01, duration=1.0, history_min_dt=0.1,
        stabilization_mode="spin",
        spin_body_diameter_m=0.127,
    )
    assert sim.spin_model is not None
    assert sim.spin_model.spec.magnus_multiplier == 1.0


def test_build_simulator_with_aero_report_rejects_bad_envelope_via_cpp_ctor() -> None:
    """Out-of-envelope value reaches the C++ ctor (via _make_aero's
    Python validator on the aero side AND via the C++ spin model ctor).
    Either layer must raise — both is fine."""
    from m13_py.server import presets
    with pytest.raises((ValueError, RuntimeError)):
        presets.build_simulator_with_aero_report(
            preset_name="aim9_lite",
            dt=0.01, duration=1.0, history_min_dt=0.1,
            stabilization_mode="spin",
            spin_body_diameter_m=0.127,
            user_magnus_multiplier=11.0,  # above envelope
        )


# ── Layer 4: app.py source-text guard ──────────────────────────────


def _read_app_source() -> str:
    return (Path(__file__).resolve().parents[1] / "m13_py" / "server" / "app.py").read_text(encoding="utf-8")


def test_app_run_sim_forwards_magnus_multiplier_to_build() -> None:
    """app.run_sim still forwards req.magnus_multiplier (Tier-2 wire
    test already covers this — duplicated here for the Magnus closure
    record + grep-ability)."""
    src = _read_app_source()
    assert "user_magnus_multiplier=req.magnus_multiplier" in src, (
        "app.py::run_sim doesn't forward 'user_magnus_multiplier=req.magnus_multiplier' "
        "— the operator's MC Magnus dispersion stops at the Pydantic boundary."
    )


# ── Compositionality: Magnus + Tier-2 multipliers don't alias ──────


def test_magnus_multiplier_compose_with_tier2_aero_multipliers() -> None:
    """Setting magnus_multiplier alongside the 9 Tier-2 aero multipliers
    must reach the spin model independently (no kwarg shadowing)."""
    from m13_py.server import presets
    sim, _, _ = presets.build_simulator_with_aero_report(
        preset_name="aim9_lite",
        dt=0.01, duration=1.0, history_min_dt=0.1,
        stabilization_mode="spin",
        spin_body_diameter_m=0.127,
        user_cy_multiplier=1.2,
        user_clp_multiplier=0.8,
        user_cnr_multiplier=1.5,
        user_cn_delta_multiplier=0.7,
        user_cm_delta_multiplier=1.1,
        user_cp_shift_m=0.05,
        user_magnus_multiplier=1.7,
        user_base_drag_multiplier=0.9,
        user_compressibility_multiplier=1.3,
        user_fin_effectiveness_multiplier=0.95,
    )
    assert sim.spin_model is not None
    assert sim.spin_model.spec.magnus_multiplier == pytest.approx(1.7, rel=1e-12)
