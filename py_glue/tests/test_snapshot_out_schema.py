from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from m13_py import sim
from m13_py.server.app import create_app
from m13_py.server.schemas import SnapshotOut


class _Snap:
    t = 1.25
    pos_ned = [1.0, 2.0, -3.0]
    vel_ned = [4.0, 5.0, -6.0]
    gravity_ned_m_s2 = [0.01, 0.02, 9.79]
    quat = [1.0, 0.0, 0.0, 0.0]
    omega_body = [0.1, -0.2, 0.3]
    mass = 99.0
    altitude = 3.0
    mach = 1.7
    pressure = 85_000.0
    dynamic_pressure = 12_000.0
    density = 0.95
    temperature = 277.0
    speed_of_sound = 333.0
    thrust = 1_500.0
    mass_flow = 1.25
    motor_on = True
    alpha = 0.02
    beta = -0.01
    CA = 0.3
    CN = 0.4
    CM = -0.05
    CM_static = -0.03
    CM_damping = -0.01
    CM_control = -0.02
    CM_reference_transfer = 0.01
    drag_force_n = 456.7
    forces_body = [100.0, 200.0, 300.0]
    moments_body = [10.0, 20.0, 30.0]
    separation_device_force_body_n = [0.0, 0.0, 0.0]
    separation_device_moment_body_nm = [0.0, 0.0, 0.0]
    angular_accel_body_rad_s2 = [0.001, -0.00625, 0.0002]
    pitch_inertia_kg_m2 = 530.8
    pitch_angular_accel_rad_s2 = -0.00625
    flight_phase = 4
    fin_deflections = [0.01, -0.01, 0.02, -0.02]
    fin_pos_saturated = [False, False, False, False]
    fin_rate_saturated = [False, False, False, False]
    any_saturated = False
    motor_anomaly = False
    structural_enabled = False
    structural_estimate_advisory = False
    structural_margin_available = False
    structural_envelope_violated = False
    bending_stress_margin = 0.0
    axial_stress_pa = 0.0
    bending_stress_pa = 0.0
    torsional_shear_pa = 0.0
    combined_von_mises_stress_pa = 0.0
    structural_wall_thickness_m = 0.0
    structural_outer_radius_m = 0.0
    structural_stage_index = 0


def test_snapshot_out_forwards_drag_force_n() -> None:
    out = SnapshotOut.from_snap(_Snap())

    assert out.drag_force_n == 456.7
    assert out.model_dump()["drag_force_n"] == 456.7


def test_native_sim_snapshot_exposes_and_forwards_drag_force_n() -> None:
    """Exercise the real C++ → pybind → Pydantic boundary (Rule #64)."""
    snap = sim.SimSnapshot()
    snap.drag_force_n = 456.7

    out = SnapshotOut.from_snap(snap)

    assert snap.drag_force_n == pytest.approx(456.7)
    assert out.drag_force_n == pytest.approx(456.7)


def test_disabled_structural_output_is_honestly_null() -> None:
    out = SnapshotOut.from_snap(_Snap())

    assert out.structural_estimate_kind == "disabled"
    assert out.structural_margin_available is False
    assert out.bending_stress_margin is None
    assert out.combined_von_mises_stress_pa is None


def test_advisory_structural_output_never_fabricates_a_margin() -> None:
    snap = sim.SimSnapshot()
    snap.structural_enabled = True
    snap.structural_estimate_advisory = True
    snap.structural_margin_available = False
    snap.bending_stress_pa = 12_345.0
    snap.combined_von_mises_stress_pa = 23_456.0
    snap.structural_wall_thickness_m = 0.003
    snap.structural_outer_radius_m = 0.08
    snap.structural_stage_index = 1

    out = SnapshotOut.from_snap(snap)

    assert out.structural_estimate_kind == "rigid_body_resultant_advisory"
    assert out.structural_margin_available is False
    assert out.bending_stress_margin is None
    assert out.combined_von_mises_stress_pa == pytest.approx(23_456.0)
    assert out.structural_wall_thickness_m == pytest.approx(0.003)
    assert out.structural_stage_index == 1


def test_inconsistent_structural_provenance_fails_loud() -> None:
    snap = sim.SimSnapshot()
    snap.structural_enabled = True

    with pytest.raises(ValueError, match="exactly one provenance"):
        SnapshotOut.from_snap(snap)


def test_native_sim_snapshot_forwards_active_plant_gravity() -> None:
    """The Python wire must expose plant truth, not recompute gravity."""
    snap = sim.SimSnapshot()
    snap.gravity_ned_m_s2 = [0.125, -0.25, 9.7]

    out = SnapshotOut.from_snap(snap)

    assert list(snap.gravity_ned_m_s2) == pytest.approx([0.125, -0.25, 9.7])
    assert out.gravity_ned_m_s2 == pytest.approx([0.125, -0.25, 9.7])


def test_missing_active_plant_gravity_fails_loud() -> None:
    fields = {
        name: value
        for name, value in vars(_Snap).items()
        if not name.startswith("_") and name != "gravity_ned_m_s2"
    }

    with pytest.raises(AttributeError, match="gravity_ned_m_s2"):
        SnapshotOut.from_snap(SimpleNamespace(**fields))


def test_snapshot_out_forwards_native_pitch_plant_diagnostics() -> None:
    out = SnapshotOut.from_snap(_Snap())

    assert out.angular_accel_body_rad_s2 == pytest.approx(
        [0.001, -0.00625, 0.0002]
    )
    assert out.pitch_inertia_kg_m2 == pytest.approx(530.8)
    assert out.pitch_angular_accel_rad_s2 == pytest.approx(-0.00625)
    assert out.model_dump()["pitch_inertia_kg_m2"] == pytest.approx(530.8)
    assert out.model_dump()["pitch_angular_accel_rad_s2"] == pytest.approx(
        -0.00625
    )


def test_snapshot_out_forwards_native_pitch_moment_decomposition() -> None:
    out = SnapshotOut.from_snap(_Snap())

    assert out.CM == pytest.approx(-0.05)
    assert out.CM_static == pytest.approx(-0.03)
    assert out.CM_damping == pytest.approx(-0.01)
    assert out.CM_control == pytest.approx(-0.02)
    assert out.CM_reference_transfer == pytest.approx(0.01)
    assert out.CM == pytest.approx(
        out.CM_static
        + out.CM_damping
        + out.CM_control
        + out.CM_reference_transfer
    )


def test_native_sim_snapshot_forwards_pitch_moment_decomposition() -> None:
    """Exercise the real C++ → pybind → Pydantic decomposition boundary."""
    snap = sim.SimSnapshot()
    snap.CM_static = -0.03
    snap.CM_damping = -0.01
    snap.CM_control = -0.02
    snap.CM_reference_transfer = 0.01
    snap.CM = -0.05

    out = SnapshotOut.from_snap(snap)

    assert out.CM_static == pytest.approx(-0.03)
    assert out.CM_damping == pytest.approx(-0.01)
    assert out.CM_control == pytest.approx(-0.02)
    assert out.CM_reference_transfer == pytest.approx(0.01)


@pytest.mark.parametrize(
    "missing_field",
    ["CM_static", "CM_damping", "CM_control", "CM_reference_transfer"],
)
def test_missing_pitch_moment_decomposition_fails_loud(
    missing_field: str,
) -> None:
    fields = {
        name: value
        for name, value in vars(_Snap).items()
        if not name.startswith("_") and name != missing_field
    }

    with pytest.raises(AttributeError, match=missing_field):
        SnapshotOut.from_snap(SimpleNamespace(**fields))


def test_native_sim_snapshot_forwards_pitch_plant_diagnostics() -> None:
    """Exercise the real C++ → pybind → Pydantic diagnostic boundary."""
    snap = sim.SimSnapshot()
    snap.angular_accel_body_rad_s2 = [0.001, -0.00625, 0.0002]
    snap.pitch_inertia_kg_m2 = 530.8
    snap.pitch_angular_accel_rad_s2 = -0.00625

    out = SnapshotOut.from_snap(snap)

    assert out.angular_accel_body_rad_s2 == pytest.approx(
        [0.001, -0.00625, 0.0002]
    )
    assert out.pitch_inertia_kg_m2 == pytest.approx(530.8)
    assert out.pitch_angular_accel_rad_s2 == pytest.approx(-0.00625)


@pytest.mark.parametrize(
    "missing_field",
    [
        "angular_accel_body_rad_s2",
        "pitch_inertia_kg_m2",
        "pitch_angular_accel_rad_s2",
    ],
)
def test_missing_pitch_plant_diagnostic_fails_loud(missing_field: str) -> None:
    fields = {
        name: value
        for name, value in vars(_Snap).items()
        if not name.startswith("_") and name != missing_field
    }
    snap_without_diagnostic = SimpleNamespace(**fields)

    with pytest.raises(AttributeError, match=missing_field):
        SnapshotOut.from_snap(snap_without_diagnostic)


def test_missing_drag_force_fails_loud_instead_of_fabricating_zero() -> None:
    """A binding omission is a contract failure, not valid 0 N telemetry."""
    fields = {
        name: value
        for name, value in vars(_Snap).items()
        if not name.startswith("_") and name != "drag_force_n"
    }
    snap_without_drag = SimpleNamespace(**fields)

    with pytest.raises(AttributeError, match="drag_force_n"):
        SnapshotOut.from_snap(snap_without_drag)


def test_drag_force_is_required_operator_telemetry() -> None:
    assert SnapshotOut.model_fields["drag_force_n"].is_required()


def test_run_endpoint_surfaces_nonzero_native_drag_force() -> None:
    """Real 6-DOF run proves the value reaches the JSON wire without mocks."""
    with TestClient(create_app()) as client:
        response = client.post(
            "/api/runs",
            json={
                "preset": "Qabthah1",
                "dt": 0.01,
                "duration": 1.0,
                "stop_on_ground_impact": False,
                "launch_latitude_deg": 15.3333,
                "launch_longitude_deg": 44.1833,
            },
        )

    assert response.status_code == 200, response.text
    history = response.json()["history"]
    assert history
    assert all("drag_force_n" in sample for sample in history)
    assert max(sample["drag_force_n"] for sample in history) > 0.0
