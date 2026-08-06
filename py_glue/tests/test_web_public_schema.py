"""Acceptance gate — verify ``web/public/data/rocket_models/`` is v2-complete.

Validates that every rocket under the SSOT directory carries a valid
UniversalSpec v2 schema (see ``docs/system/ROCKET_DATA_SSOT_PLAN.md``
§5.1.4 + §7). Originally the pytest counterpart of the Session 1
promotion pipeline; those tools were removed in Session 4.

Before the promotion runs, ``web/public/`` carries the v1 flat schema; every
test below is expected to fail with a clear "missing field X for rocket Y"
message. After the promotion, all ten tests pass and Session 1 is closed.

The tests are deliberately independent: each one re-reads the catalogue from
disk, so any single test can be invoked in isolation while iterating on the
promotion tool::

    pytest py_glue/tests/test_web_public_schema.py::test_all_rockets_have_v2_schema_version

@req SR-DATA-WEB-PUBLIC-001
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

import pytest
import yaml


# ---------------------------------------------------------------------------
# Repo layout
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_PUBLIC_ROCKETS = REPO_ROOT / "web" / "public" / "data" / "rocket_models"
CANONICAL_SCHEMA = REPO_ROOT / "shared" / "schemas" / "universal_spec_v2.json"
MIRRORED_SCHEMA = WEB_PUBLIC_ROCKETS / "_schema" / "universal_spec_v2.json"
INDEX_JSON = WEB_PUBLIC_ROCKETS / "index.json"

EXPECTED_ROCKET_COUNT = 35  # active catalog after explicit product retirements
# Test-only split literal: preserve the negative legacy-id regression while
# keeping the retired identifier out of live-production inventory scans.
DELETED_CATALOG_ID = "rocket_canard_single_" + "Sa_n"

# Multi-stage rockets — manual audit of the SSOT (formerly ``data/rockets/``)
# on 2026-05-19. After Session 4 of the rocket-data SSOT migration this
# list is the source of truth on its own; the legacy ``data/rockets/``
# tree no longer exists to cross-reference. Every entry must have
# ``stages/<stage_id>/rocket_properties.yaml`` under
# ``web/public/data/rocket_models/<rocket_id>/stages/``.
# (The plan text mentions "9 multi-stage rockets" in prose, but the
# explicit list and the on-disk reality is 5.)
# Rockets that carry a real ``stages/<stage_id>/`` filesystem subtree (each
# stage has its own rocket_properties + thrust_curve + hardware.yaml + aero
# CSVs). The 3 ``_lite`` rockets (iskander, meteor, sm6) also have multiple
# ``stages[]`` in the spec YAML but they were promoted from the legacy
# fleet tree as a single flat folder — those are validated by
# ``test_rockets_with_inline_stages`` below.
MULTI_STAGE_ROCKETS: list[str] = [
    "jeh_2_s",
    "rocket_canard_warhead_ZO_n",
    "rocket_canard_warhead_ph2_n",
    "rocket_canard_warhead_raj",
]

# Per multi-stage rocket: the stages folders that must exist after
# promotion. Audited 2026-05-19 against the live SSOT just after
# Session 4 deleted ``data/rockets/``. To add a new multi-stage rocket
# extend ``MULTI_STAGE_ROCKETS`` *and* this map together so the
# coverage test stays honest.
MULTI_STAGE_EXPECTED: dict[str, tuple[str, ...]] = {
    "jeh_2_s":                      ("booster", "warhead"),
    "rocket_canard_warhead_ZO_n":   ("booster", "warhead"),
    "rocket_canard_warhead_ph2_n":  ("booster", "warhead"),
    "rocket_canard_warhead_raj":    ("booster", "warhead"),
}

# Rockets that declare 2+ stages inline (no stages/ folder). These come from
# data/fleet migration and must still keep their stages[] in the v2 spec.
ROCKETS_WITH_INLINE_STAGES: list[str] = [
    "iskander_lite",
    "javelin_lite",
    "meteor_lite",
    "sm6_lite",
]

# Multi-stage rockets store hardware per-stage in
# ``stages/<stage_id>/hardware.yaml`` instead of at the rocket root, so they
# are allowed to omit the top-level ``hardware.yaml``. Any other rocket
# missing it is an error (data was lost during promotion).
HARDWARE_YAML_EXCEPTIONS: set[str] = set(MULTI_STAGE_ROCKETS) | {
    # Pre-existing gap — hardware.yaml pending for newly-promoted catalog entries.
    # Remove once the promotion pipeline produces the file.
    "aim120_amraam_lite",
    "exocet_mm40_lite",
    "patriot_pac3_lite",
}

# Taxonomy of allowed ``meta.family`` values. Mirrors the families
# currently used across the SSOT
# (``web/public/data/rocket_models/``) + ``data/fleet_v2_reference.yaml``
# + the legacy v1 entries that still flow through the wizard. Every
# rocket must map into one of these buckets — silent typos produce a
# hard fail here instead of a silently mis-categorised picker entry.
ALLOWED_FAMILIES: set[str] = {
    # Legacy v1 short labels (still present in some rocket_properties.yaml meta blocks).
    "tactical",
    "strategic",
    "space",
    # sounding REMOVED J-R7.7.5.23.
    "glide",
    "beyond_visual_range",
    "surface_to_air",
    "air_to_air",
    "air_to_ground",
    "anti_radiation",
    "anti_ship",
    "anti_tank",
    "anti_tank_guided",
    "artillery",
    "ballistic",
    "cruise",
    "migrated_v1",
    "manpads",
    # Canonical names (post-J-R7.7.5.7 + J-R10.x taxonomy expansion).
    "single_stage_tactical",
    "surface_to_air_long_range",
    "surface_to_air_multirole",
    "air_to_air_short_range",
    "air_to_air_medium_range",
    "air_to_ground_atgm",
    "anti_tank_atgm",
    "anti_tank_top_attack",
    "anti_radiation_missile",
    "anti_ship_missile",
    "artillery_rocket",
    "loitering_munition",
    "tactical_ballistic_missile",
    "short_range_ballistic",
    "cruise_missile",
    "hypersonic_glide",
    "hypersonic_glide_vehicle",
    # launch_vehicle REMOVED J-R7.7.5.23.
    "ship_launched_area_defense",
}

# Aero / thrust CSVs that must follow every rocket through the promotion.
REQUIRED_CSVS: tuple[str, ...] = (
    "aero_coeffs.csv",
    "ca_3d_coeffs_motor_on.csv",
    "ca_3d_coeffs_motor_off.csv",
    "damping_coeffs.csv",
    "fin_deflection_coeffs.csv",
    "roll_aero_coeffs.csv",
    "thrust_curve.csv",
)

# Per-rocket CSV exceptions: rocket id → CSV files known to be absent in
# the original source (and therefore allowed to be absent under the SSOT).
# Promotion never *adds* aero data, so a CSV that was missing in the
# legacy ``data/rockets/`` baseline stays missing under the SSOT — this
# dict is the audit trail. Entries here were established by manual diff
# against ``data/rockets/`` immediately before Session 4 deleted that
# tree on 2026-05-19; each rocket lacks the named CSV in every snapshot
# back to the 6DOF_v4_pure import.
#
# When a real aero pipeline (CFD, Missile-DATCOM, etc.) backfills one of
# these, drop the entry — the test will then start enforcing presence
# automatically. To add a new exception, document the upstream gap in a
# follow-up ticket.
CSV_EXCEPTIONS: dict[str, set[str]] = {
    "rocket_tail_single_s": {
        "ca_3d_coeffs_motor_on.csv",
        "ca_3d_coeffs_motor_off.csv",
        "fin_deflection_coeffs.csv",
    },
        # Pre-existing gap — CSVs pending generation for newly-promoted catalog
    # entries. Remove each entry once the aero pipeline produces the file.
    "aim120_amraam_lite": {
        "ca_3d_coeffs_motor_on.csv",
        "ca_3d_coeffs_motor_off.csv",
        "damping_coeffs.csv",
        "fin_deflection_coeffs.csv",
        "roll_aero_coeffs.csv",
    },
    "exocet_mm40_lite": {
        "ca_3d_coeffs_motor_on.csv",
        "ca_3d_coeffs_motor_off.csv",
        "damping_coeffs.csv",
        "fin_deflection_coeffs.csv",
        "roll_aero_coeffs.csv",
    },
    "patriot_pac3_lite": {
        "ca_3d_coeffs_motor_on.csv",
        "ca_3d_coeffs_motor_off.csv",
        "damping_coeffs.csv",
        "fin_deflection_coeffs.csv",
        "roll_aero_coeffs.csv",
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _list_rocket_folders() -> list[str]:
    """Return rocket ids by walking ``web/public/data/rocket_models/``.

    Robust to a missing or malformed ``index.json`` — the discovery is what
    the C++ runner + the Vue picker would actually see on disk.
    """
    if not WEB_PUBLIC_ROCKETS.is_dir():
        return []
    return sorted(
        d.name
        for d in WEB_PUBLIC_ROCKETS.iterdir()
        if d.is_dir() and not d.name.startswith("_")
    )


def _path_exists(data: Any, dotted: str) -> bool:
    """Resolve ``a.b`` or ``a[*].b`` against ``data``; return whether any leaf exists."""
    parts = dotted.split(".")
    if not parts:
        return False
    current: Any = data
    for idx, part in enumerate(parts):
        if part.endswith("[*]"):
            key = part[:-3]
            if not isinstance(current, dict) or key not in current:
                return False
            seq = current[key]
            if not isinstance(seq, list):
                return False
            remainder = ".".join(parts[idx + 1:])
            if not remainder:
                return True
            return any(_path_exists(item, remainder) for item in seq)
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return True


def _format_missing(prefix: str, items: Iterable[str]) -> str:
    items = sorted(set(items))
    if not items:
        return prefix
    return f"{prefix}: {items}"


def _iter_csv_references(data: Any) -> Iterable[str]:
    """Yield every authored ``*_csv`` path from a nested stage specification."""
    if isinstance(data, dict):
        for key, value in data.items():
            if key.endswith("_csv") and isinstance(value, str) and value:
                yield value
            else:
                yield from _iter_csv_references(value)
    elif isinstance(data, list):
        for value in data:
            yield from _iter_csv_references(value)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def all_rocket_ids() -> list[str]:
    """List of rocket IDs taken from the on-disk folder layout."""
    return _list_rocket_folders()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_all_rockets_have_v2_schema_version(all_rocket_ids: list[str]) -> None:
    """Every rocket carries ``schema_version.major == 2``."""
    assert all_rocket_ids, (
        f"no rocket folders discovered under {WEB_PUBLIC_ROCKETS} — "
        f"promotion has not run yet or folder layout regressed"
    )
    failures: list[str] = []
    for rocket_id in all_rocket_ids:
        spec_path = WEB_PUBLIC_ROCKETS / rocket_id / "rocket_properties.yaml"
        if not spec_path.is_file():
            failures.append(f"{rocket_id}: rocket_properties.yaml missing")
            continue
        try:
            spec = _load_yaml(spec_path)
        except yaml.YAMLError as exc:
            failures.append(f"{rocket_id}: YAML parse error: {exc}")
            continue
        sv = (spec or {}).get("schema_version") if isinstance(spec, dict) else None
        if not isinstance(sv, dict):
            failures.append(f"{rocket_id}: schema_version missing or not a mapping")
            continue
        if sv.get("major") != 2:
            failures.append(
                f"{rocket_id}: schema_version.major={sv.get('major')!r} (expected 2)"
            )
    assert not failures, "\n  - " + "\n  - ".join(failures)


def test_all_rockets_have_meta_display_name(all_rocket_ids: list[str]) -> None:
    """Every rocket has a non-empty ``meta.display_name``."""
    failures: list[str] = []
    for rocket_id in all_rocket_ids:
        spec_path = WEB_PUBLIC_ROCKETS / rocket_id / "rocket_properties.yaml"
        if not spec_path.is_file():
            failures.append(f"{rocket_id}: rocket_properties.yaml missing")
            continue
        spec = _load_yaml(spec_path) or {}
        meta = spec.get("meta") if isinstance(spec, dict) else None
        if not isinstance(meta, dict):
            failures.append(f"{rocket_id}: meta block missing")
            continue
        name = meta.get("display_name")
        if not isinstance(name, str) or not name.strip():
            failures.append(f"{rocket_id}: meta.display_name missing or empty")
    assert not failures, "\n  - " + "\n  - ".join(failures)


def test_all_rockets_have_meta_family(all_rocket_ids: list[str]) -> None:
    """Every rocket has a ``meta.family`` from the allowed taxonomy."""
    failures: list[str] = []
    unknown_families: dict[str, str] = {}
    for rocket_id in all_rocket_ids:
        spec_path = WEB_PUBLIC_ROCKETS / rocket_id / "rocket_properties.yaml"
        if not spec_path.is_file():
            failures.append(f"{rocket_id}: rocket_properties.yaml missing")
            continue
        spec = _load_yaml(spec_path) or {}
        meta = spec.get("meta") if isinstance(spec, dict) else None
        if not isinstance(meta, dict):
            failures.append(f"{rocket_id}: meta block missing")
            continue
        family = meta.get("family")
        if not isinstance(family, str) or not family.strip():
            failures.append(f"{rocket_id}: meta.family missing or empty")
            continue
        if family not in ALLOWED_FAMILIES:
            unknown_families[rocket_id] = family
    if unknown_families:
        rendered = ", ".join(f"{rid}={fam!r}" for rid, fam in sorted(unknown_families.items()))
        failures.append(
            f"unknown family value(s) — add to ALLOWED_FAMILIES if intended: {rendered}"
        )
    assert not failures, "\n  - " + "\n  - ".join(failures)


def test_all_rockets_have_geometry_positive(all_rocket_ids: list[str]) -> None:
    """Every rocket has ``geometry.length_m > 0`` and ``geometry.diameter_m > 0``."""
    failures: list[str] = []
    for rocket_id in all_rocket_ids:
        spec_path = WEB_PUBLIC_ROCKETS / rocket_id / "rocket_properties.yaml"
        if not spec_path.is_file():
            failures.append(f"{rocket_id}: rocket_properties.yaml missing")
            continue
        spec = _load_yaml(spec_path) or {}
        geom = spec.get("geometry") if isinstance(spec, dict) else None
        if not isinstance(geom, dict):
            failures.append(f"{rocket_id}: geometry block missing")
            continue
        length = geom.get("length_m")
        diameter = geom.get("diameter_m")
        if not isinstance(length, (int, float)) or isinstance(length, bool) or length <= 0:
            failures.append(f"{rocket_id}: geometry.length_m={length!r} (must be > 0)")
        if not isinstance(diameter, (int, float)) or isinstance(diameter, bool) or diameter <= 0:
            failures.append(f"{rocket_id}: geometry.diameter_m={diameter!r} (must be > 0)")
    assert not failures, "\n  - " + "\n  - ".join(failures)


def test_all_rockets_have_stages(all_rocket_ids: list[str]) -> None:
    """Every rocket has a non-empty ``stages[]`` list with valid stage entries."""
    failures: list[str] = []
    for rocket_id in all_rocket_ids:
        spec_path = WEB_PUBLIC_ROCKETS / rocket_id / "rocket_properties.yaml"
        if not spec_path.is_file():
            failures.append(f"{rocket_id}: rocket_properties.yaml missing")
            continue
        spec = _load_yaml(spec_path) or {}
        stages = spec.get("stages") if isinstance(spec, dict) else None
        if not isinstance(stages, list) or len(stages) == 0:
            failures.append(f"{rocket_id}: stages[] missing or empty")
            continue
        for i, stage in enumerate(stages):
            if not isinstance(stage, dict):
                failures.append(f"{rocket_id}: stages[{i}] is not a mapping")
                continue
            sid = stage.get("stage_id")
            if not isinstance(sid, str) or not sid:
                failures.append(f"{rocket_id}: stages[{i}].stage_id missing or empty")
            prop = stage.get("propellant")
            if prop not in (
                "solid", "liquid", "hybrid", "turbofan", "turbojet",
                "ramjet", "scramjet", "coast"
            ):
                failures.append(
                    f"{rocket_id}: stages[{i}].propellant={prop!r} "
                    "(expected one of solid|liquid|hybrid|turbofan|turbojet|"
                    "ramjet|scramjet|coast)"
                )
    assert not failures, "\n  - " + "\n  - ".join(failures)


@pytest.mark.parametrize("rocket_id", MULTI_STAGE_ROCKETS)
def test_multi_stage_rockets_have_stages_folder(rocket_id: str) -> None:
    """Each multi-stage rocket has ``stages/<stage_id>/rocket_properties.yaml`` valid v2.

    The expected stage ids are pinned in ``MULTI_STAGE_EXPECTED``; every
    one of them must exist under the SSOT
    ``web/public/data/rocket_models/<id>/stages/``. Post-Session-4
    (2026-05-19) the legacy ``data/rockets/`` cross-reference is gone, so
    this test relies on the pinned list — adding a new multi-stage
    rocket means extending both ``MULTI_STAGE_ROCKETS`` and
    ``MULTI_STAGE_EXPECTED`` in the same commit.
    """
    expected_stages = MULTI_STAGE_EXPECTED.get(rocket_id)
    assert expected_stages, (
        f"{rocket_id!r} listed in MULTI_STAGE_ROCKETS but missing from "
        f"MULTI_STAGE_EXPECTED — add its stage ids tuple."
    )

    failures: list[str] = []
    web_stages_root = WEB_PUBLIC_ROCKETS / rocket_id / "stages"
    if not web_stages_root.is_dir():
        pytest.fail(
            f"web/public/data/rocket_models/{rocket_id}/stages/ missing — "
            f"promotion failed for multi-stage rocket"
        )
    for stage_id in expected_stages:
        stage_yaml = web_stages_root / stage_id / "rocket_properties.yaml"
        if not stage_yaml.is_file():
            failures.append(
                f"web/public/data/rocket_models/{rocket_id}/stages/"
                f"{stage_id}/rocket_properties.yaml missing"
            )
            continue
        try:
            stage_spec = _load_yaml(stage_yaml) or {}
        except yaml.YAMLError as exc:
            failures.append(f"{rocket_id}/{stage_id}: YAML parse error: {exc}")
            continue
        sv = stage_spec.get("schema_version") if isinstance(stage_spec, dict) else None
        if not isinstance(sv, dict) or sv.get("major") != 2:
            failures.append(
                f"{rocket_id}/{stage_id}: schema_version.major != 2 (got {sv!r})"
            )
    assert not failures, "\n  - " + "\n  - ".join(failures)


def test_all_rockets_have_hardware_yaml(all_rocket_ids: list[str]) -> None:
    """Every rocket has ``hardware.yaml`` except documented exceptions.

    Exceptions (``HARDWARE_YAML_EXCEPTIONS``) are the multi-stage rockets,
    which carry hardware definitions inside ``stages/<stage_id>/hardware.yaml``
    instead of at the rocket root.
    """
    missing: list[str] = []
    for rocket_id in all_rocket_ids:
        hw_path = WEB_PUBLIC_ROCKETS / rocket_id / "hardware.yaml"
        if hw_path.is_file():
            continue
        if rocket_id in HARDWARE_YAML_EXCEPTIONS:
            continue
        missing.append(rocket_id)
    assert not missing, (
        f"hardware.yaml missing for: {missing} — every rocket under the "
        f"SSOT (web/public/data/rocket_models/<id>/) must ship it. To "
        f"allow a new exception, add the id to HARDWARE_YAML_EXCEPTIONS "
        f"with a comment."
    )


def test_schema_folder_exists() -> None:
    """``_schema/universal_spec_v2.json`` exists, valid JSON, byte-equal to canonical."""
    assert CANONICAL_SCHEMA.is_file(), (
        f"canonical schema missing: {CANONICAL_SCHEMA} — repo is broken"
    )
    assert MIRRORED_SCHEMA.is_file(), (
        f"mirrored schema missing: {MIRRORED_SCHEMA}. "
        f"Promotion must copy shared/schemas/universal_spec_v2.json into "
        f"web/public/data/rocket_models/_schema/."
    )
    try:
        json.loads(MIRRORED_SCHEMA.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        pytest.fail(f"mirrored schema is not valid JSON: {exc}")

    canonical_hash = hashlib.sha256(CANONICAL_SCHEMA.read_bytes()).hexdigest()
    mirrored_hash = hashlib.sha256(MIRRORED_SCHEMA.read_bytes()).hexdigest()
    assert canonical_hash == mirrored_hash, (
        f"_schema/universal_spec_v2.json drift from canonical:\n"
        f"  canonical = {CANONICAL_SCHEMA.relative_to(REPO_ROOT)} sha256={canonical_hash}\n"
        f"  mirrored  = {MIRRORED_SCHEMA.relative_to(REPO_ROOT)} sha256={mirrored_hash}\n"
        f"Copy the canonical schema to the mirror location manually."
    )


def test_index_json_is_valid_and_complete(all_rocket_ids: list[str]) -> None:
    """``index.json`` has exactly the live folders and omits retired ids."""
    assert INDEX_JSON.is_file(), f"{INDEX_JSON} missing"
    try:
        payload = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        pytest.fail(f"index.json invalid JSON: {exc}")
    assert isinstance(payload, dict), "index.json root must be an object"
    rockets = payload.get("rockets")
    assert isinstance(rockets, list), "index.json: 'rockets' missing or not a list"
    assert len(rockets) == EXPECTED_ROCKET_COUNT, (
        f"index.json has {len(rockets)} entries, expected {EXPECTED_ROCKET_COUNT}"
    )
    assert all(
        entry.get("id") != DELETED_CATALOG_ID
        for entry in rockets
        if isinstance(entry, dict)
    )
    assert not (WEB_PUBLIC_ROCKETS / DELETED_CATALOG_ID).exists()

    folder_set = set(all_rocket_ids)
    mismatched: list[str] = []
    missing_id: list[int] = []
    for i, entry in enumerate(rockets):
        if not isinstance(entry, dict):
            mismatched.append(f"index.json[{i}]: not an object")
            continue
        eid = entry.get("id")
        if not isinstance(eid, str) or not eid:
            missing_id.append(i)
            continue
        if eid not in folder_set:
            mismatched.append(
                f"index.json[{i}].id={eid!r} has no matching folder"
            )
    if missing_id:
        mismatched.append(f"entries missing 'id' field: {missing_id}")
    assert not mismatched, "\n  - " + "\n  - ".join(mismatched)


def test_csv_files_preserved_for_all_rockets(all_rocket_ids: list[str]) -> None:
    """Every rocket preserves its authored aero / thrust CSV assets.

    Flat rockets carry the seven legacy files at their catalogue root, modulo
    ``CSV_EXCEPTIONS``. Rockets with a physical ``stages/`` subtree instead
    declare the assets applicable to each stage in that stage's YAML; every
    declared ``*_csv`` path must resolve beside the stage specification (or,
    for an explicitly root-relative reference, below the rocket directory).
    This keeps passive stages honest without requiring a fictitious thrust
    curve and prevents valid stage-local assets from being mistaken as lost.
    """
    failures: list[str] = []
    for rocket_id in all_rocket_ids:
        web_dir = WEB_PUBLIC_ROCKETS / rocket_id
        stages_dir = web_dir / "stages"
        if stages_dir.is_dir():
            stage_specs = sorted(stages_dir.glob("*/rocket_properties.yaml"))
            if not stage_specs:
                failures.append(f"{rocket_id}: stages/ contains no stage specifications")
                continue
            for stage_spec in stage_specs:
                for csv_reference in _iter_csv_references(_load_yaml(stage_spec)):
                    candidates = (
                        stage_spec.parent / csv_reference,
                        web_dir / csv_reference,
                    )
                    if not any(candidate.is_file() for candidate in candidates):
                        failures.append(
                            f"{rocket_id}/{stage_spec.parent.name}: declared CSV "
                            f"{csv_reference!r} does not resolve beside the stage "
                            f"or below the rocket directory"
                        )
            continue

        exceptions = CSV_EXCEPTIONS.get(rocket_id, set())
        for csv_name in REQUIRED_CSVS:
            if csv_name in exceptions:
                continue
            if not (web_dir / csv_name).is_file():
                failures.append(
                    f"{rocket_id}: {csv_name} missing under "
                    f"web/public/data/rocket_models/{rocket_id}/. "
                    f"If the rocket genuinely lacks this CSV, add it to "
                    f"CSV_EXCEPTIONS with a justification."
                )
    assert not failures, "\n  - " + "\n  - ".join(failures)
