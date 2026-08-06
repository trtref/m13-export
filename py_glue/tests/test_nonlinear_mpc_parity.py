"""NonlinearMpcController parity — Python ↔ C++ + LQR limit (R3.3.3).

Source: ``core_cpp/src/gnc/nonlinear_mpc_controller.cpp``.

Coverage:

  * Default construction round-trip via the Python binding.
  * Determinism (Rule #4): two reruns give bit-identical first-input
    moments and identical SCP iteration counts.
  * Custom Python-side linearizer is consumed by the C++ SCP loop (the
    plant we inject is reflected in the optimizer's response).
  * SCP terminates within ``max_scp_iters`` for canonical states.
  * Long-horizon unconstrained NMPC ≈ LQR feedback ``u = -K x`` (the
    SCP-vs-LQR convergence proof from the C++ side, replayed through
    the binding so a future stub-substitution surfaces here too).
  * Saturation flag fires when bounds clamp; output respects the
    box ``moment_max`` envelope.

@req SR-CTL-NMPC-001, SR-CTL-NMPC-002, SR-CTL-NMPC-003
"""

from __future__ import annotations

import numpy as np
import pytest

import m13_py

NonlinearMpcController = m13_py.gnc.NonlinearMpcController
NonlinearMpcParams = m13_py.gnc.NonlinearMpcParams
NonlinearMpcConfigError = m13_py.gnc.NonlinearMpcConfigError
LinearizedDynamics = m13_py.gnc.LinearizedDynamics
LqrController = m13_py.gnc.LqrController
LqrControllerParams = m13_py.gnc.LqrControllerParams
NavState = m13_py.gnc.NavState
GuidanceCmd = m13_py.gnc.GuidanceCmd


# ──────────────────────────────────────────────────────────────────────
# helpers
# ──────────────────────────────────────────────────────────────────────


def _identity_nav() -> NavState:
    n = NavState()
    n.quat = np.array([1.0, 0.0, 0.0, 0.0])
    n.omega_body = np.zeros(3)
    return n


def _omega_cmd(omega: np.ndarray) -> GuidanceCmd:
    c = GuidanceCmd()
    c.has_quat_cmd = False
    c.has_omega_cmd = True
    c.omega_cmd = np.asarray(omega, dtype=float)
    return c


def _default_params(dt: float = 0.01) -> NonlinearMpcParams:
    p = NonlinearMpcParams()
    p.horizon = 15
    p.dt = dt
    p.nx = 6
    p.nu = 3
    p.moment_max = np.array([5.0, 5.0, 5.0])
    p.max_scp_iters = 3
    p.scp_tol = 1e-3
    p.trust_region = 0.5
    p.warm_start = True
    return p


# ──────────────────────────────────────────────────────────────────────
# 1. Pybind round-trip — params + controller construct cleanly.
# ──────────────────────────────────────────────────────────────────────


def test_params_round_trip():
    p = _default_params()
    assert p.horizon == 15
    assert p.dt == pytest.approx(0.01)
    assert p.nx == 6 and p.nu == 3
    assert p.max_scp_iters == 3
    assert p.warm_start is True
    np.testing.assert_allclose(p.moment_max, [5.0, 5.0, 5.0])


def test_constructor_validates_params():
    p = _default_params()
    p.horizon = 0
    with pytest.raises(NonlinearMpcConfigError):
        NonlinearMpcController(p)

    p2 = _default_params()
    p2.dt = 0.0
    with pytest.raises(NonlinearMpcConfigError):
        NonlinearMpcController(p2)


# ──────────────────────────────────────────────────────────────────────
# 2. Determinism (Rule #4) — two reruns → bit-identical answer.
# ──────────────────────────────────────────────────────────────────────


def test_two_reruns_are_bit_identical():
    p = _default_params()
    p.warm_start = False  # cold start so each call is independent
    n = _identity_nav()
    n.omega_body = np.array([0.05, 0.0, 0.0])
    cmd = GuidanceCmd()
    cmd.has_quat_cmd = False
    cmd.has_omega_cmd = False

    ctl_a = NonlinearMpcController(p)
    ctl_b = NonlinearMpcController(p)

    cmd_a = ctl_a.compute(n, cmd, 0)
    cmd_b = ctl_b.compute(n, cmd, 0)

    np.testing.assert_array_equal(cmd_a.moment_body, cmd_b.moment_body)
    assert ctl_a.last_scp_iters == ctl_b.last_scp_iters
    assert ctl_a.last_cost == ctl_b.last_cost


# ──────────────────────────────────────────────────────────────────────
# 3. Python-side linearizer is consumed by the C++ SCP loop.
# ──────────────────────────────────────────────────────────────────────


def test_python_linearizer_is_consumed():
    p = _default_params()
    n = _identity_nav()
    n.omega_body = np.array([0.1, 0.0, 0.0])
    cmd = GuidanceCmd()
    cmd.has_quat_cmd = False
    cmd.has_omega_cmd = False

    ctl_default = NonlinearMpcController(p)
    u_default = ctl_default.compute(n, cmd, 0)

    # Inject a 10× more responsive plant via Python callback.
    ctl_python = NonlinearMpcController(p)

    def linearizer(_x: np.ndarray, _u: np.ndarray, _dt: float) -> LinearizedDynamics:
        ld = LinearizedDynamics()
        A = np.eye(6)
        A[0:3, 3:6] = p.dt * np.eye(3)
        B = np.zeros((6, 3))
        B[0:3, 0:3] = 5.0 * p.dt * p.dt * np.eye(3)
        B[3:6, 0:3] = 10.0 * p.dt * np.eye(3)
        ld.A = A
        ld.B = B
        ld.c = np.zeros(6)
        return ld

    ctl_python.set_dynamics_linearizer(linearizer)
    u_python = ctl_python.compute(n, cmd, 0)

    assert (
        np.linalg.norm(u_default.moment_body - u_python.moment_body) > 1e-4
    ), (
        f"Default u={u_default.moment_body}, Python-linearized u="
        f"{u_python.moment_body}"
    )


# ──────────────────────────────────────────────────────────────────────
# 4. SCP terminates within max_scp_iters.
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "omega0",
    [
        np.array([0.05, 0.0, 0.0]),
        np.array([0.0, 0.03, -0.02]),
        np.array([-0.04, 0.01, 0.02]),
    ],
)
def test_scp_terminates_within_max_iters(omega0: np.ndarray):
    p = _default_params()
    p.max_scp_iters = 5
    ctl = NonlinearMpcController(p)
    n = _identity_nav()
    n.omega_body = omega0
    cmd = GuidanceCmd()
    cmd.has_quat_cmd = False
    cmd.has_omega_cmd = False

    ctl.compute(n, cmd, 0)
    assert 1 <= ctl.last_scp_iters <= p.max_scp_iters
    assert ctl.last_cost >= 0.0
    assert np.isfinite(ctl.last_cost)


# ──────────────────────────────────────────────────────────────────────
# 5. SCP-vs-LQR — long-horizon unconstrained NMPC matches LQR feedback.
# ──────────────────────────────────────────────────────────────────────


def test_unconstrained_matches_lqr_on_horizon_limit():
    plqr = LqrControllerParams.make_default(0.01)
    lqr = LqrController(plqr)

    pnmpc = _default_params(0.01)
    pnmpc.horizon = 30
    pnmpc.moment_max = np.array([1e3, 1e3, 1e3])
    pnmpc.trust_region = 1e3
    pnmpc.scp_tol = 1e-9
    pnmpc.max_scp_iters = 8
    pnmpc.Q = np.asarray(plqr.Q)
    pnmpc.R = np.asarray(plqr.R)
    pnmpc.Qf = lqr.cost_to_go

    ctl = NonlinearMpcController(pnmpc)

    A = np.asarray(plqr.A)
    B = np.asarray(plqr.B)

    def linearizer(_x: np.ndarray, _u: np.ndarray, _dt: float) -> LinearizedDynamics:
        ld = LinearizedDynamics()
        ld.A = A
        ld.B = B
        ld.c = np.zeros(6)
        return ld

    ctl.set_dynamics_linearizer(linearizer)

    K = np.asarray(lqr.gain)

    states = [
        np.array([0.0, 0.0, 0.0, 0.05, 0.0, 0.0]),
        np.array([0.0, 0.0, 0.0, 0.0, 0.03, -0.02]),
        np.array([0.0, 0.0, 0.0, -0.01, 0.02, 0.005]),
    ]

    for x0 in states:
        n = _identity_nav()
        n.omega_body = x0[3:6]
        cmd = GuidanceCmd()
        cmd.has_quat_cmd = False
        cmd.has_omega_cmd = False

        u_nmpc = ctl.compute(n, cmd, 0)
        u_lqr = -K @ x0

        np.testing.assert_allclose(
            u_nmpc.moment_body, u_lqr, atol=5e-2,
            err_msg=f"x0={x0}, NMPC={u_nmpc.moment_body}, LQR={u_lqr}",
        )


# ──────────────────────────────────────────────────────────────────────
# 6. Saturation behaviour — output respects the moment_max envelope.
# ──────────────────────────────────────────────────────────────────────


def test_saturation_flag_and_envelope():
    p = _default_params()
    p.horizon = 30
    p.moment_max = np.array([0.01, 0.5, 0.5])
    p.Q = np.eye(6)
    p.Q[3:6, 3:6] *= 1000.0
    p.R = 0.01 * np.eye(3)
    ctl = NonlinearMpcController(p)

    n = _identity_nav()
    n.omega_body = np.array([10.0, 0.0, 0.0])
    cmd = GuidanceCmd()
    cmd.has_quat_cmd = False
    cmd.has_omega_cmd = False

    u = ctl.compute(n, cmd, 0)
    assert u.saturated is True
    assert abs(u.moment_body[0]) <= p.moment_max[0] + 1e-9
    assert abs(u.moment_body[1]) <= p.moment_max[1] + 1e-9
    assert abs(u.moment_body[2]) <= p.moment_max[2] + 1e-9
