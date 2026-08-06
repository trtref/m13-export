"""HInfController parity — Python ↔ C++ closed-form check.

Source: `core_cpp/src/gnc/h_infinity_controller.cpp`.

Coverage:

  * The LTI realisation `u = C_K · x_K + D_K · e` then `x_K_new =
    A_K · x_K + B_K · e` matches a NumPy reference bit-exactly over
    a multi-step roll-out.
  * Default LQG/LTR factory builds with order 6 and `−C_K = K_LQR`.
  * Closed-loop simulation drives plant state to ≤ 10% of initial
    norm in 2 simulated seconds.
  * Saturation flag fires when bounds clamp.
  * Constructor validation rejects mis-shaped matrices.
  * Catalog identity: `name == "h-infinity"`.

@req SR-CTL-HINF-001..005
"""

from __future__ import annotations

import numpy as np
import pytest

import m13_py

HInfController = m13_py.gnc.HInfController
HInfControllerParams = m13_py.gnc.HInfControllerParams
HInfControllerConfigError = m13_py.gnc.HInfControllerConfigError
LqrController = m13_py.gnc.LqrController
LqrControllerParams = m13_py.gnc.LqrControllerParams
NavState = m13_py.gnc.NavState
GuidanceCmd = m13_py.gnc.GuidanceCmd


def _identity_nav() -> NavState:
    n = NavState()
    n.quat = np.array([1.0, 0.0, 0.0, 0.0])
    n.omega_body = np.zeros(3)
    return n


def _quat_error_axis_reference(q_cmd, q_meas):
    qm = q_meas / np.linalg.norm(q_meas)
    qc = q_cmd / np.linalg.norm(q_cmd)
    qm_c = np.array([qm[0], -qm[1], -qm[2], -qm[3]])
    w0, x0, y0, z0 = qc
    w1, x1, y1, z1 = qm_c
    qe_w = w0 * w1 - x0 * x1 - y0 * y1 - z0 * z1
    qe_x = w0 * x1 + x0 * w1 + y0 * z1 - z0 * y1
    qe_y = w0 * y1 - x0 * z1 + y0 * w1 + z0 * x1
    qe_z = w0 * z1 + x0 * y1 - y0 * x1 + z0 * w1
    sign = 1.0 if qe_w >= 0.0 else -1.0
    return np.array([2.0 * sign * qe_x, 2.0 * sign * qe_y, 2.0 * sign * qe_z])


def _quat_cmd_from_axis(axis):
    angle = float(np.linalg.norm(axis))
    c = GuidanceCmd()
    c.has_quat_cmd = True
    if angle < 1e-9:
        c.quat_cmd = np.array([1.0, 0.0, 0.0, 0.0])
    else:
        n = axis / angle
        c.quat_cmd = np.array([
            np.cos(angle / 2),
            np.sin(angle / 2) * n[0],
            np.sin(angle / 2) * n[1],
            np.sin(angle / 2) * n[2],
        ])
    c.has_omega_cmd = False
    return c


# ---------------------------------------------------------------------------
# 1. Default LQG/LTR factory.
# ---------------------------------------------------------------------------
def test_hinf_default_factory_order_six():
    p = HInfControllerParams.make_lqg_default(0.01)
    ctl = HInfController(p)
    assert ctl.controller_order == 6
    assert ctl.controller_state.shape == (6,)
    assert np.linalg.norm(ctl.controller_state) < 1e-12


def test_hinf_negative_ck_equals_lqr_gain():
    """LTR structural property — −C_K = K_LQR independent of ρ."""
    lqr = LqrController(LqrControllerParams.make_default(0.01))
    K_lqr = np.array(lqr.gain)

    for rho in (1.0, 100.0, 1000.0):
        p = HInfControllerParams.make_lqg_default(0.01, rho)
        K = -np.array(p.C_K)
        np.testing.assert_allclose(K, K_lqr, atol=1e-6,
                                     err_msg=f"rho={rho}")


# ---------------------------------------------------------------------------
# 2. LTI rollout parity — multi-step.
# ---------------------------------------------------------------------------
def test_hinf_lti_rollout_matches_numpy_reference():
    rng = np.random.default_rng(2026)
    p = HInfControllerParams.make_lqg_default(0.01)
    p.moment_max = np.array([1e6, 1e6, 1e6])    # avoid saturation
    A_K = np.array(p.A_K)
    B_K = np.array(p.B_K)
    C_K = np.array(p.C_K)
    D_K = np.array(p.D_K)
    moment_max = np.array(p.moment_max)
    ctl = HInfController(p)

    x_K_ref = np.zeros(6)

    for k in range(20):
        axis = 0.05 * rng.standard_normal(3)
        omega = 0.3 * rng.standard_normal(3)

        n = _identity_nav()
        n.omega_body = omega
        c = _quat_cmd_from_axis(axis)

        u_cpp = ctl.compute(n, c, 0).moment_body

        e = np.concatenate([
            _quat_error_axis_reference(n.quat, c.quat_cmd),
            omega,
        ])
        u_ref_unsat = C_K @ x_K_ref + D_K @ e
        u_ref = np.clip(u_ref_unsat, -moment_max, +moment_max)
        x_K_ref = A_K @ x_K_ref + B_K @ e

        np.testing.assert_allclose(u_cpp, u_ref, atol=1e-10,
                                     err_msg=f"step {k}")

    # Final controller state must also match.
    np.testing.assert_allclose(np.array(ctl.controller_state), x_K_ref,
                                 atol=1e-10)


# ---------------------------------------------------------------------------
# 3. Closed-loop convergence.
# ---------------------------------------------------------------------------
def test_hinf_closed_loop_drives_state_to_zero():
    dt = 0.01
    p = HInfControllerParams.make_lqg_default(dt)
    p.moment_max = np.array([50.0, 50.0, 50.0])
    ctl = HInfController(p)

    A_p = np.eye(6)
    A_p[:3, 3:] = dt * np.eye(3)
    B_p = np.zeros((6, 3))
    B_p[3:, :] = dt * np.eye(3)

    x = np.zeros(6)
    x[3] = 0.5         # 0.5 rad/s roll error
    x0_norm = np.linalg.norm(x)

    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = False

    for _ in range(200):
        n = _identity_nav()
        n.omega_body = x[3:]
        axis = x[:3]
        a = float(np.linalg.norm(axis))
        if a > 1e-12:
            n_axis = -axis / a
            c.has_quat_cmd = True
            c.quat_cmd = np.array([
                np.cos(a / 2),
                np.sin(a / 2) * n_axis[0],
                np.sin(a / 2) * n_axis[1],
                np.sin(a / 2) * n_axis[2],
            ])
        u = ctl.compute(n, c, 0)
        x = A_p @ x + B_p @ u.moment_body

    assert np.linalg.norm(x) < 0.1 * x0_norm, (
        f"x0_norm={x0_norm}, x_final_norm={np.linalg.norm(x)}"
    )


# ---------------------------------------------------------------------------
# 4. Saturation.
# ---------------------------------------------------------------------------
def test_hinf_saturation_per_axis():
    p = HInfControllerParams.make_lqg_default(0.01)
    p.moment_max = np.array([0.05, 5.0, 5.0])
    ctl = HInfController(p)

    n = _identity_nav()
    n.omega_body = np.array([10.0, 0.0, 0.0])
    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = False

    u = None
    for _ in range(5):
        u = ctl.compute(n, c, 0)
    assert u.saturated
    assert abs(u.moment_body[0]) <= 0.05 + 1e-12


# ---------------------------------------------------------------------------
# 5. Constructor validation.
# ---------------------------------------------------------------------------
def test_hinf_rejects_non_square_ak():
    p = HInfControllerParams.make_lqg_default(0.01)
    p.A_K = np.zeros((5, 6))
    with pytest.raises(HInfControllerConfigError):
        HInfController(p)


def test_hinf_rejects_bk_shape_mismatch():
    p = HInfControllerParams.make_lqg_default(0.01)
    p.B_K = np.zeros((5, 6))
    with pytest.raises(HInfControllerConfigError):
        HInfController(p)


def test_hinf_rejects_non_positive_moment_max():
    p = HInfControllerParams.make_lqg_default(0.01)
    p.moment_max = np.array([0.0, 5.0, 5.0])
    with pytest.raises(HInfControllerConfigError):
        HInfController(p)


# ---------------------------------------------------------------------------
# 6. Reset clears state.
# ---------------------------------------------------------------------------
def test_hinf_reset_clears_controller_state():
    ctl = HInfController(HInfControllerParams.make_lqg_default(0.01))
    n = _identity_nav()
    n.omega_body = np.array([1.0, 0.0, 0.0])
    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = False
    for _ in range(5):
        ctl.compute(n, c, 0)
    assert np.linalg.norm(ctl.controller_state) > 0
    ctl.reset()
    assert np.linalg.norm(ctl.controller_state) < 1e-12


# ---------------------------------------------------------------------------
# 7. Catalog identity.
# ---------------------------------------------------------------------------
def test_hinf_name_matches_catalog():
    ctl = HInfController(HInfControllerParams.make_lqg_default(0.01))
    assert ctl.name == "h-infinity"
