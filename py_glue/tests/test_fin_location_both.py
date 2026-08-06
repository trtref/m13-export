"""Verify pybind fin-location wiring parity for aerodynamics.

The old implementation of this test inspected Python source, which no
longer works with the current `jihad_py` bindings. The active binding
exposes `AerodynamicsModel` via C++ and a `FinLocation` enum (`Tail`,
`Canard`, `Both`).

Now we verify behavior through runtime outputs:
* `Both` is a valid enum value.
* Cnd/Cmd retain their authored physical signs for every location.
* Invalid enum input is rejected at construction.
"""
from __future__ import annotations

from typing import List

import math
import numpy as np
import pytest

from m13_py import aerodynamics as aero, gnc


_IDENTITY_QUAT = [1.0, 0.0, 0.0, 0.0]
_ZERO_OMEGA = [0.0, 0.0, 0.0]


def _build_model_with_fin_delta_table(
    fin_location: int | aero.FinLocation,
    *,
    cm_slope_per_deg: float = -0.015,
):
    """Build an `AerodynamicsModel` with explicit fin-control tables.

    The non-zero tables prove that fin location does not reinterpret the
    already-signed Cnd/Cmd coefficients.
    """
    bgi = aero.BoundedGridInterpolator
    mach_axis = [0.5, 1.0, 2.0]
    alpha_axis = [0.0, 5.0, 10.0]
    delta_axis = [0.0, 2.0, 5.0]
    n_m, n_a, n_d = len(mach_axis), len(alpha_axis), len(delta_axis)
    # Keep a simple but deterministic table set.
    ca_flat = [0.3] * (n_m * n_a)
    cn_flat = [0.05 * a for _ in mach_axis for a in alpha_axis]
    cm_flat = [-0.04 * a for _ in mach_axis for a in alpha_axis]
    cnd_flat = [0.02 * d for _ in mach_axis for _ in alpha_axis for d in delta_axis]
    cmd_flat = [
        cm_slope_per_deg * d
        for _ in mach_axis
        for _ in alpha_axis
        for d in delta_axis
    ]
    return aero.AerodynamicsModel(
        S_ref=0.02,
        L_ref=2.0,
        D_body=0.15,
        ca=bgi([mach_axis, alpha_axis], ca_flat),
        cn=bgi([mach_axis, alpha_axis], cn_flat),
        cm=bgi([mach_axis, alpha_axis], cm_flat),
        cn_delta=bgi([mach_axis, alpha_axis, delta_axis], cnd_flat),
        cm_delta=bgi([mach_axis, alpha_axis, delta_axis], cmd_flat),
        compute_fin_drag=False,
        fin_location=fin_location,
        n_fins=4,
    )


def _eval(model: aero.AerodynamicsModel, *, ctrl: List[float]):
    mach = 2.0
    sound_speed = 340.0
    v = mach * sound_speed
    alpha_rad = math.radians(5.0)
    velocity_ned = [v * math.cos(alpha_rad), 0.0, v * math.sin(alpha_rad)]
    rho = 0.5
    q_dyn = 0.5 * rho * v * v
    return model.compute_state(
        velocity_ned, _ZERO_OMEGA, _IDENTITY_QUAT, q_dyn, rho, ctrl,
        motor_on=True, sound_speed=sound_speed,
    )


def _valid_fin_locations() -> set[str]:
    return set(aero.FinLocation.__members__.keys())


def test_allowed_fin_locations_includes_both():
    members = _valid_fin_locations()
    assert "Both" in members


def test_allowed_fin_locations_still_has_tail():
    members = _valid_fin_locations()
    assert "Tail" in members


def test_allowed_fin_locations_still_has_canard():
    members = _valid_fin_locations()
    assert "Canard" in members


def test_both_preserves_signed_table_coefficients():
    model_tail = _build_model_with_fin_delta_table(aero.FinLocation.Tail)
    model_both = _build_model_with_fin_delta_table(aero.FinLocation.Both)
    ctrl = [0.087, 0.0, 0.0, 0.0]
    out_tail = _eval(model_tail, ctrl=ctrl)
    out_both = _eval(model_both, ctrl=ctrl)
    assert out_tail.CM_control == pytest.approx(out_both.CM_control, rel=1e-12, abs=1e-12)
    assert out_tail.Cn_control == pytest.approx(out_both.Cn_control, rel=1e-12, abs=1e-12)


def test_canard_preserves_signed_table_coefficients():
    model_tail = _build_model_with_fin_delta_table(aero.FinLocation.Tail)
    model_canard = _build_model_with_fin_delta_table(aero.FinLocation.Canard)
    ctrl = [0.087, 0.0, 0.0, 0.0]
    out_tail = _eval(model_tail, ctrl=ctrl)
    out_canard = _eval(model_canard, ctrl=ctrl)
    assert out_tail.CM_control == pytest.approx(out_canard.CM_control, rel=1e-12, abs=1e-12)
    assert out_tail.Cn_control == pytest.approx(out_canard.Cn_control, rel=1e-12, abs=1e-12)


@pytest.mark.parametrize(
    ("aero_location", "allocator_location", "cm_slope_per_deg"),
    [
        (aero.FinLocation.Canard, gnc.FinLocation.Canard, 0.015),
        (aero.FinLocation.Tail, gnc.FinLocation.Tail, -0.015),
    ],
)
def test_primary_allocator_and_plant_follow_signed_cmd_end_to_end(
    aero_location: aero.FinLocation,
    allocator_location: gnc.FinLocation,
    cm_slope_per_deg: float,
):
    """A positive requested moment stays positive for canard and tail.

    This closes the primary ``moment -> allocator -> fins -> aero -> moment``
    chain. Pitch divides by Cmd; canonical yaw divides by -Cmd after the
    fixed source-to-body axis rotation.
    """
    model = _build_model_with_fin_delta_table(
        aero_location, cm_slope_per_deg=cm_slope_per_deg
    )
    params = gnc.FinAllocatorParams()
    params.location = allocator_location
    params.s_ref = 0.02
    params.d_ref = 0.15
    params.cm_delta = cm_slope_per_deg * 180.0 / math.pi
    # Source Cmd is about source +Y in yaw, which maps to canonical body -Z.
    params.cn_delta = -params.cm_delta
    params.q_dyn_floor = 1.0
    allocator = gnc.FinAllocator(params)

    speed_mps = 340.0
    rho_kg_m3 = 1.225
    qbar_pa = 0.5 * rho_kg_m3 * speed_mps * speed_mps
    nav = gnc.NavState()
    nav.vel_ned = np.array([speed_mps, 0.0, 0.0])
    nav.alt = 0.0
    command = gnc.ControlCmd()
    command.moment_body = np.array([0.0, 5.0, 5.0])
    actuator = allocator.allocate(command, nav)

    state = model.compute_state(
        np.array([speed_mps, 0.0, 0.0]),
        np.zeros(3),
        np.array(_IDENTITY_QUAT),
        qbar_pa,
        rho_kg_m3,
        actuator.fin_deflections,
        motor_on=True,
        sound_speed=speed_mps,
    )
    assert state.moments[1] == pytest.approx(5.0, rel=1e-6, abs=1e-6)
    assert state.moments[2] == pytest.approx(5.0, rel=1e-6, abs=1e-6)


def test_unknown_fin_location_is_rejected():
    with pytest.raises(TypeError, match="fin_location"):
        _build_model_with_fin_delta_table(fin_location="both")
