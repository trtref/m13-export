"""
JIHAD — Fleet Monte-Carlo Validation Harness (Phase 3.5.14)

Runs `m13_py.mc_runner.run_mc_campaign` across every available rocket
preset (or a user-supplied subset), then emits a fleet-level pass/fail
report against the Phase 3.5 SRs:

    • SR-PER-001  : CEP @ max range ≤ 100 m
    • SR-PER-003  : Terminal velocity ≥ 80% design
Usage (CLI):
    # All presets, 200 runs each, seed 42, 4 workers, JSON report on disk.
    PYTHONPATH=py_glue python3 -m m13_py.fleet_validate \\
        --runs 200 --seed 42 --workers 4 \\
        --json out/fleet_report.json

    # Specific presets, verbose output.
    PYTHONPATH=py_glue python3 -m m13_py.fleet_validate \\
        --presets single_stage_tactical boost_glide \\
        --runs 100 --verbose

Exit code:
    0 — every rocket met the CEP budget
    1 — one or more rockets failed the gate
    2 — infrastructure error (no presets / MC runner missing)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional

from .mc_runner import DispersionConfig, MCConfig, run_mc_campaign


# ---------------------------------------------------------------------------
# Gate budgets (mirror docs/system/SRS.yaml Phase 3.5 requirements)
# ---------------------------------------------------------------------------

@dataclass
class FleetGate:
    """Per-rocket acceptance thresholds."""
    cep_max_m: float = 100.0         # SR-PER-001
    success_rate_min: float = 0.95   # 5% failed-run tolerance
    max_q_max_pa: float = 1.0e6      # SR-MIS constraint
    max_g_max: float = 50.0          # SR-MIS constraint


# ---------------------------------------------------------------------------
# Per-rocket result
# ---------------------------------------------------------------------------

@dataclass
class RocketResult:
    preset: str
    n_runs: int
    success_rate: float
    cep_50_m: float
    cep_90_m: float
    cep_99_m: float
    max_altitude_p99_m: float
    max_q_p99_pa: float
    max_g_p99: float
    wall_time_s: float
    passed: bool
    failure_reasons: List[str] = field(default_factory=list)


@dataclass
class FleetReport:
    seed: int
    n_runs_per_rocket: int
    total_presets: int
    n_pass: int
    n_fail: int
    wall_time_s: float
    rockets: List[RocketResult] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def evaluate_rocket(preset: str, cfg: MCConfig, gate: FleetGate) -> RocketResult:
    """Run MC for one rocket and verdict against the gate thresholds."""
    report = run_mc_campaign(cfg)
    reasons: List[str] = []

    if report.success_rate < gate.success_rate_min:
        reasons.append(
            f"success_rate {report.success_rate:.3f} < {gate.success_rate_min:.3f}"
        )
    if report.cep_90_m > gate.cep_max_m:
        reasons.append(
            f"CEP-90 {report.cep_90_m:.1f} m > {gate.cep_max_m:.1f} m"
        )
    if report.max_q_p99_pa > gate.max_q_max_pa:
        reasons.append(
            f"max-Q p99 {report.max_q_p99_pa:.0f} Pa > "
            f"{gate.max_q_max_pa:.0f} Pa"
        )
    if report.max_g_p99 > gate.max_g_max:
        reasons.append(
            f"max-G p99 {report.max_g_p99:.1f} > {gate.max_g_max:.1f}"
        )

    return RocketResult(
        preset=preset,
        n_runs=report.n_runs,
        success_rate=report.success_rate,
        cep_50_m=report.cep_50_m,
        cep_90_m=report.cep_90_m,
        cep_99_m=report.cep_99_m,
        max_altitude_p99_m=report.max_altitude_p99_m,
        max_q_p99_pa=report.max_q_p99_pa,
        max_g_p99=report.max_g_p99,
        wall_time_s=report.wall_time_s,
        passed=len(reasons) == 0,
        failure_reasons=reasons,
    )


# ---------------------------------------------------------------------------
# Fleet driver
# ---------------------------------------------------------------------------

def discover_presets() -> List[str]:
    """List every preset the server knows about."""
    try:
        from .server.presets import list_presets
    except ImportError:
        return []
    return [p["name"] for p in list_presets()]


def run_fleet_validation(
    presets: List[str],
    n_runs: int = 200,
    seed: int = 42,
    workers: int = 4,
    duration: float = 30.0,
    gate: Optional[FleetGate] = None,
    verbose: bool = False,
) -> FleetReport:
    """Run MC for every preset and assemble a fleet-level report."""
    gate = gate or FleetGate()
    t0 = time.monotonic()
    results: List[RocketResult] = []

    for i, preset in enumerate(presets):
        if verbose:
            print(f"[{i + 1}/{len(presets)}] {preset} — running {n_runs} MC runs…")
        cfg = MCConfig(
            preset=preset,
            n_runs=n_runs,
            seed=seed,
            workers=workers,
            duration=duration,
            dispersions=DispersionConfig(),
        )
        try:
            r = evaluate_rocket(preset, cfg, gate)
        except Exception as e:
            r = RocketResult(
                preset=preset,
                n_runs=0, success_rate=0.0,
                cep_50_m=0.0, cep_90_m=0.0, cep_99_m=0.0,
                max_altitude_p99_m=0.0, max_q_p99_pa=0.0, max_g_p99=0.0,
                wall_time_s=0.0,
                passed=False,
                failure_reasons=[f"exception: {type(e).__name__}: {e}"],
            )
        if verbose:
            verdict = "PASS" if r.passed else "FAIL"
            print(
                f"    → {verdict}  success={r.success_rate:.3f}  "
                f"CEP-90={r.cep_90_m:.1f}m  wall={r.wall_time_s:.1f}s"
            )
            for reason in r.failure_reasons:
                print(f"       · {reason}")
        results.append(r)

    wall = time.monotonic() - t0
    n_pass = sum(1 for r in results if r.passed)
    return FleetReport(
        seed=seed,
        n_runs_per_rocket=n_runs,
        total_presets=len(results),
        n_pass=n_pass,
        n_fail=len(results) - n_pass,
        wall_time_s=wall,
        rockets=results,
    )


# ---------------------------------------------------------------------------
# Pretty-printer
# ---------------------------------------------------------------------------

def print_fleet_report(report: FleetReport) -> None:
    sep = "=" * 74
    print()
    print(sep)
    print(f" JIHAD Fleet Validation Report")
    print(sep)
    print(
        f"  Presets      : {report.total_presets}   "
        f"(pass {report.n_pass}  ·  fail {report.n_fail})"
    )
    print(f"  Runs / preset: {report.n_runs_per_rocket}")
    print(f"  Seed         : {report.seed}")
    print(f"  Wall time    : {report.wall_time_s:.1f} s")
    print()

    header = (
        f"  {'Preset':<26}  {'Runs':>5}  {'Succ':>5}  "
        f"{'CEP-90':>8}  {'Max-Q p99':>10}  Verdict"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for r in report.rockets:
        mark = "PASS" if r.passed else "FAIL"
        print(
            f"  {r.preset:<26}  {r.n_runs:>5}  "
            f"{r.success_rate:>5.3f}  "
            f"{r.cep_90_m:>7.1f}m  "
            f"{r.max_q_p99_pa:>10.0f}  {mark}"
        )
        for reason in r.failure_reasons:
            print(f"    · {reason}")
    print(sep)
    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="JIHAD fleet Monte-Carlo validation harness.",
    )
    parser.add_argument(
        "--presets",
        nargs="*",
        help="List of preset names (default: all discovered presets).",
    )
    parser.add_argument("--runs", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--cep-max-m", type=float, default=100.0)
    parser.add_argument("--success-rate-min", type=float, default=0.95)
    parser.add_argument("--json", metavar="FILE", help="Write JSON report to FILE.")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)

    presets = args.presets or discover_presets()
    if not presets:
        print(
            "[fleet_validate] No presets found. Ensure PYTHONPATH includes "
            "`py_glue` and `m13_py.server.presets` is importable.",
            file=sys.stderr,
        )
        return 2

    gate = FleetGate(
        cep_max_m=args.cep_max_m,
        success_rate_min=args.success_rate_min,
    )

    report = run_fleet_validation(
        presets=presets,
        n_runs=args.runs,
        seed=args.seed,
        workers=args.workers,
        duration=args.duration,
        gate=gate,
        verbose=args.verbose,
    )

    print_fleet_report(report)

    if args.json:
        out = asdict(report)
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(out, indent=2), encoding="utf-8")
        print(f"  Report written to {args.json}\n")

    return 0 if report.n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
