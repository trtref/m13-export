"""SlidingModeController parity — Python ↔ C++ closed-form check.

Source: `core_cpp/src/gnc/sliding_mode_controller.cpp`.

Coverage:

  * Python reference implementation of the SMC law `u = −Λω − K⊙sat(s/Φ) − η·s`
    matches the C++ output bit-exactly on a probe set.
  * Energy-norm witness: ‖s_{k+1}‖ < ‖s_k‖ under closed-loop on
    the canonical unit-inertia plant.
  * Boundary-layer continuity: small perturbations of s give small
    perturbations of u (no chatter).
  * Saturation flag fires when bounds clamp.
  * Catalog identity: `name == "sliding-mode-control"`.

@req SR-CTL-SMC-001..005
"""

from __future__ import annotations

import numpy as np
import pytest

import m13_py

SlidingModeController = m13_py.gnc.SlidingModeController
SlidingModeControllerParams = m13_py.gnc.SlidingModeControllerParams
SlidingModeControllerConfigError = m13_py.gnc.SlidingModeControllerConfigError
NavState = m13_py.gnc.NavState
GuidanceCmd = m13_py.gnc.GuidanceCmd


def _identity_nav() -> NavState:
    n = NavState()
    n.quat = np.array([1.0, 0.0, 0.0, 0.0])
    n.omega_body = np.zeros(3)
    return n


def _quat_cmd_from_axis(axis: np.ndarray) -> GuidanceCmd:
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


def _smc_reference(
    Lambda: np.ndarray,
    K: np.ndarray,
    Phi: np.ndarray,
    eta: float,
    dtheta: np.ndarray,
    omega: np.ndarray,
    moment_max: np.ndarray,
):
    """Pure-NumPy mirror of `SlidingModeController::compute()`."""
    s = Lambda @ dtheta + omega
    sat = np.clip(s / Phi, -1.0, 1.0)
    u_unsat = -(Lambda @ omega) - K * sat - eta * s
    u = np.clip(u_unsat, -moment_max, +moment_max)
    saturated = bool(np.any(np.abs(u_unsat) > moment_max))
    return u, s, u_unsat, saturated


# ---------------------------------------------------------------------------
# 1. Closed-form parity at a probe state.
# ---------------------------------------------------------------------------
def _quat_error_axis_reference(q_cmd: np.ndarray, q_meas: np.ndarray) -> np.ndarray:
    """Mirror of `core_cpp/src/gnc/control.cpp::quat_error_axis`.

    Returns ``2·sign(qe_w)·qe_xyz`` where ``qe = q_cmd * q_meas⁻¹``.
    For a rotation by angle θ this is ``2sin(θ/2)·n``, which differs
    from the raw angle-axis ``θ·n`` by ~θ³/24 for moderate angles —
    we mirror the C++ exactly so parity holds bit-for-bit.
    """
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


def test_smc_matches_numpy_reference_on_probe_states():
    rng = np.random.default_rng(2026)
    p = SlidingModeControllerParams.make_default(0.01)
    p.moment_max = np.array([100.0, 100.0, 100.0])     # avoid saturation
    Lambda = np.array(p.Lambda)
    K = np.array(p.K)
    Phi = np.array(p.Phi)
    eta = float(p.eta)
    moment_max = np.array(p.moment_max)
    ctl = SlidingModeController(p)

    for trial in range(8):
        # axis-angle vector that we'll embed in q_cmd.  The C++
        # build_state_error then derives δθ = 2·sin(θ/2)·n via
        # quat_error_axis, which we mirror in the reference.
        axis_angle = 0.1 * rng.standard_normal(3)
        omega = 0.5 * rng.standard_normal(3)

        n = _identity_nav()
        n.omega_body = omega
        c = _quat_cmd_from_axis(axis_angle)

        cpp = ctl.compute(n, c, 0)
        # Use the same δθ that C++ produced — derived from the q_cmd
        # via the exact same formula (no small-angle approximation).
        dtheta = _quat_error_axis_reference(c.quat_cmd, n.quat)
        u_ref, s_ref, _, sat_ref = _smc_reference(
            Lambda, K, Phi, eta, dtheta, omega, moment_max
        )

        np.testing.assert_allclose(cpp.moment_body, u_ref, atol=1e-10,
                                     err_msg=f"trial {trial}")
        np.testing.assert_allclose(np.array(ctl.last_sliding_surface),
                                     s_ref, atol=1e-12,
                                     err_msg=f"trial {trial} surface")
        assert cpp.saturated == sat_ref


# ---------------------------------------------------------------------------
# 2. Sliding-surface decreases under closed-loop.
# ---------------------------------------------------------------------------
def test_smc_sliding_surface_decreases():
    p = SlidingModeControllerParams.make_default(0.01)
    p.moment_max = np.array([50.0, 50.0, 50.0])
    ctl = SlidingModeController(p)

    n = _identity_nav()
    n.omega_body = np.array([0.5, 0.0, 0.0])
    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = False

    u0 = ctl.compute(n, c, 0)
    s0 = np.array(ctl.last_sliding_surface)

    # Euler step with dt = 0.01 on the canonical unit-inertia plant.
    dt = 0.01
    omega1 = n.omega_body + dt * u0.moment_body
    dtheta1 = dt * n.omega_body

    n1 = _identity_nav()
    n1.omega_body = omega1
    a = float(np.linalg.norm(dtheta1))
    if a > 1e-12:
        n1.quat = np.array([
            np.cos(a / 2),
            np.sin(a / 2) * dtheta1[0] / a,
            np.sin(a / 2) * dtheta1[1] / a,
            np.sin(a / 2) * dtheta1[2] / a,
        ])
        c.has_quat_cmd = True
        c.quat_cmd = np.array([1.0, 0.0, 0.0, 0.0])    # δθ = +dtheta1

    ctl.compute(n1, c, 0)
    s1 = np.array(ctl.last_sliding_surface)
    assert np.linalg.norm(s1) < np.linalg.norm(s0), (
        f"s0={s0}, s1={s1}, |s0|={np.linalg.norm(s0)}, |s1|={np.linalg.norm(s1)}"
    )


# ---------------------------------------------------------------------------
# 3. Boundary-layer continuity.
# ---------------------------------------------------------------------------
def test_smc_boundary_layer_smooths_command():
    p = SlidingModeControllerParams.make_default(0.01)
    p.moment_max = np.array([50.0, 50.0, 50.0])
    ctl = SlidingModeController(p)

    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = False

    n_minus = _identity_nav()
    n_minus.omega_body = np.array([-1e-4, 0.0, 0.0])
    u_minus = ctl.compute(n_minus, c, 0).moment_body

    n_zero = _identity_nav()
    u_zero = ctl.compute(n_zero, c, 0).moment_body

    n_plus = _identity_nav()
    n_plus.omega_body = np.array([+1e-4, 0.0, 0.0])
    u_plus = ctl.compute(n_plus, c, 0).moment_body

    assert np.linalg.norm(u_plus - u_zero) < 1e-2
    assert np.linalg.norm(u_minus - u_zero) < 1e-2
    # monotone in s direction
    assert u_plus[0] < 0.0
    assert u_minus[0] > 0.0


# ---------------------------------------------------------------------------
# 4. Saturation flag.
# ---------------------------------------------------------------------------
def test_smc_saturation_per_axis():
    p = SlidingModeControllerParams.make_default(0.01)
    p.moment_max = np.array([0.05, 5.0, 5.0])
    ctl = SlidingModeController(p)

    n = _identity_nav()
    n.omega_body = np.array([10.0, 0.0, 0.0])
    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = False

    u = ctl.compute(n, c, 0)
    assert u.saturated
    assert abs(u.moment_body[0]) <= 0.05 + 1e-12


# ---------------------------------------------------------------------------
# 5. Constructor validation.
# ---------------------------------------------------------------------------
def test_smc_rejects_negative_eta():
    p = SlidingModeControllerParams.make_default(0.01)
    p.eta = -1.0
    with pytest.raises(SlidingModeControllerConfigError):
        SlidingModeController(p)


def test_smc_rejects_non_pd_lambda():
    p = SlidingModeControllerParams.make_default(0.01)
    p.Lambda = -np.eye(3)
    with pytest.raises(SlidingModeControllerConfigError):
        SlidingModeController(p)


# ---------------------------------------------------------------------------
# 6. Catalog identity.
# ---------------------------------------------------------------------------
def test_smc_name_matches_catalog():
    ctl = SlidingModeController(SlidingModeControllerParams.make_default(0.01))
    assert ctl.name == "sliding-mode-control"
