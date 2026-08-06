"""LinearMpcController parity — Python ↔ C++ + LQR limit.

Source: `core_cpp/src/gnc/linear_mpc_controller.cpp` + `core_cpp/src/math/box_qp.cpp`.

Coverage:

  * BoxQp solver agrees with a NumPy reference (closed form for the
    unconstrained case, QP fixed-point for the box-active case).
  * Determinism (Rule #4): rerun gives bit-identical solution.
  * MPC reproduces LQR feedback ``u = −K x``  in the limit
    ``horizon → large`` + ``Q_terminal = LQR(P)`` + wide moment_max
    (within numerical tolerance).
  * MPC saturation flag fires when bounds clamp; output respects
    ``moment_max``.

The reference NumPy code is intentionally simple — it mirrors the
condensed-MPC formulation from the C++ class so we are validating
the *implementation*, not just an alternative library.

@req SR-MAT-QP-001, SR-MAT-QP-002, SR-MAT-QP-003
@req SR-CTL-MPC-001, SR-CTL-MPC-002, SR-CTL-MPC-003
@req SR-CTL-MPC-004, SR-CTL-MPC-005
"""

from __future__ import annotations

import numpy as np
import pytest

import m13_py

solve_box_qp = m13_py.math.solve_box_qp
BoxQpOptions = m13_py.math.BoxQpOptions
BoxQpInputError = m13_py.math.BoxQpInputError
solve_dare = m13_py.math.solve_dare

LinearMpcController = m13_py.gnc.LinearMpcController
LinearMpcParams = m13_py.gnc.LinearMpcParams
LinearMpcConfigError = m13_py.gnc.LinearMpcConfigError
LqrController = m13_py.gnc.LqrController
LqrControllerParams = m13_py.gnc.LqrControllerParams

# build_state_error helpers ---------------------------------------------------
NavState = m13_py.gnc.NavState
GuidanceCmd = m13_py.gnc.GuidanceCmd


def _identity_nav() -> NavState:
    n = NavState()
    n.quat = np.array([1.0, 0.0, 0.0, 0.0])
    n.omega_body = np.zeros(3)
    return n


def _quat_cmd_from_axis(axis: np.ndarray) -> GuidanceCmd:
    """Quaternion-command whose body-frame error angle equals ``+axis``.

    This matches the LinearMpcController.build_state_error contract:
    δθ = quat_error_axis(q_cmd, q_meas=identity) = +axis.
    """
    angle = float(np.linalg.norm(axis))
    c = GuidanceCmd()
    c.has_quat_cmd = True
    if angle < 1e-9:
        c.quat_cmd = np.array([1.0, 0.0, 0.0, 0.0])
    else:
        n = axis / angle
        c.quat_cmd = np.array(
            [
                np.cos(angle / 2),
                np.sin(angle / 2) * n[0],
                np.sin(angle / 2) * n[1],
                np.sin(angle / 2) * n[2],
            ]
        )
    c.has_omega_cmd = False
    return c


# ===========================================================================
# 1. BoxQp parity with NumPy reference.
# ===========================================================================


def _numpy_box_qp(
    P: np.ndarray,
    q: np.ndarray,
    lb: np.ndarray,
    ub: np.ndarray,
    rho: float = 1.0,
    eps: float = 1e-9,
    max_iters: int = 5000,
) -> np.ndarray:
    """Plain-Python ADMM box-QP that mirrors the C++ implementation."""
    n = P.shape[0]
    P_sym = 0.5 * (P + P.T)
    M = P_sym + rho * np.eye(n)
    L = np.linalg.cholesky(M)

    z = np.clip(np.zeros(n), lb, ub)
    y = np.zeros(n)
    x = np.zeros(n)
    for _ in range(max_iters):
        rhs = rho * (z - y) - q
        x = np.linalg.solve(L.T, np.linalg.solve(L, rhs))
        z_new = np.clip(x + y, lb, ub)
        y = y + (x - z_new)
        if (
            np.max(np.abs(x - z_new)) < eps
            and rho * np.max(np.abs(z_new - z)) < eps
        ):
            return z_new
        z = z_new
    return z


def test_box_qp_unconstrained_matches_numpy_solve():
    P = np.array([[4.0, 1.0, 0.0], [1.0, 3.0, 0.5], [0.0, 0.5, 2.0]])
    q = np.array([1.0, -2.0, 0.5])
    lb = np.full(3, -1e6)
    ub = np.full(3, +1e6)

    opts = BoxQpOptions()
    opts.eps_pri = 1e-9
    opts.eps_dual = 1e-9
    opts.max_iters = 1000

    res = solve_box_qp(P, q, lb, ub, options=opts)
    assert res.converged
    analytic = np.linalg.solve(P, -q)
    np.testing.assert_allclose(res.z, analytic, atol=1e-5)


def test_box_qp_box_active_matches_numpy_reference():
    rng = np.random.default_rng(2026)
    for trial in range(5):
        n = 4
        L = rng.standard_normal((n, n))
        P = L @ L.T + 0.1 * np.eye(n)        # PSD
        q = rng.standard_normal(n)
        lb = -np.abs(rng.standard_normal(n)) - 0.1
        ub = +np.abs(rng.standard_normal(n)) + 0.1

        opts = BoxQpOptions()
        opts.eps_pri = 1e-9
        opts.eps_dual = 1e-9
        opts.max_iters = 5000

        cpp = solve_box_qp(P, q, lb, ub, options=opts)
        py = _numpy_box_qp(P, q, lb, ub, eps=1e-9, max_iters=5000)
        assert cpp.converged, f"trial {trial}: not converged"
        np.testing.assert_allclose(cpp.z, py, atol=1e-5,
                                     err_msg=f"trial {trial} disagreement")


def test_box_qp_deterministic_across_calls():
    P = np.array([[2.0, 0.5, 0.0], [0.5, 1.5, 0.1], [0.0, 0.1, 1.0]])
    q = np.array([0.7, -1.2, 0.3])
    lb = np.full(3, -1.0)
    ub = np.full(3, +1.0)

    a = solve_box_qp(P, q, lb, ub)
    b = solve_box_qp(P, q, lb, ub)
    assert a.converged and b.converged
    assert a.iterations == b.iterations
    np.testing.assert_array_equal(a.z, b.z)         # exact equality


def test_box_qp_rejects_inverted_bounds():
    with pytest.raises(BoxQpInputError):
        solve_box_qp(
            np.eye(2),
            np.zeros(2),
            np.array([+1.0, -1.0]),
            np.array([-1.0, +1.0]),
        )


# ===========================================================================
# 2. LinearMpcController bindings + LQR limit.
# ===========================================================================


def test_linear_mpc_default_construction_runs():
    p = LinearMpcParams.make_default(0.01)
    ctl = LinearMpcController(p)
    assert ctl.hessian.shape == (3 * p.horizon, 3 * p.horizon)
    assert ctl.gradient_map.shape == (3 * p.horizon, 6)
    assert ctl.last_converged
    assert ctl.last_iterations == 0


def test_linear_mpc_zero_state_zero_output():
    ctl = LinearMpcController(LinearMpcParams.make_default(0.01))
    n = _identity_nav()
    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = False

    u = ctl.compute(n, c, 0)
    assert np.linalg.norm(u.moment_body) < 1e-9
    assert not u.saturated


def test_linear_mpc_unconstrained_matches_lqr_in_horizon_limit():
    """Long horizon + LQR cost-to-go ⇒ MPC u₀ ≈ −K · x₀."""
    plqr = LqrControllerParams.make_default(0.01)
    lqr = LqrController(plqr)

    pmpc = LinearMpcParams.make_default(0.01)
    pmpc.Q_terminal = lqr.cost_to_go
    pmpc.horizon = 30
    pmpc.moment_max = np.array([1e3, 1e3, 1e3])
    qp = pmpc.qp_opts
    qp.eps_pri = 1e-9
    qp.eps_dual = 1e-9
    qp.max_iters = 5000
    pmpc.qp_opts = qp
    mpc = LinearMpcController(pmpc)

    K = lqr.gain
    states = [
        np.array([0.05, 0.0, 0.0, 0.0, 0.0, 0.0]),
        np.array([0.0, 0.03, -0.02, 0.01, 0.0, 0.005]),
        np.array([-0.04, 0.01, 0.02, -0.005, 0.01, 0.0]),
    ]
    for x0 in states:
        n = _identity_nav()
        n.omega_body = x0[3:]
        c = _quat_cmd_from_axis(x0[:3])

        # Forget warm-start across probes.
        u = mpc.compute(n, c, 0)
        u_lqr = -K @ x0
        np.testing.assert_allclose(u.moment_body, u_lqr, atol=5e-3,
                                     err_msg=f"x0={x0}, u_mpc={u.moment_body}, u_lqr={u_lqr}")


def test_linear_mpc_saturation_flag_and_clamp():
    p = LinearMpcParams.make_default(0.01)
    Q = np.eye(6)
    Q[3:, 3:] *= 1000.0          # boost rate weight
    p.Q = Q
    p.horizon = 30
    p.moment_max = np.array([0.01, 0.5, 0.5])
    ctl = LinearMpcController(p)

    n = _identity_nav()
    n.omega_body = np.array([10.0, 0.0, 0.0])    # large rate error
    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = False

    u = ctl.compute(n, c, 0)
    assert u.saturated
    assert abs(u.moment_body[0]) <= 0.01 + 1e-9


def test_linear_mpc_rejects_bad_horizon():
    p = LinearMpcParams.make_default(0.01)
    p.horizon = 0
    with pytest.raises(LinearMpcConfigError):
        LinearMpcController(p)


def test_linear_mpc_name_matches_catalog():
    ctl = LinearMpcController(LinearMpcParams.make_default(0.01))
    assert ctl.name == "linear-mpc"
