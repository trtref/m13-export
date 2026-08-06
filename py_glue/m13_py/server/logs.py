"""Phase 11 J-11.4.2 — Statistical flight-log comparator endpoint.

Surfaces ``tools.log_compare.compare_logs`` over HTTP so that:

  * Stage 5 SuiteRunner       — diff a fresh sim run against a Fleet Golden CSV.
  * GcsCompareView (Stage 4+) — overlay a real flight log on top of the
                                 corresponding (rocket × pitch) golden using
                                 the same v5.0 §C.3 tolerance bands the CI
                                 regression gate already uses.
  * Engineering smoke tests   — quick "are these two runs identical?" check
                                 from a notebook without invoking the CLI.

Endpoints (router prefix ``/api/logs``)
---------------------------------------

``POST /api/logs/compare`` — body =
    ``{
        "log_a": <LogSource>,
        "log_b": <LogSource>,
        "tolerance": { "<group>": { "abs": float, "rel": float } } | null
     }``

  ``<LogSource>`` is a discriminated union (``kind`` field):

      * ``{"kind": "inline_csv",      "csv": "..."}`` — raw 101-col CSV text
      * ``{"kind": "golden_scenario", "scenario_id": "..."}`` — pinned fleet
        golden run (resolved via the same on-disk path the ``/api/golden/*``
        router uses; respects ``set_golden_dir`` overrides).

  Response: a serialised :class:`tools.log_compare.CompareReport` (one row
  per column, plus the rolled-up ``passed``/``error_count``/``schema_match``
  flags).

The endpoint never mutates state; tolerances are advisory and default to
the ``DEFAULT_TOLERANCE`` baked into ``log_compare.py``.

@req SR-LOG-001
@req SR-VER-010
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Annotated, Dict, List, Literal, Optional, Union

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

# ``tools/`` lives at the repo root. parents[3] climbs from
# ``server/logs.py`` → ``m13_py/`` → ``py_glue/`` → repo root.
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.log_compare import (  # noqa: E402  (import after sys.path tweak)
    DEFAULT_TOLERANCE,
    ToleranceProfile,
    compare_logs,
)

from . import golden as golden_mod  # noqa: E402

router = APIRouter(prefix="/api/logs", tags=["logs"])


# ---------------------------------------------------------------------------
# Request schemas (Pydantic 2)
# ---------------------------------------------------------------------------


class InlineCsvSource(BaseModel):
    """Raw CSV text uploaded by the caller (e.g. the simulator's last run)."""

    kind: Literal["inline_csv"] = "inline_csv"
    csv: str = Field(
        ...,
        min_length=1,
        description="Full 101-col CSV including the header row.",
    )


class GoldenScenarioSource(BaseModel):
    """Pinned Fleet Golden scenario, resolved against ``set_golden_dir``."""

    kind: Literal["golden_scenario"] = "golden_scenario"
    scenario_id: str = Field(..., min_length=1)


# Discriminated union keeps the wire schema flat + the OpenAPI doc readable.
LogSource = Annotated[
    Union[InlineCsvSource, GoldenScenarioSource],
    Field(discriminator="kind"),
]


class TolerancePayload(BaseModel):
    """Per-group ``(abs, rel)`` override. Both must be ≥ 0."""

    abs: float = Field(..., ge=0.0)
    rel: float = Field(..., ge=0.0)


class CompareRequest(BaseModel):
    log_a: LogSource
    log_b: LogSource
    tolerance: Optional[Dict[str, TolerancePayload]] = None


# ---------------------------------------------------------------------------
# Response schemas — mirror ``tools.log_compare.{ColumnReport,CompareReport}``
# but expose only the fields the UI actually needs (drops local file paths).
# ---------------------------------------------------------------------------


class ColumnReportOut(BaseModel):
    column: str
    group: str
    op: Literal["match", "gap", "sanity"]
    passed: bool
    n_rows: int
    max_abs: float
    rms: float
    rel_p99: float
    note: str = ""


class CompareReportOut(BaseModel):
    schema_match: bool
    n_rows_a: int
    n_rows_b: int
    columns: List[ColumnReportOut]
    error_count: int
    warning_count: int
    passed: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_golden_csv(scenario_id: str) -> Path:
    """Look up the on-disk CSV for a Fleet Golden scenario.

    Mirrors ``golden.get_scenario_log`` but returns a ``Path`` instead of
    a streaming response so we can hand it to ``compare_logs``. Re-uses the
    same ``set_golden_dir`` override mechanism the golden router uses.
    """
    golden_dir = golden_mod.get_golden_dir()
    manifest_path = golden_dir / "manifest.json"
    if not manifest_path.is_file():
        raise HTTPException(
            status_code=503,
            detail=(
                f"Fleet Golden manifest is missing at {manifest_path}. "
                "Run `python3 tools/generate_fleet_v2_golden.py` to materialise it."
            ),
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=500, detail=f"manifest is not valid JSON: {exc}"
        )

    for entry in manifest.get("scenarios", []):
        if entry.get("scenario_id") == scenario_id:
            csv_path = golden_dir / entry["csv_filename"]
            if not csv_path.is_file():
                raise HTTPException(
                    status_code=404,
                    detail=f"CSV missing on disk: {csv_path.name}",
                )
            return csv_path
    raise HTTPException(
        status_code=404, detail=f"unknown scenario '{scenario_id}'"
    )


def _materialise_source(source: LogSource, tmpdir: Path, label: str) -> Path:
    """Resolve a :class:`LogSource` to an on-disk CSV path.

    Inline payloads are written into ``tmpdir`` so ``compare_logs`` can
    read them via the regular CSV path API. Golden scenarios resolve via
    :func:`_resolve_golden_csv`.
    """
    if isinstance(source, InlineCsvSource):
        out = tmpdir / f"{label}.csv"
        out.write_text(source.csv, encoding="utf-8")
        return out
    if isinstance(source, GoldenScenarioSource):
        return _resolve_golden_csv(source.scenario_id)
    raise HTTPException(  # pragma: no cover — Pydantic guards this earlier
        status_code=400, detail=f"unsupported log source kind on '{label}'"
    )


def _merge_tolerance(
    overrides: Optional[Dict[str, TolerancePayload]],
) -> Dict[str, ToleranceProfile]:
    """Layer caller overrides on top of ``DEFAULT_TOLERANCE``.

    Unknown group names are rejected so a typo (`"hi"` instead of
    `"high"`) doesn't silently fall through to the default profile.
    """
    if not overrides:
        return DEFAULT_TOLERANCE
    merged = dict(DEFAULT_TOLERANCE)
    for group, payload in overrides.items():
        if group not in DEFAULT_TOLERANCE:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"unknown tolerance group '{group}'. Allowed: "
                    f"{sorted(DEFAULT_TOLERANCE.keys())}"
                ),
            )
        merged[group] = ToleranceProfile(abs=payload.abs, rel=payload.rel)
    return merged


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.post("/compare", response_model=CompareReportOut)
def compare(req: CompareRequest) -> CompareReportOut:
    """Run :func:`tools.log_compare.compare_logs` over the two sources.

    Schema mismatches are returned with HTTP 200 + ``schema_match=False``
    so the UI can surface a friendly diff instead of an error toast.
    """
    tol = _merge_tolerance(req.tolerance)

    with tempfile.TemporaryDirectory(prefix="jihad_logs_compare_") as td:
        tmpdir = Path(td)
        path_a = _materialise_source(req.log_a, tmpdir, "log_a")
        path_b = _materialise_source(req.log_b, tmpdir, "log_b")

        report = compare_logs(path_a, path_b, tolerance=tol)

    return CompareReportOut(
        schema_match=report.schema_match,
        n_rows_a=report.n_rows_a,
        n_rows_b=report.n_rows_b,
        columns=[
            ColumnReportOut(
                column=c.column,
                group=c.group,
                op=c.op,  # type: ignore[arg-type]
                passed=c.passed,
                n_rows=c.n_rows,
                max_abs=c.max_abs,
                rms=c.rms,
                rel_p99=c.rel_p99,
                note=c.note,
            )
            for c in report.columns
        ],
        error_count=report.error_count,
        warning_count=report.warning_count,
        passed=report.passed,
    )
