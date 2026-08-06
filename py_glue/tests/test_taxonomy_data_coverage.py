"""SR-DSN-TAXONOMY-003 — Data files use only canonical family values (DAL B).

Walks the on-disk rocket data and asserts that every ``meta.family`` /
top-level ``family`` value is a member of the canonical enumeration declared
in ``shared/schemas/vehicle_taxonomy.yaml``. Catches drift such as:

  * A new template using a string like ``family: "tactical_short_range"``
    that doesn't exist in the canonical list (typo / synonym).
  * A migrated rocket using the *display group* (``family: "tactical"``)
    instead of a canonical value (``family: "single_stage_tactical"``).

If this fails, either:
  * Add the new value to ``shared/schemas/vehicle_taxonomy.yaml`` AND
    regenerate via ``python3 tools/taxonomy_codegen.py``, OR
  * Fix the offending data file to use a canonical value.

@req SR-DSN-TAXONOMY-003
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def canonical_families() -> set[str]:
    """Load the canonical family enumeration from the source-of-truth YAML."""
    src = REPO_ROOT / "shared/schemas/vehicle_taxonomy.yaml"
    with src.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return {f["id"] for f in data["canonical_families"]}


# ---------------------------------------------------------------------------
# Data scanners — each returns (relpath, family_value) pairs.
# ---------------------------------------------------------------------------


def _fleet_entries() -> Iterable[tuple[str, str]]:
    """Yield (entry_id, family) for every rocket in fleet_v2_reference.yaml."""
    src = REPO_ROOT / "data/fleet_v2_reference.yaml"
    if not src.exists():
        return  # file optional; skip silently if absent
    with src.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    for entry in data.get("rockets", []) or []:
        family = entry.get("family")
        if family is not None:
            yield entry.get("id", "<unknown>"), family


def _template_entries() -> Iterable[tuple[str, str]]:
    """Yield (template_path, family) for every template under data/templates/."""
    tdir = REPO_ROOT / "data/templates"
    if not tdir.exists():
        return
    for tpath in sorted(tdir.glob("*.yaml")):
        with tpath.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        meta = (data or {}).get("meta", {})
        family = meta.get("family")
        if family is not None:
            yield tpath.relative_to(REPO_ROOT).as_posix(), family


def _rocket_model_entries() -> Iterable[tuple[str, str]]:
    """Yield (model_path, family) for every rocket and stage in the SSOT tree.

    Fixes Bug #2 of the Rocket Data SSOT audit (see
    ``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §4). Pre-Session-2 the
    discovery walked a non-existent ``public/data/rocket_models/**/spec_v2.yaml``
    path and silently yielded zero entries, so the
    ``test_all_rocket_models_use_canonical_families`` assertion below
    passed vacuously. After the fix it walks the canonical SSOT tree
    (``web/public/data/rocket_models/<id>/rocket_properties.yaml``) so
    drift between the on-disk rocket data and the canonical taxonomy
    actually surfaces.
    """
    mdir = REPO_ROOT / "web/public/data/rocket_models"
    if not mdir.exists():
        return
    for mpath in sorted(mdir.rglob("rocket_properties.yaml")):
        relative = mpath.relative_to(mdir)
        if any(part.startswith("_") for part in relative.parts):
            continue
        with mpath.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        meta = data.get("meta") if isinstance(data, dict) else None
        family = meta.get("family") if isinstance(meta, dict) else None
        if isinstance(family, str) and family.strip():
            yield mpath.relative_to(REPO_ROOT).as_posix(), family.strip()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_fleet_reference_uses_canonical_families(canonical_families: set[str]) -> None:
    offenders = [
        (rid, fam) for rid, fam in _fleet_entries() if fam not in canonical_families
    ]
    assert offenders == [], (
        "fleet_v2_reference.yaml entries use non-canonical family values: "
        f"{offenders}. Canonical set: {sorted(canonical_families)}"
    )


def test_all_templates_use_canonical_families(canonical_families: set[str]) -> None:
    offenders = [
        (path, fam)
        for path, fam in _template_entries()
        if fam not in canonical_families
    ]
    assert offenders == [], (
        "Templates use non-canonical family values: "
        f"{offenders}. Canonical set: {sorted(canonical_families)}"
    )


def test_all_rocket_models_use_canonical_families(canonical_families: set[str]) -> None:
    """Every rocket and nested stage uses a canonical family value."""
    offenders = [
        (path, fam)
        for path, fam in _rocket_model_entries()
        if fam not in canonical_families
    ]
    assert offenders == [], (
        "Saved rocket_models specs use non-canonical family values: "
        f"{offenders}. Canonical set: {sorted(canonical_families)}. "
        "Promote the value into shared/schemas/vehicle_taxonomy.yaml or fix "
        "the offending catalog file; legacy aliases are not accepted."
    )


def test_fleet_reference_is_non_empty() -> None:
    """Sanity: the fleet file should still contain rockets after migration."""
    entries = list(_fleet_entries())
    assert len(entries) > 0, (
        "data/fleet_v2_reference.yaml has no entries; previous coverage tests "
        "would vacuously pass."
    )


def test_templates_are_non_empty() -> None:
    """Sanity: at least one template should still exist after migration."""
    entries = list(_template_entries())
    assert len(entries) > 0, "data/templates/ produced no .yaml entries."
