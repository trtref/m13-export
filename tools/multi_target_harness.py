#!/usr/bin/env python3
"""Phase 11.5 J-11.5.1 — Multi-Target Fleet Acceptance Harness.

Runs the cartesian product of *rockets × guidance modes × target ranges ×
seeds* and emits target-centred radial-miss percentiles.

The legacy v5.0 acceptance criteria was a single-rocket gate
(``Qabthah1 on range_m=2600 → CEP ≤ 5 m``) — useful as a smoke test, but
not a fleet-wide statement. This harness extends that single point to a
matrix so SR-VER-011 can read::

    For every rocket in data/rocket_models/, every supported guidance mode,
    and every required in-envelope target range, the radial miss satisfies
    P90(radial miss) ≤ ``gate.cep_max_m`` over ``--seeds N`` runs.

Architecture
------------

In the application, every sample is dispatched through the exact
``POST /api/runs`` service via :func:`set_trial_dispatcher`. Native runtime
unavailability is fatal; synthetic fallback is forbidden. The standalone CLI
uses ``m13_py.mc_runner``'s native simulator path and is evidence-version 1.
Canonical single-target evidence remains version 2 for audit compatibility;
multi-range server authority is version 3 and carries RunRequest hashes.

What this harness adds on top of ``mc_runner`` is three orthogonal axes::

    rockets   — one MC campaign per preset (was: one campaign per call)
    modes     — guidance-mode registry (currently BALLISTIC; extensible)
    targets   — several in-envelope ranges per rocket, each independently
                gated (was: one target shared by every seed)
    accuracy  — target-relative miss (was: mean-impact dispersion CEP)

Target-relative miss matters because the legacy CEP in ``mc_runner`` is a
*precision* metric (radial dispersion around the mean), whereas SR-VER-011
asks for *accuracy* — radial distance between the actual impact and the
intended target. Both are needed; this harness adds the latter without
disturbing the former.

Guidance Mode Registry
----------------------

Today only ``BALLISTIC`` is registered (zero fins, ``control_fn=None``)
because the simulator already exposes that path through ``mc_runner``.
Future PN / LOS-rate modes plug in via :func:`register_guidance_mode`
without touching the harness body — they only need to provide a
``control_fn`` factory. See :data:`GUIDANCE_MODES`.

Usage
-----

CLI::

    PYTHONPATH=py_glue python3 tools/multi_target_harness.py \\
        --rockets Qabthah1 rocket_canard_warhead_ZO_n \\
        --modes BALLISTIC \\
        --seeds 25 \\
        --target-range 2600 \\
        --json out/fleet_matrix.json

Programmatic::

    from tools.multi_target_harness import (
        HarnessConfig, RangeScenario, TargetSpec, run_harness,
    )
    measured_max_range_m = load_derived_mission_envelope(rocket_id).max_range_m
    matrix = run_harness(HarnessConfig(
        rocket_ids=["Qabthah1"], modes=["BALLISTIC"],
        seeds=50,
        range_scenarios_by_rocket={
            "Qabthah1": [RangeScenario(
                TargetSpec(range_m=fraction * measured_max_range_m),
                fraction,
                measured_max_range_m,
            ) for fraction in (0.25, 0.50, 0.75, 0.90)],
        },
    ))

Exit codes (CLI):
    0 — every (rocket × mode × target-range) cell passed its gate
    1 — at least one cell failed
    2 — infrastructure error (no presets discovered / unknown mode)

@req SR-VER-011
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py_glue"))

import numpy as np  # noqa: E402

from m13_py.mc_runner import (  # noqa: E402
    DispersionConfig,
    MCConfig,
    RunResult,
    _run_single as _mc_run_single,
)


# ---------------------------------------------------------------------------
# Guidance mode registry
# ---------------------------------------------------------------------------
#
# A guidance mode is, at the simulator level, just a ``control_fn`` factory.
# The simulator's ``run(control_fn)`` calls it per tick with the current
# snapshot and expects a 4-vector of fin commands.
#
# We intentionally keep the registry tiny (one canonical mode) until real
# PN / LOS-rate modes are ported from legacy. New entries plug in via
# :func:`register_guidance_mode` without touching this file.

ControlFn = Callable[[object], List[float]]
ControlFnFactory = Callable[["TargetSpec"], Optional[ControlFn]]
TrialDispatcher = Callable[[int, int, MCConfig, "TargetSpec", str], RunResult]


# The FastAPI application installs a dispatcher backed by the canonical
# POST /api/runs service.  Keeping the callback explicit prevents this tool
# from importing the application (and creating a circular router import).
_TRIAL_DISPATCHER: Optional[TrialDispatcher] = None


def set_trial_dispatcher(dispatcher: Optional[TrialDispatcher]) -> None:
    """Install the real per-trial execution service used by Fleet authority."""
    global _TRIAL_DISPATCHER
    _TRIAL_DISPATCHER = dispatcher


def _ballistic_factory(target: "TargetSpec") -> Optional[ControlFn]:
    """Zero-fin / motor-only flight. Matches ``generate_fleet_v2_golden``
    and the ``mc_runner`` default. ``None`` lets the simulator skip the
    actuator path entirely."""
    return None


GUIDANCE_MODES: Dict[str, ControlFnFactory] = {
    "BALLISTIC": _ballistic_factory,
    # Server-only authority mode.  The FastAPI dispatcher resolves each
    # rocket's locked catalog-reference mission + GNC stack before executing
    # the canonical /api/runs pipeline.  It is deliberately not interpreted
    # by the standalone fallback, which has no catalog-scenario authority.
    "CATALOG_REFERENCE": _ballistic_factory,
}


def register_guidance_mode(name: str, factory: ControlFnFactory) -> None:
    """Add a guidance mode to the registry.

    ``name`` is the user-facing label that surfaces in the matrix headers
    and the CLI ``--modes`` option. ``factory`` is called once per
    (rocket × seed) and returns a ``control_fn`` (or ``None`` for the
    motor-only / no-actuator path).
    """
    if not name or not name.replace("_", "").isalnum():
        raise ValueError(f"invalid mode name '{name}' (alnum + '_' only)")
    GUIDANCE_MODES[name] = factory


# ---------------------------------------------------------------------------
# Target + harness configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TargetSpec:
    """Target the harness measures miss-distance against.

    Coordinates are NED-relative to the launch point in metres. ``range_m``
    is north-east projection along the launch heading (defaults match the
    legacy Qabthah1 acceptance scenario at 2600 m down-range, on-axis).
    ``altitude_m`` is the elevation of the target above the launcher
    (commonly 0 for ground targets).
    """
    range_m: float = 2600.0
    cross_m: float = 0.0
    altitude_m: float = 0.0


@dataclass(frozen=True)
class RangeScenario:
    """One mandatory altitude×range cell inside a measured envelope slice.

    ``range_fraction`` identifies the policy point and is part of the durable
    evidence identity. ``envelope_max_range_m`` records the empirical physical
    reach used to derive the absolute target; the harness rejects a target that
    exceeds it instead of blaming GNC for an impossible mission.
    """

    target: TargetSpec
    range_fraction: float
    envelope_max_range_m: float
    # Ground-site MSL or carrier-release AGL altitude owning this independently
    # measured range envelope. None is retained only for the legacy harness.
    launch_altitude_m: Optional[float] = None
    launch_altitude_kind: str = ""
    launch_ground_reference_altitude_msl_m: Optional[float] = None
    altitude_envelope_sha256: str = ""
    launch_latitude_deg: Optional[float] = None
    launch_longitude_deg: Optional[float] = None
    atmosphere_profile_id: str = ""
    launch_site_id: str = ""


@dataclass
class HarnessGate:
    """Per-cell pass/fail thresholds.

    The legacy field names retain ``cep`` for wire compatibility, but the
    authoritative metric is empirical radial-miss P90 about the aim point."""
    cep_max_m: float = 100.0
    success_rate_min: float = 0.95
    fleet_median_cep_max_m: float = 5.0
    fleet_worst_cep_max_m: float = 15.0


@dataclass
class HarnessConfig:
    """Top-level configuration for one harness invocation."""
    rocket_ids: List[str] = field(default_factory=list)
    modes: List[str] = field(default_factory=lambda: ["BALLISTIC"])
    # Zarchan Ch.4 (Noise Analysis): "50 runs sufficient in the tradeoff
    # between running time and numerical accuracy" (n<20 = large σ errors;
    # >100 for ≤5%). Raised from 25 (below the reference) to the endorsed 50.
    seeds: int = 50
    base_seed: int = 42
    duration_s: float = 30.0
    dt: float = 0.01
    workers: int = 1
    launch_pitch_deg: float = 45.0
    # Fleet UI expansions are independent.  The base catalog acceptance run
    # is one measured launch condition × one in-envelope target range.
    range_matrix_enabled: bool = True
    altitude_matrix_enabled: bool = True
    target: TargetSpec = field(default_factory=TargetSpec)
    # Empty preserves the standalone one-target engineering mode. Fleet
    # authority populates every requested rocket with >= 2 in-envelope cells.
    range_scenarios_by_rocket: Dict[str, List[RangeScenario]] = field(
        default_factory=dict
    )
    dispersions: DispersionConfig = field(default_factory=DispersionConfig)
    gate: HarnessGate = field(default_factory=HarnessGate)


# ---------------------------------------------------------------------------
# Result schema (JSON-serialisable)
# ---------------------------------------------------------------------------

@dataclass
class CellResult:
    """One (rocket × mode × launch altitude × target range) matrix entry."""
    rocket_id: str
    mode: str
    n_runs: int
    n_success: int
    success_rate: float
    cep_50_m: Optional[float]
    cep_90_m: Optional[float]
    cep_99_m: Optional[float]
    miss_max_m: Optional[float]
    miss_mean_m: Optional[float]
    range_bias_m: Optional[float]  # mean(impact_range) - target.range
    cross_bias_m: Optional[float]  # mean(impact_cross) - target.cross
    wall_time_s: float
    passed: bool
    failure_reasons: List[str] = field(default_factory=list)
    execution_source: str = "unknown"
    request_fingerprint_sha256: str = ""
    # Honest metric names.  The cep_* aliases above are retained only for
    # persisted-client compatibility; these values are empirical radial miss
    # percentiles about the aim point, not a centroid-fit CEP.
    radial_miss_p50_m: Optional[float] = None
    radial_miss_p90_m: Optional[float] = None
    radial_miss_p99_m: Optional[float] = None
    target_range_m: Optional[float] = None
    target_cross_m: Optional[float] = None
    target_altitude_m: Optional[float] = None
    range_fraction: Optional[float] = None
    envelope_max_range_m: Optional[float] = None
    launch_altitude_m: Optional[float] = None
    launch_altitude_kind: str = ""
    launch_ground_reference_altitude_msl_m: Optional[float] = None
    altitude_envelope_sha256: str = ""
    launch_latitude_deg: Optional[float] = None
    launch_longitude_deg: Optional[float] = None
    atmosphere_profile_id: str = ""
    launch_site_id: str = ""


@dataclass
class HarnessReport:
    """Full matrix output."""
    seeds: int
    base_seed: int
    # There is no single shared target in CATALOG_REFERENCE mode: every
    # rocket carries its own catalog-authored launch/target geometry.
    target: Optional[TargetSpec]
    gate: HarnessGate
    n_rockets: int
    n_modes: int
    range_matrix_enabled: bool
    altitude_matrix_enabled: bool
    n_range_scenarios: int
    n_launch_altitude_scenarios: int
    launch_altitudes_m: List[float]
    launch_altitudes_by_rocket: Dict[str, List[float]]
    altitude_envelope_sha256: str
    n_pass: int
    n_fail: int
    fleet_median_cep_90_m: Optional[float]
    fleet_worst_cep_90_m: Optional[float]
    overall_pass: bool
    failure_reasons: List[str]
    wall_time_s: float
    cells: List[CellResult] = field(default_factory=list)
    evidence_version: int = 1
    execution_source: str = "unknown"
    fleet_median_radial_p90_m: Optional[float] = None
    fleet_worst_radial_p90_m: Optional[float] = None


# ---------------------------------------------------------------------------
# Discovery — reuses the canonical preset registry (post-J-11.4.7)
# ---------------------------------------------------------------------------

def discover_rockets() -> List[str]:
    """Return the list of every rocket the preset registry exposes.

    Single source of truth: ``m13_py.server.presets.list_presets()``. We
    deliberately do **not** re-implement YAML discovery here — that would
    drift from the registry the rest of the system uses.
    """
    try:
        from m13_py.server.presets import list_presets
    except ImportError:
        return []
    return [p["name"] for p in list_presets()]


# ---------------------------------------------------------------------------
# Per-cell execution
# ---------------------------------------------------------------------------

def _radial_miss_m(run: RunResult, target: TargetSpec) -> float:
    """Euclidean miss distance between the run's impact point and the
    target, in NE projection (altitude error excluded — matches the
    classical CEP definition for ground-strike weapons)."""
    if run.resolved_miss_m is not None and math.isfinite(run.resolved_miss_m):
        return float(run.resolved_miss_m)
    dn = run.impact_range_m - target.range_m
    de = run.impact_cross_m - target.cross_m
    return math.sqrt(dn * dn + de * de)


def _cell_seeds(
    base_seed: int,
    rocket_idx: int,
    mode_idx: int,
    n_seeds: int,
    range_idx: int = 0,
) -> List[int]:
    """Deterministic per-cell seed stream.

    Two cells in the same matrix MUST get distinct seeds so their CEPs are
    independent. We hash ``(base_seed, rocket_idx, mode_idx, range_idx)`` to a
    32-bit RNG state and draw from that.
    """
    rng = np.random.default_rng(
        np.uint64(
            (
                base_seed * 1_000_003
                + rocket_idx * 1009
                + mode_idx * 101
                + range_idx
            )
            & 0xFFFFFFFF
        )
    )
    return [int(s) for s in rng.integers(0, 2**31, size=n_seeds)]


def evaluate_cell(
    rocket_id: str,
    mode: str,
    cfg: HarnessConfig,
    rocket_idx: int,
    mode_idx: int,
    range_idx: int = 0,
    *,
    scenario: Optional[RangeScenario] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> CellResult:
    """Run ``cfg.seeds`` samples for one rocket/mode/range cell.

    Matrix indices feed only the deterministic seed hash. The range scenario
    changes the target geometry and is independently gated.
    """
    active_scenario = scenario or RangeScenario(
        target=cfg.target,
        range_fraction=1.0,
        envelope_max_range_m=cfg.target.range_m,
    )
    target = active_scenario.target
    if (
        not math.isfinite(target.range_m)
        or target.range_m <= 0.0
        or not math.isfinite(target.cross_m)
        or not math.isfinite(target.altitude_m)
        or not math.isfinite(active_scenario.envelope_max_range_m)
        or active_scenario.envelope_max_range_m <= 0.0
        or target.range_m > active_scenario.envelope_max_range_m + 1e-9
        or not math.isfinite(active_scenario.range_fraction)
        or not 0.0 < active_scenario.range_fraction <= 1.0
        or (
            active_scenario.launch_altitude_m is not None
            and not math.isfinite(active_scenario.launch_altitude_m)
        )
        or (
            active_scenario.launch_altitude_m is not None
            and (
                active_scenario.launch_latitude_deg is None
                or not math.isfinite(active_scenario.launch_latitude_deg)
                or not -90.0 <= active_scenario.launch_latitude_deg <= 90.0
                or active_scenario.launch_longitude_deg is None
                or not math.isfinite(active_scenario.launch_longitude_deg)
                or not -180.0 <= active_scenario.launch_longitude_deg <= 180.0
                or not active_scenario.atmosphere_profile_id
                or not active_scenario.launch_site_id
            )
        )
    ):
        return CellResult(
            rocket_id=rocket_id,
            mode=mode,
            n_runs=0,
            n_success=0,
            success_rate=0.0,
            cep_50_m=None,
            cep_90_m=None,
            cep_99_m=None,
            miss_max_m=None,
            miss_mean_m=None,
            range_bias_m=None,
            cross_bias_m=None,
            wall_time_s=0.0,
            passed=False,
            failure_reasons=[
                "target geometry is invalid or outside the measured mission envelope"
            ],
            target_range_m=target.range_m,
            target_cross_m=target.cross_m,
            target_altitude_m=target.altitude_m,
            range_fraction=active_scenario.range_fraction,
            envelope_max_range_m=active_scenario.envelope_max_range_m,
            launch_altitude_m=active_scenario.launch_altitude_m,
            launch_altitude_kind=active_scenario.launch_altitude_kind,
            launch_ground_reference_altitude_msl_m=(
                active_scenario.launch_ground_reference_altitude_msl_m
            ),
            altitude_envelope_sha256=active_scenario.altitude_envelope_sha256,
            launch_latitude_deg=active_scenario.launch_latitude_deg,
            launch_longitude_deg=active_scenario.launch_longitude_deg,
            atmosphere_profile_id=active_scenario.atmosphere_profile_id,
            launch_site_id=active_scenario.launch_site_id,
        )
    if mode not in GUIDANCE_MODES:
        return CellResult(
            rocket_id=rocket_id, mode=mode,
            n_runs=0, n_success=0, success_rate=0.0,
            cep_50_m=None, cep_90_m=None, cep_99_m=None,
            miss_max_m=None, miss_mean_m=None,
            range_bias_m=None, cross_bias_m=None,
            wall_time_s=0.0, passed=False,
            failure_reasons=[f"unknown guidance mode '{mode}'"],
            target_range_m=target.range_m,
            target_cross_m=target.cross_m,
            target_altitude_m=target.altitude_m,
            range_fraction=active_scenario.range_fraction,
            envelope_max_range_m=active_scenario.envelope_max_range_m,
            launch_altitude_m=active_scenario.launch_altitude_m,
            launch_altitude_kind=active_scenario.launch_altitude_kind,
            launch_ground_reference_altitude_msl_m=(
                active_scenario.launch_ground_reference_altitude_msl_m
            ),
            altitude_envelope_sha256=active_scenario.altitude_envelope_sha256,
            launch_latitude_deg=active_scenario.launch_latitude_deg,
            launch_longitude_deg=active_scenario.launch_longitude_deg,
            atmosphere_profile_id=active_scenario.atmosphere_profile_id,
            launch_site_id=active_scenario.launch_site_id,
        )

    t0 = time.monotonic()
    seeds = _cell_seeds(
        cfg.base_seed, rocket_idx, mode_idx, cfg.seeds, range_idx
    )

    mc_cfg = MCConfig(
        preset=rocket_id,
        n_runs=cfg.seeds,
        seed=cfg.base_seed,
        duration=cfg.duration_s,
        dt=cfg.dt,
        workers=cfg.workers,
        launch_pitch_deg=cfg.launch_pitch_deg,
        launch_altitude_m=active_scenario.launch_altitude_m,
        launch_altitude_kind=(active_scenario.launch_altitude_kind or None),
        launch_ground_reference_altitude_msl_m=(
            active_scenario.launch_ground_reference_altitude_msl_m
        ),
        launch_latitude_deg=active_scenario.launch_latitude_deg,
        launch_longitude_deg=active_scenario.launch_longitude_deg,
        atmosphere_profile_id=(
            active_scenario.atmosphere_profile_id or None
        ),
        dispersions=cfg.dispersions,
    )

    if _TRIAL_DISPATCHER is None and mode == "CATALOG_REFERENCE":
        raise RuntimeError(
            "CATALOG_REFERENCE requires the canonical server dispatcher"
        )

    def _run_trial(run_idx: int, seed: int) -> RunResult:
        if _TRIAL_DISPATCHER is not None:
            return _TRIAL_DISPATCHER(run_idx, seed, mc_cfg, target, mode)
        return _mc_run_single(run_idx, seed, mc_cfg)

    runs: List[RunResult] = []
    if cfg.workers == 1:
        for run_idx, seed in enumerate(seeds):
            if should_cancel is not None and should_cancel():
                raise HarnessCancelled("Fleet execution cancelled")
            runs.append(_run_trial(run_idx, seed))
    else:
        # Keep at most ``workers`` trials in flight.  Submitting all seeds at
        # once makes cancellation cosmetic because the executor has already
        # queued the whole cell.  The bounded refill loop stops new physics
        # work immediately while preserving deterministic result ordering.
        next_run_idx = 0
        pending: Dict[concurrent.futures.Future[RunResult], int] = {}
        executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=cfg.workers,
            thread_name_prefix="fleet-trial",
        )
        try:
            while next_run_idx < len(seeds) and len(pending) < cfg.workers:
                pending[executor.submit(
                    _run_trial, next_run_idx, seeds[next_run_idx]
                )] = next_run_idx
                next_run_idx += 1
            while pending:
                if should_cancel is not None and should_cancel():
                    raise HarnessCancelled("Fleet execution cancelled")
                done, _ = concurrent.futures.wait(
                    pending,
                    timeout=0.1,
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for future in done:
                    pending.pop(future)
                    runs.append(future.result())
                    if next_run_idx < len(seeds):
                        pending[executor.submit(
                            _run_trial, next_run_idx, seeds[next_run_idx]
                        )] = next_run_idx
                        next_run_idx += 1
        finally:
            executor.shutdown(wait=True, cancel_futures=True)
    runs.sort(key=lambda r: r.run_id)

    sources = sorted({r.execution_source for r in runs})
    execution_source = sources[0] if len(sources) == 1 else "mixed:" + ",".join(sources)
    request_hashes = [r.request_hash_sha256 for r in runs if r.request_hash_sha256]
    request_fingerprint = (
        hashlib.sha256("\n".join(request_hashes).encode("ascii")).hexdigest()
        if len(request_hashes) == len(runs) and runs
        else ""
    )

    successes = [r for r in runs if r.success]
    n_success = len(successes)
    success_rate = n_success / cfg.seeds if cfg.seeds else 0.0

    if successes:
        misses = np.array([_radial_miss_m(r, target) for r in successes])
        cep_50 = float(np.percentile(misses, 50))
        cep_90 = float(np.percentile(misses, 90))
        cep_99 = float(np.percentile(misses, 99))
        miss_max = float(misses.max())
        miss_mean = float(misses.mean())
        if mode == "CATALOG_REFERENCE":
            # Each dispatcher result owns a different catalog target and
            # already carries its resolved miss.  A bias against the legacy
            # shared target would be false provenance.
            range_bias = cross_bias = None
        else:
            ranges = np.array([r.impact_range_m for r in successes])
            crosses = np.array([r.impact_cross_m for r in successes])
            range_bias = float(ranges.mean() - target.range_m)
            cross_bias = float(crosses.mean() - target.cross_m)
    else:
        # No successful trajectory means the distance distribution is
        # undefined.  Zero would falsely claim a perfect impact and corrupt
        # the fleet median, so persist JSON null explicitly (Rule #36/#54).
        cep_50 = cep_90 = cep_99 = None
        miss_max = miss_mean = None
        range_bias = cross_bias = None

    reasons: List[str] = []
    if mode == "CATALOG_REFERENCE":
        effective_target_ranges = [
            run.target_range_m for run in runs
            if run.target_range_m is not None
        ]
        if len(effective_target_ranges) != len(runs) or any(
            not math.isclose(
                float(value), target.range_m, rel_tol=1e-12, abs_tol=1e-9
            )
            for value in effective_target_ranges
        ):
            reasons.append(
                "canonical trials did not prove the requested target range reached physics"
            )
        effective_launch_altitudes = [
            run.launch_altitude_m for run in runs
            if run.launch_altitude_m is not None
        ]
        if active_scenario.launch_altitude_m is not None and (
            len(effective_launch_altitudes) != len(runs)
            or any(
                not math.isclose(
                    float(value),
                    active_scenario.launch_altitude_m,
                    rel_tol=1e-12,
                    abs_tol=1e-9,
                )
                for value in effective_launch_altitudes
            )
        ):
            reasons.append(
                "canonical trials did not prove the requested launch altitude reached physics"
            )
        if active_scenario.launch_altitude_m is not None and any(
            run.launch_altitude_kind != active_scenario.launch_altitude_kind
            for run in runs
        ):
            reasons.append(
                "canonical trials did not prove the requested launch-altitude kind reached physics"
            )
        if active_scenario.launch_altitude_m is not None and any(
            run.launch_ground_reference_altitude_msl_m is None
            or not math.isclose(
                float(run.launch_ground_reference_altitude_msl_m),
                float(active_scenario.launch_ground_reference_altitude_msl_m),
                rel_tol=0.0,
                abs_tol=1e-9,
            )
            for run in runs
        ):
            reasons.append(
                "canonical trials did not prove the launch ground reference reached physics"
            )
        effective_sites = [
            (
                run.launch_latitude_deg,
                run.launch_longitude_deg,
                run.atmosphere_profile_id,
            )
            for run in runs
        ]
        expected_site = (
            active_scenario.launch_latitude_deg,
            active_scenario.launch_longitude_deg,
            active_scenario.atmosphere_profile_id,
        )
        if active_scenario.launch_altitude_m is not None and any(
            latitude is None
            or longitude is None
            or not math.isclose(
                float(latitude),
                float(expected_site[0]),
                rel_tol=0.0,
                abs_tol=1e-9,
            )
            or not math.isclose(
                float(longitude),
                float(expected_site[1]),
                rel_tol=0.0,
                abs_tol=1e-9,
            )
            or atmosphere != expected_site[2]
            for latitude, longitude, atmosphere in effective_sites
        ):
            reasons.append(
                "canonical trials did not prove the requested launch site reached physics"
            )
    if success_rate < cfg.gate.success_rate_min:
        reasons.append(
            f"success_rate {success_rate:.3f} < {cfg.gate.success_rate_min:.3f}"
        )
    if successes and cep_90 is not None and cep_90 > cfg.gate.cep_max_m:
        reasons.append(
            f"radial-miss P90 {cep_90:.1f} m > {cfg.gate.cep_max_m:.1f} m"
        )
    if not successes:
        reasons.append("no successful runs")
    if any(r.execution_source == "synthetic" for r in runs):
        reasons.append(
            "synthetic execution is non-authoritative; native/canonical physics required"
        )

    return CellResult(
        rocket_id=rocket_id,
        mode=mode,
        n_runs=cfg.seeds,
        n_success=n_success,
        success_rate=success_rate,
        cep_50_m=cep_50,
        cep_90_m=cep_90,
        cep_99_m=cep_99,
        miss_max_m=miss_max,
        miss_mean_m=miss_mean,
        range_bias_m=range_bias,
        cross_bias_m=cross_bias,
        wall_time_s=time.monotonic() - t0,
        passed=len(reasons) == 0,
        failure_reasons=reasons,
        execution_source=execution_source,
        request_fingerprint_sha256=request_fingerprint,
        radial_miss_p50_m=cep_50,
        radial_miss_p90_m=cep_90,
        radial_miss_p99_m=cep_99,
        target_range_m=target.range_m,
        target_cross_m=target.cross_m,
        target_altitude_m=target.altitude_m,
        range_fraction=active_scenario.range_fraction,
        envelope_max_range_m=active_scenario.envelope_max_range_m,
        launch_altitude_m=active_scenario.launch_altitude_m,
        launch_altitude_kind=active_scenario.launch_altitude_kind,
        launch_ground_reference_altitude_msl_m=(
            active_scenario.launch_ground_reference_altitude_msl_m
        ),
        altitude_envelope_sha256=active_scenario.altitude_envelope_sha256,
        launch_latitude_deg=active_scenario.launch_latitude_deg,
        launch_longitude_deg=active_scenario.launch_longitude_deg,
        atmosphere_profile_id=active_scenario.atmosphere_profile_id,
        launch_site_id=active_scenario.launch_site_id,
    )


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


class HarnessCancelled(RuntimeError):
    """Raised cooperatively when a batch job requests cancellation."""

def run_harness(
    cfg: HarnessConfig,
    *,
    verbose: bool = False,
    on_cell_done: Optional[Callable[[CellResult], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> HarnessReport:
    """Run the full matrix and return the aggregated report.

    The matrix order is ``rockets × modes × launch altitudes × target ranges``
    (row-major) — the same deterministic order in JSON and the printed table.

    If ``on_cell_done`` is provided, it is called once per completed cell
    (in order). Used by ``POST /api/runs/batch`` to stream progress over
    a WebSocket while the matrix runs.
    """
    if not cfg.rocket_ids:
        raise ValueError("rocket_ids must not be empty")
    if not cfg.modes:
        raise ValueError("modes must not be empty")
    for mode in cfg.modes:
        if mode not in GUIDANCE_MODES:
            raise ValueError(
                f"unknown guidance mode '{mode}'; "
                f"registered: {sorted(GUIDANCE_MODES)}"
            )
    if cfg.range_scenarios_by_rocket and set(
        cfg.range_scenarios_by_rocket
    ) != set(cfg.rocket_ids):
        raise ValueError(
            "multi-range scenarios must cover every requested rocket exactly"
        )
    scenario_counts = set()
    altitude_counts = set()
    range_counts = set()
    altitude_profile_hashes = set()
    for rocket_id, scenarios in cfg.range_scenarios_by_rocket.items():
        if rocket_id not in cfg.rocket_ids:
            raise ValueError(
                f"range scenarios provided for unrequested rocket {rocket_id!r}"
            )
        if len(scenarios) < 1:
            raise ValueError(
                f"{rocket_id}: Fleet acceptance requires at least 1 scenario"
            )
        launch_altitudes = [scenario.launch_altitude_m for scenario in scenarios]
        if any(value is None for value in launch_altitudes):
            if not all(value is None for value in launch_altitudes):
                raise ValueError(
                    f"{rocket_id}: launch altitude provenance is partially populated"
                )
            fractions = [scenario.range_fraction for scenario in scenarios]
            if fractions != sorted(set(fractions)):
                raise ValueError(
                    f"{rocket_id}: range fractions must be unique and ascending"
                )
            required_range_count = 2 if cfg.range_matrix_enabled else 1
            if (
                (cfg.range_matrix_enabled and len(fractions) < required_range_count)
                or (not cfg.range_matrix_enabled and len(fractions) != 1)
            ):
                raise ValueError(
                    f"{rocket_id}: selected range policy does not match its "
                    "scenario count"
                )
            altitude_counts.add(1)
            range_counts.add(len(fractions))
        else:
            ordered_cells = [
                (float(scenario.launch_altitude_m), scenario.range_fraction)
                for scenario in scenarios
            ]
            if ordered_cells != sorted(set(ordered_cells)):
                raise ValueError(
                    f"{rocket_id}: scenarios must be ordered by launch altitude "
                    "then by unique ascending range fraction"
                )
            unique_altitudes = sorted({item[0] for item in ordered_cells})
            if (
                (cfg.altitude_matrix_enabled and len(unique_altitudes) < 2)
                or (not cfg.altitude_matrix_enabled and len(unique_altitudes) != 1)
            ):
                raise ValueError(
                    f"{rocket_id}: selected altitude policy does not match its "
                    "ordered launch-altitude count"
                )
            fractions_by_altitude = [
                [
                    scenario.range_fraction
                    for scenario in scenarios
                    if math.isclose(
                        float(scenario.launch_altitude_m),
                        altitude,
                        rel_tol=0.0,
                        abs_tol=1e-12,
                    )
                ]
                for altitude in unique_altitudes
            ]
            if any(
                (cfg.range_matrix_enabled and len(fractions) < 2)
                or (not cfg.range_matrix_enabled and len(fractions) != 1)
                for fractions in fractions_by_altitude
            ):
                raise ValueError(
                    f"{rocket_id}: every launch altitude must match the selected "
                    "range policy"
                )
            if any(
                fractions != fractions_by_altitude[0]
                for fractions in fractions_by_altitude[1:]
            ):
                raise ValueError(
                    f"{rocket_id}: every launch altitude must use the same "
                    "ordered range-fraction policy"
                )
            hashes = {scenario.altitude_envelope_sha256 for scenario in scenarios}
            if len(hashes) != 1 or not next(iter(hashes)):
                raise ValueError(
                    f"{rocket_id}: one altitude-envelope hash must cover every cell"
                )
            altitude_profile_hashes.update(hashes)
            if any(
                scenario.launch_latitude_deg is None
                or scenario.launch_longitude_deg is None
                or scenario.launch_ground_reference_altitude_msl_m is None
                or not scenario.atmosphere_profile_id
                or not scenario.launch_site_id
                or scenario.launch_altitude_kind not in {
                    "ground_site_msl", "air_release_agl"
                }
                for scenario in scenarios
            ):
                raise ValueError(
                    f"{rocket_id}: every altitude slice requires a complete "
                    "terrain-consistent launch-condition identity"
                )
            altitude_counts.add(len(unique_altitudes))
            range_counts.add(len(fractions_by_altitude[0]))
        scenario_counts.add(len(scenarios))
    if len(scenario_counts) > 1:
        raise ValueError(
            "every rocket must use the same number of range scenarios"
        )
    if len(altitude_counts) > 1 or len(range_counts) > 1:
        raise ValueError(
            "every rocket must use the same altitude×range matrix shape"
        )
    if len(altitude_profile_hashes) > 1:
        raise ValueError(
            "one altitude-envelope artifact hash must cover the Fleet matrix"
        )

    # Zarchan Ch.4 (Noise Analysis): per-cell CEP / success-rate from < 20
    # seeds is statistically unreliable (large σ scatter). The low override is
    # allowed for a quick smoke sweep, but warn so a coarse run is not mistaken
    # for an acceptance-grade result (mirrors the /api/runs/batch advisory).
    if cfg.seeds < 20:
        print(
            f"WARNING: seeds={cfg.seeds} is below the Zarchan Ch.4 floor of 20 "
            f"— per-cell CEP/success-rate is statistically noisy; use >= 50 "
            f"seeds for an acceptance decision.",
            file=sys.stderr, flush=True,
        )

    t0 = time.monotonic()
    cells: List[CellResult] = []
    scenarios_by_rocket = {
        rocket_id: cfg.range_scenarios_by_rocket.get(
            rocket_id,
            [
                RangeScenario(
                    target=cfg.target,
                    range_fraction=1.0,
                    envelope_max_range_m=cfg.target.range_m,
                )
            ],
        )
        for rocket_id in cfg.rocket_ids
    }
    total = sum(
        len(cfg.modes) * len(scenarios_by_rocket[rocket_id])
        for rocket_id in cfg.rocket_ids
    )
    cell_no = 0
    for r_idx, rocket_id in enumerate(cfg.rocket_ids):
        for m_idx, mode in enumerate(cfg.modes):
            for range_idx, scenario in enumerate(scenarios_by_rocket[rocket_id]):
                if should_cancel is not None and should_cancel():
                    raise HarnessCancelled("Fleet execution cancelled")
                cell_no += 1
                if verbose:
                    altitude_label = (
                        f"{scenario.launch_altitude_m:.1f} m "
                        + (
                            "AGL release"
                            if scenario.launch_altitude_kind == "air_release_agl"
                            else "MSL"
                        )
                        if scenario.launch_altitude_m is not None
                        else "preset altitude"
                    )
                    print(
                        f"[{cell_no}/{total}] {rocket_id} × {mode} × "
                        f"{altitude_label} × "
                        f"{scenario.target.range_m:.1f} m "
                        f"({cfg.seeds} seeds)…",
                        flush=True,
                    )
                cell = evaluate_cell(
                    rocket_id,
                    mode,
                    cfg,
                    r_idx,
                    m_idx,
                    range_idx,
                    scenario=scenario,
                    should_cancel=should_cancel,
                )
                if verbose:
                    verdict = "PASS" if cell.passed else "FAIL"
                    metric = (
                        f"{cell.radial_miss_p90_m:6.1f}m"
                        if cell.radial_miss_p90_m is not None
                        else "unavailable"
                    )
                    print(
                        f"    → {verdict}  radial-P90={metric}  "
                        f"succ={cell.success_rate:.2f}  "
                        f"wall={cell.wall_time_s:.1f}s",
                    )
                    for reason in cell.failure_reasons:
                        print(f"       · {reason}")
                cells.append(cell)
                if on_cell_done is not None:
                    on_cell_done(cell)

    n_pass = sum(1 for c in cells if c.passed)
    radial_p90_values = sorted(
        c.radial_miss_p90_m
        for c in cells
        if c.radial_miss_p90_m is not None
    )
    aggregates_available = len(radial_p90_values) == len(cells)
    if aggregates_available:
        midpoint = len(radial_p90_values) // 2
        if len(radial_p90_values) % 2:
            fleet_median_cep_90_m = radial_p90_values[midpoint]
        else:
            fleet_median_cep_90_m = (
                radial_p90_values[midpoint - 1] + radial_p90_values[midpoint]
            ) / 2.0
        fleet_worst_cep_90_m = max(radial_p90_values)
    else:
        fleet_median_cep_90_m = None
        fleet_worst_cep_90_m = None
    failure_reasons: List[str] = []
    n_fail = len(cells) - n_pass
    if n_fail:
        failure_reasons.append(
            f"{n_fail} cell(s) failed CEP and/or success-rate gates"
        )
    if not aggregates_available:
        failure_reasons.append(
            "fleet radial-miss aggregates unavailable because one or more "
            "cells had no successful trajectories"
        )
    if (
        fleet_median_cep_90_m is not None
        and fleet_median_cep_90_m > cfg.gate.fleet_median_cep_max_m
    ):
        failure_reasons.append(
            f"fleet median radial-miss P90 {fleet_median_cep_90_m:.3f} m > "
            f"{cfg.gate.fleet_median_cep_max_m:.3f} m"
        )
    if (
        fleet_worst_cep_90_m is not None
        and fleet_worst_cep_90_m > cfg.gate.fleet_worst_cep_max_m
    ):
        failure_reasons.append(
            f"fleet worst radial-miss P90 {fleet_worst_cep_90_m:.3f} m > "
            f"{cfg.gate.fleet_worst_cep_max_m:.3f} m"
        )
    report_sources = sorted({c.execution_source for c in cells})
    report_source = (
        report_sources[0]
        if len(report_sources) == 1
        else "mixed:" + ",".join(report_sources)
    )
    return HarnessReport(
        seeds=cfg.seeds,
        base_seed=cfg.base_seed,
        target=(
            None
            if cfg.modes == ["CATALOG_REFERENCE"]
            else cfg.target
        ),
        gate=cfg.gate,
        n_rockets=len(cfg.rocket_ids),
        n_modes=len(cfg.modes),
        range_matrix_enabled=cfg.range_matrix_enabled,
        altitude_matrix_enabled=cfg.altitude_matrix_enabled,
        n_range_scenarios=(next(iter(range_counts)) if range_counts else 1),
        n_launch_altitude_scenarios=(
            next(iter(altitude_counts)) if altitude_counts else 1
        ),
        launch_altitudes_m=(
            sorted({
                float(scenario.launch_altitude_m)
                for scenario in scenarios_by_rocket[cfg.rocket_ids[0]]
                if scenario.launch_altitude_m is not None
            })
            if len(cfg.rocket_ids) == 1
            else []
        ),
        launch_altitudes_by_rocket={
            rocket_id: sorted({
                float(scenario.launch_altitude_m)
                for scenario in scenarios
                if scenario.launch_altitude_m is not None
            })
            for rocket_id, scenarios in scenarios_by_rocket.items()
        },
        altitude_envelope_sha256=(
            next(iter(altitude_profile_hashes))
            if altitude_profile_hashes
            else ""
        ),
        n_pass=n_pass,
        n_fail=n_fail,
        fleet_median_cep_90_m=fleet_median_cep_90_m,
        fleet_worst_cep_90_m=fleet_worst_cep_90_m,
        overall_pass=not failure_reasons,
        failure_reasons=failure_reasons,
        wall_time_s=time.monotonic() - t0,
        cells=cells,
        evidence_version=(
            5
            if (
                report_source == "canonical_run_pipeline"
                and all(
                    all(
                        scenario.launch_altitude_m is not None
                        for scenario in scenarios_by_rocket[rocket_id]
                    )
                    for rocket_id in cfg.rocket_ids
                )
                and bool(altitude_profile_hashes)
            )
            else 3
            if (
                report_source == "canonical_run_pipeline"
                and all(
                    len(scenarios_by_rocket[rocket_id]) >= 2
                    for rocket_id in cfg.rocket_ids
                )
            )
            else 2 if report_source == "canonical_run_pipeline" else 1
        ),
        execution_source=report_source,
        fleet_median_radial_p90_m=fleet_median_cep_90_m,
        fleet_worst_radial_p90_m=fleet_worst_cep_90_m,
    )


# ---------------------------------------------------------------------------
# Pretty-printer
# ---------------------------------------------------------------------------

def _format_optional_metric(value: Optional[float]) -> str:
    return f"{value:.1f} m" if value is not None else "unavailable"


def print_report(report: HarnessReport) -> None:
    sep = "=" * 86
    print()
    print(sep)
    print(" JIHAD Multi-Target Fleet Radial-Miss Acceptance Matrix")
    print(sep)
    print(
        f"  Cells       : {len(report.cells)}   "
        f"(pass {report.n_pass} · fail {report.n_fail})"
    )
    print(f"  Ranges      : {report.n_range_scenarios} required scenario(s)/rocket")
    if report.launch_altitudes_m:
        print(
            "  Altitudes   : "
            + ", ".join(f"{value:.1f} m" for value in report.launch_altitudes_m)
        )
    print(f"  Seeds/cell  : {report.seeds}   base_seed={report.base_seed}")
    if report.target is None:
        print("  Target      : per-rocket catalog reference")
    else:
        print(
            f"  Target      : range={report.target.range_m:.1f} m  "
            f"cross={report.target.cross_m:.1f} m  "
            f"alt={report.target.altitude_m:.1f} m"
        )
    print(f"  Wall time   : {report.wall_time_s:.1f} s")
    print(
        f"  Fleet gate  : {'PASS' if report.overall_pass else 'FAIL'}  "
        f"median radial P90={_format_optional_metric(report.fleet_median_radial_p90_m)}  "
        f"worst={_format_optional_metric(report.fleet_worst_radial_p90_m)}"
    )
    for reason in report.failure_reasons:
        print(f"    · {reason}")
    print()
    header = (
        f"  {'Rocket':<32}  {'Mode':<14}  {'Target':>9}  {'Succ':>5}  "
        f"{'CEP-90':>8}  {'MissMax':>8}  {'RngBias':>8}  Verdict"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for cell in report.cells:
        mark = "PASS" if cell.passed else "FAIL"
        cep_90 = (
            f"{cell.cep_90_m:.1f}m" if cell.cep_90_m is not None else "—"
        )
        miss_max = (
            f"{cell.miss_max_m:.1f}m" if cell.miss_max_m is not None else "—"
        )
        range_bias = (
            f"{cell.range_bias_m:.1f}m"
            if cell.range_bias_m is not None
            else "—"
        )
        print(
            f"  {cell.rocket_id:<32}  {cell.mode:<14}  "
            f"{(f'{cell.target_range_m:.0f}m' if cell.target_range_m is not None else '—'):>9}  "
            f"{cell.success_rate:>5.2f}  "
            f"{cep_90:>8}  {miss_max:>8}  {range_bias:>8}  {mark}"
        )
        for reason in cell.failure_reasons:
            print(f"    · {reason}")
    print(sep)
    print()


def to_json(report: HarnessReport) -> Dict:
    """JSON-serialisable view (target dataclass needs explicit conversion)."""
    out = asdict(report)
    out["target"] = asdict(report.target) if report.target is not None else None
    out["gate"] = asdict(report.gate)
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_cli() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="JIHAD Multi-Target Fleet Acceptance Harness — "
                    "runs rockets × guidance_modes × target_ranges × seeds and reports a "
                    "target-centred radial-miss matrix.",
    )
    p.add_argument(
        "--rockets", nargs="*",
        help="Rocket ids (default: every preset in the registry).",
    )
    p.add_argument(
        "--modes", nargs="*", default=["BALLISTIC"],
        help="Guidance modes (default: BALLISTIC). "
             "Use --list-modes to see the registry.",
    )
    p.add_argument(
        "--seeds", type=int, default=50,
        help="MC seeds per (rocket × mode × target-range) cell. Default 50 — Zarchan Ch.4 "
             "endorsed 'sufficient' run count (n<20 = large σ errors).",
    )
    p.add_argument("--base-seed", type=int, default=42)
    p.add_argument("--duration", type=float, default=30.0)
    p.add_argument("--dt", type=float, default=0.01)
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--target-range", type=float, default=2600.0)
    p.add_argument("--target-cross", type=float, default=0.0)
    p.add_argument("--target-alt", type=float, default=0.0)
    p.add_argument("--cep-max-m", type=float, default=100.0)
    p.add_argument("--success-rate-min", type=float, default=0.95)
    p.add_argument(
        "--json", metavar="FILE",
        help="Write the matrix as JSON to FILE.",
    )
    p.add_argument(
        "--list-modes", action="store_true",
        help="Print the registered guidance modes and exit.",
    )
    p.add_argument("--verbose", "-v", action="store_true")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_cli().parse_args(argv)

    if args.list_modes:
        print("Registered guidance modes:")
        for name in sorted(GUIDANCE_MODES):
            print(f"  · {name}")
        return 0

    rockets = list(args.rockets) if args.rockets else discover_rockets()
    if not rockets:
        print(
            "[multi_target_harness] No rockets discovered. Ensure "
            "PYTHONPATH includes 'py_glue' and 'm13_py.server.presets' "
            "is importable.",
            file=sys.stderr,
        )
        return 2

    cfg = HarnessConfig(
        rocket_ids=rockets,
        modes=list(args.modes),
        seeds=args.seeds,
        base_seed=args.base_seed,
        duration_s=args.duration,
        dt=args.dt,
        workers=args.workers,
        target=TargetSpec(
            range_m=args.target_range,
            cross_m=args.target_cross,
            altitude_m=args.target_alt,
        ),
        gate=HarnessGate(
            cep_max_m=args.cep_max_m,
            success_rate_min=args.success_rate_min,
        ),
    )

    try:
        report = run_harness(cfg, verbose=args.verbose)
    except ValueError as exc:
        print(f"[multi_target_harness] {exc}", file=sys.stderr)
        return 2

    print_report(report)

    if args.json:
        out_path = Path(args.json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(to_json(report), indent=2),
            encoding="utf-8",
        )
        print(f"  Matrix written to {out_path}\n")

    return 0 if report.n_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
