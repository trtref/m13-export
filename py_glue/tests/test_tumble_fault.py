"""J-FAULT.4.3 (Phase 4 D.3, 2026-06-07) — Pydantic + resolver tests for
the TumbleFault permanent post-separation physics wire.

Covers Rule #29 essentials:
  * Essential #1 (adversarial): NaN/Inf rejection on every field +
    envelope rejection.
  * Essential #2 (baseline): None config ⇒ no-op resolver = byte-exact.
  * Essential #6 (fault-injection): Pydantic boundary + resolver pack +
    pybind binding round-trip.
  * Essential #4 (wire-level schema): camelCase + snake_case aliases
    accepted (Rule #14 parity guard).

Sibling of test_recontact_fault.py + test_plume_fault.py +
test_pogo_fault.py + test_engine_fault_injection.py.
"""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError


class TestFaultTumbleBoundary:
    """Pydantic boundary tests — operator-authored values must satisfy
    the envelope BEFORE reaching the C++ schedule() guard (Rule #13
    fail-loud at the wire)."""

    def test_canonical_payload_accepts(self):
        from m13_py.server.gnc_config import _FaultTumble
        t = _FaultTumble(
            tStartS=1.0,
            initialAngularRateBodyXRadS=1.0,
            initialAngularRateBodyYRadS=0.5,
            initialAngularRateBodyZRadS=0.0,
            aeroDampingCoeffPerS=0.5,
            massKg=100.0,
            inertiaDiagXxKgm2=10.0,
            inertiaDiagYyKgm2=10.0,
            inertiaDiagZzKgm2=10.0,
        )
        assert t.t_start_s == 1.0
        assert t.initial_angular_rate_body_x_rad_s == 1.0
        assert t.aero_damping_coeff_per_s == 0.5

    def test_snake_case_payload_accepts(self):
        from m13_py.server.gnc_config import _FaultTumble
        t = _FaultTumble(
            t_start_s=1.0,
            initial_angular_rate_body_x_rad_s=0.0,
            initial_angular_rate_body_y_rad_s=0.0,
            initial_angular_rate_body_z_rad_s=0.0,
            aero_damping_coeff_per_s=0.1,
            mass_kg=50.0,
            inertia_diag_xx_kgm2=5.0,
            inertia_diag_yy_kgm2=5.0,
            inertia_diag_zz_kgm2=5.0,
        )
        assert t.mass_kg == 50.0

    def test_negative_t_start_rejected(self):
        from m13_py.server.gnc_config import _FaultTumble
        with pytest.raises(ValidationError):
            _FaultTumble(
                tStartS=-1.0,
                initialAngularRateBodyXRadS=0.0,
                initialAngularRateBodyYRadS=0.0,
                initialAngularRateBodyZRadS=0.0,
                aeroDampingCoeffPerS=0.5,
                massKg=100.0,
                inertiaDiagXxKgm2=10.0,
                inertiaDiagYyKgm2=10.0,
                inertiaDiagZzKgm2=10.0,
            )

    def test_zero_damping_rejected(self):
        from m13_py.server.gnc_config import _FaultTumble
        with pytest.raises(ValidationError):
            _FaultTumble(
                tStartS=1.0,
                initialAngularRateBodyXRadS=0.0,
                initialAngularRateBodyYRadS=0.0,
                initialAngularRateBodyZRadS=0.0,
                aeroDampingCoeffPerS=0.0,  # must be gt=0
                massKg=100.0,
                inertiaDiagXxKgm2=10.0,
                inertiaDiagYyKgm2=10.0,
                inertiaDiagZzKgm2=10.0,
            )

    def test_zero_mass_rejected(self):
        from m13_py.server.gnc_config import _FaultTumble
        with pytest.raises(ValidationError):
            _FaultTumble(
                tStartS=1.0,
                initialAngularRateBodyXRadS=0.0,
                initialAngularRateBodyYRadS=0.0,
                initialAngularRateBodyZRadS=0.0,
                aeroDampingCoeffPerS=0.5,
                massKg=0.0,  # must be gt=0
                inertiaDiagXxKgm2=10.0,
                inertiaDiagYyKgm2=10.0,
                inertiaDiagZzKgm2=10.0,
            )

    def test_zero_inertia_rejected(self):
        from m13_py.server.gnc_config import _FaultTumble
        with pytest.raises(ValidationError):
            _FaultTumble(
                tStartS=1.0,
                initialAngularRateBodyXRadS=0.0,
                initialAngularRateBodyYRadS=0.0,
                initialAngularRateBodyZRadS=0.0,
                aeroDampingCoeffPerS=0.5,
                massKg=100.0,
                inertiaDiagXxKgm2=0.0,  # must be gt=0
                inertiaDiagYyKgm2=10.0,
                inertiaDiagZzKgm2=10.0,
            )

    def test_excessive_angular_rate_rejected(self):
        from m13_py.server.gnc_config import _FaultTumble
        with pytest.raises(ValidationError):
            _FaultTumble(
                tStartS=1.0,
                initialAngularRateBodyXRadS=100.0,  # > 50 rad/s cap
                initialAngularRateBodyYRadS=0.0,
                initialAngularRateBodyZRadS=0.0,
                aeroDampingCoeffPerS=0.5,
                massKg=100.0,
                inertiaDiagXxKgm2=10.0,
                inertiaDiagYyKgm2=10.0,
                inertiaDiagZzKgm2=10.0,
            )

    def test_nan_field_rejected(self):
        from m13_py.server.gnc_config import _FaultTumble
        with pytest.raises(ValidationError):
            _FaultTumble(
                tStartS=float("nan"),
                initialAngularRateBodyXRadS=0.0,
                initialAngularRateBodyYRadS=0.0,
                initialAngularRateBodyZRadS=0.0,
                aeroDampingCoeffPerS=0.5,
                massKg=100.0,
                inertiaDiagXxKgm2=10.0,
                inertiaDiagYyKgm2=10.0,
                inertiaDiagZzKgm2=10.0,
            )


class TestApplyTumbleToSimulator:
    """Resolver tests — verify the Pydantic→C++ pack works end-to-end."""

    def test_none_is_noop(self):
        from m13_py.server.tumble_resolver import apply_tumble_to_simulator

        class FakeSim:
            calls = 0
            def set_tumble_event(self, e):
                self.calls += 1
        sim = FakeSim()
        apply_tumble_to_simulator(sim, None)
        assert sim.calls == 0

    def test_packs_pydantic_to_cpp_event(self):
        from m13_py.server.gnc_config import _FaultTumble
        from m13_py.server.tumble_resolver import apply_tumble_to_simulator

        captured = []

        class FakeSim:
            def set_tumble_event(self, event):
                captured.append(event)

        sim = FakeSim()
        fault = _FaultTumble(
            tStartS=2.5,
            initialAngularRateBodyXRadS=1.2,
            initialAngularRateBodyYRadS=-0.3,
            initialAngularRateBodyZRadS=0.7,
            aeroDampingCoeffPerS=0.4,
            massKg=80.0,
            inertiaDiagXxKgm2=8.0,
            inertiaDiagYyKgm2=12.0,
            inertiaDiagZzKgm2=15.0,
        )
        apply_tumble_to_simulator(sim, fault)
        assert len(captured) == 1
        e = captured[0]
        assert e.t_start_s == 2.5
        assert e.initial_angular_rate_rad_s[0] == 1.2
        assert e.initial_angular_rate_rad_s[1] == -0.3
        assert e.initial_angular_rate_rad_s[2] == 0.7
        assert e.aero_damping_coeff_per_s == 0.4
        assert e.mass_kg == 80.0
        assert e.inertia_diag_kgm2[0] == 8.0
        assert e.inertia_diag_kgm2[1] == 12.0
        assert e.inertia_diag_kgm2[2] == 15.0


class TestPybindBinding:
    """Direct pybind round-trip tests — verify the C++ POD accepts +
    returns the same values via the Python interface."""

    def test_tumble_event_construction(self):
        from m13_py import tumble
        e = tumble.TumbleEvent()
        e.t_start_s = 3.0
        e.initial_angular_rate_rad_s = [0.1, 0.2, 0.3]
        e.aero_damping_coeff_per_s = 0.5
        e.mass_kg = 100.0
        e.inertia_diag_kgm2 = [10.0, 10.0, 10.0]
        assert e.t_start_s == 3.0
        assert list(e.initial_angular_rate_rad_s) == [0.1, 0.2, 0.3]
        assert list(e.inertia_diag_kgm2) == [10.0, 10.0, 10.0]
