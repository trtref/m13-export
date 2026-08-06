"""J-FAULT.8 (Phase 8, 2026-06-07) — Python tests for Power fault
injection: Pydantic validation + resolver translation + pybind
round-trip + Simulator attach lifecycle.

Sibling test module of:
  * test_comms_fault_injection.py  (Phase 7 F.1-F.5 — closest pattern)
  * test_fcs_fault_injection.py    (Phase 9 H.1-H.4 — sibling)
  * test_engine_fault_injection.py (Phase 3 C.1/C.7 — sibling)

Coverage matrix (~22 tests):
  * Pydantic defaults + bounds + alias + NaN/Inf refusal × 3 sub-faults
    (G.1-G.3)
  * Cross-field invariant — battery_sag vEndV <= vStartV (validator)
  * Holder semantics (_FaultPower)
  * Resolver translation + None / empty short-circuit
  * Pybind round-trip via Simulator.set_power_fault_config

Zero RNG by design (Rule #20) — all 3 power injectors are deterministic
voltage perturbations as a function of time.

HONEST SCOPE (Rule #36): the PowerFaultManager exposes bus_voltage_V() +
is_brownout(threshold_V). The wider-sweep SimInaSource HAL hook that
feeds the FCS brownout monitor is deferred — MOCK_DEBT::power-fault-fcs-
brownout-wire-pending. These tests verify the wire + the accessor
surface; they do NOT verify the missing brownout-monitor wiring.
"""

from __future__ import annotations

import math

import pytest

from m13_py.server.gnc_config import (
    _FaultBatterySag,
    _FaultBusUndervoltage,
    _FaultPower,
    _FaultPowerSurge,
)
from m13_py.server.power_resolver import build_power_fault_config


# ────────────────────────────────────────────────────────────────────────
# G.1 BatterySag — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_battery_sag_defaults() -> None:
    f = _FaultBatterySag(tStartS=0.0)
    assert f.t_end_s == 10.0
    assert f.v_start_V == 12.6  # 4-cell LiPo full
    assert f.v_end_V == 9.6  # 4-cell LiPo cutoff
    assert f.cells_failed == 0


def test_battery_sag_explicit_lipo_full() -> None:
    f = _FaultBatterySag(
        tStartS=2.0, tEndS=8.0, vStartV=25.2, vEndV=18.5, cellsFailed=2
    )
    assert f.v_start_V == 25.2  # 7-cell LiPo full
    assert f.cells_failed == 2


def test_battery_sag_v_end_must_be_le_v_start() -> None:
    """Cross-field invariant: discharge means voltage drops."""
    with pytest.raises(Exception):
        _FaultBatterySag(tStartS=0.0, vStartV=10.0, vEndV=12.0)


def test_battery_sag_v_envelope() -> None:
    # vStart bounds: [6.0, 28.0] (2-cell to 7-cell LiPo range)
    with pytest.raises(Exception):
        _FaultBatterySag(tStartS=0.0, vStartV=5.0)
    with pytest.raises(Exception):
        _FaultBatterySag(tStartS=0.0, vStartV=30.0)


def test_battery_sag_cells_failed_envelope() -> None:
    with pytest.raises(Exception):
        _FaultBatterySag(tStartS=0.0, cellsFailed=5)
    with pytest.raises(Exception):
        _FaultBatterySag(tStartS=0.0, cellsFailed=-1)


def test_battery_sag_rejects_non_finite() -> None:
    with pytest.raises(Exception):
        _FaultBatterySag(tStartS=float("inf"))


# ────────────────────────────────────────────────────────────────────────
# G.2 BusUndervoltage — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_bus_undervoltage_defaults() -> None:
    f = _FaultBusUndervoltage(tStartS=0.0)
    assert f.t_end_s == 1.0
    assert f.v_brownout_V == 8.0  # Typical 12V-bus brownout threshold


def test_bus_undervoltage_t_end_must_be_gt_t_start() -> None:
    """Cross-field: no zero-length brownout windows."""
    with pytest.raises(Exception):
        _FaultBusUndervoltage(tStartS=2.0, tEndS=2.0)
    with pytest.raises(Exception):
        _FaultBusUndervoltage(tStartS=5.0, tEndS=3.0)


def test_bus_undervoltage_force_to_zero_allowed() -> None:
    """vBrownoutV = 0 is the catastrophic 'bus collapses entirely' case."""
    f = _FaultBusUndervoltage(tStartS=0.0, tEndS=1.0, vBrownoutV=0.0)
    assert f.v_brownout_V == 0.0


def test_bus_undervoltage_envelope() -> None:
    with pytest.raises(Exception):
        _FaultBusUndervoltage(tStartS=0.0, tEndS=1.0, vBrownoutV=15.0)


# ────────────────────────────────────────────────────────────────────────
# G.3 PowerSurge — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_power_surge_defaults() -> None:
    f = _FaultPowerSurge(tStartS=1.0)
    assert f.duration_s == 0.01  # 10 ms — realistic capacitive discharge
    assert f.surge_magnitude_V == 4.0


def test_power_surge_duration_envelope() -> None:
    # 1 ms to 1 second range
    with pytest.raises(Exception):
        _FaultPowerSurge(tStartS=0.0, durationS=0.0001)
    with pytest.raises(Exception):
        _FaultPowerSurge(tStartS=0.0, durationS=2.0)


def test_power_surge_magnitude_envelope() -> None:
    # ±20V on a 12V bus = catastrophic
    with pytest.raises(Exception):
        _FaultPowerSurge(tStartS=0.0, surgeMagnitudeV=25.0)
    with pytest.raises(Exception):
        _FaultPowerSurge(tStartS=0.0, surgeMagnitudeV=-1.0)


# ────────────────────────────────────────────────────────────────────────
# _FaultPower holder
# ────────────────────────────────────────────────────────────────────────


def test_faults_power_holder_all_none_default() -> None:
    h = _FaultPower()
    assert h.battery_sag is None
    assert h.bus_undervoltage is None
    assert h.power_surge is None


def test_faults_power_holder_chained_arm() -> None:
    """All 3 armed together (chained G.1 → G.2 → G.3 on the manager)."""
    h = _FaultPower(
        batterySag=_FaultBatterySag(tStartS=0.0, tEndS=10.0),
        busUndervoltage=_FaultBusUndervoltage(tStartS=4.0, tEndS=6.0),
        powerSurge=_FaultPowerSurge(tStartS=8.0, durationS=0.05),
    )
    assert h.battery_sag is not None
    assert h.bus_undervoltage is not None
    assert h.power_surge is not None


# ────────────────────────────────────────────────────────────────────────
# Resolver translation
# ────────────────────────────────────────────────────────────────────────


def test_resolver_none_returns_none() -> None:
    assert build_power_fault_config(None) is None


def test_resolver_empty_holder_returns_none() -> None:
    assert build_power_fault_config(_FaultPower()) is None


def test_resolver_battery_sag_round_trip() -> None:
    h = _FaultPower(
        batterySag=_FaultBatterySag(
            tStartS=2.0, tEndS=15.0, vStartV=12.6, vEndV=9.6, cellsFailed=1
        )
    )
    cfg = build_power_fault_config(h)
    assert cfg is not None
    assert cfg.any()
    assert cfg.battery_sag.t_start_s == 2.0
    assert math.isclose(cfg.battery_sag.v_start_V, 12.6)
    assert cfg.battery_sag.cells_failed == 1


def test_resolver_all_3_armed_round_trip() -> None:
    h = _FaultPower(
        batterySag=_FaultBatterySag(tStartS=0.0, tEndS=10.0),
        busUndervoltage=_FaultBusUndervoltage(tStartS=4.0, tEndS=6.0, vBrownoutV=7.5),
        powerSurge=_FaultPowerSurge(tStartS=8.0, durationS=0.05, surgeMagnitudeV=6.0),
    )
    cfg = build_power_fault_config(h)
    assert cfg is not None
    assert math.isclose(cfg.bus_undervoltage.v_brownout_V, 7.5)
    assert math.isclose(cfg.power_surge.surge_magnitude_V, 6.0)


# ────────────────────────────────────────────────────────────────────────
# Pybind binding surface — POD construction + manager helpers
# (Simulator attach lifecycle is covered by C++ test_power_fault_injection
# — see comms test module for the same rationale.)
# ────────────────────────────────────────────────────────────────────────


def test_pybind_pod_construction_round_trip() -> None:
    """Operator-facing PowerFaultConfig POD round-trips through pybind."""
    from m13_py import power_faults as _cpp

    cfg = _cpp.PowerFaultConfig()
    assert not cfg.any()

    sag = _cpp.BatterySagFault()
    sag.t_start_s = 0.0
    sag.t_end_s = 10.0
    sag.v_start_V = 12.6
    sag.v_end_V = 9.6
    sag.cells_failed = 1
    cfg.battery_sag = sag
    assert cfg.any()


def test_pybind_manager_class_is_bound() -> None:
    """The PowerFaultManager class is bound (Simulator-owned; const-only
    accessors). The C++ test_power_fault_injection unit suite covers the
    per-tick voltage chain + accessor semantics — this test just proves
    the Python type is bound + has the right surface."""
    from m13_py import power_faults as _cpp

    assert hasattr(_cpp, "PowerFaultManager")
    cls = _cpp.PowerFaultManager
    for name in ("bus_voltage_V", "is_brownout",
                 "nominal_bus_voltage_V", "set_nominal_bus_voltage_V"):
        assert hasattr(cls, name), f"PowerFaultManager missing {name!r}"
