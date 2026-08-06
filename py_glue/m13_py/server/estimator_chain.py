"""Phase 12 J-12.5 — EstimatorChain arbitrator (Python Track A).

Composes the three estimators implemented in Phases 12.1–12.4
(:class:`Ekf15`, :class:`Mhe`, :class:`Imm`) and arbitrates between
them per-step based on a configurable :class:`ChainPolicy`. The chain
records:

  * Per-step active-estimator selection.
  * Per-estimator wall-clock timings (used by the WCET-fallback
    policy).
  * Switch counts and overrun counts (audit-trail for Phase 13).

Why a Python-first port?
------------------------

The C++ engine already exposes the three building blocks via
``m13_py.nav.{Ekf15, Mhe, Imm}``. The arbitration layer is **policy
logic**, not heavy maths — porting it to Python first lets the wizard
and tests exercise the chain immediately, while keeping a clean C++
parity contract for Track B (J-12.5 (b)).

@req SR-NAV-006  Arbitrator drops MHE → ESKF on WCET overrun.
@req SR-NAV-007  Chain reports per-step active estimator + diagnostics.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, List, Literal, Optional, Sequence

import numpy as np

import m13_py as J


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


EstimatorKind = Literal["ekf", "mhe", "imm"]
"""Which of the three estimators is currently active."""


@dataclass
class ChainSample:
    """One time-step of measurements + flight context.

    The chain is told the **current flight phase tag** by the caller —
    we don't infer it. Phase tags conventionally follow
    ``dynamics::FlightPhase`` (1=BOOST, 2=BOOST_STG2, 3=COAST/GLIDE,
    4=TERMINAL, 0=PRELAUNCH/POST), but the policy treats them as
    opaque keys.
    """

    imu_accel_body: np.ndarray  # (3,) m/s²
    imu_gyro_body: np.ndarray   # (3,) rad/s
    dt: float                   # seconds

    gps_pos_ned: Optional[np.ndarray] = None      # (3,) m, optional
    gps_vel_ned: Optional[np.ndarray] = None      # (3,) m/s, optional
    gps_pos_sigma_m: float = 2.0
    gps_vel_sigma_m_s: float = 0.5

    baro_altitude_m: Optional[float] = None       # optional
    baro_sigma_m: float = 1.0

    phase_tag: int = 0
    """Flight-phase enum. 0 = unspecified."""

    wcet_budget_us: Optional[float] = None
    """Per-step WCET budget in microseconds. ``None`` disables the
    WCET-overrun branch of the policy (purely phase-based selection)."""


@dataclass
class ChainState:
    """Posterior produced by one or more estimators on a step."""

    pos_ned: np.ndarray         # (3,)
    vel_ned: np.ndarray         # (3,)
    quat_body_to_ned: np.ndarray  # (4,) scalar-first


@dataclass
class StepResult:
    """Per-step output of the chain (one entry per :meth:`EstimatorChain.step`)."""

    active: EstimatorKind
    state: ChainState

    # Per-estimator wall-clock timings in microseconds. Only the
    # estimators that actually ran are populated; others are ``None``.
    ekf_us: Optional[float] = None
    mhe_us: Optional[float] = None
    imm_us: Optional[float] = None

    # ``True`` iff the chain switched estimator on this step.
    switched: bool = False

    # ``True`` iff the WCET budget was exceeded by the *preferred*
    # estimator on this step (and the policy fell back to a cheaper
    # one).
    wcet_overrun: bool = False


# ---------------------------------------------------------------------------
# Policies
# ---------------------------------------------------------------------------


class ChainPolicy:
    """Decision interface — pick an estimator per step.

    Sub-classes override :meth:`select` to express their decision
    rule. Two built-ins ship with the chain; user code can supply its
    own (the engine bridge will need a deterministic, branch-free C++
    version of whatever policy lands in production).
    """

    name: str = "base"

    def select(
        self,
        sample: ChainSample,
        timings_us: dict[EstimatorKind, float],
    ) -> EstimatorKind:
        raise NotImplementedError


class PhasePriorityPolicy(ChainPolicy):
    """Phase-driven preference with WCET fallback.

    Default mapping:

      * BOOST (phase_tag in {1, 2})  → ``mhe``
      * COAST/GLIDE (phase_tag == 3) → ``imm``
      * TERMINAL  (phase_tag == 4)   → ``imm``
      * everything else              → ``ekf``

    If a WCET budget is set on the sample and the preferred
    estimator's last-step timing exceeded it, the policy drops to the
    next priority (mhe → imm → ekf for boost; imm → mhe → ekf for
    coast/terminal).

    @req SR-NAV-006 (WCET-overrun fallback).
    """

    name = "phase_priority"

    BOOST_PRIORITY: tuple[EstimatorKind, ...] = ("mhe", "imm", "ekf")
    COAST_PRIORITY: tuple[EstimatorKind, ...] = ("imm", "mhe", "ekf")
    DEFAULT_PRIORITY: tuple[EstimatorKind, ...] = ("ekf", "imm", "mhe")

    def _priority_for(self, phase: int) -> tuple[EstimatorKind, ...]:
        if phase in (1, 2):
            return self.BOOST_PRIORITY
        if phase in (3, 4):
            return self.COAST_PRIORITY
        return self.DEFAULT_PRIORITY

    def select(
        self,
        sample: ChainSample,
        timings_us: dict[EstimatorKind, float],
    ) -> EstimatorKind:
        prio = self._priority_for(sample.phase_tag)
        budget = sample.wcet_budget_us

        # If no budget is set, just pick the top priority.
        if budget is None:
            return prio[0]

        # Otherwise walk the priority list and return the first
        # estimator that fits the budget on this step.
        for kind in prio:
            t = timings_us.get(kind)
            if t is None or t <= budget:
                return kind
        # Everyone overran — fall back to the cheapest (last in priority list).
        return prio[-1]


class WcetOnlyPolicy(ChainPolicy):
    """Always prefers the cheapest estimator that fits a WCET budget.

    Useful for tests + worst-case-stress scenarios. Without a budget
    on the sample, defaults to EKF.
    """

    name = "wcet_only"

    PRIORITY: tuple[EstimatorKind, ...] = ("ekf", "imm", "mhe")

    def select(
        self,
        sample: ChainSample,
        timings_us: dict[EstimatorKind, float],
    ) -> EstimatorKind:
        if sample.wcet_budget_us is None:
            return "ekf"
        for kind in self.PRIORITY:
            t = timings_us.get(kind)
            if t is None or t <= sample.wcet_budget_us:
                return kind
        return "ekf"


# ---------------------------------------------------------------------------
# Chain
# ---------------------------------------------------------------------------


@dataclass
class ChainDiagnostics:
    """Run-level summary recorded after :meth:`EstimatorChain.run`."""

    steps: int = 0
    switches: int = 0
    wcet_overruns: int = 0

    # Number of steps each estimator was the active one.
    ekf_active_steps: int = 0
    mhe_active_steps: int = 0
    imm_active_steps: int = 0

    # Mean wall-clock per estimator (μs). Only steps where the
    # estimator actually ran contribute.
    ekf_mean_us: float = 0.0
    mhe_mean_us: float = 0.0
    imm_mean_us: float = 0.0

    policy: str = ""

    def update_active(self, kind: EstimatorKind) -> None:
        if kind == "ekf":
            self.ekf_active_steps += 1
        elif kind == "mhe":
            self.mhe_active_steps += 1
        else:
            self.imm_active_steps += 1


class EstimatorChain:
    """Composite navigator running EKF + MHE + IMM in parallel.

    Each :meth:`step` ticks all three estimators, times them, and
    delegates the selection of "active" to a :class:`ChainPolicy`.
    The active estimator's posterior is what the chain reports as the
    nominal navigation state for downstream consumers.

    Lifecycle::

        chain = EstimatorChain(policy=PhasePriorityPolicy())
        chain.configure_imm(modes=[...], transition_matrix=...)
        chain.set_prior(pos, vel, quat)         # seeds EKF + MHE prior
        for sample in stream:
            result = chain.step(sample)
        diag = chain.diagnostics()
    """

    def __init__(
        self,
        *,
        policy: Optional[ChainPolicy] = None,
        mhe_cfg: Optional[object] = None,
        imm_cfg: Optional[object] = None,
        ekf_cfg: Optional[object] = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.policy: ChainPolicy = policy or PhasePriorityPolicy()
        self._clock = clock

        # Build the three estimators. Each has its own config; defaults
        # mirror the existing nav.py endpoint defaults so a chain run
        # without explicit knobs reproduces the IMM/MHE smoke results.
        self.ekf = J.nav.Ekf15(ekf_cfg) if ekf_cfg is not None else J.nav.Ekf15()
        self.mhe = J.nav.Mhe(mhe_cfg) if mhe_cfg is not None else J.nav.Mhe()
        self.imm = J.nav.Imm(imm_cfg) if imm_cfg is not None else J.nav.Imm()

        # Last-step timings (input to the policy on the *next* step).
        self._last_timings_us: dict[EstimatorKind, float] = {}
        self._last_active: Optional[EstimatorKind] = None

        # Run-level accumulators.
        self._step_results: List[StepResult] = []
        self._timing_sums: dict[EstimatorKind, float] = {"ekf": 0.0, "mhe": 0.0, "imm": 0.0}
        self._timing_counts: dict[EstimatorKind, int] = {"ekf": 0, "mhe": 0, "imm": 0}
        self._wcet_overruns = 0

        # MHE needs a prior source — bind to our EKF by default so the
        # smoothing horizon has something to anchor against.
        self.mhe.set_prior_source(self.ekf)

    # -- Setup -----------------------------------------------------------

    def set_prior(
        self,
        pos_ned: np.ndarray,
        vel_ned: np.ndarray,
        quat_body_to_ned: np.ndarray,
    ) -> None:
        """Seed the EKF (and via it, the MHE prior source)."""
        s = J.nav.NavStateInternal()
        s.pos_ned = np.asarray(pos_ned, dtype=np.float64)
        s.vel_ned = np.asarray(vel_ned, dtype=np.float64)
        s.quat_body_to_ned = np.asarray(quat_body_to_ned, dtype=np.float64)
        P0 = J.nav.Ekf15.default_initial_covariance()
        self.ekf.initialize(s, P0)

    def configure_imm(
        self,
        modes: Sequence["ImmModeSpec"],
        transition_matrix: Optional[np.ndarray] = None,
    ) -> None:
        """Add IMM modes + (optionally) a Markov transition matrix.

        Modes are added in order — the IMM resets to a uniform prior
        after the last call. If a transition matrix is supplied it
        must be ``len(modes) × len(modes)``.
        """
        P0 = J.nav.Ekf15.default_initial_covariance()
        for spec in modes:
            s = J.nav.NavStateInternal()
            s.pos_ned = np.asarray(spec.pos_ned, dtype=np.float64)
            s.vel_ned = np.asarray(spec.vel_ned, dtype=np.float64)
            s.quat_body_to_ned = np.asarray(spec.quat_body_to_ned, dtype=np.float64)
            self.imm.add_mode(spec.name, spec.phase_tag, s, P0)

        if transition_matrix is not None:
            Pi = np.asarray(transition_matrix, dtype=np.float64)
            if Pi.shape != (len(modes), len(modes)):
                raise ValueError(
                    f"transition_matrix must be {len(modes)}×{len(modes)}, "
                    f"got {Pi.shape}"
                )
            self.imm.set_transition_matrix(Pi)

    # -- Hot path --------------------------------------------------------

    def step(self, sample: ChainSample) -> StepResult:
        """Advance all three estimators by one sample + arbitrate."""
        timings: dict[EstimatorKind, float] = {}

        # ---- 1. EKF: predict + (optional) GPS/baro update ---------------
        ekf_t0 = self._clock()
        imu = self._make_imu(sample)
        self.ekf.predict(imu)
        if sample.gps_pos_ned is not None:
            self.ekf.update_gps(self._make_gps(sample))
        if sample.baro_altitude_m is not None:
            self.ekf.update_baro(self._make_baro(sample))
        timings["ekf"] = (self._clock() - ekf_t0) * 1e6

        # ---- 2. MHE: append + smooth -----------------------------------
        mhe_t0 = self._clock()
        gps_obj = self._make_gps(sample) if sample.gps_pos_ned is not None else None
        self.mhe.add_measurement(imu, sample.dt, gps_obj)
        mhe_state = self.mhe.estimate()
        timings["mhe"] = (self._clock() - mhe_t0) * 1e6

        # ---- 3. IMM: interact + predict + update -----------------------
        imm_t0 = self._clock()
        imm_active = self.imm.num_modes() > 0
        if imm_active:
            self.imm.interact()
            self.imm.predict(imu)
            if sample.gps_pos_ned is not None:
                self.imm.update_gps(self._make_gps(sample))
            if sample.baro_altitude_m is not None:
                self.imm.update_baro(self._make_baro(sample))
        timings["imm"] = (self._clock() - imm_t0) * 1e6 if imm_active else float("inf")

        # ---- 4. Policy decision based on *previous* step's timings ----
        # Using last-step timings here mirrors the real-time arbitrator:
        # we cannot know step k's wall-clock until after we run, but the
        # policy must commit before. For the very first step we feed an
        # empty timing map (policy falls through to its phase preference).
        active = self.policy.select(sample, self._last_timings_us)

        # If the chosen estimator is IMM but no modes are configured,
        # the chain falls through to EKF (defensive).
        if active == "imm" and not imm_active:
            active = "ekf"

        # Bookkeeping --------------------------------------------------
        switched = self._last_active is not None and active != self._last_active
        wcet_overrun = self._is_wcet_overrun(sample, timings, active)
        if wcet_overrun:
            self._wcet_overruns += 1

        # Latch state from the chosen estimator.
        if active == "mhe":
            chain_state = ChainState(
                pos_ned=np.asarray(mhe_state.pos_ned, dtype=np.float64),
                vel_ned=np.asarray(mhe_state.vel_ned, dtype=np.float64),
                quat_body_to_ned=np.asarray(mhe_state.quat_body_to_ned, dtype=np.float64),
            )
        elif active == "imm":
            combined = self.imm.combined_state()
            chain_state = ChainState(
                pos_ned=np.asarray(combined.pos_ned, dtype=np.float64),
                vel_ned=np.asarray(combined.vel_ned, dtype=np.float64),
                quat_body_to_ned=np.asarray(combined.quat_body_to_ned, dtype=np.float64),
            )
        else:  # "ekf"
            ekf_state = self.ekf.state()
            chain_state = ChainState(
                pos_ned=np.asarray(ekf_state.pos_ned, dtype=np.float64),
                vel_ned=np.asarray(ekf_state.vel_ned, dtype=np.float64),
                quat_body_to_ned=np.asarray(ekf_state.quat_body_to_ned, dtype=np.float64),
            )

        result = StepResult(
            active=active,
            state=chain_state,
            ekf_us=timings.get("ekf"),
            mhe_us=timings.get("mhe"),
            imm_us=timings["imm"] if imm_active else None,
            switched=switched,
            wcet_overrun=wcet_overrun,
        )
        self._step_results.append(result)

        # Roll forward bookkeeping for the *next* step's policy decision.
        self._last_timings_us = {k: v for k, v in timings.items() if v != float("inf")}
        self._last_active = active
        for kind in ("ekf", "mhe", "imm"):
            t = timings.get(kind)
            if t is not None and t != float("inf"):
                self._timing_sums[kind] += t
                self._timing_counts[kind] += 1

        return result

    # -- Output ----------------------------------------------------------

    def diagnostics(self) -> ChainDiagnostics:
        """Roll up the per-step results into a single summary."""
        d = ChainDiagnostics()
        d.steps = len(self._step_results)
        d.policy = self.policy.name
        d.wcet_overruns = self._wcet_overruns
        d.switches = sum(1 for r in self._step_results if r.switched)
        for r in self._step_results:
            d.update_active(r.active)
        for kind in ("ekf", "mhe", "imm"):
            n = self._timing_counts[kind]
            mean = self._timing_sums[kind] / n if n > 0 else 0.0
            setattr(d, f"{kind}_mean_us", mean)
        return d

    @property
    def step_results(self) -> List[StepResult]:
        return list(self._step_results)

    # -- Helpers ---------------------------------------------------------

    def _make_imu(self, sample: ChainSample) -> "J.nav.ImuSample":
        imu = J.nav.ImuSample()
        imu.dt = sample.dt
        imu.gyro_rad_s = np.asarray(sample.imu_gyro_body, dtype=np.float64)
        imu.accel_m_s2 = np.asarray(sample.imu_accel_body, dtype=np.float64)
        return imu

    def _make_gps(self, sample: ChainSample) -> "J.nav.GpsMeas":
        gps = J.nav.GpsMeas()
        gps.pos_ned = np.asarray(sample.gps_pos_ned, dtype=np.float64)
        if sample.gps_vel_ned is not None:
            gps.vel_ned = np.asarray(sample.gps_vel_ned, dtype=np.float64)
            gps.has_velocity = True
        else:
            gps.has_velocity = False
        gps.pos_sigma_m = sample.gps_pos_sigma_m
        gps.vel_sigma_m_s = sample.gps_vel_sigma_m_s
        return gps

    def _make_baro(self, sample: ChainSample) -> "J.nav.BaroMeas":
        baro = J.nav.BaroMeas()
        baro.altitude_m = float(sample.baro_altitude_m or 0.0)
        baro.sigma_m = float(sample.baro_sigma_m)
        return baro

    @staticmethod
    def _is_wcet_overrun(
        sample: ChainSample,
        timings: dict[EstimatorKind, float],
        active: EstimatorKind,
    ) -> bool:
        if sample.wcet_budget_us is None:
            return False
        t = timings.get(active)
        return t is not None and t > sample.wcet_budget_us


# ---------------------------------------------------------------------------
# IMM mode spec — used by the configure_imm() helper
# ---------------------------------------------------------------------------


@dataclass
class ImmModeSpec:
    name: str
    phase_tag: int
    pos_ned: np.ndarray = field(default_factory=lambda: np.zeros(3))
    vel_ned: np.ndarray = field(default_factory=lambda: np.zeros(3))
    quat_body_to_ned: np.ndarray = field(
        default_factory=lambda: np.array([1.0, 0.0, 0.0, 0.0])
    )


__all__ = [
    "ChainDiagnostics",
    "ChainPolicy",
    "ChainSample",
    "ChainState",
    "EstimatorChain",
    "EstimatorKind",
    "ImmModeSpec",
    "PhasePriorityPolicy",
    "StepResult",
    "WcetOnlyPolicy",
]
