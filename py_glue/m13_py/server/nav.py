"""Phase 12 navigation endpoints — MHE, IMM, and EstimatorChain.

@req SR-NAV-004  Moving-Horizon Estimator (MHE).
@req SR-NAV-005  Interacting-Multiple-Model filter (IMM).
@req SR-NAV-006  Arbitrator: drops MHE → ESKF on WCET overrun.
@req SR-NAV-007  Chain reports per-step active estimator + diagnostics.

Endpoints:

* ``POST /api/nav/mhe/estimate``   — one-shot MHE smoothing over a supplied
  horizon of IMU + (optional) GPS samples.
* ``POST /api/nav/imm/update``     — one-shot IMM update over a sample
  stream; returns posterior mode probabilities + combined state.
* ``POST /api/nav/chain/update``   — J-12.5. Run EKF + MHE + IMM in
  parallel, arbitrate per-step via a ChainPolicy, return per-step
  active-estimator + per-estimator timings + final combined state.
"""
from __future__ import annotations

from typing import List, Optional

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import m13_py as J

from .estimator_chain import (
    ChainSample,
    EstimatorChain,
    ImmModeSpec,
    PhasePriorityPolicy,
    WcetOnlyPolicy,
)

router = APIRouter(prefix="/api/nav", tags=["navigation"])


# ---------------------------------------------------------------------------
# Pydantic request / response schemas
# ---------------------------------------------------------------------------
class NavVec3(BaseModel):
    """A 3-vector with sensible defaults; all NED unless noted."""
    x: float = Field(0.0, json_schema_extra={"audience": "operator"})
    y: float = Field(0.0, json_schema_extra={"audience": "operator"})
    z: float = Field(0.0, json_schema_extra={"audience": "operator"})

    def as_array(self) -> np.ndarray:
        return np.array([self.x, self.y, self.z], dtype=np.float64)

    @classmethod
    def from_array(cls, a) -> "NavVec3":
        return cls(x=float(a[0]), y=float(a[1]), z=float(a[2]))


class NavQuat(BaseModel):
    """Scalar-first quaternion [w, x, y, z]."""
    w: float = Field(1.0, json_schema_extra={"audience": "operator"})
    x: float = Field(0.0, json_schema_extra={"audience": "operator"})
    y: float = Field(0.0, json_schema_extra={"audience": "operator"})
    z: float = Field(0.0, json_schema_extra={"audience": "operator"})

    def as_array(self) -> np.ndarray:
        return np.array([self.w, self.x, self.y, self.z], dtype=np.float64)

    @classmethod
    def from_array(cls, a) -> "NavQuat":
        return cls(w=float(a[0]), x=float(a[1]), y=float(a[2]), z=float(a[3]))


class NavPrior(BaseModel):
    pos_ned: NavVec3 = Field(default_factory=NavVec3, json_schema_extra={"audience": "operator"})
    vel_ned: NavVec3 = Field(default_factory=NavVec3, json_schema_extra={"audience": "operator"})
    quat_body_to_ned: NavQuat = Field(default_factory=NavQuat, json_schema_extra={"audience": "operator"})


class MheGpsMeas(BaseModel):
    pos_ned: NavVec3 = Field(..., json_schema_extra={"audience": "operator"})
    vel_ned: Optional[NavVec3] = Field(None, json_schema_extra={"audience": "operator"})


class MheSample(BaseModel):
    imu_accel_body: NavVec3 = Field(default_factory=NavVec3, json_schema_extra={"audience": "operator"})
    imu_gyro_body: NavVec3 = Field(default_factory=NavVec3, json_schema_extra={"audience": "operator"})
    # J-R7.36.8 — Rule #32 sim-integration-dt envelope.
    dt: float = Field(ge=1e-6, le=0.1, json_schema_extra={"audience": "operator"})
    gps: Optional[MheGpsMeas] = Field(None, json_schema_extra={"audience": "operator"})


class MheBounds(BaseModel):
    max_position_dev: NavVec3 = Field(
        default_factory=lambda: NavVec3(x=50, y=50, z=50),
        json_schema_extra={"audience": "operator"})
    max_velocity: NavVec3 = Field(
        default_factory=lambda: NavVec3(x=600, y=600, z=600),
        json_schema_extra={"audience": "operator"})
    max_angular_rate: NavVec3 = Field(
        default_factory=lambda: NavVec3(x=10, y=10, z=10),
        json_schema_extra={"audience": "operator"})
    max_accel: NavVec3 = Field(
        default_factory=lambda: NavVec3(x=200, y=200, z=200),
        json_schema_extra={"audience": "operator"})


class MheRequest(BaseModel):
    horizon_length: int = Field(default=10, ge=2, le=100, json_schema_extra={"audience": "operator"})
    w_prior: float = Field(5.0, json_schema_extra={"audience": "operator"})
    w_process: float = Field(1.0, json_schema_extra={"audience": "operator"})
    w_measurement: float = Field(10.0, json_schema_extra={"audience": "operator"})
    max_iterations: int = Field(default=20, ge=1, le=500, json_schema_extra={"audience": "operator"})
    gradient_tol: float = Field(1e-6, json_schema_extra={"audience": "operator"})
    gradient_step: float = Field(0.01, json_schema_extra={"audience": "operator"})
    gravity_ned: NavVec3 = Field(
        default_factory=lambda: NavVec3(x=0.0, y=0.0, z=9.80665),
        json_schema_extra={"audience": "operator"})
    bounds: MheBounds = Field(default_factory=MheBounds, json_schema_extra={"audience": "operator"})
    prior: Optional[NavPrior] = Field(None, json_schema_extra={"audience": "operator"})
    samples: list[MheSample] = Field(..., json_schema_extra={"audience": "operator"})


class MheDiagnosticsOut(BaseModel):
    last_iterations: int = Field(..., json_schema_extra={"audience": "operator"})
    last_max_gradient: float = Field(..., json_schema_extra={"audience": "operator"})
    horizon_size: int = Field(..., json_schema_extra={"audience": "operator"})
    converged: bool = Field(..., json_schema_extra={"audience": "operator"})


class MheResponse(BaseModel):
    pos_ned: NavVec3 = Field(..., json_schema_extra={"audience": "operator"})
    vel_ned: NavVec3 = Field(..., json_schema_extra={"audience": "operator"})
    quat_body_to_ned: NavQuat = Field(..., json_schema_extra={"audience": "operator"})
    diagnostics: MheDiagnosticsOut = Field(..., json_schema_extra={"audience": "operator"})


# ---------------------------------------------------------------------------
# Endpoint: POST /api/nav/mhe/estimate
# ---------------------------------------------------------------------------
@router.post("/mhe/estimate", response_model=MheResponse)
def mhe_estimate(req: MheRequest) -> MheResponse:
    """Run MHE smoothing over the provided horizon of samples.

    The request carries the full MHE config + an optional prior + an ordered
    list of (IMU sample, optional GPS) tuples.  The last sample must be the
    most recent.  Horizon trimming is applied server-side — if `len(samples)
    > horizon_length`, only the last `horizon_length` are kept.
    """
    if len(req.samples) == 0:
        raise HTTPException(status_code=400, detail="samples must not be empty")

    cfg = J.nav.MheConfig()
    cfg.horizon_length = req.horizon_length
    cfg.w_prior = req.w_prior
    cfg.w_process = req.w_process
    cfg.w_measurement = req.w_measurement
    cfg.max_iterations = req.max_iterations
    cfg.gradient_tol = req.gradient_tol
    cfg.gradient_step = req.gradient_step
    cfg.gravity_ned = req.gravity_ned.as_array()
    cfg.bounds.max_position_dev = req.bounds.max_position_dev.as_array()
    cfg.bounds.max_velocity = req.bounds.max_velocity.as_array()
    cfg.bounds.max_angular_rate = req.bounds.max_angular_rate.as_array()
    cfg.bounds.max_accel = req.bounds.max_accel.as_array()

    mhe = J.nav.Mhe(cfg)

    # Optional prior: seed a fresh Ekf15 with the supplied pos/vel/quat and
    # wire it to the MHE instance.  The Ekf15 is held by the MHE via an
    # internal raw pointer — pybind11 keep-alive keeps the Python ref alive.
    if req.prior is not None:
        ekf = J.nav.Ekf15()
        s = J.nav.NavStateInternal()
        s.pos_ned = req.prior.pos_ned.as_array()
        s.vel_ned = req.prior.vel_ned.as_array()
        s.quat_body_to_ned = req.prior.quat_body_to_ned.as_array()
        ekf.initialize(s, J.nav.Ekf15.default_initial_covariance())
        mhe.set_prior_source(ekf)

    for sample in req.samples:
        imu = J.nav.ImuSample()
        imu.dt = sample.dt
        imu.gyro_rad_s = sample.imu_gyro_body.as_array()
        imu.accel_m_s2 = sample.imu_accel_body.as_array()
        gps_obj = None
        if sample.gps is not None:
            gps_obj = J.nav.GpsMeas()
            gps_obj.pos_ned = sample.gps.pos_ned.as_array()
            if sample.gps.vel_ned is not None:
                gps_obj.vel_ned = sample.gps.vel_ned.as_array()
                gps_obj.has_velocity = True
            else:
                gps_obj.has_velocity = False
        mhe.add_measurement(imu, sample.dt, gps_obj)

    out = mhe.estimate()
    diag = mhe.diagnostics()

    return MheResponse(
        pos_ned=NavVec3.from_array(out.pos_ned),
        vel_ned=NavVec3.from_array(out.vel_ned),
        quat_body_to_ned=NavQuat.from_array(out.quat_body_to_ned),
        diagnostics=MheDiagnosticsOut(
            last_iterations=diag.last_iterations,
            last_max_gradient=diag.last_max_gradient,
            horizon_size=diag.horizon_size,
            converged=diag.converged,
        ),
    )


# ---------------------------------------------------------------------------
# J-12.4 — IMM (Interacting Multiple Model) endpoint
# ---------------------------------------------------------------------------
#
# The IMM is stateful between calls on the device, but this endpoint runs a
# one-shot batch: caller supplies the initial modes + Π + the IMU/GPS stream
# to replay, and gets the final posterior mode probabilities.  Stage 4 polls
# this between sim runs to populate its phase overlay without needing a
# persistent session id.


class ImmGpsMeas(BaseModel):
    pos_ned: NavVec3 = Field(..., json_schema_extra={"audience": "operator"})
    vel_ned: Optional[NavVec3] = Field(None, json_schema_extra={"audience": "operator"})
    pos_sigma_m: float = Field(2.0, json_schema_extra={"audience": "operator"})
    vel_sigma_m_s: float = Field(0.5, json_schema_extra={"audience": "operator"})


class ImmSample(BaseModel):
    imu_accel_body: NavVec3 = Field(default_factory=NavVec3, json_schema_extra={"audience": "operator"})
    imu_gyro_body: NavVec3 = Field(default_factory=NavVec3, json_schema_extra={"audience": "operator"})
    # J-R7.36.8 — Rule #32 sim-integration-dt envelope.
    dt: float = Field(ge=1e-6, le=0.1, json_schema_extra={"audience": "operator"})
    gps: Optional[ImmGpsMeas] = Field(None, json_schema_extra={"audience": "operator"})
    baro_altitude_m: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})
    baro_sigma_m: float = Field(1.0, json_schema_extra={"audience": "operator"})


class ImmModeInit(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, json_schema_extra={"audience": "operator"})
    phase_tag: int = Field(0, json_schema_extra={"audience": "operator"})
    init_state: NavPrior = Field(default_factory=NavPrior, json_schema_extra={"audience": "operator"})
    # Optional per-mode initial probability. When omitted, IMM assigns a
    # uniform 1/N distribution after every ``add_mode`` call.
    initial_probability: Optional[float] = Field(default=None, ge=0.0, le=1.0, json_schema_extra={"audience": "operator"})


class ImmRequest(BaseModel):
    modes: List[ImmModeInit] = Field(..., json_schema_extra={"audience": "operator"})
    # Row-major Π. Dimensions must equal ``len(modes)`` — rows must sum to ~1
    # (no server-side enforcement; matches the C++ class behavior).
    transition_matrix: Optional[List[List[float]]] = Field(None, json_schema_extra={"audience": "operator"})
    # GPS measurement-noise defaults used when a sample leaves them unset.
    gps_pos_sigma_default: float = Field(2.0, json_schema_extra={"audience": "operator"})
    gps_vel_sigma_default: float = Field(0.5, json_schema_extra={"audience": "operator"})
    samples: List[ImmSample] = Field(default_factory=list, json_schema_extra={"audience": "operator"})
    # Force normalize after applying ``initial_probability`` overrides.
    normalize_initial: bool = Field(True, json_schema_extra={"audience": "operator"})


class NavStateOut(BaseModel):
    pos_ned: NavVec3 = Field(..., json_schema_extra={"audience": "operator"})
    vel_ned: NavVec3 = Field(..., json_schema_extra={"audience": "operator"})
    quat_body_to_ned: NavQuat = Field(..., json_schema_extra={"audience": "operator"})


class ImmDiagnosticsOut(BaseModel):
    num_modes: int = Field(..., json_schema_extra={"audience": "operator"})
    most_likely_index: int = Field(..., json_schema_extra={"audience": "operator"})
    most_likely_prob: float = Field(..., json_schema_extra={"audience": "operator"})
    last_total_likelihood: float = Field(..., json_schema_extra={"audience": "operator"})
    interacted_this_cycle: bool = Field(..., json_schema_extra={"audience": "operator"})


class ImmResponse(BaseModel):
    num_modes: int = Field(..., json_schema_extra={"audience": "operator"})
    mode_probabilities: List[float] = Field(..., json_schema_extra={"audience": "operator"})
    most_likely_index: int = Field(..., json_schema_extra={"audience": "operator"})
    most_likely_phase_tag: int = Field(..., json_schema_extra={"audience": "operator"})
    combined_state: NavStateOut = Field(..., json_schema_extra={"audience": "operator"})
    diagnostics: ImmDiagnosticsOut = Field(..., json_schema_extra={"audience": "operator"})


@router.post("/imm/update", response_model=ImmResponse)
def imm_update(req: ImmRequest) -> ImmResponse:
    """Run an Interacting-Multiple-Model update over the supplied samples."""
    if len(req.modes) == 0:
        raise HTTPException(status_code=400, detail="modes must not be empty")
    n = len(req.modes)

    # ---- Build the C++ IMM + seed every mode's Ekf15. ------------------
    cfg = J.nav.ImmConfig()
    cfg.gps_pos_sigma_default = req.gps_pos_sigma_default
    cfg.gps_vel_sigma_default = req.gps_vel_sigma_default
    imm = J.nav.Imm(cfg)

    P0 = J.nav.Ekf15.default_initial_covariance()
    for m in req.modes:
        s = J.nav.NavStateInternal()
        s.pos_ned = m.init_state.pos_ned.as_array()
        s.vel_ned = m.init_state.vel_ned.as_array()
        s.quat_body_to_ned = m.init_state.quat_body_to_ned.as_array()
        imm.add_mode(m.name, m.phase_tag, s, P0)

    # ---- Optional Markov transition matrix Π. --------------------------
    if req.transition_matrix is not None:
        Pi_arr = np.asarray(req.transition_matrix, dtype=np.float64)
        if Pi_arr.shape != (n, n):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"transition_matrix must be {n}×{n}, got "
                    f"{Pi_arr.shape}"
                ),
            )
        imm.set_transition_matrix(Pi_arr)

    # ---- Optional initial probability overrides. -----------------------
    overrides_any = any(m.initial_probability is not None for m in req.modes)
    if overrides_any:
        for i, m in enumerate(req.modes):
            if m.initial_probability is not None:
                imm.set_mode_probability(i, float(m.initial_probability))
        if req.normalize_initial:
            imm.normalize_probabilities()

    # ---- Replay the measurement stream. --------------------------------
    for sample in req.samples:
        imm.interact()
        imu = J.nav.ImuSample()
        imu.dt = sample.dt
        imu.gyro_rad_s = sample.imu_gyro_body.as_array()
        imu.accel_m_s2 = sample.imu_accel_body.as_array()
        imm.predict(imu)

        if sample.gps is not None:
            gps = J.nav.GpsMeas()
            gps.pos_ned = sample.gps.pos_ned.as_array()
            if sample.gps.vel_ned is not None:
                gps.vel_ned = sample.gps.vel_ned.as_array()
                gps.has_velocity = True
            else:
                gps.has_velocity = False
            gps.pos_sigma_m = sample.gps.pos_sigma_m
            gps.vel_sigma_m_s = sample.gps.vel_sigma_m_s
            imm.update_gps(gps)

        if sample.baro_altitude_m is not None:
            baro = J.nav.BaroMeas()
            baro.altitude_m = float(sample.baro_altitude_m)
            baro.sigma_m = float(sample.baro_sigma_m)
            imm.update_baro(baro)

    # ---- Extract posterior. --------------------------------------------
    probs = imm.mode_probabilities()
    combined = imm.combined_state()
    diag = imm.diagnostics()

    return ImmResponse(
        num_modes=imm.num_modes(),
        mode_probabilities=list(probs),
        most_likely_index=imm.most_likely_index(),
        most_likely_phase_tag=imm.most_likely_phase_tag(),
        combined_state=NavStateOut(
            pos_ned=NavVec3.from_array(combined.pos_ned),
            vel_ned=NavVec3.from_array(combined.vel_ned),
            quat_body_to_ned=NavQuat.from_array(combined.quat_body_to_ned),
        ),
        diagnostics=ImmDiagnosticsOut(
            num_modes=diag.num_modes,
            most_likely_index=diag.most_likely_index,
            most_likely_prob=diag.most_likely_prob,
            last_total_likelihood=diag.last_total_likelihood,
            interacted_this_cycle=diag.interacted_this_cycle,
        ),
    )


# ---------------------------------------------------------------------------
# J-12.5 — EstimatorChain (EKF + MHE + IMM with per-step arbitration)
# ---------------------------------------------------------------------------
#
# This endpoint runs all three estimators on the supplied sample stream and
# arbitrates per step via a configurable :class:`ChainPolicy`. Returns the
# per-step active-estimator track + final state + run-level diagnostics
# (timing, switch count, WCET overruns).


class ChainSampleIn(BaseModel):
    """One time-step worth of measurements + flight context."""

    imu_accel_body: NavVec3 = Field(default_factory=NavVec3, json_schema_extra={"audience": "operator"})
    imu_gyro_body: NavVec3 = Field(default_factory=NavVec3, json_schema_extra={"audience": "operator"})
    # J-R7.36.8 — Rule #32 sim-integration-dt envelope.
    dt: float = Field(ge=1e-6, le=0.1, json_schema_extra={"audience": "operator"})
    gps: Optional[ImmGpsMeas] = Field(None, json_schema_extra={"audience": "operator"})
    baro_altitude_m: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})
    baro_sigma_m: float = Field(1.0, json_schema_extra={"audience": "operator"})
    phase_tag: int = Field(0, json_schema_extra={"audience": "operator"})
    wcet_budget_us: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})


class ChainPolicySpec(BaseModel):
    """Which arbitration policy the chain should run.

    ``phase_priority`` (default) maps phase_tag → preferred estimator with a
    WCET fallback. ``wcet_only`` ignores phase and just picks the cheapest
    estimator that fits the budget. Future policies plug in here without
    changing the request schema.
    """

    kind: str = Field(default="phase_priority", json_schema_extra={"audience": "operator"})


class ChainRequest(BaseModel):
    """Body for ``POST /api/nav/chain/update``."""

    # Same prior + IMM-mode shape as MHE / IMM endpoints — caller can hand
    # us the same payload they would send to those.
    prior: Optional[NavPrior] = Field(None, json_schema_extra={"audience": "operator"})
    modes: List[ImmModeInit] = Field(default_factory=list, json_schema_extra={"audience": "operator"})
    transition_matrix: Optional[List[List[float]]] = Field(None, json_schema_extra={"audience": "operator"})
    samples: List[ChainSampleIn] = Field(..., json_schema_extra={"audience": "operator"})
    policy: ChainPolicySpec = Field(default_factory=ChainPolicySpec, json_schema_extra={"audience": "operator"})


class StepResultOut(BaseModel):
    active: str = Field(..., json_schema_extra={"audience": "operator"})
    pos_ned: NavVec3 = Field(..., json_schema_extra={"audience": "operator"})
    vel_ned: NavVec3 = Field(..., json_schema_extra={"audience": "operator"})
    quat_body_to_ned: NavQuat = Field(..., json_schema_extra={"audience": "operator"})
    ekf_us: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})
    mhe_us: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})
    imm_us: Optional[float] = Field(None, json_schema_extra={"audience": "operator"})
    switched: bool = Field(False, json_schema_extra={"audience": "operator"})
    wcet_overrun: bool = Field(False, json_schema_extra={"audience": "operator"})


class ChainDiagnosticsOut(BaseModel):
    steps: int = Field(..., json_schema_extra={"audience": "operator"})
    switches: int = Field(..., json_schema_extra={"audience": "operator"})
    wcet_overruns: int = Field(..., json_schema_extra={"audience": "operator"})
    ekf_active_steps: int = Field(..., json_schema_extra={"audience": "operator"})
    mhe_active_steps: int = Field(..., json_schema_extra={"audience": "operator"})
    imm_active_steps: int = Field(..., json_schema_extra={"audience": "operator"})
    ekf_mean_us: float = Field(..., json_schema_extra={"audience": "operator"})
    mhe_mean_us: float = Field(..., json_schema_extra={"audience": "operator"})
    imm_mean_us: float = Field(..., json_schema_extra={"audience": "operator"})
    policy: str = Field(..., json_schema_extra={"audience": "operator"})


class ChainResponse(BaseModel):
    final_state: NavStateOut = Field(..., json_schema_extra={"audience": "operator"})
    active_estimator_final: str = Field(..., json_schema_extra={"audience": "operator"})
    per_step: List[StepResultOut] = Field(..., json_schema_extra={"audience": "operator"})
    diagnostics: ChainDiagnosticsOut = Field(..., json_schema_extra={"audience": "operator"})


def _build_policy(spec: ChainPolicySpec):
    if spec.kind == "phase_priority":
        return PhasePriorityPolicy()
    if spec.kind == "wcet_only":
        return WcetOnlyPolicy()
    raise HTTPException(
        status_code=400,
        detail=f"Unknown chain policy '{spec.kind}'; supported: "
               f"phase_priority, wcet_only",
    )


@router.post("/chain/update", response_model=ChainResponse)
def chain_update(req: ChainRequest) -> ChainResponse:
    """Run the EstimatorChain over an IMU/GPS sample stream.

    The chain ticks EKF + MHE + (if modes supplied) IMM on every sample,
    times each, and selects an "active" estimator per step via the
    configured policy. The response carries the active-estimator track,
    per-estimator timings, and a roll-up summary (switches, WCET overruns,
    mean μs per estimator) for the audit log.
    """
    if not req.samples:
        raise HTTPException(status_code=400, detail="samples must not be empty")

    chain = EstimatorChain(policy=_build_policy(req.policy))

    # Optional prior — seeds the EKF and (via set_prior_source) the MHE.
    if req.prior is not None:
        chain.set_prior(
            pos_ned=req.prior.pos_ned.as_array(),
            vel_ned=req.prior.vel_ned.as_array(),
            quat_body_to_ned=req.prior.quat_body_to_ned.as_array(),
        )

    # IMM modes (optional — caller can run a chain with just EKF + MHE).
    if req.modes:
        n = len(req.modes)
        Pi: Optional[np.ndarray] = Field(None, json_schema_extra={"audience": "operator"})
        if req.transition_matrix is not None:
            Pi = np.asarray(req.transition_matrix, dtype=np.float64)
            if Pi.shape != (n, n):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"transition_matrix must be {n}×{n}, got {Pi.shape}"
                    ),
                )
        chain.configure_imm(
            modes=[
                ImmModeSpec(
                    name=m.name,
                    phase_tag=m.phase_tag,
                    pos_ned=m.init_state.pos_ned.as_array(),
                    vel_ned=m.init_state.vel_ned.as_array(),
                    quat_body_to_ned=m.init_state.quat_body_to_ned.as_array(),
                )
                for m in req.modes
            ],
            transition_matrix=Pi,
        )

    # Replay the stream.
    for s in req.samples:
        sample = ChainSample(
            imu_accel_body=s.imu_accel_body.as_array(),
            imu_gyro_body=s.imu_gyro_body.as_array(),
            dt=s.dt,
            gps_pos_ned=s.gps.pos_ned.as_array() if s.gps else None,
            gps_vel_ned=s.gps.vel_ned.as_array() if (s.gps and s.gps.vel_ned) else None,
            gps_pos_sigma_m=s.gps.pos_sigma_m if s.gps else 2.0,
            gps_vel_sigma_m_s=s.gps.vel_sigma_m_s if s.gps else 0.5,
            baro_altitude_m=s.baro_altitude_m,
            baro_sigma_m=s.baro_sigma_m,
            phase_tag=s.phase_tag,
            wcet_budget_us=s.wcet_budget_us,
        )
        chain.step(sample)

    diag = chain.diagnostics()
    last = chain.step_results[-1]

    return ChainResponse(
        final_state=NavStateOut(
            pos_ned=NavVec3.from_array(last.state.pos_ned),
            vel_ned=NavVec3.from_array(last.state.vel_ned),
            quat_body_to_ned=NavQuat.from_array(last.state.quat_body_to_ned),
        ),
        active_estimator_final=last.active,
        per_step=[
            StepResultOut(
                active=r.active,
                pos_ned=NavVec3.from_array(r.state.pos_ned),
                vel_ned=NavVec3.from_array(r.state.vel_ned),
                quat_body_to_ned=NavQuat.from_array(r.state.quat_body_to_ned),
                ekf_us=r.ekf_us,
                mhe_us=r.mhe_us,
                imm_us=r.imm_us,
                switched=r.switched,
                wcet_overrun=r.wcet_overrun,
            )
            for r in chain.step_results
        ],
        diagnostics=ChainDiagnosticsOut(
            steps=diag.steps,
            switches=diag.switches,
            wcet_overruns=diag.wcet_overruns,
            ekf_active_steps=diag.ekf_active_steps,
            mhe_active_steps=diag.mhe_active_steps,
            imm_active_steps=diag.imm_active_steps,
            ekf_mean_us=diag.ekf_mean_us,
            mhe_mean_us=diag.mhe_mean_us,
            imm_mean_us=diag.imm_mean_us,
            policy=diag.policy,
        ),
    )