"""J-FAULT.4.2 (Phase 4 D.2, 2026-06-07) — Pydantic + resolver tests for
the PlumeImpingementFault permanent post-separation physics wire.

Covers Rule #29 essentials:
  * Essential #1 (adversarial): NaN/Inf + envelope rejection.
  * Essential #2 (baseline): None config ⇒ no-op resolver = byte-exact.
  * Essential #6 (fault-injection): Pydantic + resolver + pybind round-trip.

Sibling of test_recontact_fault.py + test_tumble_fault.py +
test_pogo_fault.py + test_engine_fault_injection.py.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError


def _canonical_kwargs():
    return dict(
        tIgnitionS=1.0,
        tEndS=0.0,
        plumeHalfAngleDeg=15.0,
        plumeOriginOffsetM=0.0,
        thermalFluxAt1mWM2=100000.0,
        dynamicPressureAt1mPa=500.0,
        boosterExposedAreaM2=0.1,
        boosterThermalLimitWM2=500000.0,
    )


class TestFaultPlumeImpingementBoundary:

    def test_canonical_payload_accepts(self):
        from m13_py.server.gnc_config import _FaultPlumeImpingement
        p = _FaultPlumeImpingement(**_canonical_kwargs())
        assert p.t_ignition_s == 1.0
        assert p.plume_half_angle_deg == 15.0

    def test_negative_t_ignition_rejected(self):
        from m13_py.server.gnc_config import _FaultPlumeImpingement
        kw = _canonical_kwargs()
        kw["tIgnitionS"] = -1.0
        with pytest.raises(ValidationError):
            _FaultPlumeImpingement(**kw)

    def test_zero_half_angle_rejected(self):
        from m13_py.server.gnc_config import _FaultPlumeImpingement
        kw = _canonical_kwargs()
        kw["plumeHalfAngleDeg"] = 0.0  # gt=0
        with pytest.raises(ValidationError):
            _FaultPlumeImpingement(**kw)

    def test_excessive_half_angle_rejected(self):
        from m13_py.server.gnc_config import _FaultPlumeImpingement
        kw = _canonical_kwargs()
        kw["plumeHalfAngleDeg"] = 91.0  # le=90
        with pytest.raises(ValidationError):
            _FaultPlumeImpingement(**kw)

    def test_zero_thermal_flux_rejected(self):
        from m13_py.server.gnc_config import _FaultPlumeImpingement
        kw = _canonical_kwargs()
        kw["thermalFluxAt1mWM2"] = 0.0
        with pytest.raises(ValidationError):
            _FaultPlumeImpingement(**kw)

    def test_nan_field_rejected(self):
        from m13_py.server.gnc_config import _FaultPlumeImpingement
        kw = _canonical_kwargs()
        kw["plumeOriginOffsetM"] = float("nan")
        with pytest.raises(ValidationError):
            _FaultPlumeImpingement(**kw)

    def test_inverted_window_rejected(self):
        from m13_py.server.gnc_config import _FaultPlumeImpingement
        kw = _canonical_kwargs()
        kw["tIgnitionS"] = 5.0
        kw["tEndS"] = 2.0  # < t_ignition
        with pytest.raises(ValidationError):
            _FaultPlumeImpingement(**kw)


class TestApplyPlumeToSimulator:

    def test_none_is_noop(self):
        from m13_py.server.plume_resolver import apply_plume_to_simulator

        class FakeSim:
            calls = 0
            def set_plume_impingement_event(self, e):
                self.calls += 1

        sim = FakeSim()
        apply_plume_to_simulator(sim, None)
        assert sim.calls == 0

    def test_packs_pydantic_to_cpp_event(self):
        from m13_py.server.gnc_config import _FaultPlumeImpingement
        from m13_py.server.plume_resolver import apply_plume_to_simulator

        captured = []

        class FakeSim:
            def set_plume_impingement_event(self, event):
                captured.append(event)

        sim = FakeSim()
        fault = _FaultPlumeImpingement(**_canonical_kwargs())
        apply_plume_to_simulator(sim, fault)
        assert len(captured) == 1
        e = captured[0]
        assert e.t_ignition_s == 1.0
        assert e.plume_half_angle_deg == 15.0
        assert e.thermal_flux_at_1m_W_m2 == 100000.0


class TestPybindBinding:

    def test_plume_event_construction(self):
        from m13_py import plume
        e = plume.PlumeImpingementEvent()
        e.t_ignition_s = 2.0
        e.plume_half_angle_deg = 12.0
        e.thermal_flux_at_1m_W_m2 = 50000.0
        assert e.t_ignition_s == 2.0
        assert e.plume_half_angle_deg == 12.0
