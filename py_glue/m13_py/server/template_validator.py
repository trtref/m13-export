"""Phase 10 — Template Validator REST endpoint.

Wraps the C++ ``jihad::templates::validate_template`` clause runner
(C1..C14) behind a single ``POST /api/template/validate`` endpoint. Used by
Stage 1 wizard pages to render live PASS/WARN/FAIL badges as the user fills
in the design.

The Pydantic ``TemplateInputDTO`` mirrors the C++ ``TemplateInput`` struct
field-for-field so the Vue client can submit the live draft without any
intermediate transformation step.

@req SR-MIS-011 SR-DES-001
"""
from __future__ import annotations

from typing import List, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

import m13_py


router = APIRouter(prefix="/api/template", tags=["template"])


# ---------------------------------------------------------------------------
# Wire format — matches `jihad::templates::TemplateInput` 1:1.
# ---------------------------------------------------------------------------

class TemplateInputDTO(BaseModel):
    name: str = ""
    family: str = ""
    stages: int = 1

    mass_dry: float = 0.0
    mass_propellant: float = 0.0

    Ixx_full: float = 0.0
    Iyy_full: float = 0.0
    Izz_full: float = 0.0
    Ixy_full: float = 0.0
    Ixz_full: float = 0.0
    Iyz_full: float = 0.0
    Ixx_empty: float = 0.0
    Iyy_empty: float = 0.0
    Izz_empty: float = 0.0

    xcg_full: float = 0.0
    xcg_empty: float = 0.0

    S_ref: float = 0.0
    L_ref: float = 0.0
    D_body: float = 0.0

    xcp_full: float = 0.0
    xcp_empty: float = 0.0

    thrust_times_s: List[float] = Field(default_factory=list)
    thrust_newton: List[float] = Field(default_factory=list)
    burn_time_s: float = 0.0

    fin_count: int = 0
    actuator_count: int = 0

    loop_rate_hz: float = 100.0
    dt_sim_s: float = 0.01
    duration_s: float = 30.0

    frame_ned_declared: bool = True
    frame_body_declared: bool = True

    seeker_enabled: bool = False
    seeker_kind: str = ""


class ClauseResultDTO(BaseModel):
    clause_id: int
    severity: Literal["info", "warning", "error"]
    code: str
    message: str


class TemplateValidationReportDTO(BaseModel):
    valid: bool
    error_count: int
    warning_count: int
    info_count: int
    results: List[ClauseResultDTO]


# ---------------------------------------------------------------------------
# Conversion helpers
# ---------------------------------------------------------------------------

def _dto_to_native(dto: TemplateInputDTO) -> "m13_py.templates.TemplateInput":
    """Copy a Pydantic DTO into the C++ `TemplateInput` struct."""
    out = m13_py.templates.TemplateInput()
    for field in dto.model_fields:
        setattr(out, field, getattr(dto, field))
    return out


_SEVERITY_NAME = {
    m13_py.templates.ClauseSeverity.Info: "info",
    m13_py.templates.ClauseSeverity.Warning: "warning",
    m13_py.templates.ClauseSeverity.Error: "error",
}


def _native_report_to_dto(rep) -> TemplateValidationReportDTO:
    return TemplateValidationReportDTO(
        valid=rep.valid,
        error_count=rep.error_count,
        warning_count=rep.warning_count,
        info_count=rep.info_count,
        results=[
            ClauseResultDTO(
                clause_id=r.clause_id,
                severity=_SEVERITY_NAME[r.severity],
                code=r.code,
                message=r.message,
            )
            for r in rep.results
        ],
    )


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------

@router.post("/validate", response_model=TemplateValidationReportDTO)
def validate_template(dto: TemplateInputDTO) -> TemplateValidationReportDTO:
    """Run all 14 clauses against ``dto`` and return the report.

    The C++ validator is deterministic and allocation-bounded; this route
    is safe to call on every keystroke from the UI.
    """
    native_input = _dto_to_native(dto)
    native_report = m13_py.templates.validate_template(native_input)
    return _native_report_to_dto(native_report)
