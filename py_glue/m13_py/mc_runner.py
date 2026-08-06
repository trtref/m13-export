"""
JIHAD — Monte Carlo Dispersion Runner (B0.6)

Seed-controlled, multiprocessing native MC campaign runner.  Its standalone
path physically disperses wind, axial drag and launch angles. Dimensions that
need richer override/sensor surfaces are rejected when non-zero instead of
being ignored. Fleet authority uses the canonical ``POST /api/runs`` adapter.

Usage (CLI):
    PYTHONPATH=py_glue python3 -m m13_py.mc_runner --preset single_stage_tactical --runs 1000 --seed 42

Usage (from server endpoint):
    from m13_py.mc_runner import run_mc_campaign, MCConfig
    report = run_mc_campaign(MCConfig(preset="single_stage_tactical", n_runs=1000, seed=42))

Outputs:
    MCReport with CEP, success_rate, max-altitude/Q/g percentiles, per-run summaries.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

@dataclass
class DispersionConfig:
    """Per-parameter dispersion specification."""
    wind_sigma_mps: float = 5.0          # 3-axis Gaussian σ (m/s)
    aero_coeff_pct: float = 15.0         # uniform ± % on Cd/CL/Cm
    # These dimensions require authored override/sensor surfaces.  Zero is the
    # honest default; a caller must opt in only when its execution adapter can
    # prove the field reached physics (Rule #16/#36).
    mass_sigma_pct: float = 0.0          # Gaussian σ %
    thrust_sigma_pct: float = 0.0        # Gaussian σ %
    cg_offset_cm: float = 0.0            # uniform ± cm (3-axis)
    gps_dropout_max_s: float = 0.0       # uniform 0–max s
    imu_bias_sigma_dps: float = 0.0      # gyro bias drift σ (°/s)
    launch_pitch_sigma_deg: float = 0.5  # Gaussian σ
    launch_heading_sigma_deg: float = 0.5


@dataclass
class MCConfig:
    """Campaign configuration."""
    preset: str = "single_stage_tactical"
    n_runs: int = 1000
    seed: int = 42
    duration: float = 30.0
    dt: float = 0.01
    workers: int = 4
    launch_pitch_deg: float = 45.0
    # Effective ground-site MSL or carrier-release AGL altitude for this
    # deterministic Fleet cell. The kind disambiguates the datum.
    launch_altitude_m: float | None = None
    launch_altitude_kind: str | None = None
    launch_ground_reference_altitude_msl_m: float | None = None
    launch_latitude_deg: float | None = None
    launch_longitude_deg: float | None = None
    atmosphere_profile_id: str | None = None
    dispersions: DispersionConfig = field(default_factory=DispersionConfig)


# ---------------------------------------------------------------------------
# Per-run result
# ---------------------------------------------------------------------------

@dataclass
class RunResult:
    """Summary of a single MC run."""
    run_id: int
    seed: int
    max_altitude_m: float
    max_speed_mps: float
    max_q_pa: float
    max_g: float
    impact_range_m: float
    impact_cross_m: float
    flight_time_s: float
    success: bool
    failure_reason: str = ""
    # Authority/provenance stamp.  ``synthetic`` is deliberately never
    # accepted by the Fleet gate; ``canonical_run_pipeline`` is populated by
    # the server dispatcher that reuses POST /api/runs.
    execution_source: str = "standalone_cpp_simulator"
    request_hash_sha256: str = ""
    # The canonical run service may resolve closest approach before the last
    # stored history sample.  When present the Fleet harness uses this value
    # instead of recomputing miss from a downsampled endpoint.
    resolved_miss_m: float | None = None
    # Effective horizontal target range used by the canonical Fleet dispatcher.
    # Standalone runs leave it unset; authoritative multi-range cells persist it
    # separately in CellResult so the target geometry is auditable.
    target_range_m: float | None = None
    # Effective ground-site MSL or carrier-release AGL altitude consumed by
    # the canonical run. Authoritative Fleet cells require this provenance.
    launch_altitude_m: float | None = None
    launch_altitude_kind: str | None = None
    launch_ground_reference_altitude_msl_m: float | None = None
    launch_latitude_deg: float | None = None
    launch_longitude_deg: float | None = None
    atmosphere_profile_id: str | None = None


# ---------------------------------------------------------------------------
# Campaign report
# ---------------------------------------------------------------------------

@dataclass
class MCReport:
    """Aggregated campaign results."""
    n_runs: int
    n_success: int
    success_rate: float
    cep_50_m: float
    cep_90_m: float
    cep_99_m: float
    max_altitude_p99_m: float
    max_q_p99_pa: float
    max_g_p99: float
    failure_rate_by_cause: dict[str, float] = field(default_factory=dict)
    wall_time_s: float = 0.0
    runs: list[RunResult] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Single-run worker
# ---------------------------------------------------------------------------

def _run_single(run_id: int, seed: int, cfg: MCConfig) -> RunResult:
    """Execute a single dispersed simulation run."""
    # Late import so the C++ module is loaded per-process (fork-safe).  There
    # is intentionally no synthetic fallback: unavailable native physics is an
    # infrastructure failure, not a successful Monte-Carlo sample (Rule #13).
    try:
        from m13_py.server.presets import build_simulator
    except ImportError as exc:
        raise RuntimeError(
            "native Monte-Carlo runtime unavailable; synthetic fallback is forbidden"
        ) from exc

    rng = np.random.default_rng(seed)
    disp = cfg.dispersions

    unsupported = {
        "mass_sigma_pct": disp.mass_sigma_pct,
        "thrust_sigma_pct": disp.thrust_sigma_pct,
        "cg_offset_cm": disp.cg_offset_cm,
        "gps_dropout_max_s": disp.gps_dropout_max_s,
        "imu_bias_sigma_dps": disp.imu_bias_sigma_dps,
    }
    requested_unsupported = sorted(
        name for name, value in unsupported.items() if float(value) > 0.0
    )
    if requested_unsupported:
        raise ValueError(
            "standalone MC requested dispersions without a physical consumer: "
            + ", ".join(requested_unsupported)
        )

    # Wind dispersion
    wind = rng.normal(0, disp.wind_sigma_mps, size=3)
    ca_factor = max(
        0.5,
        min(1.5, 1.0 + rng.normal(0.0, disp.aero_coeff_pct / 100.0)),
    )
    launch_pitch_deg = max(
        1.0,
        min(
            90.0,
            cfg.launch_pitch_deg + rng.normal(0.0, disp.launch_pitch_sigma_deg),
        ),
    )
    launch_heading_deg = (
        rng.normal(0.0, disp.launch_heading_sigma_deg) % 360.0
    )

    # Build simulator
    try:
        simulator = build_simulator(
            cfg.preset,
            dt=cfg.dt,
            duration=cfg.duration,
            wind_ned=np.asarray(wind, dtype=float),
            user_ca_multiplier=float(ca_factor),
        )
        import m13_py

        simulator.initialize(
            np.zeros(3, dtype=float),
            np.zeros(3, dtype=float),
            m13_py.math.euler_to_quaternion(
                0.0,
                math.radians(float(launch_pitch_deg)),
                math.radians(float(launch_heading_deg)),
            ),
            np.zeros(3, dtype=float),
        )

        # Simple open-loop run (no GNC feedback — uses passthrough control)
        def control_fn(snap):
            return [0.0, 0.0, 0.0, 0.0]  # neutral fins

        simulator.run(control_fn)
        # pybind exposes history as a read-only sequence property (the stale
        # runner called it like a function, causing every native trial to fail).
        history = list(simulator.history)

        if not history:
            return RunResult(
                run_id=run_id, seed=seed,
                max_altitude_m=0, max_speed_mps=0, max_q_pa=0, max_g=0,
                impact_range_m=0, impact_cross_m=0, flight_time_s=0,
                success=False, failure_reason="empty_history",
            )

        # Extract statistics. NOTE (F11 closure, 2026-07-13): the pre-fix
        # code read ``s.speed`` / ``last.time`` — attributes that do NOT
        # exist on the pybind ``sim.SimSnapshot`` (it exposes ``vel_ned`` /
        # ``t``) — so every C++ run raised AttributeError, was swallowed by
        # the broad except below, and reported success=False (Rule #13
        # fail-loud violation). It also computed ``max_g = max_speed/9.81``
        # — dimensional nonsense (m/s ÷ m/s² = seconds, not g).
        alts = [s.altitude for s in history]
        speeds = [float(np.linalg.norm(s.vel_ned)) for s in history]
        q_pas = [s.dynamic_pressure for s in history]

        # Load factor per sample: the accelerometer (non-gravitational
        # specific force) magnitude |F_aero_body + thrust·x̂| / (m·g0),
        # in g. ``forces_body`` carries the aero forces only (simulator.cpp
        # fills it from aero_state.forces); thrust acts along body +x.
        g0 = 9.80665
        load_factors_g = []
        for s in history:
            m = float(s.mass)
            if m <= 0.0:
                continue
            f = np.asarray(s.forces_body, dtype=float).reshape(3).copy()
            f[0] += float(s.thrust)
            load_factors_g.append(float(np.linalg.norm(f)) / (m * g0))

        last = history[-1]
        max_alt = max(alts) if alts else 0
        max_spd = max(speeds) if speeds else 0
        max_q = max(q_pas) if q_pas else 0
        max_g = max(load_factors_g) if load_factors_g else 0

        # Impact point (last NED position)
        impact_n = last.pos_ned[0]
        impact_e = last.pos_ned[1]

        return RunResult(
            run_id=run_id, seed=seed,
            max_altitude_m=max_alt,
            max_speed_mps=max_spd,
            max_q_pa=max_q,
            max_g=max_g,
            impact_range_m=impact_n,
            impact_cross_m=impact_e,
            flight_time_s=last.t,
            success=True,
        )
    except Exception as exc:
        # A per-trial physics/configuration failure remains a failed sample and
        # carries its concrete cause.  Only runtime unavailability above aborts
        # the campaign itself.
        return RunResult(
            run_id=run_id, seed=seed,
            max_altitude_m=0, max_speed_mps=0, max_q_pa=0, max_g=0,
            impact_range_m=0, impact_cross_m=0, flight_time_s=0,
            success=False, failure_reason=f"{type(exc).__name__}: {exc}",
        )


def _synthetic_run(run_id: int, seed: int, cfg: MCConfig) -> RunResult:
    """Explicit non-authoritative fixture generator.

    Kept for isolated numerical tests only.  Production execution never calls
    this function automatically and every result is stamped ``synthetic``.
    """
    rng = np.random.default_rng(seed)
    disp = cfg.dispersions

    # Nominal values for single_stage_tactical
    nom_alt = 8500.0
    nom_speed = 420.0
    nom_q = 45000.0
    nom_range = 12000.0

    alt = nom_alt * (1 + rng.normal(0, 0.05))
    speed = nom_speed * (1 + rng.normal(0, disp.thrust_sigma_pct / 100))
    q = nom_q * (1 + rng.normal(0, disp.aero_coeff_pct / 100))
    impact_n = nom_range * (1 + rng.normal(0, 0.02))
    impact_e = rng.normal(0, nom_range * 0.005)

    wind_effect = rng.normal(0, disp.wind_sigma_mps) * cfg.duration * 0.1
    impact_e += wind_effect

    # Synthetic peak load factor (g), dimensionally honest (F11 closure —
    # the pre-fix ``speed / 9.81`` was m/s ÷ m/s² = seconds, not g): a
    # nominal ~12 g tactical boost peak dispersed with the thrust sigma.
    nom_max_g = 12.0
    max_g = nom_max_g * (1 + rng.normal(0, disp.thrust_sigma_pct / 100))

    return RunResult(
        run_id=run_id,
        seed=seed,
        max_altitude_m=max(0, alt),
        max_speed_mps=max(0, speed),
        max_q_pa=max(0, q),
        max_g=max(0.0, max_g),
        impact_range_m=impact_n,
        impact_cross_m=impact_e,
        flight_time_s=cfg.duration * (0.9 + rng.uniform(0, 0.2)),
        success=True,
        execution_source="synthetic",
    )


# ---------------------------------------------------------------------------
# Campaign runner
# ---------------------------------------------------------------------------

def compute_cep(range_errors: np.ndarray, cross_errors: np.ndarray, percentile: float) -> float:
    """Compute Circular Error Probable at a given percentile."""
    radial = np.sqrt(range_errors**2 + cross_errors**2)
    return float(np.percentile(radial, percentile))


def run_mc_campaign(cfg: MCConfig) -> MCReport:
    """Run the full MC campaign and return aggregated report."""
    t0 = time.monotonic()

    # Generate per-run seeds deterministically
    master_rng = np.random.default_rng(cfg.seed)
    run_seeds = master_rng.integers(0, 2**31, size=cfg.n_runs).tolist()

    results: list[RunResult] = []

    if cfg.workers <= 1:
        for i in range(cfg.n_runs):
            results.append(_run_single(i, run_seeds[i], cfg))
    else:
        with ProcessPoolExecutor(max_workers=cfg.workers) as pool:
            futures = {
                pool.submit(_run_single, i, run_seeds[i], cfg): i
                for i in range(cfg.n_runs)
            }
            for fut in as_completed(futures):
                results.append(fut.result())

    # Sort by run_id for reproducibility
    results.sort(key=lambda r: r.run_id)

    # Aggregate
    successes = [r for r in results if r.success]
    n_success = len(successes)

    if successes:
        # Use mean impact as nominal target
        range_vals = np.array([r.impact_range_m for r in successes])
        cross_vals = np.array([r.impact_cross_m for r in successes])
        mean_range = np.mean(range_vals)
        mean_cross = np.mean(cross_vals)
        range_errors = range_vals - mean_range
        cross_errors = cross_vals - mean_cross

        cep_50 = compute_cep(range_errors, cross_errors, 50)
        cep_90 = compute_cep(range_errors, cross_errors, 90)
        cep_99 = compute_cep(range_errors, cross_errors, 99)

        alt_p99 = float(np.percentile([r.max_altitude_m for r in successes], 99))
        q_p99 = float(np.percentile([r.max_q_pa for r in successes], 99))
        g_p99 = float(np.percentile([r.max_g for r in successes], 99))
    else:
        cep_50 = cep_90 = cep_99 = 0.0
        alt_p99 = q_p99 = g_p99 = 0.0

    # Execution failure causes
    failure_causes: dict[str, int] = {}
    for r in results:
        if not r.success and r.failure_reason:
            cause = r.failure_reason.split(":")[0].strip()
            failure_causes[cause] = failure_causes.get(cause, 0) + 1
    failure_rate = {k: v / cfg.n_runs for k, v in failure_causes.items()}

    wall = time.monotonic() - t0

    return MCReport(
        n_runs=cfg.n_runs,
        n_success=n_success,
        success_rate=n_success / cfg.n_runs if cfg.n_runs else 0,
        cep_50_m=cep_50,
        cep_90_m=cep_90,
        cep_99_m=cep_99,
        max_altitude_p99_m=alt_p99,
        max_q_p99_pa=q_p99,
        max_g_p99=g_p99,
        failure_rate_by_cause=failure_rate,
        wall_time_s=wall,
        runs=results,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="JIHAD Monte Carlo Runner")
    parser.add_argument("--preset", default="single_stage_tactical")
    parser.add_argument("--runs", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--json", metavar="FILE", help="Write JSON report")
    args = parser.parse_args()

    cfg = MCConfig(
        preset=args.preset,
        n_runs=args.runs,
        seed=args.seed,
        duration=args.duration,
        workers=args.workers,
    )

    print(f"[mc_runner] Starting {cfg.n_runs} runs (seed={cfg.seed}, workers={cfg.workers})")
    report = run_mc_campaign(cfg)

    print(f"\n{'='*60}")
    print(f"JIHAD Monte Carlo Report — {report.n_runs} runs")
    print(f"{'='*60}")
    print(f"  Success rate : {report.success_rate:.4f} ({report.n_success}/{report.n_runs})")
    print(f"  CEP 50%      : {report.cep_50_m:.1f} m")
    print(f"  CEP 90%      : {report.cep_90_m:.1f} m")
    print(f"  CEP 99%      : {report.cep_99_m:.1f} m")
    print(f"  Alt p99      : {report.max_altitude_p99_m:.0f} m")
    print(f"  Max-Q p99    : {report.max_q_p99_pa:.0f} Pa")
    print(f"  Max-G p99    : {report.max_g_p99:.1f}")
    print(f"  Wall time    : {report.wall_time_s:.1f} s")

    if report.failure_rate_by_cause:
        print(f"\n  Failure causes:")
        for cause, rate in sorted(report.failure_rate_by_cause.items(), key=lambda x: -x[1]):
            print(f"    {cause}: {rate:.4f}")

    if args.json:
        # Serialize (exclude individual runs for compact output)
        out = asdict(report)
        out.pop("runs", None)
        Path(args.json).write_text(json.dumps(out, indent=2), encoding="utf-8")
        print(f"\n  Report written to {args.json}")

    return 0


if __name__ == "__main__":
    from pathlib import Path
    sys.exit(main())
