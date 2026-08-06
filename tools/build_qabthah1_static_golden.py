#!/usr/bin/env python3
"""J-GNC-GAIN-SCHEDULING-MASTER · Session 0 step 1 — Qabthah1 Static golden.

Plan: ``GAIN_SCHEDULING_MASTER_PLAN.md`` §2 (line 127) + §12 Session 0 step 1.

CONTEXT
-------
The gain-scheduling master plan freezes the **Static catalog PID** path for
Qabthah1 as a golden regression anchor. This is NOT a hand-built rocket: it is
the catalog's own ``rocket_properties.yaml`` routed through the PRODUCTION
projection (``catalog_scenarios.build_catalog_scenario`` +
``scenario_run_builder.build_run_request``) then flown through the C++ 6-DOF
core via the live ``POST /api/runs`` endpoint — the exact path the operator
takes. A bare preset is forbidden (the memory contract requires the full
request via ``build_run_request()``).

The frozen facts (Rule #36 honest KPIs):

  * the catalog drops to **Static explicitly** — ``build_run_request`` resolves
    ``gain_schedule_enabled = False`` (the ``recommended_gnc`` block carries
    ``control_tuning`` and NO ``control_gain_table``), and
  * the static controller is **roll-off** — ``control_params.kp_pitch = 8.0``
    with ``{kp,ki,kd,k_att}_roll = 0`` (Cll≈0 zero roll authority), and
  * the resulting 6-DOF trajectory + KPIs are **deterministic** (Rule #20 —
    same request → bit-identical response physics across repeated runs).

PROVENANCE TAG
--------------
The golden was previously blocked behind the J-ATM-UNIFY sequencing contract
(T3): the atmosphere-unification work shifts every guided run (the allocator
reads air data via ``derive_scheduler_air_data``). J-ATM-UNIFY closed fully
(Phases 0→6, 2026-07-14), so this golden is frozen on the UNIFIED air-data
path (physics profile table, not the rigid ``exp(-h/8500)``). The old
"pre-ATM v1" provisional tag is retired — this is the running canonical.

WHAT IS FROZEN
--------------
Only the **physics-relevant** response subset is frozen (the request snapshot
hash + timestamp legitimately differ per call and are excluded, matching the
production Auto==Static contract test). The subset is:

    steps, final_time, max_altitude, peak_q_pa, peak_lateral_g,
    flight_phase_final, miss, trajectory

The golden stores the scalar KPIs in clear text (human-readable regression
signal) plus a SHA-256 over the canonical JSON of the full subset (bit-exact
anchor including the complete sampled trajectory).

USAGE
-----
    python tools/build_qabthah1_static_golden.py            # write
    python tools/build_qabthah1_static_golden.py --check    # CI gate
    python tools/build_qabthah1_static_golden.py --print    # dump, no write

``--check`` re-runs the catalog → build_run_request → /api/runs path and exits
non-zero if any frozen physics byte differs from the on-disk golden.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py_glue"))

ROCKET_ID = "Qabthah1"
GOLDEN_DIR = ROOT / "data" / "golden" / "gain_schedule"
GOLDEN_PATH = GOLDEN_DIR / "qabthah1_static.json"

# The physics-relevant response subset (excludes the per-call request snapshot
# hash + timestamp, which legitimately differ — same exclusion the production
# Auto==Static contract test uses).
_PHYSICS_KEYS = (
    "steps",
    "final_time",
    "max_altitude",
    "peak_q_pa",
    "peak_lateral_g",
    "flight_phase_final",
    "miss",
    "trajectory",
)


def _canonical(obj: Any) -> str:
    """Deterministic JSON encoding used for the SHA-256 anchor."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(obj: Any) -> str:
    return hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()


def build_static_run() -> Tuple[Any, Dict[str, Any]]:
    """Return ``(run_request, run_response_body)`` for the Qabthah1 static path.

    Uses the production catalog projection + the live ``/api/runs`` endpoint so
    a drift here is unambiguous (catalog data or core, never a probe script).
    """
    from fastapi.testclient import TestClient

    from m13_py.server.app import create_app
    from m13_py.server import scenario_run_builder
    from m13_py.server.catalog_scenarios import (
        CatalogScenarioCreate,
        build_catalog_scenario,
    )

    scenario = build_catalog_scenario(
        ROCKET_ID, CatalogScenarioCreate(mode="customize")
    )
    req = scenario_run_builder.build_run_request(scenario)

    client = TestClient(create_app())
    payload = req.model_dump(by_alias=True, exclude_none=True)
    resp = client.post("/api/runs", json=payload)
    if resp.status_code != 200:
        raise RuntimeError(
            f"Qabthah1 static run failed: HTTP {resp.status_code}: {resp.text}"
        )
    return req, resp.json()


def build_golden() -> Dict[str, Any]:
    """Build the golden dict from a fresh static run."""
    req, body = build_static_run()
    request_payload = req.model_dump(mode="json", by_alias=True, exclude_none=True)

    # Request-side invariants (the Static-explicit + roll-off contract).
    cp = req.control_params
    if req.gain_schedule_enabled is not False:
        raise RuntimeError(
            "Qabthah1 catalog must resolve gain_schedule_enabled=False "
            f"(Static explicit); got {req.gain_schedule_enabled!r}"
        )

    physics = {k: body.get(k) for k in _PHYSICS_KEYS}
    miss = physics["miss"] or {}

    return {
        "schema_version": 1,
        "id": "J-GNC-GAIN-SCHEDULING-MASTER/session-0/qabthah1-static",
        "rocket_id": ROCKET_ID,
        "gain_mode": "static",
        "provenance": "canonical (frozen on the unified air-data path after "
        "J-ATM-UNIFY Phases 0-6 closed 2026-07-14; supersedes the provisional "
        "pre-ATM v1 tag)",
        "generator": "tools/build_qabthah1_static_golden.py",
        "plan_ref": "GAIN_SCHEDULING_MASTER_PLAN.md §12 Session 0 step 1 (G0)",
        "path": "catalog rocket_properties.yaml -> build_catalog_scenario "
        "-> build_run_request -> POST /api/runs -> C++ 6-DOF core",
        # The request-side contract this golden documents (Rule #36).
        "request_contract": {
            "payload_sha256": _sha256(request_payload),
            "gain_schedule_enabled": req.gain_schedule_enabled,
            "control_backend": req.control_backend,
            "kp_pitch": cp.kp_pitch,
            "kp_roll": cp.kp_roll,
            "ki_roll": cp.ki_roll,
            "kd_roll": cp.kd_roll,
            "k_att_roll": cp.k_att_roll,
            "alt_hold_ki": cp.alt_hold_ki,
            "alt_hold_kd": cp.alt_hold_kd,
            "alt_hold_d_term_clamp_rad": cp.alt_hold_d_term_clamp_rad,
            "alt_hold_k_rate_damp": cp.alt_hold_k_rate_damp,
        },
        # Human-readable KPI regression signal (Rule #36 honest metrics).
        "kpis": {
            "steps": physics["steps"],
            "final_time_s": physics["final_time"],
            "max_altitude_m": physics["max_altitude"],
            "peak_q_pa": physics["peak_q_pa"],
            "peak_lateral_g": physics["peak_lateral_g"],
            "flight_phase_final": physics["flight_phase_final"],
            "miss_metric_kind": miss.get("metric_kind"),
            "miss_intercepted": miss.get("intercepted"),
            "miss_distance_m": miss.get("miss_distance_m"),
            "miss_min_range_m": miss.get("min_range_m"),
            "miss_success_radius_m": miss.get("success_radius_m"),
            "miss_hit": miss.get("hit"),
            "miss_target_radius_m": miss.get("target_radius_m"),
            "miss_physical_hit": miss.get("physical_hit"),
            "trajectory_samples": len(physics["trajectory"] or []),
        },
        # Bit-exact anchors (Rule #20). The trajectory hash pins every sample;
        # physics hash pins the whole subset (scalars + miss + trajectory).
        "trajectory_sha256": _sha256(physics["trajectory"]),
        "physics_sha256": _sha256(physics),
    }


def load_golden() -> Dict[str, Any]:
    return json.loads(GOLDEN_PATH.read_text())


def write_golden(golden: Dict[str, Any]) -> None:
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    GOLDEN_PATH.write_text(json.dumps(golden, indent=2, ensure_ascii=False) + "\n")


def _drift(fresh: Dict[str, Any], frozen: Dict[str, Any]) -> list[str]:
    """Return the list of drifted frozen fields (ignores provenance prose)."""
    drifts: list[str] = []
    for key in ("trajectory_sha256", "physics_sha256", "request_contract", "kpis"):
        if fresh.get(key) != frozen.get(key):
            drifts.append(key)
    return drifts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="CI gate: fail on drift")
    g.add_argument("--print", action="store_true", help="dump golden, no write")
    args = ap.parse_args()

    fresh = build_golden()

    if args.print:
        print(json.dumps(fresh, indent=2, ensure_ascii=False))
        return 0

    if args.check:
        if not GOLDEN_PATH.exists():
            print(f"MISSING golden {GOLDEN_PATH} — run without --check", file=sys.stderr)
            return 1
        frozen = load_golden()
        drifts = _drift(fresh, frozen)
        if drifts:
            print(f"DRIFT in Qabthah1 static golden: {drifts}", file=sys.stderr)
            print(f"  frozen physics_sha256 = {frozen.get('physics_sha256')}", file=sys.stderr)
            print(f"  fresh  physics_sha256 = {fresh.get('physics_sha256')}", file=sys.stderr)
            return 1
        print(f"OK: Qabthah1 static golden reproduces (physics_sha256={fresh['physics_sha256'][:16]}…)")
        return 0

    write_golden(fresh)
    print(f"wrote {GOLDEN_PATH}")
    print(f"  steps={fresh['kpis']['steps']} miss={fresh['kpis']['miss_distance_m']:.6f} m "
          f"hit={fresh['kpis']['miss_hit']}")
    print(f"  physics_sha256={fresh['physics_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
