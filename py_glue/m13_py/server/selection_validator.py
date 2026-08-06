"""R7.4.4 — Selection validator: checks rocket + board + algorithm compatibility.

Validates that a (rocket, board, algorithms) triple is profile-compatible
before the operator proceeds to build.  The board's ``profile`` (mcu /
linux / accelerated) is read from its ``board.yaml`` manifest, and each
algorithm's ``applicable_profiles`` / ``excluded_from_profiles`` fields
are checked against that profile.

@req SR-SELECTION-VALIDATOR-001
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import yaml
from fastapi import APIRouter
from pydantic import BaseModel, Field

router = APIRouter(
    prefix="/api/design/simulation-scenarios",
    tags=["design-simulation-scenarios"],
)

REPO_ROOT = Path(__file__).resolve().parents[3]


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------
class ValidateSelectionRequest(BaseModel):
    rocket_id: str = Field(..., min_length=1)
    board_id: str = Field(..., min_length=1)
    algorithms: Dict[str, str] = Field(default_factory=dict)


class ValidationIssue(BaseModel):
    field: str
    message: str


class ValidateSelectionResponse(BaseModel):
    valid: bool
    errors: List[ValidationIssue]
    warnings: List[ValidationIssue]


# ---------------------------------------------------------------------------
# Manifest loading + lookup
# ---------------------------------------------------------------------------
_MANIFEST_CACHE: Optional[Dict[str, dict]] = None


def _load_manifests() -> Dict[str, dict]:
    global _MANIFEST_CACHE
    if _MANIFEST_CACHE is not None:
        return _MANIFEST_CACHE

    index: Dict[str, dict] = {}
    deps_root = REPO_ROOT / "core_cpp" / "src"
    for path in sorted(deps_root.rglob("*.deps.yaml")):
        with open(path) as f:
            data = yaml.safe_load(f)
        if data and "algorithm" in data:
            index[data["algorithm"]] = data

    _MANIFEST_CACHE = index
    return index


def _find_manifest(algo_id: str) -> Optional[dict]:
    index = _load_manifests()
    if algo_id in index:
        return index[algo_id]
    for key in sorted(index.keys()):
        if key.startswith(algo_id + "_") or key.startswith(algo_id):
            return index[key]
    return None


def _load_board_profile(board_id: str) -> Optional[str]:
    board_path = REPO_ROOT / "embedded" / "boards" / board_id / "board.yaml"
    if not board_path.is_file():
        return None
    with open(board_path) as f:
        data = yaml.safe_load(f)
    return data.get("profile") if data else None


# ---------------------------------------------------------------------------
# Core validation (usable from tests without HTTP)
# ---------------------------------------------------------------------------
def validate_selection(
    rocket_id: str,
    board_id: str,
    algorithms: Dict[str, str],
    *,
    board_profile_override: Optional[str] = None,
) -> ValidateSelectionResponse:
    errors: List[ValidationIssue] = []
    warnings: List[ValidationIssue] = []

    profile = board_profile_override or _load_board_profile(board_id)
    if profile is None:
        errors.append(ValidationIssue(
            field="board_id",
            message=f"board not found: {board_id}",
        ))
        return ValidateSelectionResponse(
            valid=False, errors=errors, warnings=warnings,
        )

    for slot, algo_id in algorithms.items():
        if not algo_id:
            continue

        manifest = _find_manifest(algo_id)
        if manifest is None:
            warnings.append(ValidationIssue(
                field=slot,
                message=f"algorithm manifest not found for '{algo_id}', cannot validate",
            ))
            continue

        applicable = manifest.get("applicable_profiles", [])
        excluded = manifest.get("excluded_from_profiles", [])
        display = manifest.get("display_name", algo_id)

        if applicable and profile not in applicable:
            errors.append(ValidationIssue(
                field=slot,
                message=(
                    f"algorithm '{algo_id}' ({display}) does not support "
                    f"profile '{profile}'; applicable profiles: {applicable}"
                ),
            ))
        elif profile in excluded:
            errors.append(ValidationIssue(
                field=slot,
                message=(
                    f"algorithm '{algo_id}' ({display}) is excluded "
                    f"from profile '{profile}'"
                ),
            ))

    return ValidateSelectionResponse(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------
@router.post("/validate", response_model=ValidateSelectionResponse)
def validate_selection_endpoint(
    req: ValidateSelectionRequest,
) -> ValidateSelectionResponse:
    return validate_selection(req.rocket_id, req.board_id, req.algorithms)


def _reset_for_tests() -> None:
    global _MANIFEST_CACHE
    _MANIFEST_CACHE = None
