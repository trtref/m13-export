"""R11-PYBIND — Parity tests for the SmokeObscuration binding.

The C++ primitive (R11.5.1-NEW) lives in
``core_cpp/src/gnc/smoke_obscuration.cpp`` and computes Beer–Lambert
extinction of a line-of-sight by a localised time-evolving smoke
cloud (CS / WP / HC / diesel fog / custom).  These tests verify the
binding round-trips the enum + struct fields and that the single-
and multi-instance LOS integrators return physically sensible
values.

@req SR-DSN-SMOKE-001 SR-DSN-SMOKE-002 SR-DSN-SMOKE-003
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

gnc = m13_py.gnc


# ---------------------------------------------------------------------------
# 1. SmokeKind enum — the 5 documented values per the header.
# ---------------------------------------------------------------------------
def test_smoke_kind_enum_members_reachable() -> None:
    members = {m.name for m in gnc.SmokeKind.__members__.values()}
    assert members == {"CS", "WhitePhosphorus", "HC", "DieselFog", "Custom"}


# ---------------------------------------------------------------------------
# 2. default_visible_extinction — anchored constants per header doc
#     (Lentz 1985 CS, Pfannenstiel 1994 WP, FM 3-50 HC, Hagan 2007 fog).
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("kind,expected", [
    (gnc.SmokeKind.CS,              3.0),
    (gnc.SmokeKind.WhitePhosphorus, 5.0),
    (gnc.SmokeKind.HC,              4.0),
    (gnc.SmokeKind.DieselFog,       2.5),
    (gnc.SmokeKind.Custom,          0.0),
])
def test_default_visible_extinction_per_kind(kind, expected) -> None:
    assert gnc.default_visible_extinction(kind) == pytest.approx(
        expected, rel=1e-12
    )


# ---------------------------------------------------------------------------
# 3. SmokeInstance defaults + Eigen::Vector3d round-trip through the
#     def_property setter pattern.
# ---------------------------------------------------------------------------
def test_smoke_instance_round_trips_eigen_position() -> None:
    instance = gnc.SmokeInstance()
    instance.deploy_time_s = 0.0
    instance.deploy_position_m = np.array([100.0, 50.0, 5.0])

    pos = np.asarray(instance.deploy_position_m)
    np.testing.assert_allclose(pos, [100.0, 50.0, 5.0], rtol=1e-12)
    # SmokeSpec defaults: CS canister anchored by the header docstring.
    assert instance.spec.kind == gnc.SmokeKind.CS
    assert instance.spec.initial_density_kg_m3 == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# 4. evaluate_multiple_instances with an empty list ⇒ transmittance = 1.0
#     (Beer–Lambert: no attenuator slabs).
# ---------------------------------------------------------------------------
def test_evaluate_empty_list_returns_unity_transmittance() -> None:
    query = gnc.SmokeObscurationQuery()
    query.t_now_s = 1.0
    query.observer_position_m = np.array([0.0, 0.0, 0.0])
    query.target_position_m = np.array([100.0, 0.0, 0.0])
    query.integration_step_m = 1.0

    r = gnc.evaluate_multiple_instances([], query)
    assert r.transmittance == 1.0
    assert r.optical_depth == 0.0
    assert r.instances_intersected == 0
    assert r.accumulated_path_through_smoke_m == 0.0
    assert r.below_detection_threshold is False


# ---------------------------------------------------------------------------
# 5. evaluate_single_instance — one fresh CS cloud sitting on the LOS
#     attenuates the beam below unity.
# ---------------------------------------------------------------------------
def test_single_cs_instance_reduces_transmittance() -> None:
    instance = gnc.SmokeInstance()
    instance.deploy_time_s = 0.0
    # Cloud centre at 50 m on the +X axis ⇒ the LOS from (0,0,0) →
    # (100,0,0) drills straight through.
    instance.deploy_position_m = np.array([50.0, 0.0, 0.0])
    instance.spec.kind = gnc.SmokeKind.CS
    # Pre-deploy buoyancy bias ⇒ keep the centre on the LOS for the
    # snapshot at t = 1 s.
    instance.spec.drift_velocity_z_m_s = 0.0

    query = gnc.SmokeObscurationQuery()
    query.t_now_s = 1.0
    query.observer_position_m = np.array([0.0, 0.0, 0.0])
    query.target_position_m = np.array([100.0, 0.0, 0.0])
    query.integration_step_m = 0.5

    r = gnc.evaluate_single_instance(instance, query)
    assert 0.0 < r.transmittance < 1.0
    assert r.optical_depth > 0.0
    assert r.accumulated_path_through_smoke_m > 0.0
    assert r.instances_intersected == 1


# ---------------------------------------------------------------------------
# 6. Multiplicative composition — 2 identical CS instances on the same
#     LOS give transmittance² (Beer–Lambert: parallel slabs multiply).
# ---------------------------------------------------------------------------
def test_two_overlapping_instances_compose_multiplicatively() -> None:
    a = gnc.SmokeInstance()
    a.deploy_position_m = np.array([50.0, 0.0, 0.0])
    a.spec.drift_velocity_z_m_s = 0.0
    b = gnc.SmokeInstance()
    b.deploy_position_m = np.array([50.0, 0.0, 0.0])  # same location
    b.spec.drift_velocity_z_m_s = 0.0

    query = gnc.SmokeObscurationQuery()
    query.t_now_s = 1.0
    query.observer_position_m = np.array([0.0, 0.0, 0.0])
    query.target_position_m = np.array([100.0, 0.0, 0.0])
    query.integration_step_m = 0.5

    r_single = gnc.evaluate_single_instance(a, query)
    r_double = gnc.evaluate_multiple_instances([a, b], query)

    # τ_double should equal τ_single² (within numerical tolerance).
    assert r_double.transmittance == pytest.approx(
        r_single.transmittance ** 2, rel=1e-9
    )
    assert r_double.instances_intersected == 2
    # Optical depth sums.
    assert r_double.optical_depth == pytest.approx(
        2.0 * r_single.optical_depth, rel=1e-9
    )


# ---------------------------------------------------------------------------
# 7. validate_smoke_spec rejects zero density via SmokeObscurationError.
# ---------------------------------------------------------------------------
def test_validate_rejects_zero_initial_density() -> None:
    spec = gnc.SmokeSpec()
    spec.initial_density_kg_m3 = 0.0
    with pytest.raises(gnc.SmokeObscurationError):
        gnc.validate_smoke_spec(spec)


# ---------------------------------------------------------------------------
# 8. evaluate_cloud_at — before deploy time ⇒ radius = density = 0.
# ---------------------------------------------------------------------------
def test_evaluate_cloud_before_deploy_time() -> None:
    instance = gnc.SmokeInstance()
    instance.deploy_time_s = 5.0
    instance.deploy_position_m = np.array([10.0, 0.0, 0.0])

    snap = gnc.evaluate_cloud_at(instance, 0.0)
    assert snap.current_radius_m == 0.0
    assert snap.current_density_kg_m3 == 0.0
    centre = np.asarray(snap.centre_position_m)
    # Before deploy ⇒ centre stays at the deploy position per header.
    np.testing.assert_allclose(centre, [10.0, 0.0, 0.0], rtol=1e-12)


# ---------------------------------------------------------------------------
# 9. Exponential density decay — after one time constant the density
#     should equal initial_density × (1 / e) within tight tolerance.
# ---------------------------------------------------------------------------
def test_density_decays_exponentially() -> None:
    instance = gnc.SmokeInstance()
    instance.deploy_time_s = 0.0
    instance.deploy_position_m = np.array([0.0, 0.0, 0.0])
    instance.spec.density_decay_tau_s = 10.0
    instance.spec.initial_density_kg_m3 = 1.0
    # Stop the cloud expanding past the centre so the snapshot density
    # reflects the (initial_density × e^(−t / τ)) decay only.
    instance.spec.drift_velocity_z_m_s = 0.0

    snap = gnc.evaluate_cloud_at(instance, 10.0)
    assert snap.current_density_kg_m3 == pytest.approx(
        1.0 / math.e, rel=1e-9
    )
