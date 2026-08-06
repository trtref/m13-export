"""IndiAutopilot invariants — Sieberling, Chu & Mulder, AIAA J. Guidance 2010.

C++ source: ``core_cpp/src/gnc/indi_autopilot.cpp``.

INDI uses incremental NDI to bypass plant-drift identification:

    u_cmd  =  u_prev  +  G(x)⁺ · ( ν_cmd − ω̇_meas )                       (eq. 14)

This property set hammers the law with random ν_cmd, G, and ω probes
inside physically meaningful ranges and verifies the closed-form
relations that follow from the formula above:

  Group 1 — Pure increment on first tick (u_prev=0, ω̇_meas=0)::
      with G = I, ν_cmd ∈ [-100, 100]³ ⇒ moment_body = ν_cmd.

  Group 2 — Inverse scaling::
      G = α · I (α > 0) ⇒ first-tick moment = ν_cmd / α.

  Group 3 — Linearity::
      ν_cmd → c·ν_cmd ⇒ moment → c·moment (homogeneity, no integrator).

  Group 4 — Saturation idempotence::
      huge ν_cmd ⇒ |moment_body[i]| = moment_max[i]  ∧  saturated=True.

  Group 5 — Reset clears state::
      after reset(), the first-tick formula holds again.

  Group 6 — Filter convergence::
      constant ω across many ticks ⇒ ω̇_meas → 0  (steady-state derivative
      of a constant signal through the first-order LPF).

  Group 7 — Damped pseudo-inverse fallback never raises::
      G = 0  (rank-deficient)  ∧  throw_on_singular_g=False  ⇒  no throw,
      moment well-defined and finite.

  Group 8 — Singular G + throw_on_singular_g=True raises (negative test).

  Group 9 — Override ``set_control_effectiveness()`` is reflected::
      changing G between ticks scales the next-tick moment exactly per
      the formula above.

@req SR-CTL-INDI-001, SR-CTL-INDI-002, SR-CTL-INDI-003
"""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import m13_py

from .strategies import finite_floats, vector3


def _identity_nav(t: float = 0.01) -> "m13_py.gnc.NavState":
    n = m13_py.gnc.NavState()
    n.t = t
    n.quat = np.array([1.0, 0.0, 0.0, 0.0])
    n.omega_body = np.zeros(3)
    return n


def _ang_accel_cmd(nu: np.ndarray) -> "m13_py.gnc.GuidanceCmd":
    c = m13_py.gnc.GuidanceCmd()
    c.has_angular_accel_cmd = True
    c.angular_accel_cmd_body = np.asarray(nu, dtype=np.float64)
    return c


def _make_indi(**overrides) -> "m13_py.gnc.IndiAutopilot":
    p = m13_py.gnc.IndiAutopilotParams()
    p.moment_max = np.array([1e6, 1e6, 1e6])  # disable saturation by default
    for k, v in overrides.items():
        setattr(p, k, v)
    return m13_py.gnc.IndiAutopilot(p)


# ---------------------------------------------------------------------------
# Group 1 — first-tick increment with G=I equals ν_cmd.
# ---------------------------------------------------------------------------
@given(vector3(component=finite_floats(min_value=-100.0, max_value=100.0)))
def test_first_tick_with_identity_G_returns_nu_cmd(nu: np.ndarray) -> None:
    ap = _make_indi()
    out = ap.compute(_identity_nav(), _ang_accel_cmd(nu), 0)
    np.testing.assert_allclose(np.asarray(out.moment_body), nu, atol=1e-9)
    assert out.saturated is False


# ---------------------------------------------------------------------------
# Group 2 — inverse scaling: G = α·I ⇒ moment = ν_cmd / α.
# ---------------------------------------------------------------------------
@given(
    finite_floats(min_value=0.1, max_value=10.0),
    vector3(component=finite_floats(min_value=-50.0, max_value=50.0)),
)
def test_isotropic_G_scales_moment_inverse(alpha: float, nu: np.ndarray) -> None:
    G = alpha * np.eye(3)
    ap = _make_indi(control_effectiveness=G)
    out = ap.compute(_identity_nav(), _ang_accel_cmd(nu), 0)
    np.testing.assert_allclose(np.asarray(out.moment_body), nu / alpha, atol=1e-9)


# ---------------------------------------------------------------------------
# Group 3 — homogeneity in ν_cmd (linear law w/o integrator state).
# ---------------------------------------------------------------------------
@given(
    finite_floats(min_value=-5.0, max_value=5.0),
    vector3(component=finite_floats(min_value=-10.0, max_value=10.0)),
)
def test_homogeneity_in_nu_cmd(scale: float, nu: np.ndarray) -> None:
    ap_a = _make_indi()
    ap_b = _make_indi()
    out_a = ap_a.compute(_identity_nav(), _ang_accel_cmd(nu), 0)
    out_b = ap_b.compute(_identity_nav(), _ang_accel_cmd(scale * nu), 0)
    np.testing.assert_allclose(
        np.asarray(out_b.moment_body), scale * np.asarray(out_a.moment_body),
        atol=1e-9,
    )


# ---------------------------------------------------------------------------
# Group 4 — saturation is exact and flagged.
# ---------------------------------------------------------------------------
@given(
    st.floats(min_value=10.0, max_value=1e3),
    st.floats(min_value=0.05, max_value=2.0),
)
def test_saturation_clamps_per_axis(nu_x: float, m_max: float) -> None:
    ap = _make_indi(moment_max=np.array([m_max, m_max, m_max]))
    out = ap.compute(_identity_nav(), _ang_accel_cmd(np.array([nu_x, 0.0, 0.0])), 0)
    if nu_x > m_max:
        assert out.saturated
        assert abs(out.moment_body[0] - m_max) <= 1e-12


# ---------------------------------------------------------------------------
# Group 5 — reset clears the increment-history state.
# ---------------------------------------------------------------------------
def test_reset_restores_first_tick_formula() -> None:
    ap = _make_indi()
    ap.compute(_identity_nav(0.01), _ang_accel_cmd(np.array([1.0, 2.0, 3.0])), 0)
    ap.compute(_identity_nav(0.02), _ang_accel_cmd(np.array([0.4, 0.5, 0.6])), 0)
    assert np.linalg.norm(np.asarray(ap.last_moment)) > 0.0
    ap.reset()
    np.testing.assert_allclose(np.asarray(ap.last_moment), np.zeros(3),
                                atol=1e-12)
    out = ap.compute(_identity_nav(0.01),
                      _ang_accel_cmd(np.array([0.5, -0.5, 0.25])), 0)
    np.testing.assert_allclose(
        np.asarray(out.moment_body), np.array([0.5, -0.5, 0.25]), atol=1e-9,
    )


# ---------------------------------------------------------------------------
# Group 6 — filter convergence: constant ω ⇒ ω̇_meas → 0.
# ---------------------------------------------------------------------------
@given(vector3(component=finite_floats(min_value=-2.0, max_value=2.0)))
def test_constant_omega_drives_omega_dot_to_zero(omega: np.ndarray) -> None:
    ap = _make_indi(omega_dot_cutoff_hz=100.0)
    n = _identity_nav()
    n.omega_body = omega
    cmd = m13_py.gnc.GuidanceCmd()  # no command — observer-only
    for k in range(400):
        n.t = 0.001 * k
        ap.compute(n, cmd, 0)
    np.testing.assert_allclose(
        np.asarray(ap.last_omega_dot_meas), np.zeros(3), atol=2e-3,
    )


# ---------------------------------------------------------------------------
# Group 7 — damped pseudo-inverse never raises with G=0.
# ---------------------------------------------------------------------------
@given(vector3(component=finite_floats(min_value=-1.0, max_value=1.0)))
def test_singular_G_with_damping_never_throws(nu: np.ndarray) -> None:
    ap = _make_indi(
        control_effectiveness=np.zeros((3, 3)),
        throw_on_singular_g=False,
        g_pinv_damping=1.0,
    )
    out = ap.compute(_identity_nav(), _ang_accel_cmd(nu), 0)
    assert np.all(np.isfinite(np.asarray(out.moment_body)))


# ---------------------------------------------------------------------------
# Group 8 — singular G + throw_on_singular_g raises.
# ---------------------------------------------------------------------------
def test_singular_G_with_throw_flag_raises() -> None:
    ap = _make_indi(
        control_effectiveness=np.zeros((3, 3)),
        throw_on_singular_g=True,
    )
    with pytest.raises(RuntimeError):
        ap.compute(_identity_nav(),
                    _ang_accel_cmd(np.array([0.1, 0.0, 0.0])), 0)


# ---------------------------------------------------------------------------
# Group 9 — set_control_effectiveness() override is honoured next tick.
# ---------------------------------------------------------------------------
@given(finite_floats(min_value=0.5, max_value=8.0))
def test_set_control_effectiveness_override(beta: float) -> None:
    ap = _make_indi()
    ap.set_control_effectiveness(beta * np.eye(3))
    out = ap.compute(_identity_nav(),
                      _ang_accel_cmd(np.array([1.0, 0.0, 0.0])), 0)
    np.testing.assert_allclose(out.moment_body[0], 1.0 / beta, atol=1e-9)
