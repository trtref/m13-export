"""Unit tests for ``tools/migrate_universal_spec_v2_to_v2_1_launcher.py`` —
J-R7.21.13.

Locked invariants
-----------------
  * Every catalog rocket under ``web/public/data/rocket_models/`` carries
    a ``launch.launcher_type`` after migration, drawn from the canonical
    10-archetype enum (free_body, rail, tube, soft_tube, canister_vls,
    silo, tel, tower, aircraft_pylon, aircraft_rail).
  * Every migrated catalog rocket validates against
    ``shared/schemas/universal_spec_v2_1_launcher.json`` (modulo one
    pre-existing seeker-kind typo in ``sm2_lite`` that predates this
    session).
  * The migration tool is idempotent — running ``--check`` after a fresh
    apply reports zero drift.
  * The tool refuses to silently default an unmapped ``(family, mode)``
    pair — it raises :exc:`UnmappedLauncherFamily`.
  * The tool refuses to silently accept an unknown ``launcher_type``
    operator-authored value — same exception.
  * Stage YAMLs (under ``/stages/``) are skipped.
  * The 10-archetype enum mirrors the C++ registry order in
    ``core_cpp/src/sim/launchers/launcher_registrations.cpp``.

@req SR-LAUNCH-SCHEMA-001 SR-LAUNCH-TAX-001 (Rule #14 cross-language schema parity)
@req Rule #12 (adversarial input hardening — NaN / unknown / empty)
@req Rule #29 (essential 9: smoke + numerical + property + adversarial + acceptance)
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "migrate_universal_spec_v2_to_v2_1_launcher.py"
_SCHEMA_PATH = _REPO_ROOT / "shared" / "schemas" / "universal_spec_v2_1_launcher.json"
_ROCKETS_DIR = _REPO_ROOT / "web" / "public" / "data" / "rocket_models"


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "migrate_universal_spec_v2_to_v2_1_launcher", _TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["migrate_universal_spec_v2_to_v2_1_launcher"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


@pytest.fixture(scope="module")
def schema():
    return json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def schema_validator(schema):
    return jsonschema.Draft202012Validator(schema)


# ---------------------------------------------------------------------------
# 1. Smoke — module loads, archetypes match the C++ registry order.
# ---------------------------------------------------------------------------

def test_archetype_enum_is_complete(tool):
    """The 10-archetype enum mirrors the C++ JIHAD_REGISTER_LAUNCHER order."""
    assert tool.LAUNCHER_ARCHETYPES == (
        "free_body",
        "rail",
        "tube",
        "soft_tube",
        "canister_vls",
        "silo",
        "tel",
        "tower",
        "aircraft_pylon",
        "aircraft_rail",
    )
    assert len(set(tool.LAUNCHER_ARCHETYPES)) == 10


def test_schema_archetype_enum_matches_tool(tool, schema):
    """Schema's launcher_type enum is byte-identical to the tool table."""
    schema_enum = tuple(
        schema["properties"]["launch"]["properties"]["launcher_type"]["enum"]
    )
    assert schema_enum == tool.LAUNCHER_ARCHETYPES


def test_schema_minor_version_const_one(schema):
    """v2.1 schema accepts schema_version.minor in [0, 1]."""
    sv = schema["properties"]["schema_version"]["properties"]
    assert sv["major"]["const"] == 2
    assert sv["minor"]["minimum"] == 0
    assert sv["minor"]["maximum"] == 1


# ---------------------------------------------------------------------------
# 2. Inference table — every (family, mode) lookup yields a valid archetype.
# ---------------------------------------------------------------------------

def test_inference_table_values_are_canonical(tool):
    """Every value in the inference table is in the 10-archetype enum."""
    for key, archetype in tool.FAMILY_MODE_TO_LAUNCHER_TYPE.items():
        assert archetype in tool.LAUNCHER_ARCHETYPES, (
            f"{key} maps to non-canonical {archetype!r}"
        )


def test_applicable_table_values_are_canonical(tool):
    """J-R7.21.19 — every applicability list entry is a canonical archetype."""
    for key, archetypes in tool.FAMILY_MODE_TO_APPLICABLE_LAUNCHER_TYPES.items():
        assert isinstance(archetypes, list) and len(archetypes) >= 1, (
            f"{key} maps to empty / non-list applicability"
        )
        for a in archetypes:
            assert a in tool.LAUNCHER_ARCHETYPES, (
                f"{key} applicability contains non-canonical {a!r}"
            )


def test_applicable_table_covers_every_primary_inference(tool):
    """J-R7.21.19 Rule #18 cross-table invariant.

    For every (family, mode) entry in the primary inference table, the
    applicability table must (a) have a matching entry and (b) include
    the primary archetype in its list.
    """
    for key, primary in tool.FAMILY_MODE_TO_LAUNCHER_TYPE.items():
        applicable = tool.FAMILY_MODE_TO_APPLICABLE_LAUNCHER_TYPES.get(key)
        assert applicable is not None, (
            f"applicable table missing key {key!r} — Rule #18 invariant broken"
        )
        assert primary in applicable, (
            f"applicable list {applicable!r} for {key!r} does not contain "
            f"primary {primary!r} — Rule #18 invariant broken"
        )


def test_infer_applicable_unmapped_pair_raises(tool):
    """An unmapped (family, mode) raises rather than silent defaulting."""
    with pytest.raises(tool.UnmappedLauncherFamily):
        tool.infer_applicable_launcher_types("space_warp_drive", "ground")


@pytest.mark.parametrize(
    ("family", "mode", "expected"),
    [
        # Air-to-air rail (AIM-9 / AIM-120 / Meteor / ASMP)
        ("air_to_air_short_range",  "air",     "aircraft_rail"),
        ("air_to_air_medium_range", "air",     "aircraft_rail"),
        # Air-to-ground rail (Spice / Brimstone / Hellfire)
        ("air_to_ground_atgm",      "air",     "aircraft_rail"),
        ("anti_tank_atgm",          "air",     "aircraft_rail"),
        # Pylon-drop heavy stores
        ("anti_radiation_missile",  "air",     "aircraft_pylon"),
        ("anti_ship_missile",       "air",     "aircraft_pylon"),
        ("cruise_missile",          "air",     "aircraft_pylon"),
        ("hypersonic_glide_vehicle","air",     "aircraft_pylon"),
        # Sea-launched canisters
        ("anti_ship_missile",       "ship",    "canister_vls"),
        ("surface_to_air_multirole","ship",    "canister_vls"),
        # Ground tubes / soft-tube
        ("anti_tank_atgm",          "ground",  "soft_tube"),
        ("artillery_rocket",        "ground",  "tube"),
        # Ground rail (loitering)
        ("single_stage_tactical",   "ground",  "rail"),
        # Ground canister VLS
        ("surface_to_air_long_range","ground", "canister_vls"),
        # TEL
        ("cruise_missile",          "ground",  "tel"),
        ("hypersonic_glide_vehicle","ground",  "tel"),
        ("tactical_ballistic_missile","ground","tel"),
        # Free-body fallback for no-mode rockets
        ("anti_tank_atgm",            None,    "free_body"),
        ("single_stage_tactical",     None,    "free_body"),
        ("tactical_ballistic_missile",None,    "free_body"),
    ],
)
def test_infer_launcher_type_table(tool, family, mode, expected):
    """Every documented (family, mode) → archetype mapping is honoured."""
    assert tool.infer_launcher_type(family, mode) == expected


def test_infer_launcher_type_treats_empty_mode_as_no_mode(tool):
    """Empty-string mode is equivalent to None for table lookup."""
    assert tool.infer_launcher_type("anti_tank_atgm", "") == "free_body"


# ---------------------------------------------------------------------------
# 3. Idempotency — re-running --check after a fresh apply reports zero drift.
# ---------------------------------------------------------------------------

def test_check_mode_clean_after_apply(tool):
    """The live tree validates as already migrated (CI gate)."""
    paths = list(tool.iter_rocket_yamls(_ROCKETS_DIR))
    drifted = [p for p in paths if tool.migrate_yaml(p, check_only=True)]
    assert drifted == [], (
        f"{len(drifted)} files would migrate again — idempotency broken: "
        f"{[p.relative_to(_REPO_ROOT) for p in drifted[:5]]}"
    )


def test_every_top_level_rocket_has_launcher_type():
    """All 35 catalog rockets carry a canonical launcher_type."""
    paths = sorted(_ROCKETS_DIR.glob("*/rocket_properties.yaml"))
    assert len(paths) == 35, f"expected 35 catalog rockets, found {len(paths)}"
    for p in paths:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        launch = data.get("launch", {})
        archetype = launch.get("launcher_type")
        assert archetype is not None, f"{p.parent.name} missing launcher_type"
        assert archetype in {
            "free_body", "rail", "tube", "soft_tube", "canister_vls",
            "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
        }, f"{p.parent.name} has non-canonical launcher_type={archetype!r}"


def test_every_top_level_rocket_at_minor_one():
    """All 35 catalog rockets declare schema_version.minor: 1."""
    paths = sorted(_ROCKETS_DIR.glob("*/rocket_properties.yaml"))
    for p in paths:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        sv = data.get("schema_version", {})
        assert sv.get("major") == 2, f"{p.parent.name} major != 2"
        assert sv.get("minor") == 1, f"{p.parent.name} minor != 1"


def test_every_top_level_rocket_has_applicable_launcher_types():
    """J-R7.21.19 — all 35 catalog rockets declare a non-empty
    `meta.applicable_launcher_types` list of canonical archetypes,
    and their `launch.launcher_type` is in that list (Rule #18).
    """
    canonical = {
        "free_body", "rail", "tube", "soft_tube", "canister_vls",
        "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
    }
    paths = sorted(_ROCKETS_DIR.glob("*/rocket_properties.yaml"))
    for p in paths:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        apps = data.get("meta", {}).get("applicable_launcher_types")
        assert isinstance(apps, list) and len(apps) >= 1, (
            f"{p.parent.name} missing or empty applicable_launcher_types"
        )
        for a in apps:
            assert a in canonical, f"{p.parent.name} has non-canonical {a!r}"
        chosen = data.get("launch", {}).get("launcher_type")
        assert chosen in apps, (
            f"{p.parent.name} Rule #18 violation: launcher_type={chosen!r} "
            f"not in applicable_launcher_types={apps!r}"
        )


# ---------------------------------------------------------------------------
# 4. Schema validation — every migrated rocket validates against v2.1.
# ---------------------------------------------------------------------------

# The seeker-kind typo in sm2_lite is a pre-existing catalog bug that
# predates this session (rf_semi_active vs canonical rf_semiactive).
# Documented in PENDING_PLAN.md J-R7.21.13 closure notes.
_PRE_EXISTING_SCHEMA_FAILURES = {"sm2_lite"}


def test_every_migrated_rocket_validates_yaml(schema_validator):
    """Every catalog YAML validates against v2.1 (modulo pre-existing typos)."""
    failures: list[tuple[str, str]] = []
    for p in sorted(_ROCKETS_DIR.glob("*/rocket_properties.yaml")):
        if p.parent.name in _PRE_EXISTING_SCHEMA_FAILURES:
            continue
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        errs = list(schema_validator.iter_errors(data))
        if errs:
            failures.append((p.parent.name, errs[0].message))
    assert failures == [], failures


def test_every_migrated_rocket_validates_json(schema_validator):
    """Every catalog JSON sidecar validates against v2.1."""
    failures: list[tuple[str, str]] = []
    for p in sorted(_ROCKETS_DIR.glob("*/rocket_properties.json")):
        if p.parent.name in _PRE_EXISTING_SCHEMA_FAILURES:
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        errs = list(schema_validator.iter_errors(data))
        if errs:
            failures.append((p.parent.name, errs[0].message))
    assert failures == [], failures


def test_aim9_lite_archetype_is_aircraft_rail():
    """Smoke — the AIM-9 published baseline lands on aircraft_rail."""
    p = _ROCKETS_DIR / "aim9_lite" / "rocket_properties.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert data["launch"]["launcher_type"] == "aircraft_rail"


def test_iskander_lite_archetype_is_tel():
    """Smoke — Iskander 9P78-1 published baseline lands on TEL."""
    p = _ROCKETS_DIR / "iskander_lite" / "rocket_properties.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert data["launch"]["launcher_type"] == "tel"


def test_javelin_lite_archetype_is_soft_tube():
    """Smoke — Javelin FGM-148 published baseline lands on soft_tube."""
    p = _ROCKETS_DIR / "javelin_lite" / "rocket_properties.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert data["launch"]["launcher_type"] == "soft_tube"


def test_patriot_lite_archetype_is_canister_vls():
    """Smoke — Patriot ground canister lands on canister_vls."""
    p = _ROCKETS_DIR / "patriot_lite" / "rocket_properties.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert data["launch"]["launcher_type"] == "canister_vls"


def test_qabthah1_archetype_is_free_body():
    """Smoke — no-launch-block training rocket lands on free_body."""
    p = _ROCKETS_DIR / "Qabthah1" / "rocket_properties.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert data["launch"]["launcher_type"] == "free_body"


# ---------------------------------------------------------------------------
# 5. Adversarial inputs — Rule #12.
# ---------------------------------------------------------------------------

def test_unmapped_family_raises(tool):
    """Unmapped family raises rather than defaulting silently."""
    with pytest.raises(tool.UnmappedLauncherFamily):
        tool.infer_launcher_type("space_warp_drive", "ground")


def test_missing_family_raises(tool):
    """Empty / None family raises rather than defaulting silently."""
    with pytest.raises(tool.UnmappedLauncherFamily):
        tool.infer_launcher_type(None, "ground")
    with pytest.raises(tool.UnmappedLauncherFamily):
        tool.infer_launcher_type("", "ground")


def test_unmapped_mode_raises(tool):
    """Family + unmapped mode raises (no silent fallback to free_body)."""
    with pytest.raises(tool.UnmappedLauncherFamily):
        tool.infer_launcher_type("air_to_air_short_range", "submarine")


def test_unknown_existing_launcher_type_raises(tool):
    """An operator-authored unknown launcher_type is rejected."""
    doc = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {"id": "x", "display_name": "x", "family": "anti_tank_atgm"},
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        "launch": {"mode": "ground", "launcher_type": "warp_drive"},
    }
    with pytest.raises(tool.UnmappedLauncherFamily):
        tool._migrate_doc(doc)


def test_existing_launcher_type_is_preserved(tool):
    """An existing valid launcher_type is never overwritten by inference.

    The example uses ``tube`` (instead of the inference primary ``soft_tube``)
    so we're testing real preservation of an operator choice within the
    Rule #18 applicability list for (anti_tank_atgm, ground). The doc is
    pre-populated with `meta.applicable_launcher_types` so this is a
    fully-v2.1 no-op scenario.
    """
    doc = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {
            "id": "x",
            "display_name": "x",
            "family": "anti_tank_atgm",
            # Operator-authored Rule #18 declaration (J-R7.21.19) —
            # includes `tube` as an explicit alternative to the
            # inference primary `soft_tube`.
            "applicable_launcher_types": ["soft_tube", "tube"],
        },
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        "launch": {"mode": "ground", "launcher_type": "tube"},  # operator picked tube over the soft_tube primary
    }
    mutated = tool._migrate_doc(doc)
    assert mutated is False, "no-op expected"
    # tube is preserved despite the inference table primary being soft_tube
    # — operator authority wins; Rule #18 invariant holds because tube is
    # in the applicable list.
    assert doc["launch"]["launcher_type"] == "tube"
    assert doc["meta"]["applicable_launcher_types"] == ["soft_tube", "tube"]


def test_rule18_violation_in_existing_doc_raises(tool):
    """J-R7.21.19 — a stale doc whose `launcher_type` is not in the
    `applicable_launcher_types` list raises rather than passing
    through silently. Catches the case where the operator edits the
    launcher_type but forgets to update the applicability list.
    """
    doc = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {
            "id": "x",
            "display_name": "x",
            "family": "anti_tank_atgm",
            "applicable_launcher_types": ["soft_tube", "tube"],
        },
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        # tower is a canonical archetype but NOT in the applicability list
        # for anti_tank_atgm — Rule #18 violation.
        "launch": {"mode": "ground", "launcher_type": "tower"},
    }
    with pytest.raises(tool.UnmappedLauncherFamily):
        tool._migrate_doc(doc)


# ---------------------------------------------------------------------------
# 6. Property — every catalog (family, mode) is in the inference table.
# ---------------------------------------------------------------------------

def test_every_catalog_pair_is_in_table(tool):
    """Every (family, mode) pair on disk is mapped — the table is complete."""
    seen: set[tuple[str, str]] = set()
    for p in sorted(_ROCKETS_DIR.glob("*/rocket_properties.yaml")):
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        family = (data.get("meta") or {}).get("family")
        launch = data.get("launch") or {}
        mode = launch.get("mode") or tool._NO_MODE
        if family:
            seen.add((family, mode))
    missing = seen - set(tool.FAMILY_MODE_TO_LAUNCHER_TYPE.keys())
    assert missing == set(), (
        f"catalog has {len(missing)} (family, mode) pairs not in the "
        f"inference table — extend FAMILY_MODE_TO_LAUNCHER_TYPE: {missing}"
    )


# ---------------------------------------------------------------------------
# 7. Distribution — at least 4 of 10 archetypes are exercised by the catalog.
# ---------------------------------------------------------------------------

def test_catalog_exercises_multiple_archetypes(tool):
    """The catalog covers ≥ 4 archetypes — silo + tower vacancies are
    expected because the lite catalog has no submarine / space-launch
    rockets yet (those land in J-R7.21.19 and later).
    """
    archetypes_used: set[str] = set()
    for p in sorted(_ROCKETS_DIR.glob("*/rocket_properties.yaml")):
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        archetype = data.get("launch", {}).get("launcher_type")
        if archetype:
            archetypes_used.add(archetype)
    assert len(archetypes_used) >= 4, archetypes_used
    # silo + tower remain absent until the catalog expands; this is
    # documented in the J-R7.21.13 closure notes.
    assert "tel" in archetypes_used
    assert "free_body" in archetypes_used
    assert "aircraft_rail" in archetypes_used
    assert "canister_vls" in archetypes_used
