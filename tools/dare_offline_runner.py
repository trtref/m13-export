#!/usr/bin/env python3
"""R7.3.1 — DARE Offline Runner.

Solves the discrete-time algebraic Riccati equation (DARE) for an LQR
attitude regulator at a grid of (Mach, altitude) design points and
emits a JSON gain table that the flight binary can consume at runtime
(via the loader added in J-R7.3.3).

Why offline?
============

The current ``LqrController`` constructor calls ``solve_dare()`` in
process, which:

  * pulls Eigen heap allocations into the flight binary,
  * relies on C++ exceptions (forbidden on the ``mcu`` profile per
    AGENTS.md Rule #8),
  * costs ~5-10 ms per construction — incompatible with the 1 kHz
    flight loop deadline.

Moving DARE to a build-time tool lets the flight code load a small
``gain_table.bin`` (R7.3.2 binary format) and interpolate between
anchors with ``LqrScheduler`` (already in production).

What this script does
=====================

1. Build the per-design (A, B, Q, R) matrices from a baseline plant +
   per-Mach gain scaling. The baseline mirrors
   ``LqrControllerParams::make_default(dt)`` so the offline table is
   byte-equivalent to the in-process result at the baseline anchor.
2. Call ``m13_py.math.solve_dare`` for every (Mach, altitude) grid
   point.
3. Emit a JSON document carrying full-precision matrices, the solver
   metadata (iterations + residual), and the per-anchor scaling
   factors so downstream consumers can audit how the grid was built.

The schema is documented in ``docs/system/GAIN_TABLE_SCHEMA.md``
(J-R7.3.2 will lift the same shape into a packed binary format).

CLI
===

Generate a default 50-point grid (10 Mach × 5 altitude)::

    python tools/dare_offline_runner.py \\
        --output data/gain_tables/lqr_attitude_default.json

Custom grid::

    python tools/dare_offline_runner.py \\
        --mach 0.5,1.0,1.5,2.0 \\
        --altitude 0,10000 \\
        --output /tmp/scratch.json

Check-mode (CI gate)::

    python tools/dare_offline_runner.py \\
        --output data/gain_tables/lqr_attitude_default.json --check

Exit codes:

  * ``0`` — table written / matches on-disk file
  * ``1`` — DARE failed to converge / drift detected in --check mode

@req SR-CTL-GAIN-TABLE-001 — R7.3.1 / P1c.1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List

import numpy as np

# m13_py lives under py_glue/ — make sure we can import it whether the
# script is invoked from the repo root or anywhere else on the system.
_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "py_glue"))

from m13_py import math as jm  # noqa: E402
from m13_py.server import atmosphere_lookup  # noqa: E402

SCHEMA_VERSION = "1.0.0"
DEFAULT_MACH_GRID = (0.5, 0.7, 0.9, 1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0)
DEFAULT_ALTITUDE_GRID_M = (0.0, 1000.0, 5000.0, 10000.0, 20000.0)

# The baseline plant mirrors LqrControllerParams::make_default(dt=0.01)
# in core_cpp/src/gnc/lqr_controller.cpp lines 37-58. Keeping the two
# in sync is what makes the parity test possible (test 6.1 below).
BASELINE_DT_S = 0.01
STATE_DIM = 6  # [δθ_x, δθ_y, δθ_z, ω_x, ω_y, ω_z]
INPUT_DIM = 3  # M_body = [M_x, M_y, M_z]


# ---------------------------------------------------------------------------
# Plant model — closed-form (A, B, Q, R) per design point.
# ---------------------------------------------------------------------------
def _baseline_AB(dt: float = BASELINE_DT_S):
    """The 6-state attitude regulator linearisation.

    State:  x = [δθ ; ω]   ∈ ℝ⁶
    Input:  u = M_body      ∈ ℝ³  (commanded body-frame moment)
    Plant:  δθ̇ = ω,  ω̇ = u  (unit-inertia stand-in — the per-Mach
            scaling below shrinks/expands the effective control
            authority so the grid spans the rocket's flight envelope).
    """
    A = np.eye(STATE_DIM)
    A[0:3, 3:6] = dt * np.eye(3)

    B = np.zeros((STATE_DIM, INPUT_DIM))
    B[3:6, :] = dt * np.eye(3)
    return A, B


def _baseline_QR():
    """Cost weights — attitude error twice as expensive as rate error.

    Matches ``LqrControllerParams::make_default`` exactly so the
    parity test can compare against the in-process result.
    """
    Q = np.eye(STATE_DIM)
    Q[0, 0] = 2.0
    Q[1, 1] = 2.0
    Q[2, 2] = 2.0
    R = 0.1 * np.eye(INPUT_DIM)
    return Q, R


def _control_authority_scale(mach: float, altitude_m: float) -> float:
    """Per-anchor B-scale that approximates control-surface authority
    as a function of dynamic pressure.

    The factor is the ratio of (Mach × √atmos_density) to a sea-level
    Mach-1 reference. Aerodynamic moments scale linearly with q = ½ρV²,
    so the control-effectiveness B matrix scales with √q. This keeps
    the DARE iterations bounded across the full envelope while
    still producing distinct K matrices per anchor (the canary case
    needs distinguishable entries for the scheduler test).

    Notes
    -----
    * This is a deliberately-simple proxy — the real per-rocket
      linearisation lives in the fleet aero tables (R3.13). R7.3.x
      stays generic so the loader contract is exercised first;
      per-rocket tables move to R3.3.1.5.
    * The reference (mach=1, alt=0) returns 1.0 → the baseline
      anchor matches the in-process default exactly.
    """
    # Density RATIO ρ(h)/ρ(0) from the shared atmosphere table (Rule #108,
    # #23, #64) — replaces the crude exponential-atmosphere fit. This is a
    # generic canary / loader-contract tool with no per-rocket envelope, so it
    # reads the densified US-Standard-1976 ``isa_standard`` table (the same
    # tables the run path + ``controls_design`` read); the sea-level reference
    # stays exactly 1.0 (ρ(0)/ρ(0)).
    profile_id = atmosphere_lookup.DEFAULT_PROFILE_ID
    rho_ratio = atmosphere_lookup.density(altitude_m, profile_id) / atmosphere_lookup.density(
        0.0, profile_id
    )
    q_ratio = mach * np.sqrt(max(rho_ratio, 1e-6))
    return q_ratio / 1.0  # divide by reference (mach=1, sea level)


def _build_plant(mach: float, altitude_m: float):
    """Return the (A, B, Q, R) matrices for one design point."""
    A, B = _baseline_AB()
    scale = _control_authority_scale(mach, altitude_m)
    # B carries the control effectiveness — scale it; A is kinematic
    # and stays Mach-independent.
    B = B * scale
    Q, R = _baseline_QR()
    return A, B, Q, R, scale


# ---------------------------------------------------------------------------
# Data classes — match the JSON schema 1:1.
# ---------------------------------------------------------------------------
@dataclass
class AnchorRecord:
    mach: float
    altitude_m: float
    label: str
    control_authority_scale: float
    K_matrix: List[List[float]]
    P_matrix: List[List[float]]
    A_matrix: List[List[float]]
    B_matrix: List[List[float]]
    moment_max_nm: List[float]
    solver_iterations: int
    residual_norm: float
    converged: bool


@dataclass
class GainTableDoc:
    schema_version: str
    schema_id: str
    generator: str
    generated_utc: str
    state_dim: int
    input_dim: int
    dt_s: float
    mach_grid: List[float]
    altitude_grid_m: List[float]
    dare_options: dict
    vehicle_id: str
    design_source_sha256: str
    design_delta_max_rad: float
    include_aero_stiffness: bool = False
    # Atmosphere provenance (J-ATM-UNIFY.4.4, Rule #36/#67/#68) — the profile
    # the per-anchor control-authority scale's density ratio was read from +
    # its committed SHA-256 seal. This generic canary reads ``isa_standard``
    # (``atmosphere_lookup.DEFAULT_PROFILE_ID``). Defaulted so the field is
    # additive (older callers / fixtures constructing the doc still work).
    atmosphere_profile_id: str = ""
    atmosphere_profile_sha256: str = ""
    anchors: List[AnchorRecord] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Solver loop
# ---------------------------------------------------------------------------
def _solve_anchor(mach: float, alt: float, opts: jm.DareOptions) -> AnchorRecord:
    A, B, Q, R, scale = _build_plant(mach, alt)
    result = jm.solve_dare(A, B, Q, R, opts)
    if not result.converged:
        raise RuntimeError(
            f"DARE did not converge at mach={mach} alt={alt}: "
            f"residual={result.residual_norm:.3e} after "
            f"{result.iterations} iterations"
        )
    return AnchorRecord(
        mach=float(mach),
        altitude_m=float(alt),
        label=f"lqr_attitude_M{mach:.2f}_alt{int(alt)}m",
        control_authority_scale=float(scale),
        K_matrix=np.asarray(result.K, dtype=np.float64).tolist(),
        P_matrix=np.asarray(result.P, dtype=np.float64).tolist(),
        A_matrix=np.asarray(A, dtype=np.float64).tolist(),
        B_matrix=np.asarray(B, dtype=np.float64).tolist(),
        moment_max_nm=[0.5, 5.0, 5.0],
        solver_iterations=int(result.iterations),
        residual_norm=float(result.residual_norm),
        converged=bool(result.converged),
    )


def build_gain_table(
    mach_grid: List[float],
    altitude_grid_m: List[float],
    verbose: bool = True,
) -> GainTableDoc:
    """Solve DARE on every (Mach, altitude) and return the document.

    Anchors are stored in row-major order: outer loop = Mach,
    inner loop = altitude. Two anchors are never allowed to share the
    same (mach, altitude) pair — duplicates would break the loader's
    bilinear interpolation.
    """
    if not mach_grid:
        raise ValueError("mach_grid must contain at least one entry")
    if not altitude_grid_m:
        raise ValueError("altitude_grid_m must contain at least one entry")

    mach_grid = sorted(set(float(m) for m in mach_grid))
    altitude_grid_m = sorted(set(float(a) for a in altitude_grid_m))

    opts = jm.DareOptions()
    opts.max_iterations = 5000
    opts.tolerance = 1.0e-10

    profile_id = atmosphere_lookup.DEFAULT_PROFILE_ID
    source_contract = {
        "vehicle_id": "reference-double-integrator",
        "model": "delta_theta_dot=omega; omega_dot=scaled_body_moment",
        "dt_s": BASELINE_DT_S,
        "state_order": "attitude_error_rad_then_body_rate_rad_s_body_frd",
        "input": "body_moment_nm_body_frd",
        "discretization": "forward_euler",
        "design_delta_max_rad": math.radians(30.0),
        "atmosphere_profile_id": profile_id,
        "atmosphere_profile_sha256": atmosphere_lookup.profile_sha256(profile_id),
    }
    design_source_sha256 = hashlib.sha256(json.dumps(
        source_contract, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()

    doc = GainTableDoc(
        schema_version=SCHEMA_VERSION,
        schema_id="jihad.gnc.lqr_attitude_gain_table",
        generator="tools/dare_offline_runner.py",
        # generated_utc is filled in by the writer (it's volatile,
        # excluded from the --check parity comparison).
        generated_utc="",
        state_dim=STATE_DIM,
        input_dim=INPUT_DIM,
        dt_s=BASELINE_DT_S,
        mach_grid=list(mach_grid),
        altitude_grid_m=list(altitude_grid_m),
        dare_options={
            "max_iterations": opts.max_iterations,
            "tolerance": opts.tolerance,
            "regulariser_eps": opts.regulariser_eps,
            "max_condition_number": opts.max_condition_number,
            "psd_tolerance": opts.psd_tolerance,
            "rank_tolerance": opts.rank_tolerance,
            "unit_circle_tolerance": opts.unit_circle_tolerance,
            "stability_margin": opts.stability_margin,
            "equation_residual_tolerance": opts.equation_residual_tolerance,
        },
        vehicle_id="reference-double-integrator",
        design_source_sha256=design_source_sha256,
        design_delta_max_rad=math.radians(30.0),
        # Provenance (J-ATM-UNIFY.4.4): the density ratio in
        # ``_control_authority_scale`` reads the ``isa_standard`` table, so the
        # canary stamps that profile + its committed seal (Rule #36/#67/#68).
        atmosphere_profile_id=profile_id,
        atmosphere_profile_sha256=atmosphere_lookup.profile_sha256(
            atmosphere_lookup.DEFAULT_PROFILE_ID
        ),
        anchors=[],
    )

    n = len(mach_grid) * len(altitude_grid_m)
    if verbose:
        print(
            f"==> Solving DARE on {n} anchor(s) "
            f"({len(mach_grid)} Mach × {len(altitude_grid_m)} altitudes)"
        )
    started = time.monotonic()

    idx = 0
    for mach in mach_grid:
        for alt in altitude_grid_m:
            idx += 1
            anchor = _solve_anchor(mach, alt, opts)
            doc.anchors.append(anchor)
            if verbose:
                print(
                    f"    [{idx:>3}/{n}] mach={mach:5.2f} alt={int(alt):>6}m "
                    f"→ iters={anchor.solver_iterations:>4} "
                    f"residual={anchor.residual_norm:.2e} "
                    f"K[0,0]={anchor.K_matrix[0][0]:+.6e}"
                )

    elapsed = time.monotonic() - started
    if verbose:
        print(f"==> Solved {n} anchor(s) in {elapsed:.2f}s")
    return doc


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------
def _doc_to_json_text(doc: GainTableDoc, stamp_utc: str) -> str:
    """Serialize to a deterministic JSON string.

    Stable key ordering + 2-space indentation keeps the file
    diff-friendly. Floats are written via `json.dumps` which preserves
    every double precision bit (Python's float repr is round-trip safe).
    """
    payload = asdict(doc)
    payload["generated_utc"] = stamp_utc
    return json.dumps(payload, indent=2, sort_keys=False)


def _strip_volatile(text: str) -> str:
    """Remove fields that change every run so --check can compare."""
    return "\n".join(
        line
        for line in text.splitlines()
        if '"generated_utc"' not in line
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_grid(arg: str | None, default: tuple[float, ...]) -> List[float]:
    if not arg:
        return list(default)
    parts = [p.strip() for p in arg.split(",") if p.strip()]
    try:
        return [float(p) for p in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"grid must be a comma-separated list of floats, got {arg!r}"
        ) from exc


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="R7.3.1 — DARE Offline Runner (LQR attitude gain table).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Path to write the gain table JSON.",
    )
    parser.add_argument(
        "--mach",
        type=str,
        default=None,
        help=(
            "Comma-separated Mach grid (e.g. '0.5,1.0,2.0'). "
            "Default: " + ",".join(f"{m:.1f}" for m in DEFAULT_MACH_GRID)
        ),
    )
    parser.add_argument(
        "--altitude",
        type=str,
        default=None,
        help=(
            "Comma-separated altitude grid in metres. "
            "Default: " + ",".join(f"{a:.0f}" for a in DEFAULT_ALTITUDE_GRID_M)
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Build the table in memory and compare against the on-disk "
            "file. Exits 1 if the regenerated content differs."
        ),
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress per-anchor progress output.",
    )
    args = parser.parse_args(argv)

    mach_grid = _parse_grid(args.mach, DEFAULT_MACH_GRID)
    altitude_grid = _parse_grid(args.altitude, DEFAULT_ALTITUDE_GRID_M)

    doc = build_gain_table(mach_grid, altitude_grid, verbose=not args.quiet)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    fresh_text = _doc_to_json_text(doc, stamp)

    if args.check:
        if not args.output.is_file():
            print(
                f"ERROR: --check requires an existing file at {args.output}",
                file=sys.stderr,
            )
            return 1
        on_disk = args.output.read_text(encoding="utf-8")
        if _strip_volatile(fresh_text) != _strip_volatile(on_disk):
            print(
                f"DRIFT: regenerated table differs from {args.output}. "
                f"Re-run without --check to update.",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {args.output} matches the regenerated table.")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(fresh_text + "\n", encoding="utf-8")
    print(
        f"==> Wrote {len(doc.anchors)} anchor(s) → {args.output} "
        f"({args.output.stat().st_size} bytes)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
