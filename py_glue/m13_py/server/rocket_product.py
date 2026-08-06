"""R12.1.1 — Rocket product-card backend (Roketsan-style per-rocket page).

Aggregates the v2 UniversalSpec manifest under
``web/public/data/rocket_models/<id>/rocket_properties.yaml`` (mass /
geometry / envelope / capabilities / validation — sourced via the
existing :mod:`rockets` loader so the SSOT stays single-source) with
curated marketing copy carried in
``web/public/data/rocket_models/<id>/datasheet.yaml`` (summary,
mission_capabilities[], potential_targets[], optional notes). The two
streams are joined into a single :class:`ProductCard` DTO that the
Vue product page consumes via ``GET /api/rockets/{id}/product_card``.

Endpoint contract (router prefix ``/api/rockets``)
--------------------------------------------------

* ``GET /api/rockets/{rocket_id}/product_card`` — returns the joined
  product card. ``404`` when the rocket folder does not exist in the
  catalog; ``200`` otherwise. When ``datasheet.yaml`` is absent the
  response degrades cleanly: ``summary`` falls back to
  ``display_name``, the two bullet lists fall back to ``[]``, and
  ``technical_specs`` is still fully populated from the manifest.

Design notes
------------

* The loader functions are **imported** from :mod:`rockets` rather
  than duplicated. This is deliberate — the SSOT promotion rules
  (AGENTS.md §6.2) require every rocket-data consumer to share the
  same on-disk walker so a future schema bump only touches one place.
* The technical-specs table is built in a Roketsan-style fixed group
  order (geometry → mass → propulsion → performance → envelope →
  guidance). Rows are emitted only when the underlying field is
  present + non-zero; an absent value never shows ``"None"`` in the
  table — the row is simply dropped.
* Classification is derived from ``meta.family``, ``meta.operator_class``,
  and ``envelope.range_max_km`` via the rule table at
  :func:`_classify`. The five permitted values match SR-PRODPAGE-001.

@req SR-PRODPAGE-001 SR-PRODPAGE-002
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List, Literal, Optional

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .rockets import (
    EnvelopeSpec,
    ValidationSpec,
    _REPO_ROOT,
    _build_envelope,
    _build_validation,
    _catalog,
    _load_meta_block,
    _load_yaml,
    _optional_float,
    _optional_int,
    _optional_str,
)

# ---------------------------------------------------------------------------
# Pydantic schemas (Pydantic 2)
# ---------------------------------------------------------------------------

Classification = Literal["tactical", "strategic", "sounding", "research", "test"]

SpecGroup = Literal[
    "geometry",
    "mass",
    "propulsion",
    "performance",
    "envelope",
    "guidance",
]


class SpecRow(BaseModel):
    """One row of the Roketsan-style technical-specs table."""
    label: str
    value: str
    group: SpecGroup


class ProductCard(BaseModel):
    """Per-rocket product-page DTO.

    Aggregates the v2 UniversalSpec manifest (geometry, mass, envelope,
    validation) with the curated marketing copy carried in the per-rocket
    ``datasheet.yaml`` (summary, capabilities, targets). Every field
    except the four mandatory strings (id, display_name, classification,
    summary) is permitted to be absent / empty so partial datasheets and
    legacy rockets both yield a usable response.
    """
    id: str
    display_name: str
    family: Optional[str] = None
    nation: Optional[str] = None
    operator_class: Optional[str] = None
    classification: Classification
    summary: str
    mission_capabilities: List[str] = Field(default_factory=list)
    potential_targets: List[str] = Field(default_factory=list)
    technical_specs: List[SpecRow] = Field(default_factory=list)
    envelope: Optional[EnvelopeSpec] = None
    validation_spec: Optional[ValidationSpec] = None


# ---------------------------------------------------------------------------
# Datasheet loader (best-effort, permissive)
# ---------------------------------------------------------------------------

_MAX_BULLETS = 8  # UI cap — the Vue cards reserve seven slots; we trim to eight.


def _read_datasheet(rocket_dir: Path) -> dict:
    """Return the parsed ``datasheet.yaml`` mapping or ``{}`` when absent.

    The schema is intentionally permissive — every field is optional and
    malformed YAML is treated as "no datasheet". This matches Rule #1
    Backend-First semantics (the endpoint must answer for every rocket
    even before all 29 datasheets are authored).
    """
    path = rocket_dir / "datasheet.yaml"
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def _string_list_capped(raw: object) -> List[str]:
    """Coerce ``raw`` to a list of non-empty stripped strings, capped at 8."""
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        s = item.strip()
        if s:
            out.append(s)
        if len(out) >= _MAX_BULLETS:
            break
    return out


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _classify(
    family: Optional[str],
    operator_class: Optional[str],
    envelope: Optional[EnvelopeSpec],
) -> Classification:
    """Derive a Roketsan-style classification from manifest hints.

    The rule order is deliberate — explicit family hints win over the
    range-based fallback so that a sounding rocket with a long range
    (e.g. ``MAPHEUS``) still classifies as ``"sounding"``, and a
    research demonstrator (e.g. X-43) classifies as ``"research"``
    even when its range envelope looks tactical.

    Returns one of the five values in :data:`Classification`.
    """
    fam = (family or "").strip().lower()
    op = (operator_class or "").strip().lower()
    combined = f"{fam} {op}"

    if "sounding" in combined:
        return "sounding"

    if "research" in combined or "demonstrator" in combined:
        return "research"

    # Internal JIHAD rockets ship without a published envelope
    # (no range_max_km / speed_max_mach in the v2 YAML). They're
    # hand-built test articles, not production missiles — classify
    # as "test" so the UI does not show marketing copy that would
    # falsely advertise capability.
    #
    # Pre-J-R7.7.5.7 this check looked at ``family == 'migrated_v1'``;
    # post-canonical-migration that placeholder is gone, so the
    # discriminator moved to the envelope presence which carries the
    # same semantic ("no published spec = not a production article").
    rmax = envelope.range_max_km if envelope is not None else None
    mach = envelope.speed_max_mach if envelope is not None else None
    if envelope is None or (rmax is None and mach is None):
        return "test"

    # Empty family string is a corrupted manifest — also treat as test
    # (defensive; the canonical-family CI gate should have caught it).
    if fam == "":
        return "test"

    # Range-based partition for real-world rockets. The 300 km
    # threshold separates short-range tactical (Patriot 160 km, SM-6
    # 370 km borderline) from medium / strategic systems (Iskander 500
    # km, dart 1500 km, Falcon S1 launch vehicle).
    if rmax is not None and rmax >= 300.0:
        return "strategic"

    return "tactical"


# ---------------------------------------------------------------------------
# Technical-specs table builder
# ---------------------------------------------------------------------------

def _fmt_metres(value: Optional[float]) -> Optional[str]:
    if value is None or value <= 0.0:
        return None
    return f"{value:.3f} m"


def _fmt_kg(value: Optional[float]) -> Optional[str]:
    if value is None or value <= 0.0:
        return None
    return f"{value:.2f} kg"


def _fmt_km(value: Optional[float]) -> Optional[str]:
    if value is None:
        return None
    if value <= 0.0:
        return None
    return f"{value:.1f} km"


def _fmt_int(value: Optional[int]) -> Optional[str]:
    if value is None or value <= 0:
        return None
    return str(value)


def _fmt_mach(value: Optional[float]) -> Optional[str]:
    if value is None or value <= 0.0:
        return None
    return f"Mach {value:.1f}"


def _fmt_seconds(value: Optional[float]) -> Optional[str]:
    if value is None or value <= 0.0:
        return None
    return f"{value:.1f} s"


def _build_specs(
    *,
    raw: dict,
    yaml_props,  # ``rockets._YamlProps`` (avoid hard import-cycle)
    envelope: Optional[EnvelopeSpec],
) -> List[SpecRow]:
    """Assemble the ordered :class:`SpecRow` list from the manifest blocks.

    Rows are appended in fixed group order (geometry → mass →
    propulsion → performance → envelope → guidance). Each row is
    emitted only when its underlying value is present + plausible
    (positive, non-empty), which keeps the table compact for half-
    populated rockets without leaving placeholder ``"None"`` cells.
    """
    rows: List[SpecRow] = []
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    geometry = raw.get("geometry") if isinstance(raw.get("geometry"), dict) else {}
    stages = raw.get("stages") if isinstance(raw.get("stages"), list) else []
    capabilities = (
        raw.get("capabilities")
        if isinstance(raw.get("capabilities"), dict)
        else {}
    )

    # ── Geometry ─────────────────────────────────────────────────────
    def _add(group: SpecGroup, label: str, value: Optional[str]) -> None:
        if value is not None:
            rows.append(SpecRow(label=label, value=value, group=group))

    _add("geometry", "Length", _fmt_metres(yaml_props.ref_length_m))
    _add("geometry", "Diameter", _fmt_metres(yaml_props.ref_diameter_m))
    _add(
        "geometry",
        "Nose length",
        _fmt_metres(_optional_float(geometry.get("nose_length_m"))),
    )
    _add(
        "geometry",
        "Fin count",
        _fmt_int(_optional_int(geometry.get("fin_count"))),
    )

    # ── Mass ─────────────────────────────────────────────────────────
    _add("mass", "Mass (dry)", _fmt_kg(yaml_props.mass_dry_kg))
    _add("mass", "Mass (propellant)", _fmt_kg(yaml_props.mass_propellant_kg))
    launch_mass = yaml_props.mass_dry_kg + yaml_props.mass_propellant_kg
    _add("mass", "Mass (launch)", _fmt_kg(launch_mass))

    # ── Propulsion (from the first declared stage entry; the v2 spec
    # always carries at least one ``stages[]`` row even for single-stage
    # rockets) ──────────────────────────────────────────────────────────
    if stages and isinstance(stages[0], dict):
        first = stages[0]
        propellant = _optional_str(first.get("propellant"))
        if propellant is not None:
            _add("propulsion", "Propellant", propellant)
        solid = first.get("solid") if isinstance(first.get("solid"), dict) else None
        liquid = first.get("liquid") if isinstance(first.get("liquid"), dict) else None
        engine = solid or liquid or {}
        burn = _optional_float(engine.get("burn_time_s"))
        isp = _optional_float(engine.get("isp_vacuum_s"))
        _add("propulsion", "Burn time", _fmt_seconds(burn))
        _add(
            "propulsion",
            "Specific impulse (vac)",
            f"{isp:.0f} s" if isp is not None and isp > 0.0 else None,
        )

    # Multi-stage hint: surface the stage count when > 1 so the wizard
    # can render the badge without re-walking the catalog.
    if len(stages) > 1:
        _add("propulsion", "Stages", str(len(stages)))

    # ── Performance (envelope rollups) ────────────────────────────────
    if envelope is not None:
        _add("performance", "Max speed", _fmt_mach(envelope.speed_max_mach))
        _add("performance", "Max range", _fmt_km(envelope.range_max_km))
        _add(
            "performance",
            "Typical engagement",
            _fmt_km(envelope.typical_engagement_km),
        )
        _add("envelope", "Min range", _fmt_km(envelope.range_min_km))
        _add(
            "envelope",
            "Max altitude",
            _fmt_km(envelope.apogee_max_km),
        )
        cep = envelope.cep_m
        if cep is not None and cep > 0.0:
            _add("envelope", "CEP", f"{cep:.1f} m")
        if envelope.typical_target_g is not None and envelope.typical_target_g > 0.0:
            _add(
                "envelope",
                "Target maneuver",
                f"{envelope.typical_target_g:.1f} g",
            )

    # ── Guidance / control (capability lists are short — surface the
    # first three names per category as a comma-separated string) ─────
    def _cap_join(items: object) -> Optional[str]:
        if not isinstance(items, list):
            return None
        picked = [s.strip() for s in items if isinstance(s, str) and s.strip()]
        return ", ".join(picked[:3]) if picked else None

    _add("guidance", "Guidance", _cap_join(capabilities.get("guidance")))
    _add("guidance", "Control", _cap_join(capabilities.get("control")))
    _add("guidance", "Navigation", _cap_join(capabilities.get("navigation")))

    # Meta back-fills (operator class is part of the product story).
    op = _optional_str(meta.get("operator_class"))
    if op is not None:
        _add("guidance", "Platform", op.replace("_", " "))

    return rows


# ---------------------------------------------------------------------------
# Cached per-rocket assembler
# ---------------------------------------------------------------------------

@lru_cache(maxsize=64)
def _product_card_for(rocket_id: str) -> ProductCard:
    """Build (and cache) the :class:`ProductCard` for ``rocket_id``.

    Raises :class:`HTTPException` (404) when the rocket does not exist
    in the catalog. The cache key is the rocket id; tests that mutate
    the on-disk tree call :func:`_invalidate_cache` to flush.
    """
    entry = _catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown rocket: {rocket_id}")

    # Top-level v2 manifest carries meta / envelope / capabilities /
    # validation — the booster stage manifest only carries per-stage
    # physics, so read both and merge in the same way ``rockets.py``
    # does for ``GET /properties``.
    top_yaml = entry.rocket_dir / "rocket_properties.yaml"
    raw = _load_meta_block(top_yaml) if top_yaml.is_file() else {}
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    envelope = _build_envelope(raw.get("envelope"))
    validation = _build_validation(raw.get("validation"))
    yaml_props = _load_yaml(entry.booster.yaml_path)

    datasheet = _read_datasheet(entry.rocket_dir)
    summary_text = datasheet.get("summary")
    if not isinstance(summary_text, str) or not summary_text.strip():
        # SR-PRODPAGE-002 — graceful fallback when datasheet is absent.
        summary_text = _optional_str(meta.get("display_name")) or rocket_id

    family = _optional_str(meta.get("family"))
    operator_class = _optional_str(meta.get("operator_class"))

    return ProductCard(
        id=entry.rocket_id,
        display_name=_optional_str(meta.get("display_name")) or rocket_id,
        family=family,
        nation=_optional_str(meta.get("nation")),
        operator_class=operator_class,
        classification=_classify(family, operator_class, envelope),
        summary=summary_text.strip(),
        mission_capabilities=_string_list_capped(datasheet.get("mission_capabilities")),
        potential_targets=_string_list_capped(datasheet.get("potential_targets")),
        technical_specs=_build_specs(
            raw=raw, yaml_props=yaml_props, envelope=envelope,
        ),
        envelope=envelope,
        validation_spec=validation,
    )


def _invalidate_cache() -> None:
    """Flush the product-card LRU cache. Used by tests that mutate disk."""
    _product_card_for.cache_clear()


def build_product_card(rocket_id: str) -> ProductCard:
    """Public, additive shim around :func:`_product_card_for`.

    Sibling modules (J-R12.1.4 ``datasheet_pdf``) reuse the product-card
    SSOT assembly without binding to the private cache helper. Behaviour
    is byte-identical to the underscored implementation — same cache,
    same 404 contract — so the route handler below can stay a one-line
    delegate without changing existing callers' semantics.
    """
    return _product_card_for(rocket_id)


# ---------------------------------------------------------------------------
# FastAPI router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/rockets", tags=["rockets"])


@router.get("/{rocket_id}/product_card", response_model=ProductCard)
def get_product_card(rocket_id: str) -> ProductCard:
    """Return the Roketsan-style product card for one rocket.

    * ``200`` with a populated :class:`ProductCard` when the rocket
      exists in the catalog.
    * ``404`` with ``detail = "unknown rocket: {id}"`` otherwise.

    Missing ``datasheet.yaml`` degrades the response gracefully —
    ``summary`` falls back to ``display_name``, the bullet lists fall
    back to empty arrays, and ``technical_specs`` is still populated
    from the manifest (SR-PRODPAGE-002).
    """
    return _product_card_for(rocket_id)
