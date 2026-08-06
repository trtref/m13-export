"""J-FAULT.10 (Phase 10, 2026-06-07) — Python tests for Environment
fault injection: Pydantic validation + resolver translation + pybind
round-trip + Simulator attach lifecycle.

Sibling test module of:
  * test_comms_fault_injection.py   (Phase 7 F.1-F.5 — closest pattern,
                                     same channel-enum mapping shape)
  * test_power_fault_injection.py   (Phase 8 G.1-G.3 — sibling)
  * test_fcs_fault_injection.py     (Phase 9 H.1-H.4 — sibling)

Coverage matrix (~25 tests):
  * Pydantic defaults + bounds + alias + NaN/Inf refusal × 4 sub-faults
    (I.1-I.4)
  * Holder semantics (_FaultEnvironment with all-None / partial /
    all-armed)
  * Resolver translation (Pydantic → C++ POD): per-field + channel-enum
    mapping + None / empty short-circuit
  * Pybind binding surface — POD construction + SensorChannel enum +
    EnvironmentFaultManager class

Zero RNG by design (Rule #20) — all 4 environment injectors are
deterministic atmospheric perturbations as a function of time + altitude.

HONEST SCOPE (Rule #36): the EnvironmentFaultManager exposes
``wind_perturbation_ned`` + ``density_multiplier`` + ``is_sensor_jammed``
+ ``solar_severity`` accessors. The wider-sweep callsite wiring
(AerodynamicsModel wind input, AtmosphereModel density lookup, sensor
noise pipelines, GPS skip / mag noise / ECC rate) is deferred — see
MOCK_DEBT::env-fault-* entries (6 entries). These tests verify the wire
+ the accessor surface; they do NOT verify the missing callsite wiring.
"""

from __future__ import annotations

import math

import pytest

from m13_py.server.environment_resolver import build_environment_fault_config
from m13_py.server.gnc_config import (
    _FaultEmiInterference,
    _FaultEnvironment,
    _FaultSolarFlare,
    _FaultThermalLayer,
    _FaultWindGust,
)


# ────────────────────────────────────────────────────────────────────────
# I.1 WindGust — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_wind_gust_defaults() -> None:
    f = _FaultWindGust(tStartS=0.0)
    assert f.duration_s == 5.0
    assert f.gust_north_mps == 10.0  # Pydantic default
    assert f.gust_east_mps == 0.0
    assert f.gust_down_mps == 0.0


def test_wind_gust_explicit_max_q_jet_stream() -> None:
    """A 30 m/s northward gust at max-Q is plausible mountain wave."""
    f = _FaultWindGust(
        tStartS=8.0,
        durationS=6.0,
        gustNorthMps=30.0,
        gustEastMps=-5.0,
        gustDownMps=2.0,
    )
    assert f.t_start_s == 8.0
    assert math.isclose(f.gust_north_mps, 30.0)
    assert math.isclose(f.gust_east_mps, -5.0)


def test_wind_gust_alias_only() -> None:
    """Operator-facing JSON uses camelCase aliases (Rule #14 schema parity)."""
    f = _FaultWindGust(**{"tStartS": 4.0, "durationS": 2.0, "gustEastMps": 8.0})
    assert f.t_start_s == 4.0
    assert f.duration_s == 2.0
    assert f.gust_east_mps == 8.0


def test_wind_gust_duration_envelope() -> None:
    # 0.1 s to 60 s (100 ms to 1 min gust)
    with pytest.raises(Exception):
        _FaultWindGust(tStartS=0.0, durationS=0.05)
    with pytest.raises(Exception):
        _FaultWindGust(tStartS=0.0, durationS=65.0)


def test_wind_gust_magnitude_envelope() -> None:
    # |gust| ≤ 100 m/s = ~360 km/h Saturn-V class
    with pytest.raises(Exception):
        _FaultWindGust(tStartS=0.0, gustNorthMps=150.0)
    with pytest.raises(Exception):
        _FaultWindGust(tStartS=0.0, gustDownMps=-150.0)


def test_wind_gust_rejects_non_finite() -> None:
    with pytest.raises(Exception):
        _FaultWindGust(tStartS=float("nan"))
    with pytest.raises(Exception):
        _FaultWindGust(tStartS=0.0, gustEastMps=float("inf"))


# ────────────────────────────────────────────────────────────────────────
# I.2 ThermalLayer — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_thermal_layer_defaults() -> None:
    f = _FaultThermalLayer(tStartS=0.0)
    assert f.duration_s == 30.0
    assert f.transition_altitude_m == 5000.0  # Tropopause shoulder default
    assert f.density_multiplier == 0.85  # 15% density drop


def test_thermal_layer_density_envelope() -> None:
    # densityMultiplier ∈ [0.5, 2.0]
    with pytest.raises(Exception):
        _FaultThermalLayer(tStartS=0.0, densityMultiplier=0.4)
    with pytest.raises(Exception):
        _FaultThermalLayer(tStartS=0.0, densityMultiplier=2.5)


def test_thermal_layer_altitude_envelope() -> None:
    # [0, 100_000] m
    with pytest.raises(Exception):
        _FaultThermalLayer(tStartS=0.0, transitionAltitudeM=-1.0)
    with pytest.raises(Exception):
        _FaultThermalLayer(tStartS=0.0, transitionAltitudeM=150000.0)


def test_thermal_layer_duration_envelope() -> None:
    # 0.1 s to 600 s (10 min — typical transit time through layer)
    with pytest.raises(Exception):
        _FaultThermalLayer(tStartS=0.0, durationS=0.05)
    with pytest.raises(Exception):
        _FaultThermalLayer(tStartS=0.0, durationS=700.0)


def test_thermal_layer_rejects_non_finite() -> None:
    with pytest.raises(Exception):
        _FaultThermalLayer(tStartS=float("inf"))


# ────────────────────────────────────────────────────────────────────────
# I.3 EmiInterference — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_emi_interference_defaults() -> None:
    f = _FaultEmiInterference(tStartS=2.0)
    assert f.t_end_s == 5.0
    assert f.channel == "all"
    assert f.noise_floor_dB == 40.0


def test_emi_interference_explicit_channel() -> None:
    f = _FaultEmiInterference(
        tStartS=3.0, tEndS=8.0, channel="gps", noiseFloorDB=80.0
    )
    assert f.channel == "gps"
    assert f.noise_floor_dB == 80.0


def test_emi_interference_channel_literal_enforced() -> None:
    """Pydantic Literal rejects unknown channels — safety against typos."""
    with pytest.raises(Exception):
        _FaultEmiInterference(tStartS=0.0, channel="radar")  # type: ignore[arg-type]


def test_emi_interference_noise_floor_envelope() -> None:
    # noiseFloorDB ∈ [0, 120] — 120 dB ≈ Soviet-era radar jamming
    with pytest.raises(Exception):
        _FaultEmiInterference(tStartS=0.0, noiseFloorDB=-5.0)
    with pytest.raises(Exception):
        _FaultEmiInterference(tStartS=0.0, noiseFloorDB=150.0)


def test_emi_interference_rejects_non_finite() -> None:
    with pytest.raises(Exception):
        _FaultEmiInterference(tStartS=float("nan"))


# ────────────────────────────────────────────────────────────────────────
# I.4 SolarFlare — Pydantic
# ────────────────────────────────────────────────────────────────────────


def test_solar_flare_defaults() -> None:
    f = _FaultSolarFlare(tStartS=0.0)
    assert f.duration_s == 120.0  # 2 min (sub-flare test window)
    assert f.severity == 0.5  # Mid-X-class default


def test_solar_flare_severity_envelope() -> None:
    # severity ∈ [0.0, 1.0] — normalised X-class intensity
    with pytest.raises(Exception):
        _FaultSolarFlare(tStartS=0.0, severity=-0.1)
    with pytest.raises(Exception):
        _FaultSolarFlare(tStartS=0.0, severity=1.5)


def test_solar_flare_duration_envelope() -> None:
    # 1 s to 7200 s (2 hr); real flares 10-60 min
    with pytest.raises(Exception):
        _FaultSolarFlare(tStartS=0.0, durationS=0.5)
    with pytest.raises(Exception):
        _FaultSolarFlare(tStartS=0.0, durationS=8000.0)


def test_solar_flare_rejects_non_finite() -> None:
    with pytest.raises(Exception):
        _FaultSolarFlare(tStartS=float("inf"))


# ────────────────────────────────────────────────────────────────────────
# _FaultEnvironment holder — independence + Optional semantics
# ────────────────────────────────────────────────────────────────────────


def test_faults_environment_holder_all_none_default() -> None:
    """The 4 fields are independent + all default to None."""
    h = _FaultEnvironment()
    assert h.wind_gust is None
    assert h.thermal_layer is None
    assert h.emi_interference is None
    assert h.solar_flare is None


def test_faults_environment_holder_partial_arm() -> None:
    """The operator can arm any subset (e.g. only I.1 + I.4)."""
    h = _FaultEnvironment(
        windGust=_FaultWindGust(tStartS=10.0, gustNorthMps=15.0),
        solarFlare=_FaultSolarFlare(tStartS=0.0, durationS=60.0, severity=0.7),
    )
    assert h.wind_gust is not None
    assert h.thermal_layer is None
    assert h.emi_interference is None
    assert h.solar_flare is not None


def test_faults_environment_holder_chained_arm_all_4() -> None:
    """All 4 armed together (operator chains a worst-case environment)."""
    h = _FaultEnvironment(
        windGust=_FaultWindGust(tStartS=10.0, gustNorthMps=20.0),
        thermalLayer=_FaultThermalLayer(tStartS=20.0, transitionAltitudeM=10000.0),
        emiInterference=_FaultEmiInterference(tStartS=30.0, tEndS=40.0, channel="gps"),
        solarFlare=_FaultSolarFlare(tStartS=0.0, durationS=600.0, severity=0.8),
    )
    assert h.wind_gust is not None
    assert h.thermal_layer is not None
    assert h.emi_interference is not None
    assert h.solar_flare is not None


# ────────────────────────────────────────────────────────────────────────
# Resolver translation — Pydantic → C++ POD round-trip
# ────────────────────────────────────────────────────────────────────────


def test_resolver_none_returns_none() -> None:
    """Bit-exact baseline (Rule #20): None ⇒ skip C++ attach entirely."""
    assert build_environment_fault_config(None) is None


def test_resolver_empty_holder_returns_none() -> None:
    """All-None holder ⇒ no C++ attach (saves the manager unique_ptr alloc)."""
    assert build_environment_fault_config(_FaultEnvironment()) is None


def test_resolver_wind_gust_round_trip() -> None:
    h = _FaultEnvironment(
        windGust=_FaultWindGust(
            tStartS=8.0, durationS=6.0,
            gustNorthMps=15.0, gustEastMps=-3.0, gustDownMps=1.0,
        )
    )
    cfg = build_environment_fault_config(h)
    assert cfg is not None
    assert cfg.any()
    assert cfg.wind_gust.t_start_s == 8.0
    assert math.isclose(cfg.wind_gust.duration_s, 6.0)
    assert math.isclose(cfg.wind_gust.gust_north_mps, 15.0)
    assert math.isclose(cfg.wind_gust.gust_east_mps, -3.0)
    assert math.isclose(cfg.wind_gust.gust_down_mps, 1.0)


def test_resolver_channel_enum_mapping() -> None:
    """The 6 Pydantic Literal values map 1:1 to the C++ SensorChannel."""
    from m13_py import environment_faults as _cpp

    for py_value, cpp_value in [
        ("imu", _cpp.SensorChannel.Imu),
        ("gps", _cpp.SensorChannel.Gps),
        ("mag", _cpp.SensorChannel.Mag),
        ("baro", _cpp.SensorChannel.Baro),
        ("pitot", _cpp.SensorChannel.Pitot),
        ("all", _cpp.SensorChannel.All),
    ]:
        cfg = build_environment_fault_config(
            _FaultEnvironment(emiInterference=_FaultEmiInterference(
                tStartS=0.0, tEndS=1.0, channel=py_value,  # type: ignore[arg-type]
                noiseFloorDB=50.0,
            ))
        )
        assert cfg is not None
        assert cfg.emi_interference.channel == cpp_value


def test_resolver_all_4_armed_round_trip() -> None:
    h = _FaultEnvironment(
        windGust=_FaultWindGust(tStartS=5.0, durationS=3.0, gustNorthMps=20.0),
        thermalLayer=_FaultThermalLayer(
            tStartS=10.0, durationS=60.0,
            transitionAltitudeM=12000.0, densityMultiplier=0.7,
        ),
        emiInterference=_FaultEmiInterference(
            tStartS=15.0, tEndS=25.0, channel="gps", noiseFloorDB=80.0,
        ),
        solarFlare=_FaultSolarFlare(tStartS=0.0, durationS=600.0, severity=0.9),
    )
    cfg = build_environment_fault_config(h)
    assert cfg is not None
    assert cfg.any()
    # I.1
    assert math.isclose(cfg.wind_gust.gust_north_mps, 20.0)
    # I.2
    assert math.isclose(cfg.thermal_layer.transition_altitude_m, 12000.0)
    assert math.isclose(cfg.thermal_layer.density_multiplier, 0.7)
    # I.3 — Python str → C++ enum
    from m13_py import environment_faults as _cpp
    assert cfg.emi_interference.channel == _cpp.SensorChannel.Gps
    assert math.isclose(cfg.emi_interference.noise_floor_dB, 80.0)
    # I.4
    assert math.isclose(cfg.solar_flare.severity, 0.9)


# ────────────────────────────────────────────────────────────────────────
# Pybind binding surface — POD construction + enum + manager helpers
# (Simulator attach lifecycle is covered by C++
# test_environment_fault_injection — see comms test module for the same
# rationale.)
# ────────────────────────────────────────────────────────────────────────


def test_pybind_pod_construction_round_trip() -> None:
    """Operator-facing EnvironmentFaultConfig POD round-trips through pybind."""
    from m13_py import environment_faults as _cpp

    cfg = _cpp.EnvironmentFaultConfig()
    assert not cfg.any()

    wg = _cpp.WindGustFault()
    wg.t_start_s = 10.0
    wg.duration_s = 5.0
    wg.gust_north_mps = 15.0
    wg.gust_east_mps = 0.0
    wg.gust_down_mps = 0.0
    cfg.wind_gust = wg
    assert cfg.any()


def test_pybind_sensor_channel_enum_values() -> None:
    """All 6 SensorChannel enum values are accessible."""
    from m13_py import environment_faults as _cpp

    for name in ("Imu", "Gps", "Mag", "Baro", "Pitot", "All"):
        assert hasattr(_cpp.SensorChannel, name), (
            f"SensorChannel missing {name!r}"
        )


def test_pybind_manager_class_is_bound() -> None:
    """The EnvironmentFaultManager class is bound (Simulator-owned;
    const-only accessors). The C++ test_environment_fault_injection unit
    suite covers the per-tick perturbation chain + accessor semantics —
    this test just proves the Python type is bound + has the right
    surface."""
    from m13_py import environment_faults as _cpp

    assert hasattr(_cpp, "EnvironmentFaultManager")
    cls = _cpp.EnvironmentFaultManager
    # The 4 accessors the wider-sweep callsite-wiring (AerodynamicsModel
    # + AtmosphereModel + sensor noise pipelines + GPS skip) + the
    # diagnostic tests will consume:
    for name in (
        "density_multiplier",
        "is_sensor_jammed",
        "is_solar_event_active",
        "solar_severity",
    ):
        assert hasattr(cls, name), f"EnvironmentFaultManager missing {name!r}"
