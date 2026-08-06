"""JIHAD — `/api/bench/*` FastAPI router (J-R5.0.5 + R5.0.10).

Backend-first: the UI in `web/src/views/bench/*` consumes only these
endpoints. No physics in the frontend.

Endpoints (R5.0):
  * `GET  /api/bench/list`             — registered benches + descriptions.
  * `GET  /api/bench/runs/{unit}`      — every run for a unit.
  * `GET  /api/bench/run/{unit}/{id}`  — a single bundle's metadata.
  * `GET  /api/bench/twin/state`       — Hardware Digital Twin state
                                         (consumed by HardwareTwinView 3D).

R5.1+ will add `POST /api/bench/<name>/start`, `GET /api/bench/<name>/status`
per-bench progress streams.

@req SR-BEN-001, SR-BEN-002, SR-BEN-003
"""

from __future__ import annotations

import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from . import bench_common as bc
from . import preflight_gate
from . import twin as twin_module
from ..auth import current_user


router = APIRouter(prefix="/api/bench", tags=["bench"])
preflight_router = APIRouter(prefix="/api/preflight", tags=["preflight"])


# ---------------------------------------------------------------------------
# Static registry of benches the dispatcher recognises.
# Mirror of `tools/bench_dispatcher.BENCHES` (kept in lock-step in tests).
# ---------------------------------------------------------------------------
_REGISTRY = [
    {
        "id": "noop",
        "name": "noop",
        "title": "Noop reference",
        "description": "Reference bench — exercises infra only (R5.0 acceptance gate).",
        "phase": "R5.0",
        "dal": "B",
        "status": "available",
        "layers": [1],
    },
    # R5.1+ entries arrive as their phases land. They are *declared*
    # here with status="planned" so the UI shows them grey-out.
    {
        "id": "property",
        "name": "property",
        "title": "Mathematical laws",
        "description": "Hypothesis property tests over math foundations.",
        "phase": "R5.10",
        "dal": "B",
        "status": "planned",
        "layers": [1],
    },
    {
        "id": "direct",
        "name": "direct",
        "title": "Servo baseline",
        "description": "PC → CAN → servo, no FC, no sim.",
        "phase": "R5.1",
        "dal": "B",
        "status": "planned",
        "layers": [5],
    },
    {
        "id": "sensor",
        "name": "sensor",
        "title": "Sensor characterization",
        "description": "Allan + frame + FFT + dynamic range.",
        "phase": "R5.2",
        "dal": "B",
        "status": "planned",
        "layers": [5],
    },
    {
        "id": "pil",
        "name": "pil",
        "title": "Processor-in-Loop",
        "description": "Real FC + fake sensors via USB-CDC.",
        "phase": "R5.3",
        "dal": "B",
        "status": "planned",
        "layers": [1, 2, 3, 4],
    },
    {
        "id": "lab",
        "name": "lab",
        "title": "SITL + real servos",
        "description": "Host-side MPC driving real CAN servos.",
        "phase": "R5.4",
        "dal": "B",
        "status": "planned",
        "layers": [1, 2, 5],
    },
    {
        "id": "ground",
        "name": "ground",
        "title": "Full static integration",
        "description": "FC + sensors + servos + EKF + MPC, motor inert.",
        "phase": "R5.5",
        "dal": "B",
        "status": "planned",
        "layers": [1, 2, 3, 4, 5, 6],
    },
    {
        "id": "e2e_latency",
        "name": "e2e_latency",
        "title": "End-to-end latency",
        "description": "Solenoid tap injector + logic analyzer.",
        "phase": "R5.6",
        "dal": "B",
        "status": "planned",
        "layers": [3, 4, 5],
    },
    {
        "id": "scheduler_jitter",
        "name": "scheduler_jitter",
        "title": "Scheduler jitter",
        "description": "RTOS determinism under load.",
        "phase": "R5.8",
        "dal": "B",
        "status": "planned",
        "layers": [3],
    },
    {
        "id": "thermal_stress",
        "name": "thermal_stress",
        "title": "Thermal stress",
        "description": "MPC under thermal throttling.",
        "phase": "R5.7",
        "dal": "B",
        "status": "planned",
        "layers": [3, 4, 5],
    },
    {
        "id": "watchdog",
        "name": "watchdog",
        "title": "Watchdog crash matrix",
        "description": "Fault injection + recovery timing.",
        "phase": "R5.9",
        "dal": "A",
        "status": "planned",
        "layers": [3, 4, 5],
    },
    {
        "id": "preflight_gate",
        "name": "preflight_gate",
        "title": "Pre-flight aggregator",
        "description": "10-gate bundle aggregator + Flight Authority sign.",
        "phase": "R5.11",
        "dal": "A",
        "status": "planned",
        "layers": [7, 8],
    },
]


@router.get("/list")
def list_benches() -> List[dict]:
    """Catalogue every bench the dispatcher can run.

    Returns id, title, description, phase, DAL, status (available/planned),
    and the architectural layers each bench exercises. Drives the UI's
    BenchCard list and the GcsPreflightView gates.
    """
    return list(_REGISTRY)


# ---------------------------------------------------------------------------
# Bundle browsing
# ---------------------------------------------------------------------------
@router.get("/runs/{unit_serial}")
def list_runs(unit_serial: str) -> List[dict]:
    """Return every bench bundle belonging to a unit, newest first."""
    base = bc.artifact_root() / unit_serial
    if not base.is_dir():
        return []
    out: List[dict] = []
    for run_dir in sorted(base.iterdir()):
        if not run_dir.is_dir():
            continue
        try:
            bundle = bc.load_bundle(run_dir)
        except Exception:  # noqa: BLE001 — skip malformed bundles  # allow-silent-except: DAL-C bench — skip malformed run dirs (J-R7.7.0)
            continue
        out.append({
            "run_id": bundle.metadata.run_id,
            "bench": bundle.metadata.bench,
            "verdict": bundle.metadata.verdict,
            "started_utc": bundle.metadata.started_utc,
            "finished_utc": bundle.metadata.finished_utc,
            "artifact_sha256": bundle.metadata.artifact_sha256,
            "signed": bundle.metadata.signature is not None,
        })
    out.sort(key=lambda r: r["finished_utc"], reverse=True)
    return out


@router.get("/run/{unit_serial}/{run_id}")
def get_run(unit_serial: str, run_id: str) -> dict:
    """Return the metadata + verify status for a single bundle."""
    base = bc.artifact_root() / unit_serial / run_id
    if not base.is_dir():
        raise HTTPException(status_code=404, detail="bundle not found")
    bundle = bc.load_bundle(base)
    ok, reason = bc.verify_bundle(bundle)
    return {
        "metadata": bundle.metadata.model_dump(),
        "data_csv_path": bundle.data_csv_path,
        "metrics_json_path": bundle.metrics_json_path,
        "verify_ok": ok,
        "verify_reason": reason,
    }


@router.get("/run/{unit_serial}/{run_id}/metrics")
def get_run_metrics(unit_serial: str, run_id: str) -> dict:
    """Return parsed metrics.json for a bundle (for the deep-dive view)."""
    base = bc.artifact_root() / unit_serial / run_id
    metrics_path = base / bc.METRICS_JSON_NAME
    if not metrics_path.is_file():
        raise HTTPException(status_code=404, detail="metrics.json missing")
    try:
        return json.loads(metrics_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail=f"corrupt metrics.json: {exc}")


# ---------------------------------------------------------------------------
# Hardware Digital Twin (J-R5.0.10)
# ---------------------------------------------------------------------------
@router.get("/twin/state")
def get_twin_state(
    bench: Optional[str] = Query(None, description="Filter by active bench id"),
    unit_serial: Optional[str] = Query(None, description="Optional unit context"),
) -> dict:
    """Return the canonical TwinState describing every component on the bench.

    See `web/src/lib/twin/twin_state.ts` for the matching TypeScript
    schema. Re-emitting on every poll/SSE tick is acceptable in R5.0 —
    the payload is small (~1.5 KB).
    """
    state = twin_module.compose_twin_state(bench=bench, unit_serial=unit_serial)
    return state.model_dump()


# ---------------------------------------------------------------------------
# Pre-flight gate aggregator (R5.11)
# ---------------------------------------------------------------------------
@preflight_router.get("/gates/status")
def get_gates_status(
    unit: str = Query(..., description="unit serial"),
    stage: preflight_gate.FlightStage = Query(
        preflight_gate.FlightStage.STATIC_FIRE,
        description="flight stage to evaluate against",
    ),
) -> dict:
    """Walk the bench tree for `unit`, return per-gate status + GO/NO-GO."""
    evaluation = preflight_gate.evaluate_gates(unit, stage)
    return evaluation.model_dump()


class FlightCertRequest(BaseModel):
    unit_serial: str
    flight_stage: preflight_gate.FlightStage


@preflight_router.post("/flight_cert")
def post_flight_cert(
    body: FlightCertRequest,
    actor: str = Depends(current_user),
) -> dict:
    """Issue a signed flight certificate iff the gate evaluates to GO.

    Always writes an audit row first; raises 412 (Precondition Failed)
    when the gate refuses, returning the full breakdown so the UI can
    show the operator *why* the launch is blocked.
    """
    try:
        cert = preflight_gate.issue_flight_cert(
            body.unit_serial, body.flight_stage, actor
        )
    except preflight_gate.FlightCertRefused as exc:
        raise HTTPException(status_code=412, detail=exc.args[0])
    return cert.model_dump()
