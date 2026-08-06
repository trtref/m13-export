"""Phase 12 — MHE + IMM + EstimatorChain parity tests.

@req SR-NAV-004 @req SR-NAV-005 @req SR-NAV-006

Each test compares the C++ `jihad_py.nav.*` output to a pure-Python reference
that mirrors the same algorithm step-for-step.  Tolerance: 1e-8 per component
(the algorithm is iterative, so bit-exactness is not achievable, but the
same IEEE-754 ops in the same order should match at machine precision).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pytest

import m13_py as J

D2R = np.pi / 180.0


# ---------------------------------------------------------------------------
# Pure-Python MHE reference (mirrors core_cpp/src/nav/mhe.cpp)
# ---------------------------------------------------------------------------
@dataclass
class _PyNode:
    position: np.ndarray = field(default_factory=lambda: np.zeros(3))
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(3))
    attitude: np.ndarray = field(default_factory=lambda: np.array([1.0, 0.0, 0.0, 0.0]))
    accel_body: np.ndarray = field(default_factory=lambda: np.zeros(3))
    gyro_body: np.ndarray = field(default_factory=lambda: np.zeros(3))
    dt: float = 0.0
    has_gps: bool = False
    gps_position: np.ndarray = field(default_factory=lambda: np.zeros(3))
    gps_velocity: np.ndarray = field(default_factory=lambda: np.zeros(3))


def _quat_to_R(q: np.ndarray) -> np.ndarray:
    """Scalar-first [w,x,y,z] → 3x3 rotation matrix (body→NED)."""
    w, x, y, z = q
    return np.array([
        [1 - 2*(y*y + z*z),   2*(x*y - w*z),       2*(x*z + w*y)],
        [2*(x*y + w*z),       1 - 2*(x*x + z*z),   2*(y*z - w*x)],
        [2*(x*z - w*y),       2*(y*z + w*x),       1 - 2*(x*x + y*y)],
    ])


class PyMhe:
    def __init__(self, horizon=10, w_prior=5.0, w_process=1.0, w_measurement=10.0,
                 max_iterations=20, gradient_tol=1e-6, gradient_step=0.01,
                 gravity_ned=(0.0, 0.0, 9.80665),
                 max_pos_dev=(50, 50, 50), max_vel=(600, 600, 600),
                 max_omega=(10, 10, 10), max_accel=(200, 200, 200)):
        self.N = max(2, int(horizon))
        self.w_prior = float(w_prior)
        self.w_process = float(w_process)
        self.w_measurement = float(w_measurement)
        self.max_iter = int(max_iterations)
        self.gtol = float(gradient_tol)
        self.gstep = float(gradient_step)
        self.g = np.asarray(gravity_ned, dtype=np.float64)
        self.b_pos = np.asarray(max_pos_dev, dtype=np.float64)
        self.b_vel = np.asarray(max_vel, dtype=np.float64)
        self.b_omega = np.asarray(max_omega, dtype=np.float64)
        self.b_accel = np.asarray(max_accel, dtype=np.float64)
        self.horizon: deque[_PyNode] = deque()
        self.prior_state = None    # (pos, vel, quat) — simulates Ekf15 state
        self.last_iters = 0
        self.last_max_grad = 0.0
        self.converged = False

    def set_prior(self, pos, vel, quat):
        self.prior_state = (np.asarray(pos, dtype=np.float64).copy(),
                            np.asarray(vel, dtype=np.float64).copy(),
                            np.asarray(quat, dtype=np.float64).copy())

    def add(self, accel_body, gyro_body, dt, gps_pos=None, gps_vel=None):
        n = _PyNode()
        n.dt = float(dt)
        if self.prior_state is not None:
            n.position = self.prior_state[0].copy()
            n.velocity = self.prior_state[1].copy()
            n.attitude = self.prior_state[2].copy()
        n.accel_body = np.asarray(accel_body, dtype=np.float64).copy()
        n.gyro_body = np.asarray(gyro_body, dtype=np.float64).copy()
        if gps_pos is not None:
            n.has_gps = True
            n.gps_position = np.asarray(gps_pos, dtype=np.float64).copy()
            if gps_vel is not None:
                n.gps_velocity = np.asarray(gps_vel, dtype=np.float64).copy()
        self.horizon.append(n)
        while len(self.horizon) > self.N:
            self.horizon.popleft()

    def _proj(self, node: _PyNode, ref_pos: np.ndarray) -> None:
        node.position = np.clip(node.position, ref_pos - self.b_pos, ref_pos + self.b_pos)
        node.velocity = np.clip(node.velocity, -self.b_vel, self.b_vel)
        node.gyro_body = np.clip(node.gyro_body, -self.b_omega, self.b_omega)
        node.accel_body = np.clip(node.accel_body, -self.b_accel, self.b_accel)

    def _res_pos(self, prev, curr):
        R = _quat_to_R(prev.attitude)
        pred = prev.position + prev.velocity * prev.dt + 0.5 * R @ prev.accel_body * prev.dt * prev.dt
        return curr.position - pred

    def _res_vel(self, prev, curr):
        R = _quat_to_R(prev.attitude)
        pred = prev.velocity + R @ prev.accel_body * prev.dt + self.g * prev.dt
        return curr.velocity - pred

    def estimate(self):
        N = len(self.horizon)
        if N == 0:
            if self.prior_state is not None:
                return (self.prior_state[0].copy(),
                        self.prior_state[1].copy(),
                        self.prior_state[2].copy())
            return np.zeros(3), np.zeros(3), np.array([1.0, 0, 0, 0])
        if N < 2:
            n = self.horizon[-1]
            return n.position.copy(), n.velocity.copy(), n.attitude.copy()

        priors_pos = [n.position.copy() for n in self.horizon]
        priors_vel = [n.velocity.copy() for n in self.horizon]

        ref = self.prior_state[0].copy() if self.prior_state is not None else None

        self.converged = False
        self.last_iters = 0
        max_grad = 0.0
        nodes = list(self.horizon)   # stable index access; deque is a reference

        for it in range(self.max_iter):
            max_grad = 0.0
            for k in range(N):
                gp = self.w_prior * (nodes[k].position - priors_pos[k])
                gv = self.w_prior * (nodes[k].velocity - priors_vel[k])
                if k > 0:
                    rp = self._res_pos(nodes[k-1], nodes[k])
                    rv = self._res_vel(nodes[k-1], nodes[k])
                    gp = gp + self.w_process * rp
                    gv = gv + self.w_process * rv
                    nodes[k-1].position -= self.gstep * self.w_process * (-rp)
                    nodes[k-1].velocity -= self.gstep * self.w_process * (-rv)
                if nodes[k].has_gps:
                    gp = gp + self.w_measurement * (nodes[k].position - nodes[k].gps_position)
                    gv = gv + self.w_measurement * (nodes[k].velocity - nodes[k].gps_velocity)
                nodes[k].position -= self.gstep * gp
                nodes[k].velocity -= self.gstep * gv
                max_grad = max(max_grad,
                               float(np.max(np.abs(gp))),
                               float(np.max(np.abs(gv))))
                ref_k = ref if ref is not None else priors_pos[k]
                self._proj(nodes[k], ref_k)
            self.last_iters = it + 1
            self.last_max_grad = max_grad
            if max_grad < self.gtol:
                self.converged = True
                break

        # Write back into the deque (nodes is a shallow copy of references,
        # so positions/velocities are already updated in-place).
        return nodes[-1].position.copy(), nodes[-1].velocity.copy(), nodes[-1].attitude.copy()


# ---------------------------------------------------------------------------
# Helper: build a C++ Mhe that mirrors a PyMhe's config 1:1
# ---------------------------------------------------------------------------
def _build_cpp_mhe_from_py(py: PyMhe) -> J.nav.Mhe:
    cfg = J.nav.MheConfig()
    cfg.horizon_length = py.N
    cfg.w_prior = py.w_prior
    cfg.w_process = py.w_process
    cfg.w_measurement = py.w_measurement
    cfg.max_iterations = py.max_iter
    cfg.gradient_tol = py.gtol
    cfg.gradient_step = py.gstep
    cfg.gravity_ned = py.g.copy()
    cfg.bounds.max_position_dev = py.b_pos.copy()
    cfg.bounds.max_velocity = py.b_vel.copy()
    cfg.bounds.max_angular_rate = py.b_omega.copy()
    cfg.bounds.max_accel = py.b_accel.copy()
    return J.nav.Mhe(cfg)


def _mk_ekf15_with_state(pos, vel, quat=(1.0, 0, 0, 0)) -> J.nav.Ekf15:
    ekf = J.nav.Ekf15()
    s = J.nav.NavStateInternal()
    s.pos_ned = np.asarray(pos, dtype=np.float64)
    s.vel_ned = np.asarray(vel, dtype=np.float64)
    s.quat_body_to_ned = np.asarray(quat, dtype=np.float64)
    ekf.initialize(s, J.nav.Ekf15.default_initial_covariance())
    return ekf


# ===========================================================================
# Parity Test 1 — Empty horizon both return prior
# ===========================================================================
def test_mhe_parity_empty_horizon_returns_prior():
    py = PyMhe()
    py.set_prior((1.0, 2.0, -3.0), (0.1, 0.2, -0.3), (1.0, 0, 0, 0))
    p, v, q = py.estimate()

    cpp = _build_cpp_mhe_from_py(py)
    cpp.set_prior_source(_mk_ekf15_with_state((1.0, 2.0, -3.0), (0.1, 0.2, -0.3)))
    out = cpp.estimate()

    np.testing.assert_allclose(out.pos_ned, p, atol=1e-12)
    np.testing.assert_allclose(out.vel_ned, v, atol=1e-12)


# ===========================================================================
# Parity Test 2 — Stationary prior + GPS at 10 m, 5 steps
# ===========================================================================
def test_mhe_parity_stationary_gps_pulls_to_measurement():
    py = PyMhe(horizon=5, w_measurement=50.0, w_prior=0.5,
               max_pos_dev=(100, 100, 100))
    py.set_prior((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1, 0, 0, 0))
    imu_a = (0.0, 0.0, -9.80665)
    imu_g = (0.0, 0.0, 0.0)
    for _ in range(5):
        py.add(imu_a, imu_g, 0.01, gps_pos=(10.0, 0.0, 0.0),
               gps_vel=(2.0, 0.0, 0.0))
    p_py, v_py, _ = py.estimate()

    cpp = _build_cpp_mhe_from_py(py)
    ekf = _mk_ekf15_with_state((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    cpp.set_prior_source(ekf)
    imu = J.nav.ImuSample(); imu.dt = 0.01
    imu.gyro_rad_s = np.array(imu_g); imu.accel_m_s2 = np.array(imu_a)
    gps = J.nav.GpsMeas(); gps.pos_ned = np.array([10.0, 0.0, 0.0])
    gps.vel_ned = np.array([2.0, 0.0, 0.0])
    for _ in range(5):
        cpp.add_measurement(imu, 0.01, gps)
    out = cpp.estimate()

    np.testing.assert_allclose(out.pos_ned, p_py, atol=1e-10)
    np.testing.assert_allclose(out.vel_ned, v_py, atol=1e-10)


# ===========================================================================
# Parity Test 3 — Horizon trim behavior
# ===========================================================================
def test_mhe_parity_horizon_trim_consistency():
    py = PyMhe(horizon=3, w_prior=1.0, w_measurement=5.0)
    py.set_prior((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1, 0, 0, 0))
    for k in range(8):
        py.add((0, 0, -9.80665), (0, 0, 0), 0.02,
               gps_pos=(float(k), 0.0, 0.0))
    p_py, _, _ = py.estimate()

    cpp = _build_cpp_mhe_from_py(py)
    cpp.set_prior_source(_mk_ekf15_with_state((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))
    imu = J.nav.ImuSample(); imu.dt = 0.02
    imu.accel_m_s2 = np.array([0.0, 0.0, -9.80665])
    for k in range(8):
        gps = J.nav.GpsMeas(); gps.pos_ned = np.array([float(k), 0.0, 0.0])
        cpp.add_measurement(imu, 0.02, gps)
    assert cpp.horizon_size() == 3
    out = cpp.estimate()
    np.testing.assert_allclose(out.pos_ned, p_py, atol=1e-10)


# ===========================================================================
# Parity Test 4 — Bounds saturation on unreasonable GPS velocity
# ===========================================================================
def test_mhe_parity_velocity_saturation():
    py = PyMhe(horizon=3, w_measurement=1000.0, w_prior=0.01,
               max_vel=(50.0, 50.0, 50.0),
               max_pos_dev=(10.0, 10.0, 10.0))
    py.set_prior((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1, 0, 0, 0))
    for _ in range(3):
        py.add((0, 0, -9.80665), (0, 0, 0), 0.01,
               gps_pos=(5.0, 0.0, 0.0), gps_vel=(10000.0, 0.0, 0.0))
    p_py, v_py, _ = py.estimate()

    cpp = _build_cpp_mhe_from_py(py)
    cpp.set_prior_source(_mk_ekf15_with_state((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))
    imu = J.nav.ImuSample(); imu.dt = 0.01
    imu.accel_m_s2 = np.array([0.0, 0.0, -9.80665])
    gps = J.nav.GpsMeas()
    gps.pos_ned = np.array([5.0, 0.0, 0.0])
    gps.vel_ned = np.array([10000.0, 0.0, 0.0])
    for _ in range(3):
        cpp.add_measurement(imu, 0.01, gps)
    out = cpp.estimate()

    assert abs(out.vel_ned[0]) <= 50.0 + 1e-9
    np.testing.assert_allclose(out.pos_ned, p_py, atol=1e-10)
    np.testing.assert_allclose(out.vel_ned, v_py, atol=1e-10)


# ===========================================================================
# Server smoke — POST /api/nav/mhe/estimate returns 200 with sane payload
# ===========================================================================
def test_mhe_server_endpoint_smoke():
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    cli = TestClient(create_app())
    body = {
        "horizon_length": 5,
        "w_measurement": 50.0,
        "w_prior": 0.5,
        "bounds": {"max_position_dev": {"x": 100, "y": 100, "z": 100}},
        "prior": {},
        "samples": [
            {
                "imu_accel_body": {"x": 0, "y": 0, "z": -9.80665},
                "imu_gyro_body": {},
                "dt": 0.01,
                "gps": {
                    "pos_ned": {"x": 10.0, "y": 0, "z": 0},
                    "vel_ned": {"x": 2.0, "y": 0, "z": 0},
                },
            }
        ] * 5,
    }
    r = cli.post("/api/nav/mhe/estimate", json=body)
    assert r.status_code == 200, r.text
    j = r.json()
    assert "pos_ned" in j and "vel_ned" in j and "diagnostics" in j
    # GPS target is 10 → should be pulled > 2 m in x.
    assert j["pos_ned"]["x"] > 2.0
    assert j["pos_ned"]["x"] < 15.0
    assert j["diagnostics"]["horizon_size"] == 5


def test_mhe_server_endpoint_rejects_empty_samples():
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    cli = TestClient(create_app())
    r = cli.post("/api/nav/mhe/estimate", json={"samples": []})
    assert r.status_code == 400


def test_mhe_parity_no_prior_cold_start():
    py = PyMhe(horizon=4, w_prior=2.0, w_measurement=5.0)
    # no set_prior — leaves prior_state = None
    for k in range(4):
        py.add((0, 0, -9.80665), (0, 0, 0), 0.01,
               gps_pos=(float(k), 0.0, 0.0) if k >= 2 else None)
    p_py, v_py, _ = py.estimate()

    cpp = _build_cpp_mhe_from_py(py)
    # no set_prior_source — prior_ stays nullptr
    imu = J.nav.ImuSample(); imu.dt = 0.01
    imu.accel_m_s2 = np.array([0.0, 0.0, -9.80665])
    for k in range(4):
        if k >= 2:
            gps = J.nav.GpsMeas(); gps.pos_ned = np.array([float(k), 0.0, 0.0])
            cpp.add_measurement(imu, 0.01, gps)
        else:
            cpp.add_measurement(imu, 0.01, None)
    out = cpp.estimate()

    np.testing.assert_allclose(out.pos_ned, p_py, atol=1e-10)
    np.testing.assert_allclose(out.vel_ned, v_py, atol=1e-10)


# ===========================================================================
# ===========================================================================
# J-12.4 — IMM bindings smoke + invariants
# ===========================================================================
# ===========================================================================
#
# These mirror the C++ GoogleTests in ``test_nav_imm.cpp`` 1:1 so the bindings
# are validated end-to-end without replicating the full IMM algorithm in
# Python. Each test re-proves a C++ invariant from the Python side.


def _stationary_state(px: float, py_: float, pz: float) -> "J.nav.NavStateInternal":
    s = J.nav.NavStateInternal()
    s.pos_ned = np.array([px, py_, pz], dtype=np.float64)
    s.vel_ned = np.zeros(3)
    s.quat_body_to_ned = np.array([1.0, 0.0, 0.0, 0.0])
    return s


def _Pi_2x2(s_boost: float, s_glide: float) -> np.ndarray:
    return np.array(
        [[s_boost,        1.0 - s_boost],
         [1.0 - s_glide,  s_glide]],
        dtype=np.float64,
    )


def _sum_probs(imm: "J.nav.Imm") -> float:
    return sum(imm.mode_probability(i) for i in range(imm.num_modes()))


def test_imm_add_mode_assigns_uniform_prior() -> None:
    imm = J.nav.Imm()
    assert imm.num_modes() == 0

    P0 = J.nav.Ekf15.default_initial_covariance()
    imm.add_mode("BOOST", 1, _stationary_state(0, 0, 0), P0)
    assert imm.num_modes() == 1
    assert imm.mode_probability(0) == 1.0

    imm.add_mode("GLIDE", 2, _stationary_state(0, 0, 0), P0)
    assert imm.num_modes() == 2
    assert abs(imm.mode_probability(0) - 0.5) < 1e-12
    assert abs(imm.mode_probability(1) - 0.5) < 1e-12


def test_imm_set_transition_matrix_round_trips() -> None:
    imm = J.nav.Imm()
    P0 = J.nav.Ekf15.default_initial_covariance()
    imm.add_mode("A", 1, _stationary_state(0, 0, 0), P0)
    imm.add_mode("B", 2, _stationary_state(0, 0, 0), P0)

    Pi = _Pi_2x2(0.95, 0.99)
    imm.set_transition_matrix(Pi)
    read_back = imm.transition_matrix()
    assert read_back.shape == (2, 2)
    np.testing.assert_allclose(read_back, Pi, atol=1e-12)

    # Wrong-size matrix is silently ignored (matches legacy).
    imm.set_transition_matrix(np.eye(3))
    still = imm.transition_matrix()
    assert still.shape == (2, 2)
    np.testing.assert_allclose(still, Pi, atol=1e-12)


def test_imm_likelihood_prefers_model_matching_gps() -> None:
    imm = J.nav.Imm()
    P0 = J.nav.Ekf15.default_initial_covariance()
    imm.add_mode("NEAR", 1, _stationary_state(40.0, 0.0, 0.0), P0)
    imm.add_mode("FAR",  2, _stationary_state( 0.0, 0.0, 0.0), P0)
    imm.set_transition_matrix(np.eye(2))

    meas = J.nav.GpsMeas()
    meas.pos_ned = np.array([40.0, 0.0, 0.0])
    meas.vel_ned = np.zeros(3)
    meas.pos_sigma_m = 2.0
    meas.vel_sigma_m_s = 0.5
    meas.has_velocity = True

    imm.update_gps(meas)
    assert imm.mode_probability(0) > imm.mode_probability(1)
    assert abs(_sum_probs(imm) - 1.0) < 1e-9


def test_imm_repeated_updates_concentrate_on_matching_mode() -> None:
    imm = J.nav.Imm()
    P0 = J.nav.Ekf15.default_initial_covariance()
    imm.add_mode("AT_50",  1, _stationary_state( 50.0, 0, 0), P0)
    imm.add_mode("AT_0",   2, _stationary_state(  0.0, 0, 0), P0)
    imm.add_mode("AT_n50", 3, _stationary_state(-50.0, 0, 0), P0)
    imm.set_transition_matrix(np.eye(3))

    imu = J.nav.ImuSample()
    imu.dt = 0.01
    imu.accel_m_s2 = np.array([0.0, 0.0, -9.80665])

    meas = J.nav.GpsMeas()
    meas.pos_ned = np.array([50.0, 0.0, 0.0])
    meas.vel_ned = np.zeros(3)
    meas.pos_sigma_m = 2.0
    meas.vel_sigma_m_s = 0.5
    meas.has_velocity = True

    for _ in range(20):
        imm.predict(imu)
        imm.update_gps(meas)

    probs = imm.mode_probabilities()
    assert len(probs) == 3
    assert abs(sum(probs) - 1.0) < 1e-9
    assert imm.most_likely_index() == 0
    assert imm.most_likely_phase_tag() == 1
    assert imm.mode_probability(0) > 0.6


def test_imm_combined_state_is_probability_weighted() -> None:
    imm = J.nav.Imm()
    P0 = J.nav.Ekf15.default_initial_covariance()
    imm.add_mode("LOW",  1, _stationary_state(  0.0, 0, 0), P0)
    imm.add_mode("HIGH", 2, _stationary_state(100.0, 0, 0), P0)

    imm.set_mode_probability(0, 0.25)
    imm.set_mode_probability(1, 0.75)
    imm.normalize_probabilities()
    assert abs(imm.mode_probability(0) - 0.25) < 1e-12
    assert abs(imm.mode_probability(1) - 0.75) < 1e-12

    combined = imm.combined_state()
    assert abs(combined.pos_ned[0] - 75.0) < 1e-9
    assert abs(np.linalg.norm(combined.quat_body_to_ned) - 1.0) < 1e-12


def test_imm_mode_accessor_returns_none_for_bad_index() -> None:
    imm = J.nav.Imm()
    P0 = J.nav.Ekf15.default_initial_covariance()
    imm.add_mode("A", 7, _stationary_state(0, 0, 0), P0)

    m = imm.mode(0)
    assert m is not None
    assert m.name == "A"
    assert m.phase_tag == 7
    assert abs(m.probability - 1.0) < 1e-12
    # Filter accessor returns the Ekf15 instance owned by the mode.
    assert m.filter is not None
    assert m.filter.state().pos_ned[0] == 0.0

    # Out-of-range queries stay safe.
    assert imm.mode(-1) is None
    assert imm.mode(99) is None
    assert imm.mode_probability(-1) == 0.0
    assert imm.mode_probability(99) == 0.0


# ===========================================================================
# J-12.4 — IMM server endpoint smoke
# ===========================================================================


def test_imm_server_endpoint_smoke() -> None:
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    cli = TestClient(create_app())
    body = {
        "modes": [
            {"name": "NEAR",
             "phase_tag": 1,
             "init_state": {"pos_ned": {"x": 40.0, "y": 0.0, "z": 0.0}}},
            {"name": "FAR",
             "phase_tag": 2,
             "init_state": {"pos_ned": {"x": 0.0, "y": 0.0, "z": 0.0}}},
        ],
        "transition_matrix": [[0.99, 0.01], [0.01, 0.99]],
        "samples": [
            {
                "imu_accel_body": {"x": 0, "y": 0, "z": -9.80665},
                "imu_gyro_body": {},
                "dt": 0.01,
                "gps": {
                    "pos_ned": {"x": 40.0, "y": 0.0, "z": 0.0},
                    "vel_ned": {"x": 0.0, "y": 0.0, "z": 0.0},
                    "pos_sigma_m": 2.0,
                    "vel_sigma_m_s": 0.5,
                },
            }
        ] * 15,
    }
    r = cli.post("/api/nav/imm/update", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert "mode_probabilities" in out
    assert len(out["mode_probabilities"]) == 2
    assert abs(sum(out["mode_probabilities"]) - 1.0) < 1e-9
    # NEAR (index 0) should dominate after 15 matching GPS updates.
    assert out["most_likely_index"] == 0
    assert out["most_likely_phase_tag"] == 1
    assert out["mode_probabilities"][0] > out["mode_probabilities"][1]
    assert "combined_state" in out
    assert "pos_ned" in out["combined_state"]


def test_imm_server_endpoint_rejects_empty_modes() -> None:
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    cli = TestClient(create_app())
    r = cli.post("/api/nav/imm/update", json={"modes": [], "samples": []})
    assert r.status_code == 400
