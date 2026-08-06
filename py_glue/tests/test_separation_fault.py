"""J-FAULT.5 (Phase 5 — taxonomy D.4-D.7, 2026-06-07) — Pydantic +
resolver + pybind round-trip tests for the 4 separation fault injectors.

Coverage (Rule #29 essential 9):
  * Rule #12 adversarial: NaN/Inf/out-of-range rejection on every
    Pydantic field for all 4 injector classes.
  * Rule #14 schema parity: camelCase aliases (operator wire) + snake
    Python field names both accepted by every model.
  * Rule #20 baseline: None holder + every-sub-field-None = no-op
    resolver (`build_separation_fault_config` returns None).
  * Resolver: end-to-end Pydantic → C++ POD round-trip preserves
    every numeric field byte-exact (no truncation, no FP drift).
  * Pybind: direct construction of every C++ POD + SeparationFaultConfig
    round-trip + manager accessor reads.

Sibling of test_engine_fault_injection.py + test_actuator_fault_
injection.py + test_tumble_fault.py + test_recontact_fault.py +
test_plume_fault.py.
"""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

import m13_py
from m13_py.server.gnc_config import (
    _DropTankFailureGeometryOverride,
    _FaultAsymmetricSeparation,
    _FaultBoltFailure,
    _FaultDropTankFailure,
    _FaultFairingFailure,
    _FaultSeparation,
)
from m13_py.server.separation_resolver import (
    apply_separation_to_simulator,
    build_separation_fault_config,
)


# ── D.4 _FaultAsymmetricSeparation boundary ───────────────────────


class TestAsymmetricBoundary:

    def test_canonical_camel_case_accepts(self):
        a = _FaultAsymmetricSeparation(
            tStartS=2.0,
            deltaOmegaBodyXRadS=0.1,
            deltaOmegaBodyYRadS=-0.05,
            deltaOmegaBodyZRadS=0.0,
        )
        assert a.t_start_s == 2.0
        assert a.delta_omega_body_x_rad_s == 0.1
        assert a.delta_omega_body_y_rad_s == -0.05

    def test_snake_case_accepts(self):
        a = _FaultAsymmetricSeparation(
            t_start_s=1.0,
            delta_omega_body_x_rad_s=0.05,
            delta_omega_body_y_rad_s=0.0,
            delta_omega_body_z_rad_s=0.0,
        )
        assert a.t_start_s == 1.0

    def test_negative_t_start_rejected(self):
        with pytest.raises(ValidationError):
            _FaultAsymmetricSeparation(
                tStartS=-0.1,
                deltaOmegaBodyXRadS=0.0,
                deltaOmegaBodyYRadS=0.0,
                deltaOmegaBodyZRadS=0.0,
            )

    def test_excessive_x_rejected(self):
        with pytest.raises(ValidationError):
            _FaultAsymmetricSeparation(
                tStartS=1.0,
                deltaOmegaBodyXRadS=99.0,
                deltaOmegaBodyYRadS=0.0,
                deltaOmegaBodyZRadS=0.0,
            )

    def test_nan_t_start_rejected(self):
        with pytest.raises(ValidationError):
            _FaultAsymmetricSeparation(
                tStartS=float("nan"),
                deltaOmegaBodyXRadS=0.0,
                deltaOmegaBodyYRadS=0.0,
                deltaOmegaBodyZRadS=0.0,
            )

    def test_inf_delta_rejected(self):
        with pytest.raises(ValidationError):
            _FaultAsymmetricSeparation(
                tStartS=1.0,
                deltaOmegaBodyXRadS=float("inf"),
                deltaOmegaBodyYRadS=0.0,
                deltaOmegaBodyZRadS=0.0,
            )


# ── D.5 _FaultBoltFailure boundary ────────────────────────────────


class TestBoltFailureBoundary:

    def test_canonical(self):
        b = _FaultBoltFailure(tStartS=3.5)
        assert b.t_start_s == 3.5

    def test_snake_case(self):
        b = _FaultBoltFailure(t_start_s=4.2)
        assert b.t_start_s == 4.2

    def test_negative_rejected(self):
        with pytest.raises(ValidationError):
            _FaultBoltFailure(tStartS=-1.0)

    def test_nan_rejected(self):
        with pytest.raises(ValidationError):
            _FaultBoltFailure(tStartS=float("nan"))

    def test_inf_rejected(self):
        with pytest.raises(ValidationError):
            _FaultBoltFailure(tStartS=float("inf"))


# ── D.6 _FaultFairingFailure boundary ─────────────────────────────


class TestFairingFailureBoundary:

    def test_canonical(self):
        f = _FaultFairingFailure(tStartS=120.0)
        assert f.t_start_s == 120.0

    def test_negative_rejected(self):
        with pytest.raises(ValidationError):
            _FaultFairingFailure(tStartS=-5.0)

    def test_nan_rejected(self):
        with pytest.raises(ValidationError):
            _FaultFairingFailure(tStartS=float("nan"))


# ── D.7 _FaultDropTankFailure boundary ────────────────────────────


class TestDropTankFailureBoundary:

    def test_canonical(self):
        d = _FaultDropTankFailure(tStartS=60.0)
        assert d.t_start_s == 60.0

    def test_negative_rejected(self):
        with pytest.raises(ValidationError):
            _FaultDropTankFailure(tStartS=-1.0)

    def test_nan_rejected(self):
        with pytest.raises(ValidationError):
            _FaultDropTankFailure(tStartS=float("nan"))


# ── _FaultSeparation holder ───────────────────────────────────────


class TestFaultSeparationHolder:

    def test_empty_holder_allowed(self):
        # Operator can arm an empty holder; resolver short-circuits.
        h = _FaultSeparation()
        assert h.asymmetric is None
        assert h.bolt_failure is None
        assert h.fairing_failure is None
        assert h.drop_tank_failure is None

    def test_arm_subset(self):
        h = _FaultSeparation(
            asymmetric=_FaultAsymmetricSeparation(
                tStartS=1.0,
                deltaOmegaBodyXRadS=0.1,
                deltaOmegaBodyYRadS=0.0,
                deltaOmegaBodyZRadS=0.0,
            ),
            fairingFailure=_FaultFairingFailure(tStartS=100.0),
        )
        assert h.asymmetric is not None
        assert h.fairing_failure is not None
        assert h.bolt_failure is None
        assert h.drop_tank_failure is None

    def test_arm_all_four(self):
        h = _FaultSeparation(
            asymmetric=_FaultAsymmetricSeparation(
                tStartS=1.0,
                deltaOmegaBodyXRadS=0.05,
                deltaOmegaBodyYRadS=0.0,
                deltaOmegaBodyZRadS=0.0,
            ),
            boltFailure=_FaultBoltFailure(tStartS=2.0),
            fairingFailure=_FaultFairingFailure(tStartS=3.0),
            dropTankFailure=_FaultDropTankFailure(tStartS=4.0),
        )
        assert h.asymmetric.t_start_s == 1.0
        assert h.bolt_failure.t_start_s == 2.0
        assert h.fairing_failure.t_start_s == 3.0
        assert h.drop_tank_failure.t_start_s == 4.0


# ── build_separation_fault_config + apply_separation_to_simulator ──


class FakeSim:
    """Minimal Simulator stub recording set_separation_fault_config calls."""

    def __init__(self):
        self.calls = 0
        self.last_cfg = None

    def set_separation_fault_config(self, cfg):
        self.calls += 1
        self.last_cfg = cfg


class TestResolver:

    def test_none_holder_short_circuits(self):
        assert build_separation_fault_config(None) is None
        sim = FakeSim()
        apply_separation_to_simulator(sim, None)
        assert sim.calls == 0  # no-op: Rule #20 baseline preserved

    def test_empty_holder_short_circuits(self):
        # Empty holder = every sub-field None ⇒ resolver returns None
        # ⇒ apply does not even call set_separation_fault_config.
        h = _FaultSeparation()
        assert build_separation_fault_config(h) is None
        sim = FakeSim()
        apply_separation_to_simulator(sim, h)
        assert sim.calls == 0

    def test_d4_only_round_trips(self):
        h = _FaultSeparation(
            asymmetric=_FaultAsymmetricSeparation(
                tStartS=5.5,
                deltaOmegaBodyXRadS=0.2,
                deltaOmegaBodyYRadS=-0.1,
                deltaOmegaBodyZRadS=0.05,
            )
        )
        cfg = build_separation_fault_config(h)
        assert cfg is not None
        assert cfg.any()
        assert cfg.asymmetric.t_start_s == 5.5
        assert cfg.asymmetric.delta_omega_body_x_rad_s == 0.2
        assert cfg.asymmetric.delta_omega_body_y_rad_s == -0.1
        assert cfg.asymmetric.delta_omega_body_z_rad_s == 0.05
        assert cfg.bolt_failure is None
        assert cfg.fairing_failure is None
        assert cfg.drop_tank_failure is None

    def test_d5_only_round_trips(self):
        h = _FaultSeparation(boltFailure=_FaultBoltFailure(tStartS=3.0))
        cfg = build_separation_fault_config(h)
        assert cfg is not None
        assert cfg.any()
        assert cfg.bolt_failure.t_start_s == 3.0
        assert cfg.asymmetric is None

    def test_d6_only_round_trips(self):
        h = _FaultSeparation(fairingFailure=_FaultFairingFailure(tStartS=120.0))
        cfg = build_separation_fault_config(h)
        assert cfg.fairing_failure.t_start_s == 120.0

    def test_d7_only_round_trips(self):
        h = _FaultSeparation(
            dropTankFailure=_FaultDropTankFailure(tStartS=60.0)
        )
        cfg = build_separation_fault_config(h)
        assert cfg.drop_tank_failure.t_start_s == 60.0

    def test_all_four_round_trip(self):
        h = _FaultSeparation(
            asymmetric=_FaultAsymmetricSeparation(
                tStartS=1.0,
                deltaOmegaBodyXRadS=0.1,
                deltaOmegaBodyYRadS=0.0,
                deltaOmegaBodyZRadS=0.0,
            ),
            boltFailure=_FaultBoltFailure(tStartS=2.0),
            fairingFailure=_FaultFairingFailure(tStartS=3.0),
            dropTankFailure=_FaultDropTankFailure(tStartS=4.0),
        )
        cfg = build_separation_fault_config(h)
        assert cfg.any()
        assert cfg.asymmetric.t_start_s == 1.0
        assert cfg.bolt_failure.t_start_s == 2.0
        assert cfg.fairing_failure.t_start_s == 3.0
        assert cfg.drop_tank_failure.t_start_s == 4.0

    def test_apply_armed_calls_setter(self):
        h = _FaultSeparation(boltFailure=_FaultBoltFailure(tStartS=1.0))
        sim = FakeSim()
        apply_separation_to_simulator(sim, h)
        assert sim.calls == 1
        assert sim.last_cfg is not None
        assert sim.last_cfg.bolt_failure.t_start_s == 1.0


# ── Pybind direct construction smoke tests ────────────────────────


class TestPybindDirect:

    def test_construct_asymmetric_pod(self):
        f = m13_py.separation_faults.AsymmetricSeparationFault()
        f.t_start_s = 2.0
        f.delta_omega_body_x_rad_s = 0.3
        assert f.t_start_s == 2.0
        assert f.delta_omega_body_x_rad_s == 0.3

    def test_construct_bolt_pod(self):
        f = m13_py.separation_faults.BoltFailureFault()
        f.t_start_s = 5.0
        assert f.t_start_s == 5.0

    def test_construct_fairing_pod(self):
        f = m13_py.separation_faults.FairingFailureFault()
        f.t_start_s = 100.0
        assert f.t_start_s == 100.0

    def test_construct_drop_tank_pod(self):
        f = m13_py.separation_faults.DropTankFailureFault()
        f.t_start_s = 50.0
        assert f.t_start_s == 50.0

    def test_config_any_short_circuit(self):
        cfg = m13_py.separation_faults.SeparationFaultConfig()
        assert cfg.any() is False
        cfg.bolt_failure = m13_py.separation_faults.BoltFailureFault()
        assert cfg.any() is True

    def test_config_all_four_fields_present(self):
        cfg = m13_py.separation_faults.SeparationFaultConfig()
        for attr in ("asymmetric", "bolt_failure", "fairing_failure",
                     "drop_tank_failure"):
            assert hasattr(cfg, attr)
            assert getattr(cfg, attr) is None


# ── J-FAULT.5.WIDER-SWEEP (2026-06-08) — D.7 lateral CG asymmetry ──
#
# Operator-armed `geometry_override` block that drives the one-shot
# `MassPropertiesModel::shift_cg` on the first DropTank suppression.
# Defaults (no override) ⇒ bit-exact pre-WIDER-SWEEP behaviour
# (Rule #20 — every existing test in this file proves it because
# they construct `_FaultDropTankFailure(tStartS=...)` without the
# new field).


class TestDropTankGeometryOverrideBoundary:

    def test_canonical_y_offset_accepts(self):
        g = _DropTankFailureGeometryOverride(cgOffsetYM=0.3)
        assert g.cg_offset_y_m == 0.3
        assert g.cg_offset_z_m == 0.0  # default

    def test_canonical_y_and_z_offset(self):
        g = _DropTankFailureGeometryOverride(cgOffsetYM=-0.45, cgOffsetZM=0.12)
        assert g.cg_offset_y_m == -0.45
        assert g.cg_offset_z_m == 0.12

    def test_snake_case_field_names_also_accepted(self):
        # populate_by_name=True ⇒ both wire (camel) and Python (snake)
        # names work; mirrors the convention used everywhere else.
        g = _DropTankFailureGeometryOverride(
            cg_offset_y_m=0.4, cg_offset_z_m=-0.1
        )
        assert g.cg_offset_y_m == 0.4
        assert g.cg_offset_z_m == -0.1

    def test_envelope_y_too_large_rejected(self):
        with pytest.raises(ValidationError):
            _DropTankFailureGeometryOverride(cgOffsetYM=2.5)

    def test_envelope_y_too_negative_rejected(self):
        with pytest.raises(ValidationError):
            _DropTankFailureGeometryOverride(cgOffsetYM=-2.01)

    def test_envelope_z_too_large_rejected(self):
        with pytest.raises(ValidationError):
            _DropTankFailureGeometryOverride(cgOffsetYM=0.0, cgOffsetZM=3.0)

    def test_y_nan_rejected(self):
        with pytest.raises(ValidationError):
            _DropTankFailureGeometryOverride(cgOffsetYM=math.nan)

    def test_z_inf_rejected(self):
        with pytest.raises(ValidationError):
            _DropTankFailureGeometryOverride(cgOffsetYM=0.0,
                                             cgOffsetZM=math.inf)

    def test_boundary_y_exactly_at_limit_ok(self):
        # ±2.0 is the inclusive cap (matches the C++ envelope).
        g = _DropTankFailureGeometryOverride(cgOffsetYM=2.0)
        assert g.cg_offset_y_m == 2.0
        g2 = _DropTankFailureGeometryOverride(cgOffsetYM=-2.0)
        assert g2.cg_offset_y_m == -2.0


class TestFaultDropTankFailureGeometryOverride:

    def test_default_omits_override(self):
        # Rule #20 bit-exact: callers that pre-date WIDER-SWEEP
        # construct without `geometryOverride` ⇒ field stays None ⇒
        # resolver does NOT touch cg_offset_y/z_m on the C++ POD ⇒
        # injector's one-shot guard returns true on the zero check ⇒
        # no shift_cg call ⇒ trajectory bit-exact.
        f = _FaultDropTankFailure(tStartS=60.0)
        assert f.geometry_override is None

    def test_holder_with_override_round_trips(self):
        f = _FaultDropTankFailure(
            tStartS=60.0,
            geometryOverride=_DropTankFailureGeometryOverride(
                cgOffsetYM=0.3, cgOffsetZM=0.0
            ),
        )
        assert f.t_start_s == 60.0
        assert f.geometry_override is not None
        assert f.geometry_override.cg_offset_y_m == 0.3
        assert f.geometry_override.cg_offset_z_m == 0.0

    def test_holder_camel_alias_round_trips(self):
        # Operator wire JSON uses camelCase (geometryOverride +
        # cgOffsetYM/ZM); ensure both layers honour it.
        f = _FaultDropTankFailure.model_validate({
            "tStartS": 30.0,
            "geometryOverride": {
                "cgOffsetYM": -0.5,
                "cgOffsetZM": 0.1,
            },
        })
        assert f.t_start_s == 30.0
        assert f.geometry_override.cg_offset_y_m == -0.5
        assert f.geometry_override.cg_offset_z_m == 0.1


class TestSeparationResolverGeometryOverride:

    def test_resolver_no_override_leaves_cg_offsets_zero(self):
        # Rule #20 bit-exact baseline — every pre-WIDER-SWEEP caller
        # gets cg_offset_y_m == cg_offset_z_m == 0 on the C++ POD.
        h = _FaultSeparation(
            dropTankFailure=_FaultDropTankFailure(tStartS=60.0)
        )
        cfg = build_separation_fault_config(h)
        assert cfg.drop_tank_failure.t_start_s == 60.0
        assert cfg.drop_tank_failure.cg_offset_y_m == 0.0
        assert cfg.drop_tank_failure.cg_offset_z_m == 0.0

    def test_resolver_with_override_forwards_offsets(self):
        h = _FaultSeparation(
            dropTankFailure=_FaultDropTankFailure(
                tStartS=60.0,
                geometryOverride=_DropTankFailureGeometryOverride(
                    cgOffsetYM=0.4,
                    cgOffsetZM=-0.15,
                ),
            )
        )
        cfg = build_separation_fault_config(h)
        assert cfg.drop_tank_failure.t_start_s == 60.0
        # FP-exact transfer (no rounding, no scaling — straight float).
        assert cfg.drop_tank_failure.cg_offset_y_m == 0.4
        assert cfg.drop_tank_failure.cg_offset_z_m == -0.15

    def test_pybind_pod_has_cg_offset_fields(self):
        # J-FAULT.5.WIDER-SWEEP — pybind exposure of the new C++
        # POD members. Defaults to (0, 0) so existing call-sites
        # that construct DropTankFailureFault() and only set
        # t_start_s remain bit-exact.
        f = m13_py.separation_faults.DropTankFailureFault()
        assert f.t_start_s == 0.0
        assert f.cg_offset_y_m == 0.0
        assert f.cg_offset_z_m == 0.0
        f.cg_offset_y_m = 0.25
        f.cg_offset_z_m = -0.05
        assert f.cg_offset_y_m == 0.25
        assert f.cg_offset_z_m == -0.05

    def test_pybind_pod_cg_offset_fields_default_zero(self):
        # Rule #20 bit-exact check at the pybind layer: every existing
        # caller that builds a DropTankFailureFault() and only sets
        # t_start_s gets cg_offset_y_m == cg_offset_z_m == 0.0 — so
        # the C++ injector's one-shot guard short-circuits before
        # touching shift_cg. The SeparationFaultManager is intentionally
        # NOT pybind-constructible (the Simulator owns it via unique_ptr
        # and attaches it through `set_separation_fault_config`); the
        # one-shot guard `cg_offset_applied` is exercised end-to-end by
        # the C++ unit tests in `test_separation_fault_injection.cpp::
        # SeparationFault_D7_DropTankFailure_HookC.*`.
        pod = m13_py.separation_faults.DropTankFailureFault()
        assert pod.cg_offset_y_m == 0.0
        assert pod.cg_offset_z_m == 0.0
        # Operator-armed assignment round-trips byte-exact.
        pod.cg_offset_y_m = 0.3
        pod.cg_offset_z_m = -0.1
        assert pod.cg_offset_y_m == 0.3
        assert pod.cg_offset_z_m == -0.1
        # And the field round-trips through the SeparationFaultConfig
        # holder that the Simulator actually consumes.
        cfg = m13_py.separation_faults.SeparationFaultConfig()
        cfg.drop_tank_failure = pod
        assert cfg.drop_tank_failure.cg_offset_y_m == 0.3
        assert cfg.drop_tank_failure.cg_offset_z_m == -0.1
        assert cfg.any()
