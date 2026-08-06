#!/usr/bin/env python3
"""J-CTRL-SDRE Phase 7 — SDRE offline design tool (Path A, tabulated).

Solves the State-Dependent Riccati Equation (SDRE) for a catalog rocket at a
grid of (Mach, altitude) design points and emits a gain table the flight
binary can consume at runtime via ``SdreController::load_from_table`` /
``set_schedule`` (reusing ``LqrScheduler2D`` — Rule #23). This is the
STANDARD flight deployment of SDRE (Menon & Ohlmeyer): the online SD-DARE
re-solve (Path B) is not WCET-bounded on an ``mcu`` (AGENTS.md Rule #8 +
Rule #26), so the flight profile freezes ``K(x)`` on the SDC scheduling
variables offline and interpolates between anchors at 1 kHz.

Why (Mach, altitude)?
=====================
The SDRE gain ``K(x)`` depends on the full state ``x`` through the
state-dependent-coefficient (SDC) matrices ``A(x), B(x)``. For attitude
regulation the dominant dependence is the flight condition — dynamic
pressure ``q̄`` scales the aerodynamic moment coefficients, and ``q̄`` is a
function of (Mach, altitude). We therefore evaluate ``K`` at the *trim*
operating point (zero attitude error, zero body rates) for each grid point,
exactly as the runtime ``derive_scheduler_air_data(nav)`` will key the
schedule. The airspeed that realises ``mach_i`` at ``alt_j`` uses the SAME
ISA tropospheric speed-of-sound the C++ scheduler derives inline
(``scheduler_air_data.hpp``), so the anchor's ``mach`` label is consistent
with the runtime lookup (Rule #34 approximation fidelity).

Roll-off (Rule #104)
====================
``gnc_factories._make_sdre`` enforces the roll-off discipline for tactical
bodies with no roll authority (``Q_attitude[0] = 0``, ``Q_rate[0] = 0``) so
the online SD-DARE converges (the roll attitude is an uncontrollable
kinematic integrator otherwise). The emitted ``K`` carries a zero roll row —
this is the honest, catalog-derived gain (Rule #37), not a hand-tuned stand-in.

Output
======
The gain table reuses the ``jihad.gnc.lqr_attitude_gain_table`` binary
format (Rule #23 — same (K 3×6, P 6×6) anchor shape), so ``pack_gain_table``
and the existing C++ ``load_gain_table`` loader consume it unchanged.

CLI
===
Generate a default grid for Qabthah1::

    python tools/sdre_design.py --preset Qabthah1 \\
        --output data/gain_tables/sdre_qabthah1.json

Pack straight to the flight binary blob::

    python tools/sdre_design.py --preset Qabthah1 \\
        --output data/gain_tables/sdre_qabthah1.json --pack

Check-mode (CI parity gate)::

    python tools/sdre_design.py --preset Qabthah1 \\
        --output data/gain_tables/sdre_qabthah1.json --check

Exit codes:
  * ``0`` — table written / matches on-disk file
  * ``1`` — a design point produced no valid gain / drift detected in --check

@req SR-CTL-SDRE-006  (Rule #8 profile gating + Path A offline design)
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional

import numpy as np

# m13_py lives under py_glue/ — importable from the repo root or anywhere.
_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "py_glue"))

from m13_py import gnc  # noqa: E402
from m13_py.server import gnc_factories as gf  # noqa: E402

SCHEMA_VERSION = "1.0.0"
# Reuse the LQR attitude gain-table schema id: the SDRE Path A table has the
# identical (K 3×6, P 6×6) anchor shape, so the C++ loader + pack_gain_table
# consume it unchanged (Rule #23).
SCHEMA_ID = "jihad.gnc.lqr_attitude_gain_table"

DEFAULT_MACH_GRID = (0.5, 0.8, 1.1, 1.5, 2.0, 2.5, 3.0)
DEFAULT_ALTITUDE_GRID_M = (0.0, 2000.0, 6000.0, 12000.0, 20000.0)

BASELINE_DT_S = 0.01
STATE_DIM = 6  # [δθ_x, δθ_y, δθ_z, ω_x, ω_y, ω_z]
INPUT_DIM = 3  # M_body = [M_x, M_y, M_z]

# ISA constants — MUST match scheduler_air_data.hpp so the anchor `mach`
# label equals the runtime `derive_scheduler_air_data(nav)` value.
_ISA_T0_K = 288.15
_ISA_LAPSE_K_PER_M = 0.0065
_ISA_STRATO_FLOOR_K = 216.65
_GAMMA = 1.4
_R_SPECIFIC = 287.05287


def isa_speed_of_sound_m_s(altitude_m: float) -> float:
    """ISA tropospheric speed of sound, bit-for-bit with the C++ scheduler.

    ``T(h) = max(216.65, 288.15 − 0.0065·h)``; ``c = sqrt(γ·R·T)``.
    """
    temp_k = max(_ISA_STRATO_FLOOR_K, _ISA_T0_K - _ISA_LAPSE_K_PER_M * altitude_m)
    return math.sqrt(_GAMMA * _R_SPECIFIC * temp_k)


# ---------------------------------------------------------------------------
# Data classes — match the gain-table JSON schema 1:1.
# ---------------------------------------------------------------------------
@dataclass
class AnchorRecord:
    mach: float
    altitude_m: float
    label: str
    airspeed_m_s: float
    K_matrix: List[List[float]]
    P_matrix: List[List[float]]
    riccati_iterations: int
    pointwise_stabilizable: bool


@dataclass
class SdreGainTableDoc:
    schema_version: str
    schema_id: str
    generator: str
    generated_utc: str
    preset: str
    state_dim: int
    input_dim: int
    dt_s: float
    mach_grid: List[float]
    altitude_grid_m: List[float]
    roll_off: bool
    anchors: List[AnchorRecord] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Solve one design point.
# ---------------------------------------------------------------------------
def _trim_nav(mach: float, altitude_m: float) -> "gnc.NavState":
    """A trim NavState (zero attitude error / body rates) at (mach, alt)."""
    n = gnc.NavState()
    n.quat = [1.0, 0.0, 0.0, 0.0]
    n.omega_body = [0.0, 0.0, 0.0]
    airspeed = mach * isa_speed_of_sound_m_s(altitude_m)
    n.vel_ned = [airspeed, 0.0, 0.0]
    n.alt = float(altitude_m)
    return n


def _solve_anchor(
    preset: str, mach: float, altitude_m: float, dt: float
) -> AnchorRecord:
    """Build the catalog SDRE controller and read its trim-condition gain.

    The controller solves the SD-DARE online (Path B) at construction-time
    aero; driving one ``compute()`` at the trim operating point yields the
    frozen ``K(mach, alt)`` and cost-to-go ``P`` the flight table stores.
    """
    ctl = gf._make_sdre(dt, None, preset)
    # Ensure the online path is active so a real solve populates (K, P).
    if not ctl.params.online_solve:
        raise RuntimeError(
            f"_make_sdre({preset!r}) returned a Path-A controller; the design "
            "tool needs the online solve to compute the anchor gains"
        )
    nav = _trim_nav(mach, altitude_m)
    cmd = gnc.GuidanceCmd()  # zero-error trim command
    ctl.compute(nav, cmd, 0)
    if not ctl.has_valid_gain:
        raise RuntimeError(
            f"SDRE produced no valid gain at mach={mach} alt={altitude_m} "
            f"(preset={preset}); the SDC parameterisation is not pointwise "
            "stabilisable at this operating point"
        )
    K = np.asarray(ctl.last_gain, dtype=np.float64)
    P = np.asarray(ctl.last_riccati, dtype=np.float64)
    if K.shape != (INPUT_DIM, STATE_DIM):
        raise RuntimeError(f"unexpected K shape {K.shape}")
    if P.shape != (STATE_DIM, STATE_DIM):
        raise RuntimeError(f"unexpected P shape {P.shape}")
    if not (np.all(np.isfinite(K)) and np.all(np.isfinite(P))):
        raise RuntimeError(
            f"non-finite gain/Riccati at mach={mach} alt={altitude_m}"
        )
    return AnchorRecord(
        mach=float(mach),
        altitude_m=float(altitude_m),
        label=f"sdre_{preset}_M{mach:.2f}_alt{int(altitude_m)}m",
        airspeed_m_s=float(nav.vel_ned[0]),
        K_matrix=K.tolist(),
        P_matrix=P.tolist(),
        riccati_iterations=0,
        pointwise_stabilizable=True,
    )


def build_gain_table(
    preset: str,
    mach_grid: List[float],
    altitude_grid_m: List[float],
    dt: float = BASELINE_DT_S,
    verbose: bool = True,
) -> SdreGainTableDoc:
    """Solve SDRE on every (Mach, altitude) and return the document.

    Anchors are row-major: outer loop Mach, inner loop altitude — the layout
    the C++ ``load_gain_table`` bilinear interpolator expects.
    """
    if not mach_grid:
        raise ValueError("mach_grid must contain at least one entry")
    if not altitude_grid_m:
        raise ValueError("altitude_grid_m must contain at least one entry")

    mach_grid = sorted(set(float(m) for m in mach_grid))
    altitude_grid_m = sorted(set(float(a) for a in altitude_grid_m))

    # Read the roll-off flag off a probe controller (Rule #104 disclosure).
    probe = gf._make_sdre(dt, None, preset)
    roll_off = bool(
        list(probe.params.Q_attitude)[0] == 0.0
        and list(probe.params.Q_rate)[0] == 0.0
    )

    doc = SdreGainTableDoc(
        schema_version=SCHEMA_VERSION,
        schema_id=SCHEMA_ID,
        generator="tools/sdre_design.py",
        generated_utc="",  # filled by the writer (volatile, excluded from --check)
        preset=preset,
        state_dim=STATE_DIM,
        input_dim=INPUT_DIM,
        dt_s=dt,
        mach_grid=list(mach_grid),
        altitude_grid_m=list(altitude_grid_m),
        roll_off=roll_off,
        anchors=[],
    )

    n = len(mach_grid) * len(altitude_grid_m)
    if verbose:
        print(
            f"==> SDRE design for {preset!r}: {n} anchor(s) "
            f"({len(mach_grid)} Mach × {len(altitude_grid_m)} altitudes), "
            f"roll_off={roll_off}"
        )
    started = time.monotonic()

    idx = 0
    for mach in mach_grid:
        for alt in altitude_grid_m:
            idx += 1
            anchor = _solve_anchor(preset, mach, alt, dt)
            doc.anchors.append(anchor)
            if verbose:
                print(
                    f"    [{idx:>3}/{n}] mach={mach:5.2f} alt={int(alt):>6}m "
                    f"→ K[1,1]={anchor.K_matrix[1][1]:+.6e} "
                    f"K[0,0]={anchor.K_matrix[0][0]:+.3e} (roll)"
                )

    elapsed = time.monotonic() - started
    if verbose:
        print(f"==> Solved {n} anchor(s) in {elapsed:.2f}s")
    return doc


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------
def _doc_to_json_text(doc: SdreGainTableDoc, stamp_utc: str) -> str:
    payload = asdict(doc)
    payload["generated_utc"] = stamp_utc
    return json.dumps(payload, indent=2, sort_keys=False)


def _strip_volatile(text: str) -> str:
    return "\n".join(
        line for line in text.splitlines() if '"generated_utc"' not in line
    )


def _write_outputs(
    doc: SdreGainTableDoc, output: Path, pack: bool
) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    text = _doc_to_json_text(doc, stamp)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    print(f"==> Wrote {output} ({len(doc.anchors)} anchors)")
    if pack:
        sys.path.insert(0, str(_ROOT / "tools"))
        from pack_gain_table import pack_json_to_bytes  # noqa: E402

        blob = pack_json_to_bytes(json.loads(text))
        bin_path = output.with_suffix(".bin")
        bin_path.write_bytes(blob)
        print(f"==> Packed {bin_path} ({len(blob)} bytes)")


def _check_against_disk(doc: SdreGainTableDoc, output: Path) -> int:
    if not output.is_file():
        print(f"[check] FAIL — {output} does not exist", file=sys.stderr)
        return 1
    on_disk = _strip_volatile(output.read_text(encoding="utf-8"))
    fresh = _strip_volatile(_doc_to_json_text(doc, ""))
    if on_disk.strip() == fresh.strip():
        print(f"[check] OK — {output} matches freshly-solved table")
        return 0
    print(
        f"[check] FAIL — {output} is stale; re-run without --check to refresh",
        file=sys.stderr,
    )
    return 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_float_list(text: str) -> List[float]:
    return [float(tok) for tok in text.split(",") if tok.strip()]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="SDRE offline gain-table design (Path A).")
    ap.add_argument("--preset", required=True, help="Catalog rocket id (e.g. Qabthah1).")
    ap.add_argument("--output", required=True, type=Path, help="Output JSON path.")
    ap.add_argument("--mach", type=str, default=None, help="Comma-separated Mach grid.")
    ap.add_argument("--altitude", type=str, default=None, help="Comma-separated altitude grid (m).")
    ap.add_argument("--dt", type=float, default=BASELINE_DT_S, help="Controller timestep (s).")
    ap.add_argument("--pack", action="store_true", help="Also emit the packed .bin blob.")
    ap.add_argument("--check", action="store_true", help="CI parity check against on-disk file.")
    ap.add_argument("--quiet", action="store_true", help="Suppress per-anchor logging.")
    args = ap.parse_args(argv)

    mach_grid = _parse_float_list(args.mach) if args.mach else list(DEFAULT_MACH_GRID)
    alt_grid = _parse_float_list(args.altitude) if args.altitude else list(DEFAULT_ALTITUDE_GRID_M)

    try:
        doc = build_gain_table(
            args.preset, mach_grid, alt_grid, dt=args.dt, verbose=not args.quiet
        )
    except Exception as exc:  # allow-silent-except: stderr plus exit code 1 is the CLI failure contract (J-AUTH-SECURITY-CLOSURE)
        print(f"[sdre_design] ERROR: {exc}", file=sys.stderr)
        return 1

    if args.check:
        return _check_against_disk(doc, args.output)

    _write_outputs(doc, args.output, args.pack)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
