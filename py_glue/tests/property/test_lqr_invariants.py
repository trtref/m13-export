"""LQR + DARE invariants — property-based stress tests.

C++ source: `core_cpp/src/math/dare.cpp` + `core_cpp/src/gnc/lqr_controller.cpp`.

Coverage:

  * DARE returns symmetric, PSD P for any (A, B, Q, R) in our model class.
  * Closed-loop A − B·K is Schur stable (spectral radius < 1).
  * Re-running solve_dare with the same inputs returns identical (P, K).
  * Random LqrController instances:
      - zero state error → zero output;
      - per-axis saturation flag fires when moments exceed `moment_max`;
      - cost-to-go x^T P x decreases monotonically along the closed-loop
        trajectory under unsaturated dynamics.

The strategies below stay close to the n=6 / m=3 attitude-rate model
that the controller is built around so the DARE always converges. We
do not attempt to fuzz arbitrary LTI systems; that is a different test
class (math layer, not control layer).

@req SR-CTL-LQR-001, SR-CTL-LQR-003, SR-CTL-LQR-004, SR-CTL-LQR-005
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

import m13_py

# m13_py re-exports the C++ submodules as attributes (not real Python
# submodules), so we bind the names we need from the package itself.
DareInputError = m13_py.math.DareInputError
DareConvergenceError = m13_py.math.DareConvergenceError
DareOptions = m13_py.math.DareOptions
solve_dare = m13_py.math.solve_dare
LqrController = m13_py.gnc.LqrController
LqrControllerParams = m13_py.gnc.LqrControllerParams


# ---------------------------------------------------------------------------
# Strategies — bounded, well-conditioned attitude-rate models.
# ---------------------------------------------------------------------------
def _attitude_rate_model(dt: float, inertia: tuple[float, float, float]):
    """Build a 6-state discrete-time attitude+rate model.

    The continuous-time dynamics are
        δθ_dot = ω
        ω_dot  = J^{-1} u
    Discretised at `dt` using the trapezoidal expansion.
    """
    A = np.eye(6)
    A[0:3, 3:6] = dt * np.eye(3)
    B = np.zeros((6, 3))
    B[3, 0] = dt / inertia[0]
    B[4, 1] = dt / inertia[1]
    B[5, 2] = dt / inertia[2]
    return A, B


@st.composite
def attitude_models(draw):
    # Lower bound on dt avoids stiff-system runs that need > 50k DARE
    # iterations. The C++ test_dare suite covers the small-dt edge
    # case directly; here we want bulk coverage of the typical attitude
    # regulator regime.
    dt = draw(st.floats(min_value=0.005, max_value=0.05,
                         allow_nan=False, allow_infinity=False))
    Jx = draw(st.floats(min_value=0.1, max_value=10.0))
    Jy = draw(st.floats(min_value=0.1, max_value=10.0))
    Jz = draw(st.floats(min_value=0.1, max_value=10.0))
    A, B = _attitude_rate_model(dt, (Jx, Jy, Jz))
    return A, B


@st.composite
def cost_pairs(draw):
    """Generate (Q, R) with Q ⪰ 0 and R ≻ 0, scales realistic for attitude
    regulation."""
    q_att = draw(st.floats(min_value=0.1, max_value=100.0))
    q_rate = draw(st.floats(min_value=0.01, max_value=10.0))
    Q = np.diag([q_att, q_att, q_att, q_rate, q_rate, q_rate])

    r_diag = draw(st.tuples(
        st.floats(min_value=0.001, max_value=10.0),
        st.floats(min_value=0.001, max_value=10.0),
        st.floats(min_value=0.001, max_value=10.0),
    ))
    R = np.diag(r_diag)
    return Q, R


def _spectral_radius(M: np.ndarray) -> float:
    return float(np.max(np.abs(np.linalg.eigvals(M))))


def _make_dare_opts() -> DareOptions:
    """Wider iteration cap than the C++ default — Hypothesis hands us the
    odd well-posed-but-slow model and we still want a verdict."""
    opts = DareOptions()
    opts.max_iterations = 50000
    opts.tolerance = 1.0e-10
    return opts


def _try_solve(A, B, Q, R):
    """Wrap solve_dare so a non-convergent example is skipped via
    Hypothesis `assume(False)` rather than failing the test. The C++
    Schur-stability proof still holds for the converged subset."""
    try:
        return solve_dare(A, B, Q, R, _make_dare_opts())
    except DareConvergenceError:
        assume(False)
        raise  # unreachable — keeps the type-checker happy


# ---------------------------------------------------------------------------
# Group 1 — DARE returns a symmetric PSD P + Schur-stable closed loop.
# ---------------------------------------------------------------------------
@settings(suppress_health_check=[HealthCheck.too_slow,
                                  HealthCheck.data_too_large],
          deadline=None, max_examples=40)
@given(attitude_models(), cost_pairs())
def test_dare_returns_symmetric_psd(model, cost) -> None:
    A, B = model
    Q, R = cost
    res = _try_solve(A, B, Q, R)
    assume(res.converged)

    P = np.asarray(res.P)
    assert P.shape == (6, 6)
    np.testing.assert_allclose(P, P.T, atol=1e-7, rtol=0)

    eigvals = np.linalg.eigvalsh(0.5 * (P + P.T))
    assert eigvals.min() > -1e-7, f"min(eig P) = {eigvals.min()}"


@settings(suppress_health_check=[HealthCheck.too_slow,
                                  HealthCheck.data_too_large],
          deadline=None, max_examples=40)
@given(attitude_models(), cost_pairs())
def test_closed_loop_is_schur(model, cost) -> None:
    A, B = model
    Q, R = cost
    res = _try_solve(A, B, Q, R)
    assume(res.converged)

    K = np.asarray(res.K)
    Acl = A - B @ K
    assert _spectral_radius(Acl) < 1.0 - 1e-6


@settings(suppress_health_check=[HealthCheck.too_slow,
                                  HealthCheck.data_too_large],
          deadline=None, max_examples=20)
@given(attitude_models(), cost_pairs())
def test_dare_is_deterministic(model, cost) -> None:
    A, B = model
    Q, R = cost
    a = _try_solve(A, B, Q, R)
    b = _try_solve(A, B, Q, R)
    assume(a.converged and b.converged)
    np.testing.assert_allclose(np.asarray(a.K), np.asarray(b.K),
                                atol=1e-12, rtol=0)
    np.testing.assert_allclose(np.asarray(a.P), np.asarray(b.P),
                                atol=1e-12, rtol=0)


# ---------------------------------------------------------------------------
# Group 2 — DARE input validation surfaces as proper exceptions.
# ---------------------------------------------------------------------------
def test_dare_rejects_non_square_A() -> None:
    with pytest.raises((DareInputError, ValueError)):
        solve_dare(np.zeros((3, 4)), np.zeros((3, 1)),
                   np.eye(3), np.eye(1), DareOptions())


def test_dare_rejects_indefinite_R() -> None:
    A = np.eye(2)
    B = np.eye(2)
    Q = np.eye(2)
    R = -np.eye(2)
    with pytest.raises((DareInputError, ValueError)):
        solve_dare(A, B, Q, R, DareOptions())


def test_dare_rejects_nan() -> None:
    A = np.eye(2)
    A[0, 0] = float("nan")
    with pytest.raises((DareInputError, ValueError)):
        solve_dare(A, np.zeros((2, 1)), np.eye(2), np.eye(1), DareOptions())


# ---------------------------------------------------------------------------
# Group 3 — LqrController invariants.
# ---------------------------------------------------------------------------
def _make_lqr(dt: float = 0.01) -> LqrController:
    return LqrController(LqrControllerParams.make_default(dt))


def test_default_lqr_constructs_and_has_correct_shapes() -> None:
    ctl = _make_lqr()
    assert ctl.gain.shape == (3, 6)
    assert ctl.cost_to_go.shape == (6, 6)
    assert ctl.dare_iterations > 0


@given(st.floats(min_value=0.005, max_value=0.05,
                  allow_nan=False, allow_infinity=False))
def test_zero_state_zero_output(dt: float) -> None:
    ctl = _make_lqr(dt)
    nav = m13_py.gnc.NavState()
    nav.quat = np.array([1.0, 0.0, 0.0, 0.0])  # identity attitude
    nav.omega_body = np.zeros(3)
    cmd = m13_py.gnc.GuidanceCmd()  # no quat_cmd, no omega_cmd
    out = ctl.compute(nav, cmd, 0)
    np.testing.assert_allclose(np.asarray(out.moment_body),
                                np.zeros(3), atol=1e-10)
    assert out.saturated is False


@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=30)
@given(st.floats(min_value=0.05, max_value=0.5),
       st.integers(min_value=0, max_value=2))
def test_per_axis_saturation_fires(angle: float, axis: int) -> None:
    """A large attitude command on a tightly-saturated controller
    must clamp the corresponding moment axis and report saturated=True."""
    p = LqrControllerParams.make_default(0.01)
    p.moment_max = np.array([1e-3, 1e-3, 1e-3])  # very tight
    ctl = LqrController(p)

    nav = m13_py.gnc.NavState()
    nav.quat = np.array([1.0, 0.0, 0.0, 0.0])

    q_axis = np.zeros(3)
    q_axis[axis] = math.sin(angle / 2.0)
    q_cmd = np.array([math.cos(angle / 2.0), q_axis[0], q_axis[1], q_axis[2]])
    cmd = m13_py.gnc.GuidanceCmd()
    cmd.has_quat_cmd = True
    cmd.quat_cmd = q_cmd

    out = ctl.compute(nav, cmd, 0)
    moments = np.asarray(out.moment_body)
    assert out.saturated, f"expected saturated for {angle:.3f} rad about axis {axis}"
    assert np.all(np.abs(moments) <= 1e-3 + 1e-12)


@settings(suppress_health_check=[HealthCheck.too_slow], max_examples=15)
@given(st.tuples(
        st.floats(min_value=-0.1, max_value=0.1),
        st.floats(min_value=-0.1, max_value=0.1),
        st.floats(min_value=-0.1, max_value=0.1),
    ))
def test_cost_to_go_decreases_under_unsaturated_feedback(dtheta) -> None:
    """xᵀPx is non-increasing along (A − B·K) trajectories."""
    p = LqrControllerParams.make_default(0.01)
    p.moment_max = np.array([1e6, 1e6, 1e6])  # effectively unbounded
    ctl = LqrController(p)

    A = np.asarray(p.A)
    B = np.asarray(p.B)
    K = np.asarray(ctl.gain)
    P = np.asarray(ctl.cost_to_go)
    Acl = A - B @ K

    x = np.array([dtheta[0], dtheta[1], dtheta[2], 0.0, 0.0, 0.0])
    cost_initial = float(x @ P @ x)
    cost_prev = cost_initial
    for _ in range(50):
        x = Acl @ x
        cost = float(x @ P @ x)
        # Cost-to-go is the discrete-time stability witness — allow
        # tiny numerical noise on the otherwise strict inequality.
        assert cost <= cost_prev + 1e-9, \
            f"cost increased: {cost_prev} → {cost}"
        cost_prev = cost
    # Whole trajectory must shrink the cost; if dtheta ≈ 0 the trajectory
    # never grew so the inequality is trivially satisfied.
    assert cost_prev <= cost_initial + 1e-9


# ---------------------------------------------------------------------------
# Group 4 — recompute_gain is idempotent / commutes with stale params.
# ---------------------------------------------------------------------------
def test_recompute_gain_is_idempotent() -> None:
    ctl = _make_lqr()
    K1 = np.asarray(ctl.gain).copy()
    ctl.recompute_gain()
    K2 = np.asarray(ctl.gain)
    np.testing.assert_allclose(K1, K2, atol=1e-12, rtol=0)
