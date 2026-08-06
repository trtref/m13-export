"""J-R7.SENSOR-PHASE — unit tests for ``build_sensor_phase_mask`` (Stage 3.1
perPhase matrix → C++ ``SensorPhaseMask``).

Locks the all-on ⇒ None contract (bit-exact legacy path, Rule #20) and the
per-phase / per-sensor mapping. The all-on / None cases never touch the C++
binding (the helper returns None before constructing the mask); the partial
case constructs ``m13_py.sim.SensorPhaseMask`` so it also pins the pybind
surface (Rule #14 cross-language parity).

@req SR-SNS-PHASE-GATE-001 Rule #16 Rule #20
"""
from __future__ import annotations

from typing import Dict

from m13_py.server.gnc_config import SensorsConfig
from m13_py.server.gnc_factories import build_sensor_phase_mask


def _row(gps: bool = True, baro: bool = True, mag: bool = True) -> Dict[str, bool]:
    return {"imu": True, "gps": gps, "baro": baro, "mag": mag}


def _cfg(boost: Dict[str, bool], coast: Dict[str, bool], terminal: Dict[str, bool]):
    return SensorsConfig(
        mode="ideal",
        per_phase={"boost": boost, "coast": coast, "terminal": terminal},
        noise_multipliers={"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0},
    )


def test_none_when_sensors_cfg_none() -> None:
    assert build_sensor_phase_mask(None) is None


def test_none_when_all_gateable_on() -> None:
    # Every gps/baro/mag cell on ⇒ no gate constructed ⇒ bit-exact legacy.
    cfg = _cfg(_row(), _row(), _row())
    assert build_sensor_phase_mask(cfg) is None


def test_none_ignores_imu_column() -> None:
    # IMU is not gateable (propagation backbone), so toggling it must NOT
    # trigger a mask.
    boost = {"imu": False, "gps": True, "baro": True, "mag": True}
    cfg = _cfg(boost, _row(), _row())
    assert build_sensor_phase_mask(cfg) is None


def test_mask_built_when_gps_off_in_boost() -> None:
    cfg = _cfg(_row(gps=False), _row(), _row())
    mask = build_sensor_phase_mask(cfg)
    assert mask is not None
    assert mask.boost.gps is False
    assert mask.boost.baro is True
    assert mask.boost.mag is True
    # Other phases stay all-on.
    assert mask.coast.gps is True
    assert mask.terminal.gps is True


def test_mask_maps_all_three_phases_and_sensors() -> None:
    cfg = _cfg(
        _row(gps=False, baro=True, mag=True),
        _row(gps=True, baro=False, mag=True),
        _row(gps=True, baro=True, mag=False),
    )
    mask = build_sensor_phase_mask(cfg)
    assert mask is not None
    assert (mask.boost.gps, mask.boost.baro, mask.boost.mag) == (False, True, True)
    assert (mask.coast.gps, mask.coast.baro, mask.coast.mag) == (True, False, True)
    assert (mask.terminal.gps, mask.terminal.baro, mask.terminal.mag) == (True, True, False)
