"""J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 (Phase 3 founding) — Python
wire-level tests for the engine fault injection chain:

    Pydantic boundary (_FaultFlameout + _FaultCombustionInstability +
                       EngineFaultInjection holder)
        → engine_resolver.build_engine_fault_config
            → m13_py.engine.EngineFaultConfig (pybind POD)
                → Simulator.set_engine_fault_config (binding)
                    → C++ EngineFaultManager + injectors

Mirror of test_actuator_fault_injection.py (Phase 2 sibling) + test_pogo_
fault.py (Phase 3 sibling). Each test exercises one essential invariant
from the founding session (Rule #29 essentials #1 adversarial + #4 wire-
level schema + #6 fault-injection).
"""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from m13_py.server.engine_resolver import build_engine_fault_config
from m13_py.server.gnc_config import (
    EngineFaultInjection,
    _FaultCombustionInstability,
    _FaultFlameout,
    _FaultNozzleBurnThrough,  # J-FAULT.3.3 (C.5)
    _FaultThrustAsymmetry,  # J-FAULT.3.2 (C.4)
    _FaultThrustScale,       # J-FAULT.3.2 (C.2/C.3)
)


# =====================================================================
# Pydantic boundary — _FaultFlameout
# =====================================================================


class TestFaultFlameout:
    """Pydantic validators for the C.1 flameout sub-fault."""

    def test_accepts_canonical(self) -> None:
        f = _FaultFlameout(tStartS=5.0)
        assert f.t_start_s == 5.0

    def test_accepts_t_start_zero(self) -> None:
        # 0 = legitimate "flameout at ignition" scenario.
        f = _FaultFlameout(tStartS=0.0)
        assert f.t_start_s == 0.0

    def test_rejects_negative_t_start(self) -> None:
        with pytest.raises(ValidationError, match="greater than or equal to 0"):
            _FaultFlameout(tStartS=-0.1)

    def test_rejects_nan_t_start(self) -> None:
        # NaN trips Pydantic's ge=0 first (NaN comparisons are false ⇒
        # `nan >= 0` is False ⇒ "greater than or equal to 0" message).
        # The custom `_t_start_is_finite` validator is the belt-and-
        # suspenders second layer that catches it if Pydantic's bound
        # check ever relaxes.
        with pytest.raises(ValidationError):
            _FaultFlameout(tStartS=math.nan)

    def test_rejects_inf_t_start(self) -> None:
        # +Inf passes ge=0 (it IS ≥ 0) but fails our `_t_start_is_finite`
        # validator. Loud refusal at the boundary.
        with pytest.raises(ValidationError, match="finite"):
            _FaultFlameout(tStartS=math.inf)


# =====================================================================
# Pydantic boundary — _FaultCombustionInstability
# =====================================================================


class TestFaultCombustionInstability:
    """Pydantic validators for the C.7 combustion_instability sub-fault."""

    def test_accepts_canonical(self) -> None:
        f = _FaultCombustionInstability(
            tStartS=1.0,
            tEndS=3.0,
            frequencyHz=500.0,
            amplitudePct=0.10,
            noiseSigmaPct=0.02,
        )
        assert f.t_start_s == 1.0
        assert f.t_end_s == 3.0
        assert f.frequency_hz == 500.0
        assert f.amplitude_pct == 0.10
        assert f.noise_sigma_pct == 0.02

    def test_accepts_persistent_t_end_zero(self) -> None:
        # t_end = 0 = persistent (no end time).
        f = _FaultCombustionInstability(
            tStartS=0.5, tEndS=0.0, frequencyHz=200.0,
            amplitudePct=0.05, noiseSigmaPct=0.0,
        )
        assert f.t_end_s == 0.0

    def test_rejects_inverted_window(self) -> None:
        # t_end < t_start when t_end > 0 ⇒ rejected.
        with pytest.raises(ValidationError, match="t_end_s must be >= t_start_s"):
            _FaultCombustionInstability(
                tStartS=3.0,
                tEndS=1.0,
                frequencyHz=500.0,
                amplitudePct=0.10,
                noiseSigmaPct=0.02,
            )

    def test_rejects_zero_frequency(self) -> None:
        # frequency_hz must be > 0 (gt=0).
        with pytest.raises(ValidationError):
            _FaultCombustionInstability(
                tStartS=0.0,
                tEndS=0.0,
                frequencyHz=0.0,
                amplitudePct=0.05,
                noiseSigmaPct=0.0,
            )

    def test_rejects_excessive_amplitude(self) -> None:
        # amplitude_pct > 0.5 ⇒ rejected (out of approximation regime).
        with pytest.raises(ValidationError):
            _FaultCombustionInstability(
                tStartS=0.0,
                tEndS=0.0,
                frequencyHz=500.0,
                amplitudePct=0.6,
                noiseSigmaPct=0.0,
            )

    def test_rejects_nan_frequency(self) -> None:
        # NaN trips Pydantic's le=5000 first (NaN comparisons are false ⇒
        # `nan <= 5000` is False). Either layer (Pydantic bound OR our
        # custom `_validate_envelope`) is acceptable — we only require
        # that the loud refusal happens at the boundary.
        with pytest.raises(ValidationError):
            _FaultCombustionInstability(
                tStartS=0.0,
                tEndS=0.0,
                frequencyHz=math.nan,
                amplitudePct=0.05,
                noiseSigmaPct=0.02,
            )


# =====================================================================
# EngineFaultInjection holder
# =====================================================================


class TestEngineFaultInjection:
    """The wire-level holder bundles both engine sub-faults."""

    def test_accepts_empty_holder(self) -> None:
        # Both sub-faults None ⇒ valid (no-fault baseline).
        f = EngineFaultInjection()
        assert f.flameout is None
        assert f.combustion_instability is None

    def test_accepts_flameout_only(self) -> None:
        f = EngineFaultInjection(flameout=_FaultFlameout(tStartS=2.5))
        assert f.flameout is not None
        assert f.flameout.t_start_s == 2.5
        assert f.combustion_instability is None

    def test_accepts_combustion_only(self) -> None:
        f = EngineFaultInjection(
            combustionInstability=_FaultCombustionInstability(
                tStartS=0.5, tEndS=2.0, frequencyHz=800.0,
                amplitudePct=0.08, noiseSigmaPct=0.03,
            ),
        )
        assert f.flameout is None
        assert f.combustion_instability is not None
        assert f.combustion_instability.frequency_hz == 800.0

    def test_accepts_both_faults_concurrently(self) -> None:
        # Operator can arm both at once — manager handles independently.
        f = EngineFaultInjection(
            flameout=_FaultFlameout(tStartS=4.0),
            combustionInstability=_FaultCombustionInstability(
                tStartS=1.0, tEndS=3.0, frequencyHz=500.0,
                amplitudePct=0.10, noiseSigmaPct=0.02,
            ),
        )
        assert f.flameout is not None
        assert f.combustion_instability is not None


# =====================================================================
# engine_resolver.build_engine_fault_config — Pydantic → C++ POD
# =====================================================================


class TestBuildEngineFaultConfig:
    """The resolver translates the operator's Pydantic intent into the
    C++ POD config that the Simulator consumes."""

    def test_none_input_returns_none(self) -> None:
        # Rule #20 byte-exact: no faults configured ⇒ no Simulator call.
        assert build_engine_fault_config(None) is None

    def test_empty_holder_returns_none(self) -> None:
        # Both sub-faults absent ⇒ resolver returns None (no armed injector).
        cfg = build_engine_fault_config(EngineFaultInjection())
        assert cfg is None

    def test_flameout_only_round_trip(self) -> None:
        faults = EngineFaultInjection(flameout=_FaultFlameout(tStartS=3.5))
        cfg = build_engine_fault_config(faults)
        assert cfg is not None
        assert cfg.any()
        assert cfg.flameout is not None
        assert cfg.flameout.t_start_s == 3.5
        # combustion_instability not configured ⇒ still None on the POD.
        # Pybind exposes None for an empty std::optional.
        assert cfg.combustion_instability is None

    def test_combustion_instability_only_round_trip(self) -> None:
        faults = EngineFaultInjection(
            combustionInstability=_FaultCombustionInstability(
                tStartS=2.0, tEndS=4.0, frequencyHz=750.0,
                amplitudePct=0.12, noiseSigmaPct=0.025,
            ),
        )
        cfg = build_engine_fault_config(faults)
        assert cfg is not None
        assert cfg.any()
        assert cfg.flameout is None
        ci = cfg.combustion_instability
        assert ci is not None
        assert ci.t_start_s == 2.0
        assert ci.t_end_s == 4.0
        assert ci.frequency_hz == 750.0
        assert ci.amplitude_pct == 0.12
        assert ci.noise_sigma_pct == 0.025

    def test_both_faults_round_trip(self) -> None:
        faults = EngineFaultInjection(
            flameout=_FaultFlameout(tStartS=6.0),
            combustionInstability=_FaultCombustionInstability(
                tStartS=0.5, tEndS=2.5, frequencyHz=300.0,
                amplitudePct=0.05, noiseSigmaPct=0.01,
            ),
        )
        cfg = build_engine_fault_config(faults)
        assert cfg is not None
        assert cfg.any()
        assert cfg.flameout.t_start_s == 6.0
        assert cfg.combustion_instability.frequency_hz == 300.0


# =====================================================================
# J-FAULT.3.2 (C.2/C.3) — _FaultThrustScale Pydantic boundary
# =====================================================================


class TestFaultThrustScale:
    """Pydantic validators for the C.2/C.3 combined thrust scale sub-fault."""

    def test_accepts_canonical_under_performance(self) -> None:
        # C.2 — scale < 1.0
        f = _FaultThrustScale(tStartS=2.0, tEndS=0.0, scale=0.7)
        assert f.t_start_s == 2.0
        assert f.t_end_s == 0.0
        assert f.scale == 0.7

    def test_accepts_canonical_over_performance(self) -> None:
        # C.3 — scale > 1.0
        f = _FaultThrustScale(tStartS=1.0, tEndS=3.0, scale=1.3)
        assert f.scale == 1.3

    def test_accepts_scale_eq_1_degenerate_no_op(self) -> None:
        # scale == 1.0 is the degenerate no-op — allowed for completeness.
        f = _FaultThrustScale(tStartS=0.0, tEndS=0.0, scale=1.0)
        assert f.scale == 1.0

    def test_rejects_zero_scale(self) -> None:
        # gt=0 — scale must be strictly positive.
        with pytest.raises(ValidationError):
            _FaultThrustScale(tStartS=0.0, tEndS=0.0, scale=0.0)

    def test_rejects_negative_scale(self) -> None:
        with pytest.raises(ValidationError):
            _FaultThrustScale(tStartS=0.0, tEndS=0.0, scale=-0.5)

    def test_rejects_excessive_scale(self) -> None:
        # le=5 catches unit-confusion (operator typing "50" for "+50%").
        with pytest.raises(ValidationError):
            _FaultThrustScale(tStartS=0.0, tEndS=0.0, scale=10.0)

    def test_rejects_inverted_window(self) -> None:
        # t_end < t_start when t_end > 0 ⇒ rejected.
        with pytest.raises(ValidationError, match="t_end_s must be >= t_start_s"):
            _FaultThrustScale(tStartS=3.0, tEndS=1.0, scale=0.5)

    def test_rejects_nan_scale(self) -> None:
        with pytest.raises(ValidationError):
            _FaultThrustScale(tStartS=0.0, tEndS=0.0, scale=math.nan)

    def test_rejects_inf_scale(self) -> None:
        # Inf trips Pydantic's le=5 first; either layer is acceptable.
        with pytest.raises(ValidationError):
            _FaultThrustScale(tStartS=0.0, tEndS=0.0, scale=math.inf)

    def test_persistent_t_end_zero(self) -> None:
        # t_end = 0 = persistent (no end time).
        f = _FaultThrustScale(tStartS=1.0, tEndS=0.0, scale=0.6)
        assert f.t_end_s == 0.0


# =====================================================================
# J-FAULT.3.2 (C.4) — _FaultThrustAsymmetry Pydantic boundary
# =====================================================================


class TestFaultThrustAsymmetry:
    """Pydantic validators for the C.4 thrust asymmetry sub-fault."""

    def test_accepts_canonical(self) -> None:
        f = _FaultThrustAsymmetry(
            tStartS=2.0, tEndS=0.0,
            sideForceBodyYN=100.0, sideForceBodyZN=-25.0,
        )
        assert f.t_start_s == 2.0
        assert f.side_force_body_y_N == 100.0
        assert f.side_force_body_z_N == -25.0

    def test_accepts_zero_forces_inert(self) -> None:
        # Both components 0 ⇒ inert (the operator armed the fault but
        # hasn't set any side force yet — wizard default seed).
        f = _FaultThrustAsymmetry(
            tStartS=0.0, tEndS=0.0,
            sideForceBodyYN=0.0, sideForceBodyZN=0.0,
        )
        assert f.side_force_body_y_N == 0.0

    def test_accepts_negative_side_force(self) -> None:
        # Negative direction is valid (the body-axis y/z can go either
        # way — operator chooses the polarity of the asymmetry).
        f = _FaultThrustAsymmetry(
            tStartS=0.0, tEndS=0.0,
            sideForceBodyYN=-500.0, sideForceBodyZN=300.0,
        )
        assert f.side_force_body_y_N == -500.0

    def test_rejects_excessive_y_force(self) -> None:
        # le=1e6 — catches unit-confusion (operator typing "1000000"
        # for "1000 kN" exceeds tactical envelope).
        with pytest.raises(ValidationError):
            _FaultThrustAsymmetry(
                tStartS=0.0, tEndS=0.0,
                sideForceBodyYN=2.0e6, sideForceBodyZN=0.0,
            )

    def test_rejects_inverted_window(self) -> None:
        with pytest.raises(ValidationError, match="t_end_s must be >= t_start_s"):
            _FaultThrustAsymmetry(
                tStartS=3.0, tEndS=1.0,
                sideForceBodyYN=100.0, sideForceBodyZN=0.0,
            )

    def test_rejects_nan_side_force(self) -> None:
        with pytest.raises(ValidationError):
            _FaultThrustAsymmetry(
                tStartS=0.0, tEndS=0.0,
                sideForceBodyYN=math.nan, sideForceBodyZN=0.0,
            )


# =====================================================================
# J-FAULT.3.2 — Resolver round-trips for the 2 new sub-faults
# =====================================================================


class TestBuildEngineFaultConfigThrustScaleAndAsymmetry:
    """Resolver translation of the 2 new J-FAULT.3.2 sub-faults."""

    def test_thrust_scale_only_round_trip(self) -> None:
        faults = EngineFaultInjection(
            thrustScale=_FaultThrustScale(
                tStartS=1.5, tEndS=4.0, scale=0.8,
            ),
        )
        cfg = build_engine_fault_config(faults)
        assert cfg is not None
        assert cfg.any()
        assert cfg.flameout is None
        assert cfg.combustion_instability is None
        ts = cfg.thrust_scale
        assert ts is not None
        assert ts.t_start_s == 1.5
        assert ts.t_end_s == 4.0
        assert ts.scale == 0.8
        # The thrust_asymmetry slot stays unset.
        assert cfg.thrust_asymmetry is None

    def test_thrust_asymmetry_only_round_trip(self) -> None:
        faults = EngineFaultInjection(
            thrustAsymmetry=_FaultThrustAsymmetry(
                tStartS=0.5, tEndS=0.0,
                sideForceBodyYN=125.0, sideForceBodyZN=-37.5,
            ),
        )
        cfg = build_engine_fault_config(faults)
        assert cfg is not None
        assert cfg.any()
        assert cfg.flameout is None
        assert cfg.thrust_scale is None
        ta = cfg.thrust_asymmetry
        assert ta is not None
        assert ta.t_start_s == 0.5
        assert ta.t_end_s == 0.0
        assert ta.side_force_body_y_N == 125.0
        assert ta.side_force_body_z_N == -37.5

    def test_all_four_faults_concurrently_round_trip(self) -> None:
        # Rule #20 essential: composing all 4 sub-faults in one POD
        # works end-to-end. The resolver returns a single
        # EngineFaultConfig with all 4 slots populated.
        faults = EngineFaultInjection(
            flameout=_FaultFlameout(tStartS=8.0),
            combustionInstability=_FaultCombustionInstability(
                tStartS=0.0, tEndS=2.0, frequencyHz=400.0,
                amplitudePct=0.08, noiseSigmaPct=0.015,
            ),
            thrustScale=_FaultThrustScale(
                tStartS=2.5, tEndS=5.0, scale=1.15,
            ),
            thrustAsymmetry=_FaultThrustAsymmetry(
                tStartS=3.0, tEndS=0.0,
                sideForceBodyYN=80.0, sideForceBodyZN=0.0,
            ),
        )
        cfg = build_engine_fault_config(faults)
        assert cfg is not None
        assert cfg.any()
        # All 4 slots populated.
        assert cfg.flameout is not None and cfg.flameout.t_start_s == 8.0
        assert cfg.combustion_instability is not None
        assert cfg.combustion_instability.frequency_hz == 400.0
        assert cfg.thrust_scale is not None and cfg.thrust_scale.scale == 1.15
        assert cfg.thrust_asymmetry is not None
        assert cfg.thrust_asymmetry.side_force_body_y_N == 80.0


# =====================================================================
# J-FAULT.3.2 — EngineFaultInjection holder accepts new sub-faults
# =====================================================================


class TestEngineFaultInjectionWithNewSubFaults:
    """The wire-level holder bundles all 4 engine sub-faults."""

    def test_accepts_thrust_scale_only(self) -> None:
        f = EngineFaultInjection(
            thrustScale=_FaultThrustScale(tStartS=1.0, scale=0.5),
        )
        assert f.flameout is None
        assert f.combustion_instability is None
        assert f.thrust_scale is not None
        assert f.thrust_asymmetry is None
        assert f.thrust_scale.scale == 0.5

    def test_accepts_thrust_asymmetry_only(self) -> None:
        f = EngineFaultInjection(
            thrustAsymmetry=_FaultThrustAsymmetry(
                tStartS=2.0, sideForceBodyYN=200.0,
            ),
        )
        assert f.flameout is None
        assert f.combustion_instability is None
        assert f.thrust_scale is None
        assert f.thrust_asymmetry is not None
        assert f.thrust_asymmetry.side_force_body_y_N == 200.0

    def test_accepts_all_four_faults_concurrently(self) -> None:
        # The wire schema supports all 4 sub-faults armed simultaneously.
        f = EngineFaultInjection(
            flameout=_FaultFlameout(tStartS=5.0),
            combustionInstability=_FaultCombustionInstability(
                tStartS=1.0, tEndS=3.0, frequencyHz=500.0,
                amplitudePct=0.10, noiseSigmaPct=0.02,
            ),
            thrustScale=_FaultThrustScale(tStartS=2.0, scale=0.7),
            thrustAsymmetry=_FaultThrustAsymmetry(
                tStartS=2.0, sideForceBodyYN=100.0,
            ),
        )
        assert f.flameout is not None
        assert f.combustion_instability is not None
        assert f.thrust_scale is not None
        assert f.thrust_asymmetry is not None


# =====================================================================
# J-FAULT.3.3 (C.5) — _FaultNozzleBurnThrough Pydantic boundary
# =====================================================================


class TestFaultNozzleBurnThrough:
    """Pydantic validators for the C.5 nozzle_burn_through sub-fault.
    Progressive Isp degradation — distinct from C.1 flameout
    (instantaneous), C.2/C.3 thrust scale (constant factor), and C.7
    combustion instability (sinusoidal modulation)."""

    def test_accepts_canonical(self) -> None:
        f = _FaultNozzleBurnThrough(tStartS=3.0, ratePerS=0.05)
        assert f.t_start_s == 3.0
        assert f.rate_per_s == 0.05

    def test_accepts_t_start_zero(self) -> None:
        # 0 = legitimate "nozzle pre-damaged at ignition" scenario
        # (e.g. manufacturing-defect testing).
        f = _FaultNozzleBurnThrough(tStartS=0.0, ratePerS=0.01)
        assert f.t_start_s == 0.0

    def test_accepts_maximum_rate(self) -> None:
        # rate_per_s = 1.0 is the upper bound (100% per second; clamped
        # at 99% cumulative drop by the C++ side). Above 1.0 ⇒ rejected.
        f = _FaultNozzleBurnThrough(tStartS=0.0, ratePerS=1.0)
        assert f.rate_per_s == 1.0

    def test_rejects_negative_t_start(self) -> None:
        with pytest.raises(ValidationError, match="greater than or equal to 0"):
            _FaultNozzleBurnThrough(tStartS=-0.1, ratePerS=0.05)

    def test_rejects_zero_rate(self) -> None:
        # rate_per_s must be > 0 (gt=0); zero would be silent no-op.
        with pytest.raises(ValidationError):
            _FaultNozzleBurnThrough(tStartS=1.0, ratePerS=0.0)

    def test_rejects_excessive_rate(self) -> None:
        # rate_per_s > 1.0 ⇒ rejected (le=1.0). Above this rate the
        # 100 Hz simulator tick can't resolve the cumulative drop
        # meaningfully + the model breaks beyond 99% drop anyway.
        with pytest.raises(ValidationError):
            _FaultNozzleBurnThrough(tStartS=1.0, ratePerS=1.5)

    def test_rejects_nan_t_start(self) -> None:
        with pytest.raises(ValidationError):
            _FaultNozzleBurnThrough(tStartS=math.nan, ratePerS=0.05)

    def test_rejects_inf_rate(self) -> None:
        # +Inf passes the boundary check on le=1.0 in Pydantic's
        # bound logic in some versions (NaN comparisons are false),
        # so the custom `_all_fields_are_finite` validator is the
        # belt-and-suspenders guard.
        with pytest.raises(ValidationError):
            _FaultNozzleBurnThrough(tStartS=0.0, ratePerS=math.inf)


# =====================================================================
# J-FAULT.3.3 — Resolver round-trip (Pydantic → C++ POD)
# =====================================================================


class TestBuildEngineFaultConfigNozzleBurnThrough:
    """The resolver translates the operator's Pydantic intent into the
    C++ POD config that the Simulator consumes — extended for C.5."""

    def test_nozzle_burn_through_only_round_trip(self) -> None:
        faults = EngineFaultInjection(
            nozzleBurnThrough=_FaultNozzleBurnThrough(
                tStartS=2.5, ratePerS=0.08,
            ),
        )
        cfg = build_engine_fault_config(faults)
        assert cfg is not None
        assert cfg.any()
        assert cfg.flameout is None
        assert cfg.combustion_instability is None
        assert cfg.nozzle_burn_through is not None
        assert cfg.nozzle_burn_through.t_start_s == 2.5
        assert cfg.nozzle_burn_through.rate_per_s == 0.08

    def test_nozzle_burn_through_with_other_faults_round_trip(self) -> None:
        # All 5 engine sub-faults armed simultaneously — the C++
        # manager handles each independently (Pattern A for flameout
        # + thrust_scale + nozzle_burn_through; Pattern B for
        # combustion_instability; Pattern C for thrust_asymmetry).
        faults = EngineFaultInjection(
            flameout=_FaultFlameout(tStartS=8.0),
            combustionInstability=_FaultCombustionInstability(
                tStartS=1.0, tEndS=3.0, frequencyHz=500.0,
                amplitudePct=0.10, noiseSigmaPct=0.02,
            ),
            thrustScale=_FaultThrustScale(tStartS=2.0, scale=0.7),
            thrustAsymmetry=_FaultThrustAsymmetry(
                tStartS=2.0, sideForceBodyYN=100.0,
            ),
            nozzleBurnThrough=_FaultNozzleBurnThrough(
                tStartS=4.0, ratePerS=0.05,
            ),
        )
        cfg = build_engine_fault_config(faults)
        assert cfg is not None
        assert cfg.any()
        assert cfg.flameout.t_start_s == 8.0
        assert cfg.combustion_instability.frequency_hz == 500.0
        assert cfg.thrust_scale.scale == 0.7
        assert cfg.thrust_asymmetry.side_force_body_y_N == 100.0
        assert cfg.nozzle_burn_through.t_start_s == 4.0
        assert cfg.nozzle_burn_through.rate_per_s == 0.05

    def test_holder_accepts_nozzle_burn_through_only(self) -> None:
        f = EngineFaultInjection(
            nozzleBurnThrough=_FaultNozzleBurnThrough(
                tStartS=1.0, ratePerS=0.10,
            ),
        )
        assert f.flameout is None
        assert f.combustion_instability is None
        assert f.thrust_scale is None
        assert f.thrust_asymmetry is None
        assert f.nozzle_burn_through is not None
        assert f.nozzle_burn_through.rate_per_s == 0.10
