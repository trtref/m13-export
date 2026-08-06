"""J-R3.1.5 — UniversalSpec v2 template registry + ``from_template`` endpoint.

Two HTTP routes for the design-time UI to:

1. **GET ``/api/templates``** — list every stock template under
   ``data/templates/`` with its display name + family + a short
   description (pulled from ``provenance.notes``) so the wizard can
   render a starter-card grid.

2. **POST ``/api/rockets/from_template``** — instantiate a template,
   apply caller overrides via deep-merge, validate via
   ``schema_loader``, and return either ``valid: true`` (with the
   final spec) or ``valid: false`` (with structured per-field errors).

Backend-First (Rule #1)
-----------------------
The Vue layer never decides what "template" means or what fields to
override — it just submits the user's choices and renders the
backend's response. Adding a new template = drop a new YAML under
``data/templates/`` and it shows up in the catalog automatically.

@req SR-SCHEMA-001 @req SR-SCHEMA-002 @req SR-SCHEMA-003 @req SR-SCHEMA-004
@req SR-SCHEMA-005 @req SR-SCHEMA-006 @req SR-SCHEMA-007
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any, List, Mapping, Optional

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import schema_loader as sl
from .universal_spec import ValidationError, ValidationResponse, _format_schema_error

# ---------------------------------------------------------------------------
# Repo layout
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_TEMPLATES_DIR = _REPO_ROOT / "data" / "templates"


# ---------------------------------------------------------------------------
# Wire format
# ---------------------------------------------------------------------------

class TemplateInfo(BaseModel):
    """Lightweight catalog entry used by ``GET /api/templates``."""
    template_id: str = Field(
        ...,
        description=(
            "Stable identifier — the YAML stem (e.g. 'single_solid'). "
            "Use this in `from_template` requests."
        ),
    )
    display_name: str = Field(..., description="Human label.")
    family: str = Field(
        ...,
        description="UniversalSpec ``meta.family`` field.",
    )
    description: str = Field(
        ...,
        description=(
            "First non-empty line of ``provenance.notes``. Empty string "
            "if the template doesn't carry a description."
        ),
    )


class TemplatesResponse(BaseModel):
    """Catalog response — one entry per discovered template."""
    templates: List[TemplateInfo]


class FromTemplateRequest(BaseModel):
    """Body of ``POST /api/rockets/from_template``."""
    template: str = Field(
        ..., description="Template id from ``GET /api/templates``."
    )
    overrides: Optional[dict] = Field(
        default=None,
        description=(
            "Deep-merged into the template before validation. Use this "
            "to set ``meta.id`` and any per-design tweaks."
        ),
    )


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

templates_router = APIRouter(prefix="/api", tags=["templates"])


@templates_router.get("/templates", response_model=TemplatesResponse)
def list_templates() -> TemplatesResponse:
    """Return one entry per template YAML under ``data/templates/``."""
    return TemplatesResponse(templates=_catalog())


@templates_router.post(
    "/rockets/from_template", response_model=ValidationResponse
)
def from_template(req: FromTemplateRequest) -> ValidationResponse:
    """Instantiate a template + caller overrides, validated end-to-end.

    Pipeline:
        load_template(req.template)
        spec = deep_merge(template, req.overrides or {})
        spec = schema_loader.validate_universal_spec_dict(spec)
        return ValidationResponse(valid=True, spec=spec)

    On any schema_loader violation we short-circuit with
    ``valid: false`` + a single structured error (mirrors the wire
    format of ``POST /api/rockets/validate`` from J-R3.1.4).
    """
    try:
        template_dict = _load_template(req.template)
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err))

    spec = deep_merge(template_dict, req.overrides or {})

    try:
        validated = sl.validate_universal_spec_dict(
            spec, source=f"<from_template:{req.template}>"
        )
    except sl.SchemaError as err:
        return ValidationResponse(
            valid=False, error_count=1, errors=[_format_schema_error(err)],
        )

    return ValidationResponse(
        valid=True, error_count=0, errors=[], spec=validated,
    )


# ---------------------------------------------------------------------------
# Discovery + loading
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _catalog() -> List[TemplateInfo]:
    """Discover every ``*.yaml`` under ``data/templates/`` (cached)."""
    out: List[TemplateInfo] = []
    if not _DEFAULT_TEMPLATES_DIR.is_dir():
        return out
    for path in sorted(_DEFAULT_TEMPLATES_DIR.glob("*.yaml")):
        if path.name.startswith("_"):
            # Reserved for future manifest files.
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            continue
        if not isinstance(data, Mapping):
            continue
        meta = data.get("meta", {}) if isinstance(data.get("meta"), Mapping) else {}
        provenance = (
            data.get("provenance", {})
            if isinstance(data.get("provenance"), Mapping) else {}
        )
        notes = provenance.get("notes", "")
        first_line = _first_meaningful_line(notes if isinstance(notes, str) else "")

        out.append(
            TemplateInfo(
                template_id=path.stem,
                display_name=str(meta.get("display_name") or path.stem),
                family=str(meta.get("family") or "unknown"),
                description=first_line,
            )
        )
    return out


def _load_template(template_id: str) -> dict:
    """Resolve ``template_id`` → parsed dict (deep-copied per call)."""
    path = _DEFAULT_TEMPLATES_DIR / f"{template_id}.yaml"
    if not path.is_file():
        raise FileNotFoundError(
            f"unknown template '{template_id}' (no such file: {path.name})"
        )
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise FileNotFoundError(
            f"template '{template_id}' is not a YAML mapping"
        )
    return deepcopy(raw)


def _first_meaningful_line(text: str) -> str:
    """Return the first non-empty whitespace-stripped line of ``text``."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return text.strip()


# ---------------------------------------------------------------------------
# Deep merge
# ---------------------------------------------------------------------------

def deep_merge(base: Mapping[str, Any], overrides: Mapping[str, Any]) -> dict:
    """Recursively merge ``overrides`` into a deep copy of ``base``.

    Rules
    -----
    * ``dict + dict`` → recursive merge (override wins on conflicts).
    * ``list + list`` → override REPLACES the list entirely. Lists are
      treated atomically because UniversalSpec lists (``stages``, ``seekers``,
      ``rcs.thrusters``) carry semantic ordering that we don't want to
      stitch by index.
    * Any other type → override replaces.

    A new dict is always returned; ``base`` is never mutated.
    """
    out: dict = deepcopy(dict(base))
    for key, value in overrides.items():
        existing = out.get(key)
        if isinstance(existing, Mapping) and isinstance(value, Mapping):
            out[key] = deep_merge(existing, value)
        else:
            out[key] = deepcopy(value)
    return out


def _invalidate_catalog_cache() -> None:
    """Test hook: drop the catalog cache so a freshly added template appears."""
    _catalog.cache_clear()


__all__ = [
    "templates_router",
    "TemplateInfo",
    "TemplatesResponse",
    "FromTemplateRequest",
    "deep_merge",
    "_invalidate_catalog_cache",
]
