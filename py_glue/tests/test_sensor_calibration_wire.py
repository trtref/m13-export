"""J-SENSOR-CALIB-WIRE — factory-flow + Rule #20 bit-exact tests for the
newly-exposed GPS/Mag calibration knobs.

Covers the plumbing half of Rule #99 (does the operator field REACH C++?):

  * GPS lever-arm (``lever_arm_{x,y,z}_m``)  → NoisyTruthConfig.gps_lever_arm_body_m
  * GPS latency    (``latency_ms``)          → NoisyTruthConfig.gps_latency_s
  * Mag hard-iron  (``hard_iron_{x,y,z}_nt``)→ NoisyTruthConfig.mag_hard_iron_body_nt
  * Mag soft-iron  (``soft_iron_[xyz][xyz]``)→ NoisyTruthConfig.mag_soft_iron_[xyz][xyz]

The behavioural half (does it MOVE a trajectory observable?) lives in
``test_input_influence_sensor_calibration.py``.

Rule #20: every DEFAULT (no override) must reproduce the pre-change
NoisyTruthConfig bit-exact — zero lever-arm, zero latency, identity
soft-iron, zero hard-iron, canonical earth field untouched.

@req SR-SNS-RESOLVER-001 (DAL B)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.gnc_config import (  # noqa: E402
    BaroConfig,
    GpsConfig,
    GpsOverrides,
    ImuConfig,
    MagConfig,
    MagOverrides,
    SensorsConfig,
    default_sensors,
)

# The factory build requires the C++ pybind binding for m13_py.gnc.
try:
    import m13_py as _m13_py  # noqa: E402

    _m13_py.gnc.NoisyTruthConfig()
    _has_gnc_binding = True
except (ImportError, AttributeError):
    _has_gnc_binding = False

pytestmark = pytest.mark.skipif(
    not _has_gnc_binding,
    reason="m13_py.gnc C++ binding unavailable",
)

_SOFT_AXES = ("xx", "xy", "xz", "yx", "yy", "yz", "zx", "zy", "zz")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _all_active_phases():
    on = {"imu": True, "gps": True, "baro": True, "mag": True}
    return {"boost": dict(on), "coast": dict(on), "terminal": dict(on)}


def _unit_mult():
    return {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0}


def _custom_cfg(*, gps_overrides=None, mag_overrides=None):
    """A fully-populated custom-mode SensorsConfig.

    Custom mode requires every active sensor to carry a chip_ref OR an
    overrides block, so the IMU/Baro get a chip and the GPS/Mag carry the
    override under test (falling back to a chip when no override is given).
    """
    return SensorsConfig(
        mode="custom",
        per_phase=_all_active_phases(),
        noise_multipliers=_unit_mult(),
        imu=ImuConfig(chip_ref="bmi088"),
        baro=BaroConfig(chip_ref="bmp388"),
        gps=(
            GpsConfig(overrides=gps_overrides)
            if gps_overrides is not None
            else GpsConfig(chip_ref="ublox-zed-f9p")
        ),
        mag=(
            MagConfig(chip_ref="bmm150", overrides=mag_overrides)
            if mag_overrides is not None
            else MagConfig(chip_ref="bmm150")
        ),
    )


def _build(cfg):
    from m13_py.server.gnc_factories import (
        build_noisy_truth_config_from_sensors_config,
    )

    return build_noisy_truth_config_from_sensors_config(cfg)


# ---------------------------------------------------------------------------
# Rule #20 — defaults are bit-exact (no override → legacy C++ config)
# ---------------------------------------------------------------------------


def test_defaults_leave_lever_arm_zero():
    nt = _build(_custom_cfg())
    assert list(nt.gps_lever_arm_body_m) == [0.0, 0.0, 0.0]


def test_ideal_mode_leaves_latency_zero():
    # Ideal mode has no chip datasheet ⇒ latency stays at the C++ legacy 0.
    nt = _build(default_sensors())
    assert nt.gps_latency_s == 0.0


def test_zed_f9p_chip_latency_auto_consumed():
    # Option A (J-SENSOR-CALIB-WIRE): the ublox-zed-f9p datasheet declares a
    # 50 ms fix latency (sensor_library.yaml). It is now auto-consumed into
    # the noisy backend even without an explicit override — closing the
    # "defined-but-unconsumed" silent-backdoor the audit flagged.
    nt = _build(_custom_cfg())
    assert nt.gps_latency_s == pytest.approx(0.05)


def test_defaults_leave_hard_iron_zero():
    nt = _build(_custom_cfg())
    assert list(nt.mag_hard_iron_body_nt) == [0.0, 0.0, 0.0]


def test_defaults_leave_soft_iron_identity():
    nt = _build(_custom_cfg())
    for a in _SOFT_AXES:
        expect = 1.0 if a[0] == a[1] else 0.0
        assert getattr(nt, f"mag_soft_iron_{a}") == expect, a


def test_defaults_leave_earth_field_canonical():
    # Skipped-when-identity path must never rewrite the reference field.
    nt = _build(_custom_cfg())
    assert list(nt.mag_earth_field_ned_nt) == [20000.0, 0.0, 44000.0]


# ---------------------------------------------------------------------------
# GPS lever-arm — each axis flows independently
# ---------------------------------------------------------------------------


def test_lever_arm_x_flows():
    nt = _build(_custom_cfg(gps_overrides=GpsOverrides(lever_arm_x_m=1.25)))
    assert nt.gps_lever_arm_body_m[0] == pytest.approx(1.25)
    assert nt.gps_lever_arm_body_m[1] == 0.0
    assert nt.gps_lever_arm_body_m[2] == 0.0


def test_lever_arm_y_flows():
    nt = _build(_custom_cfg(gps_overrides=GpsOverrides(lever_arm_y_m=-0.75)))
    assert nt.gps_lever_arm_body_m[1] == pytest.approx(-0.75)
    assert nt.gps_lever_arm_body_m[0] == 0.0
    assert nt.gps_lever_arm_body_m[2] == 0.0


def test_lever_arm_z_flows():
    nt = _build(_custom_cfg(gps_overrides=GpsOverrides(lever_arm_z_m=0.4)))
    assert nt.gps_lever_arm_body_m[2] == pytest.approx(0.4)
    assert nt.gps_lever_arm_body_m[0] == 0.0
    assert nt.gps_lever_arm_body_m[1] == 0.0


def test_lever_arm_all_three_axes():
    nt = _build(
        _custom_cfg(
            gps_overrides=GpsOverrides(
                lever_arm_x_m=1.5, lever_arm_y_m=-0.3, lever_arm_z_m=0.9
            )
        )
    )
    assert list(nt.gps_lever_arm_body_m) == pytest.approx([1.5, -0.3, 0.9])


# ---------------------------------------------------------------------------
# GPS latency — ms → s conversion
# ---------------------------------------------------------------------------


def test_latency_ms_converts_to_seconds():
    nt = _build(_custom_cfg(gps_overrides=GpsOverrides(latency_ms=250.0)))
    assert nt.gps_latency_s == pytest.approx(0.25)


def test_latency_zero_ms_stays_zero():
    nt = _build(_custom_cfg(gps_overrides=GpsOverrides(latency_ms=0.0)))
    assert nt.gps_latency_s == 0.0


@pytest.mark.parametrize("backend", ["ekf15", "ekf22", "ukf15", "ckf15"])
def test_gps_installation_flows_to_every_kalman_wrapper(backend):
    from m13_py.server.gnc_factories import build_navigation_backend

    sensors = _custom_cfg(
        gps_overrides=GpsOverrides(
            latency_ms=125.0,
            lever_arm_x_m=1.0,
            lever_arm_y_m=-0.5,
            lever_arm_z_m=0.25,
        )
    )
    nav = build_navigation_backend(backend, sensors=sensors)
    model = nav.config.sensor_model
    assert model.gps_latency_s == pytest.approx(0.125)
    assert list(model.gps_lever_arm_body_m) == pytest.approx([1.0, -0.5, 0.25])


@pytest.mark.parametrize("backend", ["ekf15", "ekf22"])
def test_mag_installation_flows_to_mag_fusing_kalman_wrappers(backend):
    from m13_py.server.gnc_factories import build_navigation_backend

    sensors = _custom_cfg(
        mag_overrides=MagOverrides(
            hard_iron_x_nt=3500.0,
            soft_iron_xy=0.12,
        )
    )
    nav = build_navigation_backend(backend, sensors=sensors)
    model = nav.config.sensor_model
    assert model.mag_hard_iron_body_nt[0] == pytest.approx(3500.0)
    assert model.mag_soft_iron_xy == pytest.approx(0.12)


# ---------------------------------------------------------------------------
# Mag hard-iron — each axis flows independently
# ---------------------------------------------------------------------------


def test_hard_iron_x_flows():
    nt = _build(_custom_cfg(mag_overrides=MagOverrides(hard_iron_x_nt=3000.0)))
    assert nt.mag_hard_iron_body_nt[0] == pytest.approx(3000.0)
    assert nt.mag_hard_iron_body_nt[1] == 0.0
    assert nt.mag_hard_iron_body_nt[2] == 0.0


def test_hard_iron_y_flows():
    nt = _build(_custom_cfg(mag_overrides=MagOverrides(hard_iron_y_nt=-1500.0)))
    assert nt.mag_hard_iron_body_nt[1] == pytest.approx(-1500.0)


def test_hard_iron_z_flows():
    nt = _build(_custom_cfg(mag_overrides=MagOverrides(hard_iron_z_nt=800.0)))
    assert nt.mag_hard_iron_body_nt[2] == pytest.approx(800.0)


def test_hard_iron_all_three_axes():
    nt = _build(
        _custom_cfg(
            mag_overrides=MagOverrides(
                hard_iron_x_nt=3000.0, hard_iron_y_nt=-1500.0, hard_iron_z_nt=800.0
            )
        )
    )
    assert list(nt.mag_hard_iron_body_nt) == pytest.approx([3000.0, -1500.0, 800.0])


# ---------------------------------------------------------------------------
# Mag soft-iron — each of the 9 matrix elements flows independently
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("axis", _SOFT_AXES)
def test_soft_iron_axis_flows(axis):
    diag = axis[0] == axis[1]
    # Perturb this element only, keep the rest at identity.
    val = 1.2 if diag else 0.18
    nt = _build(_custom_cfg(mag_overrides=MagOverrides(**{f"soft_iron_{axis}": val})))
    assert getattr(nt, f"mag_soft_iron_{axis}") == pytest.approx(val)
    # Every other element stays at its identity default.
    for other in _SOFT_AXES:
        if other == axis:
            continue
        expect = 1.0 if other[0] == other[1] else 0.0
        assert getattr(nt, f"mag_soft_iron_{other}") == expect, other


def test_soft_iron_full_matrix_flows():
    vals = {
        "xx": 1.1, "xy": 0.02, "xz": -0.03,
        "yx": 0.04, "yy": 0.95, "yz": 0.05,
        "zx": -0.06, "zy": 0.07, "zz": 1.05,
    }
    nt = _build(_custom_cfg(mag_overrides=MagOverrides(**{f"soft_iron_{k}": v for k, v in vals.items()})))
    for a, v in vals.items():
        assert getattr(nt, f"mag_soft_iron_{a}") == pytest.approx(v), a
