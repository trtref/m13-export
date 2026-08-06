"""J-R11.8.3 — Visible-light seeker fleet migration acceptance tests.

Three new rockets added to the SSOT (``web/public/data/rocket_models/``)
covering visible-light electro-optical seekers (no IR, no radar, no
laser):

  * ``spice_lite``        — Rafael Spice-1000 glide bomb, gimballed
                            electro-optical + DSMAC scene matching.
  * ``switchblade_lite``  — AeroVironment Switchblade 300 loitering munition,
                            forward-facing strap-down visible camera.
  * ``lancet_lite``       — Zala Lancet-3 loitering munition, 2-axis
                            gimballed visible camera.

Schema v2 ``additionalProperties: false`` blocks adding new top-level or
``SeekerSpec`` fields; instead this session encodes the seeker payload via
existing fields:

  * gimbal vs strap-down → ``seeker.mode`` string (``gimbal_2axis`` /
    ``strapdown``)
  * DSMAC enable        → a second ``SeekerSpec`` entry whose ``kind``
    enum is ``tercom_dsmac``
  * camera intrinsics   → encoded as ``focal_length_mm=… sensor_width_mm=…
    image_width_px=…`` key-value tokens inside ``seeker.notes``

The tests below freeze that contract so a future schema or migration
cannot silently regress it.

@req SR-FLEET-VISIBLE-001 (DAL B)
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator


REPO_ROOT = Path(__file__).resolve().parents[2]
SSOT_BASE = REPO_ROOT / "web" / "public" / "data" / "rocket_models"
INDEX_JSON = SSOT_BASE / "index.json"
CANONICAL_SCHEMA = REPO_ROOT / "shared" / "schemas" / "universal_spec_v2.json"

NEW_ROCKETS: tuple[str, ...] = ("spice_lite", "switchblade_lite", "lancet_lite")

CAMERA_INTRINSICS_RE = re.compile(
    r"focal_length_mm=([\d.]+).*"
    r"sensor_width_mm=([\d.]+).*"
    r"image_width_px=(\d+)",
    re.DOTALL,
)


def _load_rocket(rocket_id: str) -> dict[str, Any]:
    """Load ``rocket_properties.yaml`` for ``rocket_id`` from the SSOT."""
    spec_path = SSOT_BASE / rocket_id / "rocket_properties.yaml"
    assert spec_path.is_file(), (
        f"{rocket_id}: rocket_properties.yaml missing under "
        f"{spec_path.relative_to(REPO_ROOT)} — did J-R11.8.3 land?"
    )
    data = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{rocket_id}: YAML root must be a mapping"
    return data


def _seekers(spec: dict[str, Any]) -> list[dict[str, Any]]:
    seekers = spec.get("seekers")
    assert isinstance(seekers, list) and seekers, (
        "seekers[] missing or empty — visible-light fleet rockets must "
        "declare at least one optical seeker entry"
    )
    return seekers


def _kinds(seekers: list[dict[str, Any]]) -> set[str]:
    return {str(s.get("kind") or "") for s in seekers}


def _camera_from_notes(note: str) -> tuple[float, float, int] | None:
    match = CAMERA_INTRINSICS_RE.search(note)
    if not match:
        return None
    return float(match.group(1)), float(match.group(2)), int(match.group(3))


# ---------------------------------------------------------------------------
# Test 1 — spice_lite: visible/optical seeker + DSMAC enabled.
# ---------------------------------------------------------------------------

def test_spice_lite_has_visible_optical_and_dsmac() -> None:
    """spice_lite loads + has visible/optical seeker + enable_dsmac=true.

    DSMAC enable is encoded as a second ``SeekerSpec`` entry with
    ``kind: tercom_dsmac`` (the schema enum's nearest match) — the
    schema does not let us add an ``enable_dsmac`` boolean directly
    (``additionalProperties: false``).
    """
    spec = _load_rocket("spice_lite")
    seekers = _seekers(spec)
    kinds = _kinds(seekers)
    assert "optical" in kinds, (
        f"spice_lite: expected a visible-light 'optical' seeker entry, "
        f"got kinds={sorted(kinds)}"
    )
    assert "tercom_dsmac" in kinds, (
        f"spice_lite: expected a 'tercom_dsmac' seeker entry to represent "
        f"DSMAC scene-matching (enable_dsmac=true), got kinds={sorted(kinds)}"
    )
    optical = next(s for s in seekers if s.get("kind") == "optical")
    assert optical.get("mode") == "gimbal_2axis", (
        f"spice_lite: optical seeker.mode expected 'gimbal_2axis' "
        f"(is_gimballed=true), got {optical.get('mode')!r}"
    )
    intrinsics = _camera_from_notes(str(optical.get("notes") or ""))
    assert intrinsics is not None, (
        "spice_lite: optical seeker.notes must encode camera intrinsics "
        "as 'focal_length_mm=… sensor_width_mm=… image_width_px=…'"
    )
    focal, sensor, width = intrinsics
    assert focal == pytest.approx(50.0), (
        f"spice_lite: focal_length_mm expected 50, got {focal}"
    )
    assert sensor == pytest.approx(8.0), (
        f"spice_lite: sensor_width_mm expected 8.0, got {sensor}"
    )
    assert width == 1024, (
        f"spice_lite: image_width_px expected 1024, got {width}"
    )


# ---------------------------------------------------------------------------
# Test 2 — switchblade_lite: strap-down (no gimbal).
# ---------------------------------------------------------------------------

def test_switchblade_lite_is_strapdown() -> None:
    """switchblade_lite loads + visible optical seeker is strap-down."""
    spec = _load_rocket("switchblade_lite")
    seekers = _seekers(spec)
    assert len(seekers) == 1, (
        f"switchblade_lite: expected exactly 1 seeker (no DSMAC, no IR), "
        f"got {len(seekers)}"
    )
    seeker = seekers[0]
    assert seeker.get("kind") == "optical", (
        f"switchblade_lite: seeker.kind expected 'optical' (visible), "
        f"got {seeker.get('kind')!r}"
    )
    assert seeker.get("mode") == "strapdown", (
        f"switchblade_lite: seeker.mode expected 'strapdown' "
        f"(is_gimballed=false), got {seeker.get('mode')!r}"
    )
    intrinsics = _camera_from_notes(str(seeker.get("notes") or ""))
    assert intrinsics is not None, (
        "switchblade_lite: seeker.notes must encode camera intrinsics"
    )
    focal, sensor, width = intrinsics
    assert focal == pytest.approx(12.0)
    assert sensor == pytest.approx(4.5)
    assert width == 640


# ---------------------------------------------------------------------------
# Test 3 — lancet_lite: 2-axis gimbal.
# ---------------------------------------------------------------------------

def test_lancet_lite_has_2axis_gimbal() -> None:
    """lancet_lite loads + visible optical seeker is 2-axis gimballed."""
    spec = _load_rocket("lancet_lite")
    seekers = _seekers(spec)
    assert len(seekers) == 1, (
        f"lancet_lite: expected exactly 1 seeker (visible only, no DSMAC), "
        f"got {len(seekers)}"
    )
    seeker = seekers[0]
    assert seeker.get("kind") == "optical", (
        f"lancet_lite: seeker.kind expected 'optical', got "
        f"{seeker.get('kind')!r}"
    )
    assert seeker.get("mode") == "gimbal_2axis", (
        f"lancet_lite: seeker.mode expected 'gimbal_2axis' "
        f"(is_gimballed=true, gimbal_axes=2), got {seeker.get('mode')!r}"
    )
    intrinsics = _camera_from_notes(str(seeker.get("notes") or ""))
    assert intrinsics is not None, (
        "lancet_lite: seeker.notes must encode camera intrinsics"
    )
    focal, sensor, width = intrinsics
    assert focal == pytest.approx(35.0)
    assert sensor == pytest.approx(6.0)
    assert width == 1280


# ---------------------------------------------------------------------------
# Test 4 — all 3 rockets validate against the canonical v2 JSON Schema.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rocket_id", NEW_ROCKETS)
def test_new_rockets_validate_against_v2_schema(rocket_id: str) -> None:
    """Every new rocket passes ``Draft202012Validator(universal_spec_v2.json)``.

    Catches regressions in ``additionalProperties: false`` enforcement —
    if a future edit slips an out-of-schema field in, this test fails.
    """
    assert CANONICAL_SCHEMA.is_file(), (
        f"canonical schema missing: {CANONICAL_SCHEMA}"
    )
    schema = json.loads(CANONICAL_SCHEMA.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    spec = _load_rocket(rocket_id)
    errors = sorted(
        validator.iter_errors(spec),
        key=lambda e: list(e.absolute_path),
    )
    rendered = [
        f"{'.'.join(str(p) for p in err.absolute_path) or '<root>'}: {err.message}"
        for err in errors
    ]
    assert not errors, (
        f"{rocket_id}: v2 schema validation failed:\n  - "
        + "\n  - ".join(rendered)
    )


# ---------------------------------------------------------------------------
# Test 5 — index.json lists all 3 new rockets with matching folders.
# ---------------------------------------------------------------------------

def test_index_json_lists_all_three_new_rockets() -> None:
    """``index.json`` carries entries for every J-R11.8.3 rocket id."""
    assert INDEX_JSON.is_file(), f"{INDEX_JSON} missing"
    payload = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    assert isinstance(payload, dict), "index.json root must be an object"
    rockets = payload.get("rockets")
    assert isinstance(rockets, list), "index.json: 'rockets' must be a list"
    listed_ids = {
        str(entry.get("id"))
        for entry in rockets
        if isinstance(entry, dict)
    }
    missing = sorted(set(NEW_ROCKETS) - listed_ids)
    assert not missing, (
        f"index.json missing entries for {missing}. "
        f"Re-run `python3 tools/regenerate_index_json.py --write`."
    )
    for rocket_id in NEW_ROCKETS:
        folder = SSOT_BASE / rocket_id
        assert folder.is_dir(), (
            f"index.json lists {rocket_id} but folder {folder} missing"
        )
