#!/usr/bin/env python3
"""J-TB.7 — Build the four frozen closed-loop golden trajectories.

@req SR-CTL-TB-005
@req SR-CTL-TB-007    (this session — golden trajectory regression scaffolding)

CONTEXT
-------
Track B's full bit-exact parity gate (SR-CTL-TB-005, DAL A) requires:

    1.  A canonical Python rocket configuration in ``6DOF_v4_pure/``
        whose ODE integrator + aero + propulsion + mass match the C++
        ``m13_py.sim.Simulator`` bit-for-bit (within 4 ULP).
    2.  Four scenarios run on both engines, producing matching CSVs.
    3.  Independent DAL-A reviewer attesting that the comparison
        protocol is sound and ULP ≤ 4 holds across every trajectory
        column.

Item 1 is *out of scope* for the JIHAD GNC software session — building
the parallel Python rocket is a separate engineering deliverable owed
to the DAL-A reviewer engagement. Item 2's C++ side IS in scope and is
what this script delivers.

WHAT THIS SCRIPT DOES
---------------------
For each of the four canonical scenarios — ``zero_cmd``, ``pid_step``,
``lqr_ramp``, ``apn_maneuvering`` — it:

    *   Builds the canonical default rocket (same one
        ``test_simulator_parity.py`` uses).
    *   Constructs the GNC backend stack from the scenario spec.
    *   Initialises with a frozen pos / vel / quat / omega.
    *   Runs the ``ClosedLoopRunner`` for the scenario's tick count.
    *   Writes every recorded simulator snapshot to a CSV with full
        ``%.17g`` precision (sufficient for round-trip of IEEE 754
        double).
    *   Adds one entry to ``data/golden/closed_loop/manifest.yaml``
        capturing: scenario id, dt, ticks, backend selections, initial
        state, target state, output path, SHA-256 of the CSV bytes.

The manifest is the artifact the DAL-A reviewer mirrors on the
``6DOF_v4_pure`` side. The CSVs are the regression anchor consumed by
``py_glue/tests/test_closed_loop_goldens.py`` — that test re-runs the
C++ side and asserts bit-exact reproduction.

USAGE
-----
    python tools/build_closed_loop_goldens.py
    python tools/build_closed_loop_goldens.py --check       # CI gate
    python tools/build_closed_loop_goldens.py --scenario pid_step

The ``--check`` flag re-generates each CSV in a tempdir and exits with
non-zero status if any byte differs from the on-disk golden — this is
the CI guard against accidental drift.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import math
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py_glue"))
sys.path.insert(0, str(ROOT / "py_glue" / "tests"))

import m13_py  # noqa: E402

# Re-use the canonical default rocket from the parity test fixture so
# that goldens are anchored to the SAME rocket every other test sees.
from test_simulator_parity import (  # noqa: E402
    make_actuator,
    make_aero,
    make_atmosphere,
    make_dynamics,
    make_flight_phase,
    make_mass_properties,
    make_propulsion,
    vertical_launch_quat,
)

GOLDEN_DIR = ROOT / "data" / "golden" / "closed_loop"
MANIFEST_PATH = GOLDEN_DIR / "manifest.yaml"


# ─────────────────────────────────────────────────────────────────────
# Scenario specification — every scenario is fully reconstructable from
# this dataclass + the canonical rocket fixture. Anything that lands
# in this struct is part of the reviewer-visible input contract.
# ─────────────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class TargetSpec:
    """Frozen ``TargetState`` spec — used by APN-style guidance laws.

    Fields mirror ``m13_py.gnc.TargetState`` 1:1 so the manifest can
    round-trip bit-exactly.
    """
    pos_ned: Tuple[float, float, float]
    vel_ned: Tuple[float, float, float]
    accel_ned: Tuple[float, float, float]
    moving: bool = False


@dataclasses.dataclass(frozen=True)
class ScenarioSpec:
    name: str
    dt: float                          # integration step (s)
    ticks: int                         # explicit tick count (overrides duration)
    nav_id: str
    guidance_id: str
    autopilot_id: str
    allocator_id: str
    init_pos_ned: Tuple[float, float, float]
    init_vel_ned: Tuple[float, float, float]
    init_quat:    Tuple[float, float, float, float]
    init_omega:   Tuple[float, float, float]
    target: Optional[TargetSpec]
    description: str

    @property
    def duration(self) -> float:
        return self.dt * self.ticks


# Vertical launch quaternion — pitch +90° (rocket pointing up in NED-z down).
_VLAUNCH_QUAT = tuple(vertical_launch_quat().tolist())


SCENARIOS: List[ScenarioSpec] = [
    # 1. Open-loop sanity. Passthrough every step → trajectory should be
    #    identical to legacy ``sim.run()`` because guidance + autopilot +
    #    allocator emit zeros. 200 ticks @ 1 ms = 0.2 s.
    ScenarioSpec(
        name="zero_cmd",
        dt=0.01, ticks=200,
        nav_id="truth",
        guidance_id="passthrough",
        autopilot_id="passthrough",
        allocator_id="ballistic-passthrough",
        init_pos_ned=(0.0, 0.0, 0.0),
        init_vel_ned=(0.0, 0.0, -50.0),
        init_quat=_VLAUNCH_QUAT,
        init_omega=(0.0, 0.0, 0.0),
        target=None,
        description=(
            "Open-loop sanity: passthrough chain emits zero command "
            "every tick. Trajectory driven exclusively by gravity + "
            "thrust + aerodynamics."
        ),
    ),
    # 2. Closed-loop step. PID-cascade autopilot with a passthrough
    #    guidance so the autopilot's reference is zero — the resulting
    #    trajectory exercises the controller's response to the natural
    #    body-rate disturbances from the integrator. 1000 ticks @ 1 ms
    #    = 1.0 s, well into burn (burn time = 6.0 s).
    ScenarioSpec(
        name="pid_step",
        dt=0.01, ticks=500,
        nav_id="truth",
        guidance_id="passthrough",
        autopilot_id="pid-cascade",
        allocator_id="ballistic-passthrough",
        init_pos_ned=(0.0, 0.0, 0.0),
        init_vel_ned=(0.0, 0.0, -50.0),
        init_quat=_VLAUNCH_QUAT,
        init_omega=(0.05, -0.03, 0.02),    # small body-rate seed
        target=None,
        description=(
            "Closed-loop PID-cascade with a small initial body-rate "
            "perturbation. Exercises rate damping path of the autopilot."
        ),
    ),
    # 3. LQR ramp. LQR controller + passthrough guidance + 1000 ticks.
    #    Same disturbance pattern as pid_step but driven by the LQR
    #    state-space gain.
    ScenarioSpec(
        name="lqr_ramp",
        dt=0.01, ticks=500,
        nav_id="truth",
        guidance_id="passthrough",
        autopilot_id="lqr",
        allocator_id="ballistic-passthrough",
        init_pos_ned=(0.0, 0.0, 0.0),
        init_vel_ned=(0.0, 0.0, -50.0),
        init_quat=_VLAUNCH_QUAT,
        init_omega=(0.0, 0.05, 0.0),       # ramp-style pitch perturbation
        target=None,
        description=(
            "Closed-loop LQR with a small pitch-rate perturbation. "
            "Exercises the state-space DARE-derived gain matrix."
        ),
    ),
    # 4. APN maneuvering. APN guidance + PID-cascade autopilot + a
    #    fixed (stationary) target 5 km downrange + 2 km altitude +
    #    a non-zero initial body rate so PID-cascade has authority
    #    over the fins (the accel-cmd → moment-cmd interface
    #    conversion lives in the autopilot, and PID-cascade tracks
    #    rate references rather than acceleration; the body-rate seed
    #    is what drives the fin deflection signal in this scenario.)
    ScenarioSpec(
        name="apn_maneuvering",
        dt=0.01, ticks=200,
        nav_id="truth",
        guidance_id="apn",
        autopilot_id="pid-cascade",
        allocator_id="ballistic-passthrough",
        init_pos_ned=(0.0, 0.0, 0.0),
        init_vel_ned=(0.0, 0.0, -50.0),
        init_quat=_VLAUNCH_QUAT,
        init_omega=(0.02, -0.04, 0.01),     # mild 3-axis perturbation
        target=TargetSpec(
            pos_ned=(5000.0, 500.0, -2000.0),    # 5 km north, 500 m east, 2 km up
            vel_ned=(0.0, 0.0, 0.0),
            accel_ned=(0.0, 0.0, 0.0),
            moving=False,
        ),
        description=(
            "APN guidance against a stationary target 5 km downrange + "
            "2 km altitude with a 3-axis body-rate perturbation seed. "
            "Exercises both APN's LOS-rate-driven accel command AND "
            "PID-cascade's rate-damping path simultaneously."
        ),
    ),
]


# ─────────────────────────────────────────────────────────────────────
# Simulator construction — the canonical default rocket. Identical to
# ``test_simulator_parity.build_simulator`` but pinned here so a future
# refactor of the parity helper cannot silently drift the goldens.
# ─────────────────────────────────────────────────────────────────────


def _build_simulator(spec: ScenarioSpec) -> Any:
    cfg = m13_py.sim.SimConfig()
    cfg.dt = spec.dt
    cfg.duration = spec.duration + spec.dt   # +1 dt slop so last tick logs
    cfg.history_min_dt = spec.dt              # log every tick — golden anchor
    cfg.stop_on_ground_impact = True
    mass = make_mass_properties()
    return m13_py.sim.Simulator(
        config=cfg,
        dynamics=make_dynamics(mass),
        atmosphere=make_atmosphere(),
        propulsion=make_propulsion(),
        aerodynamics=make_aero(),
        actuator=make_actuator(),
        flight_phase=make_flight_phase(),
    )


def _build_target(spec: TargetSpec) -> Any:
    t = m13_py.gnc.TargetState()
    t.pos_ned_launch = np.array(spec.pos_ned)
    t.has_pos_ned_launch = True
    t.vel_ned   = np.array(spec.vel_ned)
    t.accel_ned = np.array(spec.accel_ned)
    t.moving    = spec.moving
    return t


def _build_runner(sim: Any, spec: ScenarioSpec) -> Any:
    from m13_py.server.gnc_factories import (   # noqa: E402  local import
        build_navigation_backend, build_guidance_backend,
        build_autopilot_backend, build_allocator_backend,
    )
    nav = build_navigation_backend(spec.nav_id)
    guidance = build_guidance_backend(spec.guidance_id)
    autopilot = build_autopilot_backend(spec.autopilot_id, dt=spec.dt)
    allocator = build_allocator_backend(spec.allocator_id)

    target_obj = _build_target(spec.target) if spec.target else None
    return m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
        target=target_obj,
    )


# ─────────────────────────────────────────────────────────────────────
# Trajectory CSV writer — fixed schema. Adding / removing columns
# breaks the manifest hash and forces a reviewer-visible re-issue.
# ─────────────────────────────────────────────────────────────────────


CSV_COLUMNS = (
    "t",
    "pos_n", "pos_e", "pos_d",
    "vel_n", "vel_e", "vel_d",
    "qw", "qx", "qy", "qz",
    "omega_p", "omega_q", "omega_r",
    "mass",
    "fin_0", "fin_1", "fin_2", "fin_3",
    "altitude",
)


def _format_row(snapshot: Any) -> str:
    """Single CSV row formatted with %.17g per column."""
    pos = list(snapshot.pos_ned)
    vel = list(snapshot.vel_ned)
    q   = list(snapshot.quat)
    om  = list(snapshot.omega_body)
    fin = list(snapshot.fin_deflections)
    fields = (
        snapshot.t,
        pos[0], pos[1], pos[2],
        vel[0], vel[1], vel[2],
        q[0], q[1], q[2], q[3],
        om[0], om[1], om[2],
        snapshot.mass,
        fin[0], fin[1], fin[2], fin[3],
        snapshot.altitude,
    )
    assert len(fields) == len(CSV_COLUMNS), \
        "_format_row column count out of sync with CSV_COLUMNS"
    return ",".join(f"{x:.17g}" for x in fields)


def _trajectory_csv_bytes(scenario: ScenarioSpec) -> bytes:
    sim = _build_simulator(scenario)
    sim.initialize(
        np.array(scenario.init_pos_ned),
        np.array(scenario.init_vel_ned),
        np.array(scenario.init_quat),
        np.array(scenario.init_omega),
    )
    runner = _build_runner(sim, scenario)
    n_done = 0
    while n_done < scenario.ticks and runner.step():
        n_done += 1

    header = ",".join(CSV_COLUMNS) + "\n"
    body_rows = [_format_row(snap) for snap in sim.history]
    body = "\n".join(body_rows) + "\n"
    return (header + body).encode("utf-8")


# ─────────────────────────────────────────────────────────────────────
# Manifest — minimal YAML emitter (no PyYAML dep on the codegen path).
# ─────────────────────────────────────────────────────────────────────


def _emit_yaml_value(v: Any, indent: int) -> str:
    pad = " " * indent
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        if isinstance(v, float):
            return f"{v:.17g}"
        return str(v)
    if v is None:
        return "null"
    if isinstance(v, str):
        if any(c in v for c in ":#'\"") or v != v.strip():
            return '"' + v.replace('"', '\\"') + '"'
        return v
    if isinstance(v, (list, tuple)):
        if not v:
            return "[]"
        # Inline list for primitives, block list otherwise.
        if all(isinstance(x, (int, float, bool, str)) or x is None for x in v):
            return "[" + ", ".join(_emit_yaml_value(x, 0) for x in v) + "]"
        body = "\n".join(
            pad + "- " + _emit_yaml_value(x, indent + 2).lstrip()
            for x in v
        )
        return "\n" + body
    if isinstance(v, dict):
        if not v:
            return "{}"
        lines = []
        for k, vv in v.items():
            rendered = _emit_yaml_value(vv, indent + 2)
            if rendered.startswith("\n"):
                lines.append(f"{pad}{k}:{rendered}")
            else:
                lines.append(f"{pad}{k}: {rendered}")
        return "\n" + "\n".join(lines)
    raise TypeError(f"Unsupported YAML value type: {type(v).__name__}")


def _scenario_to_manifest_entry(spec: ScenarioSpec, csv_bytes: bytes) -> Dict[str, Any]:
    sha = hashlib.sha256(csv_bytes).hexdigest()
    initial_state = {
        "pos_ned":  list(spec.init_pos_ned),
        "vel_ned":  list(spec.init_vel_ned),
        "quat":     list(spec.init_quat),
        "omega_body": list(spec.init_omega),
    }
    target: Optional[Dict[str, Any]] = None
    if spec.target is not None:
        target = {
            "pos_ned":   list(spec.target.pos_ned),
            "vel_ned":   list(spec.target.vel_ned),
            "accel_ned": list(spec.target.accel_ned),
            "moving":    spec.target.moving,
        }
    return {
        "name": spec.name,
        "dt_s": spec.dt,
        "ticks": spec.ticks,
        "duration_s": spec.duration,
        "backends": {
            "navigation":  spec.nav_id,
            "guidance":    spec.guidance_id,
            "autopilot":   spec.autopilot_id,
            "allocation":  spec.allocator_id,
        },
        "initial_state": initial_state,
        "target": target,
        "csv_path": f"{spec.name}.csv",
        "csv_columns": list(CSV_COLUMNS),
        "sha256": sha,
        "description": spec.description,
    }


def _emit_manifest(entries: List[Dict[str, Any]]) -> bytes:
    header = (
        "# JIHAD — Track B closed-loop golden trajectories manifest.\n"
        "# Generated by tools/build_closed_loop_goldens.py — DO NOT HAND-EDIT.\n"
        "# @req SR-CTL-TB-005 SR-CTL-TB-007\n"
        "schema: jihad.tracks.b.closed_loop_goldens\n"
        "schema_version: 1.0.0\n"
        "rocket_fixture: py_glue/tests/test_simulator_parity.py::build_simulator (canonical)\n"
        "scenarios:"
    )
    body = _emit_yaml_value(entries, 2)
    return (header + body + "\n").encode("utf-8")


# ─────────────────────────────────────────────────────────────────────
# CLI entry points
# ─────────────────────────────────────────────────────────────────────


def generate(scenario_filter: Optional[str], target_dir: Path) -> Tuple[Dict[str, bytes], bytes]:
    """Build the requested goldens. Returns (csv_bytes_by_name, manifest_bytes)."""
    target_dir.mkdir(parents=True, exist_ok=True)
    csvs: Dict[str, bytes] = {}
    entries: List[Dict[str, Any]] = []
    for spec in SCENARIOS:
        if scenario_filter and spec.name != scenario_filter:
            continue
        csv_bytes = _trajectory_csv_bytes(spec)
        csvs[spec.name] = csv_bytes
        entries.append(_scenario_to_manifest_entry(spec, csv_bytes))
    manifest_bytes = _emit_manifest(entries)
    return csvs, manifest_bytes


def main() -> int:
    p = argparse.ArgumentParser(
        description="Generate the J-TB.7 closed-loop golden trajectories.")
    p.add_argument("--check", action="store_true",
                   help="Re-generate in-memory; exit non-zero if any "
                        "byte differs from the on-disk golden.")
    p.add_argument("--scenario",
                   help="Generate only this scenario (skip the rest).")
    args = p.parse_args()

    if args.check:
        csvs, manifest = generate(args.scenario, GOLDEN_DIR)
        ok = True
        for name, want in csvs.items():
            disk = GOLDEN_DIR / f"{name}.csv"
            if not disk.is_file():
                print(f"[FAIL] missing golden: {disk}")
                ok = False
                continue
            have = disk.read_bytes()
            if have != want:
                print(f"[FAIL] drift in {disk} "
                      f"(have {len(have)} B, want {len(want)} B, "
                      f"sha-have={hashlib.sha256(have).hexdigest()[:12]}, "
                      f"sha-want={hashlib.sha256(want).hexdigest()[:12]})")
                ok = False
        if MANIFEST_PATH.is_file():
            if MANIFEST_PATH.read_bytes() != manifest:
                print(f"[FAIL] manifest drift: {MANIFEST_PATH}")
                ok = False
        else:
            print(f"[FAIL] missing manifest: {MANIFEST_PATH}")
            ok = False
        if not ok:
            return 1
        print("[OK] every golden + manifest is in sync.")
        return 0

    csvs, manifest = generate(args.scenario, GOLDEN_DIR)
    for name, body in csvs.items():
        dst = GOLDEN_DIR / f"{name}.csv"
        dst.write_bytes(body)
        print(f"[OK] {dst} ({len(body)} bytes, "
              f"sha256={hashlib.sha256(body).hexdigest()[:12]})")
    if not args.scenario:
        # Only refresh the manifest on a full regeneration. Per-scenario
        # refresh would leave the manifest inconsistent with disk.
        MANIFEST_PATH.write_bytes(manifest)
        print(f"[OK] {MANIFEST_PATH} ({len(manifest)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
