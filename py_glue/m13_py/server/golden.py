"""Phase 11 J-11.2 — Fleet Golden Reference Suite endpoints.

Surfaces the manifest + per-scenario CSVs emitted by
``tools/generate_fleet_v2_golden.py`` to:

  * Stage 5 SuiteRunner    — picks a scenario id and feeds the CSV into
                              ``log_compare`` against a fresh sim run.
  * GcsCompareView         — overlays a real flight log on top of the
                              corresponding (rocket × pitch) golden.
  * Regression CI gate     — re-runs ``--check`` against the manifest's
                              SHA-256s; any drift fails the build.

Endpoints
---------

``GET  /api/golden/manifest``                — full manifest (rockets, pitches,
                                               sha256s, achieved apogees).
``GET  /api/golden/scenarios``               — concise scenario list (id +
                                               apogee + sha256[:12]).
``GET  /api/golden/{scenario_id}/log.csv``   — raw 101-column log download.
``GET  /api/golden/{scenario_id}/metadata``  — single manifest entry.
``POST /api/golden/verify``                  — re-hash on disk + diff against
                                               the manifest. Returns the
                                               problem list when SHAs drift.

The CSVs live under ``data/golden/fleet_v2/`` (regenerated against the
SSOT ``web/public/data/rocket_models/`` tree in Session 4 of the rocket-data
SSOT migration on 2026-05-19, superseding the legacy ``data/golden/fleet/``
6DOF baseline). The router never re-runs the simulator — that is the
generator's job; this is a read-only data plane.

The original v5.0 plan named the directory ``BA/`` after the legacy
``H/oc_p/Missiles/BA/`` reference rocket; renamed to ``fleet/`` on
2026-05-07 once the suite covered all 14 rockets, then again to
``fleet_v2/`` on 2026-05-19 once the v2 schema was the SSOT.

@req SR-LOG-001 SR-VER-010
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import auth  # noqa: F401 — keeps RBAC in scope for future hardening

# Match ``generate_fleet_v2_golden.GOLDEN_DIR`` semantics.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_GOLDEN_DIR = _REPO_ROOT / "data" / "golden" / "fleet_v2"
_MANIFEST_NAME = "manifest.json"

router = APIRouter(prefix="/api/golden", tags=["golden"])


# ---------------------------------------------------------------------------
# Configuration — overridable for tests (see ``set_golden_dir``)
# ---------------------------------------------------------------------------

_golden_dir = _DEFAULT_GOLDEN_DIR


def set_golden_dir(path: Path) -> None:
    """Override the on-disk location used by every endpoint.

    Tests use a tempdir + a synthetic manifest so they don't depend on the
    full ~40 MB suite being present.
    """
    global _golden_dir
    _golden_dir = path


def get_golden_dir() -> Path:
    """Read the currently-configured golden suite root."""
    return _golden_dir


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_manifest() -> Dict[str, Any]:
    path = _golden_dir / _MANIFEST_NAME
    if not path.is_file():
        raise HTTPException(
            status_code=503,
            detail=(
                f"Fleet Golden manifest is missing at {path}. "
                "Run `python3 tools/generate_fleet_v2_golden.py` to materialise it."
            ),
        )
    import json
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail=f"manifest is not valid JSON: {exc}")


def _scenario_index(manifest: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Map ``scenario_id → manifest entry`` for O(1) lookups."""
    return {entry["scenario_id"]: entry for entry in manifest.get("scenarios", [])}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------

class GoldenScenarioOut(BaseModel):
    """Single scenario row from the manifest."""
    scenario_id: str
    rocket_id: str
    rocket_yaml_path: str
    is_multi_stage: bool
    launch_pitch_deg: float
    launch_heading_deg: float
    duration_s: float
    dt: float
    history_min_dt: float
    initial_tw: float
    csv_filename: str
    sha256: str
    row_count: int
    final_t_s: float
    achieved_apogee_m: float
    final_altitude_m: float


class GoldenManifestOut(BaseModel):
    """Full manifest as the generator emits it."""
    schema_name: str = Field(..., alias="schema")  # avoid Pydantic 2 ``schema`` shadow
    schema_version: str
    column_count: int
    column_names: List[str]
    pitches_deg: List[float]
    rocket_count: int
    scenario_count: int
    scenarios: List[GoldenScenarioOut]

    model_config = {"populate_by_name": True}


class GoldenScenarioSummary(BaseModel):
    """Compact summary suitable for dropdowns / pickers."""
    scenario_id: str
    rocket_id: str
    launch_pitch_deg: float
    achieved_apogee_m: float
    row_count: int
    sha256_prefix: str = Field(..., min_length=12, max_length=12)


class GoldenScenariosListOut(BaseModel):
    pitches_deg: List[float]
    rocket_count: int
    scenario_count: int
    scenarios: List[GoldenScenarioSummary]


class GoldenVerifyProblem(BaseModel):
    scenario_id: str
    kind: str   # "missing_csv" | "sha256_drift"
    detail: str
    expected_sha256: Optional[str] = None
    actual_sha256: Optional[str] = None


class GoldenVerifyResult(BaseModel):
    ok: bool
    checked: int
    problems: List[GoldenVerifyProblem]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/manifest", response_model=GoldenManifestOut, response_model_by_alias=True)
def get_manifest() -> Dict[str, Any]:
    """Return the fleet golden manifest verbatim."""
    return _load_manifest()


@router.get("/scenarios", response_model=GoldenScenariosListOut)
def get_scenarios() -> GoldenScenariosListOut:
    """Compact scenario list — useful for picker UIs that don't need every
    column name + the full sha256."""
    manifest = _load_manifest()
    summaries = [
        GoldenScenarioSummary(
            scenario_id=s["scenario_id"],
            rocket_id=s["rocket_id"],
            launch_pitch_deg=s["launch_pitch_deg"],
            achieved_apogee_m=s["achieved_apogee_m"],
            row_count=s["row_count"],
            sha256_prefix=s["sha256"][:12],
        )
        for s in manifest.get("scenarios", [])
    ]
    return GoldenScenariosListOut(
        pitches_deg=manifest.get("pitches_deg", []),
        rocket_count=manifest.get("rocket_count", 0),
        scenario_count=manifest.get("scenario_count", len(summaries)),
        scenarios=summaries,
    )


@router.get("/{scenario_id}/metadata", response_model=GoldenScenarioOut)
def get_scenario_metadata(scenario_id: str) -> Dict[str, Any]:
    """Single manifest entry — 404 when the id is unknown."""
    manifest = _load_manifest()
    idx = _scenario_index(manifest)
    if scenario_id not in idx:
        raise HTTPException(status_code=404, detail=f"unknown scenario '{scenario_id}'")
    return idx[scenario_id]


@router.get("/{scenario_id}/log.csv")
def get_scenario_log(scenario_id: str) -> FileResponse:
    """Raw 101-column CSV download for a single scenario.

    Streamed directly from disk via FastAPI's :class:`FileResponse` so we
    never load the whole log into memory. Content-Type is ``text/csv`` and
    Content-Disposition forces a friendly filename.
    """
    manifest = _load_manifest()
    idx = _scenario_index(manifest)
    if scenario_id not in idx:
        raise HTTPException(status_code=404, detail=f"unknown scenario '{scenario_id}'")
    csv_path = _golden_dir / idx[scenario_id]["csv_filename"]
    if not csv_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"CSV missing on disk: {csv_path.name}",
        )
    return FileResponse(
        path=str(csv_path),
        media_type="text/csv",
        filename=csv_path.name,
    )


@router.post("/verify", response_model=GoldenVerifyResult)
def verify() -> GoldenVerifyResult:
    """Re-hash every CSV and diff against the manifest's pinned SHA-256s.

    This is the regression gate Stage 5 calls before flagging a build green.
    Returns ``ok=true`` only when every CSV is present and bit-identical.
    """
    manifest = _load_manifest()
    problems: List[GoldenVerifyProblem] = []
    checked = 0
    for entry in manifest.get("scenarios", []):
        checked += 1
        csv_path = _golden_dir / entry["csv_filename"]
        if not csv_path.is_file():
            problems.append(
                GoldenVerifyProblem(
                    scenario_id=entry["scenario_id"],
                    kind="missing_csv",
                    detail=f"missing on disk: {csv_path.name}",
                    expected_sha256=entry["sha256"],
                )
            )
            continue
        digest = _sha256_file(csv_path)
        if digest != entry["sha256"]:
            problems.append(
                GoldenVerifyProblem(
                    scenario_id=entry["scenario_id"],
                    kind="sha256_drift",
                    detail=(
                        f"expected {entry['sha256'][:12]}…, "
                        f"got {digest[:12]}…"
                    ),
                    expected_sha256=entry["sha256"],
                    actual_sha256=digest,
                )
            )
    return GoldenVerifyResult(
        ok=len(problems) == 0,
        checked=checked,
        problems=problems,
    )
