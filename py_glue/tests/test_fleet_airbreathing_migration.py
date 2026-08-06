"""J-R10.6.1 — Fleet air-breathing propulsion migration tests.

Pins the data-layer contract for the R10 air-breathing propulsion fleet
upgrade on the live SSOT (``web/public/data/rocket_models/``):

  * ``meteor_lite`` (MBDA Meteor BVRAAM) — sustainer migrated from the
    pre-R10 hybrid-engine proxy to the real ``RamjetEngine`` (R10.1)
    physics.
  * ``asmp_lite``  (Air-Sol Moyenne Portee Amelioree — French nuclear
    stand-off cruise) — added with a short solid booster + ramjet
    sustainer (R10.1 consumer).
  * ``x43_lite``   (NASA X-43 Hyper-X research demonstrator) — added
    with a Pegasus-class boost + pure scramjet sustainer (R10.2 consumer).

Companion to ``test_fleet_propulsion_upgrade.py`` — this file focuses on
the *migration deltas* (hybrid→ramjet retirement, schema validation via
``jsonschema``, JSON↔YAML round-trip, index.json visibility) and is
intentionally readable in isolation as the R10.6 acceptance trace.

Layer 8 only (data) — no flight code is exercised here.

@req SR-FLEET-AIRBREATHING-001 — DAL B air-breathing fleet data contract
@req SR-DSN-RAMJET-001         — RamjetEngine consumer surface
@req SR-DSN-SCRAMJET-001       — ScramjetEngine consumer surface
@req SR-DATA-SSOT-001          — Rocket Data SSOT (AGENTS.md §6.2)
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SSOT_BASE = REPO_ROOT / "web" / "public" / "data" / "rocket_models"
INDEX_JSON = SSOT_BASE / "index.json"
SCHEMA_JSON = SSOT_BASE / "_schema" / "universal_spec_v2.json"

REGENERATE_TOOL = REPO_ROOT / "tools" / "regenerate_rocket_json.py"

AIRBREATHING_FLEET = ("meteor_lite", "asmp_lite", "x43_lite")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _yaml(rocket_id: str) -> dict:
    path = SSOT_BASE / rocket_id / "rocket_properties.yaml"
    assert path.is_file(), f"{rocket_id}: missing {path.relative_to(REPO_ROOT)}"
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _json_sidecar(rocket_id: str) -> dict:
    path = SSOT_BASE / rocket_id / "rocket_properties.json"
    assert path.is_file(), f"{rocket_id}: missing {path.relative_to(REPO_ROOT)}"
    return json.loads(path.read_text(encoding="utf-8"))


def _sustainer_stage(spec: dict) -> dict:
    """Return the second (index 1) stage block — both meteor + asmp +
    x43 carry the air-breather as the post-boost stage."""
    stages = spec.get("stages")
    assert isinstance(stages, list) and len(stages) >= 2, (
        f"expected multi-stage rocket, got stages={stages!r}"
    )
    return stages[1]


# ---------------------------------------------------------------------------
# Test 1 — meteor_lite: hybrid-proxy retired, real RamjetEngine wired in
# ---------------------------------------------------------------------------

def test_meteor_propellant_is_ramjet_not_hybrid() -> None:
    """``meteor_lite.stages[1].propellant`` is ``ramjet`` (not ``hybrid``).

    Pre-R10 the Meteor was modelled with a ``HybridEngine`` proxy because
    no ramjet primitive existed. R10.1 added the real
    ``jihad::dynamics::RamjetEngine``; this test pins the migration so a
    revert (or a typo on ``ramjet``) is caught at the data layer.
    """
    spec = _yaml("meteor_lite")
    sustainer = _sustainer_stage(spec)
    propellant = sustainer.get("propellant")
    assert propellant == "ramjet", (
        f"meteor_lite sustainer propellant expected 'ramjet' (post-R10.1), "
        f"got {propellant!r} — hybrid proxy must not regress."
    )
    assert "hybrid" not in sustainer, (
        "meteor_lite sustainer still carries a 'hybrid' block — the old "
        "proxy must be deleted or the C++ loader could mis-pick the engine."
    )
    ramjet = sustainer.get("ramjet")
    assert isinstance(ramjet, dict) and ramjet, (
        "meteor_lite sustainer is missing its 'ramjet' sub-block — "
        "RamjetEngineSpec needs inlet + capture + fuel + nozzle fields."
    )


# ---------------------------------------------------------------------------
# Test 2 — asmp_lite: loads cleanly + sustainer is a ramjet
# ---------------------------------------------------------------------------

def test_asmp_loads_with_ramjet_sustainer() -> None:
    """``asmp_lite`` YAML loads and declares a ramjet sustainer.

    Validates the second air-breathing consumer for ``RamjetEngine``
    (Rule #10 reach for R10.1) — ASMP-A is a stand-off cruise missile
    with a short solid booster + ramjet sustainer.
    """
    folder = SSOT_BASE / "asmp_lite"
    assert folder.is_dir(), f"asmp_lite folder missing: {folder}"
    spec = _yaml("asmp_lite")
    assert (spec.get("meta") or {}).get("id") == "asmp_lite"
    booster, sustainer = spec["stages"][0], spec["stages"][1]
    assert booster.get("propellant") == "solid", (
        f"asmp_lite booster propellant expected 'solid', got "
        f"{booster.get('propellant')!r}"
    )
    assert sustainer.get("propellant") == "ramjet", (
        f"asmp_lite sustainer propellant expected 'ramjet', got "
        f"{sustainer.get('propellant')!r}"
    )
    ramjet = sustainer.get("ramjet") or {}
    assert ramjet.get("fuel") == "kerosene", (
        f"asmp_lite ramjet fuel expected 'kerosene' (typical ASMP-A "
        f"choice), got {ramjet.get('fuel')!r}"
    )


# ---------------------------------------------------------------------------
# Test 3 — x43_lite: loads cleanly + sustainer is a scramjet
# ---------------------------------------------------------------------------

def test_x43_loads_with_scramjet_sustainer() -> None:
    """``x43_lite`` YAML loads and declares a scramjet sustainer.

    Validates the first consumer for ``ScramjetEngine`` (Rule #10 reach
    for R10.2) — X-43 Hyper-X is a NASA research vehicle with a
    Pegasus-class solid boost + pure scramjet (H2 fuel).
    """
    folder = SSOT_BASE / "x43_lite"
    assert folder.is_dir(), f"x43_lite folder missing: {folder}"
    spec = _yaml("x43_lite")
    assert (spec.get("meta") or {}).get("id") == "x43_lite"
    booster, sustainer = spec["stages"][0], spec["stages"][1]
    assert booster.get("propellant") == "solid", (
        f"x43_lite booster propellant expected 'solid' (Pegasus class), got "
        f"{booster.get('propellant')!r}"
    )
    assert sustainer.get("propellant") == "scramjet", (
        f"x43_lite sustainer propellant expected 'scramjet', got "
        f"{sustainer.get('propellant')!r}"
    )
    scramjet = sustainer.get("scramjet") or {}
    assert scramjet.get("fuel") == "hydrogen", (
        f"x43_lite scramjet fuel expected 'hydrogen' (X-43A reference), "
        f"got {scramjet.get('fuel')!r}"
    )
    hv = scramjet.get("fuel_heating_value_mj_per_kg")
    assert isinstance(hv, (int, float)) and hv >= 100, (
        f"x43_lite H2 heating value must be >= 100 MJ/kg, got {hv!r}"
    )


# ---------------------------------------------------------------------------
# Test 4 — all 3 rockets pass UniversalSpec v2 schema validation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rocket_id", AIRBREATHING_FLEET)
def test_airbreathing_rocket_passes_v2_schema(rocket_id: str) -> None:
    """Each rocket's YAML validates against ``universal_spec_v2.json``.

    The mirrored schema under ``_schema/`` is hash-locked to the canonical
    ``shared/schemas/universal_spec_v2.json`` (see
    ``test_fleet_propulsion_upgrade.test_schema_mirror_hash_matches_canonical``);
    this test uses the mirror because it ships with the SSOT directory.
    """
    jsonschema = pytest.importorskip("jsonschema")
    assert SCHEMA_JSON.is_file(), f"v2 schema missing: {SCHEMA_JSON}"

    schema = json.loads(SCHEMA_JSON.read_text(encoding="utf-8"))
    instance = _yaml(rocket_id)
    sv = instance.get("schema_version") or {}
    assert sv.get("major") == 2, (
        f"{rocket_id}: schema_version.major must equal 2, got {sv!r}"
    )
    try:
        jsonschema.validate(instance=instance, schema=schema)
    except jsonschema.ValidationError as exc:
        pytest.fail(
            f"{rocket_id}: UniversalSpec v2 validation failed:\n"
            f"  path:    {'/'.join(str(p) for p in exc.absolute_path)}\n"
            f"  message: {exc.message}"
        )


# ---------------------------------------------------------------------------
# Test 5 — JSON sidecars round-trip the YAML content (no drift)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rocket_id", AIRBREATHING_FLEET)
def test_json_sidecar_round_trips_yaml(rocket_id: str) -> None:
    """The generated ``rocket_properties.json`` matches the YAML source.

    The C++ fleet runner (J-R3.13.2) reads the JSON sidecar rather than
    the YAML, so any drift here silently feeds stale propulsion physics
    into the simulator. This is the same invariant the
    ``tools/regenerate_rocket_json.py --check`` CI gate enforces, but
    scoped to the three airbreathing rockets so the failure message names
    which one drifted first.
    """
    yaml_data = _yaml(rocket_id)
    json_data = _json_sidecar(rocket_id)
    # The YAML → JSON conversion is canonical (the tool dumps via the
    # default ``json.dumps`` with sorted keys); compare via round-trip
    # through JSON to normalise away YAML-specific representation
    # differences (e.g. tuple vs list, unicode).
    assert json.loads(json.dumps(yaml_data, sort_keys=True)) == json.loads(
        json.dumps(json_data, sort_keys=True)
    ), (
        f"{rocket_id}: rocket_properties.json drifted from "
        f"rocket_properties.yaml — re-run "
        f"`python3 tools/regenerate_rocket_json.py --write` and commit."
    )

    # Cross-check with the CI gate so a tool bug doesn't slip past us.
    result = subprocess.run(
        [sys.executable, str(REGENERATE_TOOL), "--check"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, (
        f"regenerate_rocket_json.py --check exited "
        f"{result.returncode}\nstdout: {result.stdout}\nstderr: {result.stderr}"
    )


# ---------------------------------------------------------------------------
# Test 6 — index.json lists all 3 airbreathing rockets
# ---------------------------------------------------------------------------

def test_index_json_lists_all_airbreathing_rockets() -> None:
    """``index.json`` enumerates ``meteor_lite``, ``asmp_lite``, ``x43_lite``.

    The manifest is the fleet-picker source of truth for the Vue wizard;
    rocket folders that aren't listed here are invisible to the UI even
    if their YAML is valid on disk. This is the data-layer analogue of
    Rule #10 (Consumer-Reach) for the air-breathing fleet additions.
    """
    assert INDEX_JSON.is_file(), f"index.json missing: {INDEX_JSON}"
    payload = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    rockets = payload.get("rockets")
    assert isinstance(rockets, list), "index.json: 'rockets' must be a list"

    ids_in_manifest = {entry.get("id") for entry in rockets if isinstance(entry, dict)}
    missing = [r for r in AIRBREATHING_FLEET if r not in ids_in_manifest]
    assert not missing, (
        f"index.json: airbreathing fleet entries missing from manifest: "
        f"{missing} (have ids: {sorted(ids_in_manifest)})"
    )

    # Each enumerated entry must map back to a real folder on disk.
    for entry in rockets:
        if entry.get("id") in AIRBREATHING_FLEET:
            folder = SSOT_BASE / entry["id"]
            assert folder.is_dir(), (
                f"index.json lists {entry['id']!r} but its folder is missing: "
                f"{folder.relative_to(REPO_ROOT)}"
            )
