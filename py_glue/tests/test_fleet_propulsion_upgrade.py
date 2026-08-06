"""J-R10.6.1 — Fleet propulsion upgrade acceptance gate (post-SSOT migration).

Pins three R10 propulsion-physics outcomes on the live SSOT
(``web/public/data/rocket_models/``):

  * ``meteor_lite`` is no longer a "ramjet-as-hybrid-proxy" rocket — its
    sustainer now declares ``propellant: ramjet`` and carries the real
    ``RamjetEngine`` (R10.1) spec block.
  * ``asmp_lite`` (Air-Sol Moyenne Portee Amelioree — French nuclear
    stand-off cruise) joins the fleet with a solid booster + ramjet
    sustainer pair (R10.1 consumer).
  * ``x43_lite`` (NASA X-43 Hyper-X research demonstrator) joins the
    fleet with a Pegasus-class boost + pure scramjet sustainer
    (R10.2 consumer).

Together the three rockets close ``R10`` reach for the ramjet + scramjet
primitives by giving each one at least one mission-wizard consumer.

The tests intentionally rely only on the SSOT layout + the two CI gates
(``tools/regenerate_rocket_json.py --check`` + ``tools/check_rocket_ssot.py
--check``); they do not exercise the C++ runner, the FastAPI endpoints,
or the Vue layer. Backend-First (Rule #1) keeps the propulsion physics
wiring on the engine side; this file just pins the data contract.

@req SR-DATA-SSOT-001 — SSOT enforcement
@req SR-DSN-RAMJET-001 — meteor_lite + asmp_lite ramjet engine consumer
@req SR-DSN-SCRAMJET-001 — x43_lite scramjet engine consumer
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SSOT_BASE = REPO_ROOT / "web" / "public" / "data" / "rocket_models"
INDEX_JSON = SSOT_BASE / "index.json"
CANONICAL_SCHEMA = REPO_ROOT / "shared" / "schemas" / "universal_spec_v2.json"
MIRRORED_SCHEMA = SSOT_BASE / "_schema" / "universal_spec_v2.json"

REGENERATE_TOOL = REPO_ROOT / "tools" / "regenerate_rocket_json.py"
SSOT_GATE_TOOL = REPO_ROOT / "tools" / "check_rocket_ssot.py"

EXPECTED_ROCKET_COUNT_POST_R10 = 35


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _rocket_yaml(rocket_id: str) -> dict:
    path = SSOT_BASE / rocket_id / "rocket_properties.yaml"
    assert path.is_file(), (
        f"{rocket_id}: rocket_properties.yaml missing under "
        f"{path.relative_to(REPO_ROOT)}"
    )
    return _load_yaml(path)


# ---------------------------------------------------------------------------
# Test 1 — meteor_lite: hybrid proxy retired in favour of real RamjetEngine
# ---------------------------------------------------------------------------

def test_meteor_uses_ramjet_not_hybrid() -> None:
    """The sustainer stage must declare ``propellant: ramjet`` with the
    full ``ramjet`` sub-block populated. The legacy ``hybrid`` proxy is
    forbidden — its presence would mean the R10.1 RamjetEngine wiring
    silently regressed back to the pre-R10 placeholder model.
    """
    spec = _rocket_yaml("meteor_lite")
    stages = spec.get("stages")
    assert isinstance(stages, list) and len(stages) >= 2, (
        f"meteor_lite must be multi-stage (booster + sustainer); got "
        f"{stages!r}"
    )
    sustainer = stages[1]
    assert sustainer.get("stage_id") == "sustainer", (
        f"meteor_lite.stages[1].stage_id expected 'sustainer', got "
        f"{sustainer.get('stage_id')!r}"
    )
    assert sustainer.get("propellant") == "ramjet", (
        f"meteor_lite.stages[1].propellant expected 'ramjet' "
        f"(R10.1 RamjetEngine consumer), got "
        f"{sustainer.get('propellant')!r}. Did the hybrid proxy regress?"
    )
    # Legacy hybrid block must be gone; ramjet block must be populated.
    assert "hybrid" not in sustainer, (
        "meteor_lite.stages[1].hybrid still present — the hybrid proxy "
        "block must be deleted when switching to ramjet (otherwise the "
        "C++ loader could mis-pick the engine)."
    )
    ramjet = sustainer.get("ramjet")
    assert isinstance(ramjet, dict) and ramjet, (
        "meteor_lite.stages[1].ramjet missing or empty — RamjetEngineSpec "
        "needs at least inlet + capture + fuel + nozzle fields."
    )
    # Spot-check the spec fields the C++ RamjetEngineSpec consumes.
    for field in (
        "inlet_kind",
        "capture_area_m2",
        "fuel",
        "fuel_heating_value_mj_per_kg",
        "nozzle_exit_area_m2",
        "design_mach",
        "isp_vacuum_s",
    ):
        assert field in ramjet, (
            f"meteor_lite.stages[1].ramjet missing field {field!r} — "
            f"required by jihad::dynamics::RamjetEngineSpec"
        )


# ---------------------------------------------------------------------------
# Test 2 — asmp_lite: present + v2 schema + ramjet sustainer
# ---------------------------------------------------------------------------

def test_asmp_lite_exists_in_v2_schema() -> None:
    """``asmp_lite`` folder, v2 manifest, and SSOT contract are intact."""
    folder = SSOT_BASE / "asmp_lite"
    assert folder.is_dir(), (
        f"asmp_lite folder missing under {folder.relative_to(REPO_ROOT)}"
    )
    spec = _rocket_yaml("asmp_lite")

    sv = spec.get("schema_version")
    assert isinstance(sv, dict) and sv.get("major") == 2, (
        f"asmp_lite schema_version.major must equal 2, got {sv!r}"
    )

    meta = spec.get("meta") or {}
    assert meta.get("id") == "asmp_lite", (
        f"asmp_lite meta.id mismatch: {meta.get('id')!r}"
    )
    assert isinstance(meta.get("display_name"), str) and meta["display_name"].strip(), (
        "asmp_lite meta.display_name missing or empty"
    )

    geom = spec.get("geometry") or {}
    assert geom.get("length_m", 0) > 0, "asmp_lite geometry.length_m must be > 0"
    assert geom.get("diameter_m", 0) > 0, "asmp_lite geometry.diameter_m must be > 0"

    stages = spec.get("stages")
    assert isinstance(stages, list) and len(stages) == 2, (
        f"asmp_lite must be 2-stage (solid booster + ramjet sustainer), "
        f"got {len(stages) if isinstance(stages, list) else stages!r}"
    )
    assert stages[0].get("propellant") == "solid", (
        f"asmp_lite.stages[0].propellant expected 'solid' (booster), got "
        f"{stages[0].get('propellant')!r}"
    )
    assert stages[1].get("propellant") == "ramjet", (
        f"asmp_lite.stages[1].propellant expected 'ramjet', got "
        f"{stages[1].get('propellant')!r}"
    )
    assert isinstance(stages[1].get("ramjet"), dict) and stages[1]["ramjet"], (
        "asmp_lite.stages[1].ramjet block missing or empty"
    )

    # Air-launch invariants (schema enforces these via allOf but pin them
    # here so a YAML edit can't silently break the wizard's launch IC).
    launch = spec.get("launch") or {}
    assert launch.get("mode") == "air", (
        f"asmp_lite launch.mode expected 'air', got {launch.get('mode')!r}"
    )
    assert launch.get("altitude_m", 0) > 0, "asmp_lite launch.altitude_m must be > 0"
    assert launch.get("carrier_speed_mps", 0) > 0, (
        "asmp_lite launch.carrier_speed_mps must be > 0"
    )


# ---------------------------------------------------------------------------
# Test 3 — x43_lite: present + v2 schema + scramjet sustainer
# ---------------------------------------------------------------------------

def test_x43_lite_uses_scramjet() -> None:
    """``x43_lite`` sustainer must declare ``propellant: scramjet`` with
    the full ``scramjet`` sub-block populated. Boost stage is Pegasus-
    class solid that brings the vehicle above the scramjet's
    ``minimum_lighting_mach`` floor (Mach 4.5).
    """
    folder = SSOT_BASE / "x43_lite"
    assert folder.is_dir(), (
        f"x43_lite folder missing under {folder.relative_to(REPO_ROOT)}"
    )
    spec = _rocket_yaml("x43_lite")

    sv = spec.get("schema_version")
    assert isinstance(sv, dict) and sv.get("major") == 2, (
        f"x43_lite schema_version.major must equal 2, got {sv!r}"
    )

    stages = spec.get("stages")
    assert isinstance(stages, list) and len(stages) == 2, (
        f"x43_lite must be 2-stage (solid boost + scramjet), "
        f"got {len(stages) if isinstance(stages, list) else stages!r}"
    )
    # Stage 1 = solid Pegasus-class boost.
    assert stages[0].get("propellant") == "solid", (
        f"x43_lite.stages[0].propellant expected 'solid' (boost), got "
        f"{stages[0].get('propellant')!r}"
    )
    # Stage 2 = pure scramjet research vehicle.
    sustainer = stages[1]
    assert sustainer.get("propellant") == "scramjet", (
        f"x43_lite.stages[1].propellant expected 'scramjet' "
        f"(R10.2 ScramjetEngine consumer), got "
        f"{sustainer.get('propellant')!r}"
    )
    scramjet = sustainer.get("scramjet")
    assert isinstance(scramjet, dict) and scramjet, (
        "x43_lite.stages[1].scramjet missing or empty — "
        "ScramjetEngineSpec needs inlet + capture + fuel + nozzle fields."
    )
    # Pin the X-43A-class fuel + Mach floor — these are the fields that
    # distinguish a scramjet from a ramjet in the C++ engine class.
    assert scramjet.get("fuel") == "hydrogen", (
        f"x43_lite.stages[1].scramjet.fuel expected 'hydrogen' "
        f"(X-43A reference vehicle), got {scramjet.get('fuel')!r}"
    )
    minimum_lighting = scramjet.get("minimum_lighting_mach")
    assert (
        isinstance(minimum_lighting, (int, float))
        and not isinstance(minimum_lighting, bool)
        and minimum_lighting > 0
    ), (
        f"x43_lite.stages[1].scramjet.minimum_lighting_mach missing or "
        f"non-positive ({minimum_lighting!r}) — scramjet ignition floor "
        f"is mandatory per Heiser & Pratt §7.4."
    )
    # The H2 fuel heating value (~120 MJ/kg) is the source of the
    # scramjet's huge Isp lead over kerosene; pin it so a typo on
    # 'hydrogen' fuel can't silently halve the propellant energy.
    hv = scramjet.get("fuel_heating_value_mj_per_kg")
    assert isinstance(hv, (int, float)) and hv >= 100, (
        f"x43_lite.stages[1].scramjet.fuel_heating_value_mj_per_kg "
        f"expected H2-class (>= 100 MJ/kg), got {hv!r}"
    )


# ---------------------------------------------------------------------------
# Test 4 — index.json catalogue lists the new rockets and matches the count
# ---------------------------------------------------------------------------

def test_index_json_includes_new_rockets() -> None:
    """``index.json`` must list both new rockets at the post-R10 count.

    The manifest is the fleet-picker source of truth for the wizard; any
    rocket folder that isn't enumerated here would be invisible to the UI
    even if the YAML is valid on disk.
    """
    assert INDEX_JSON.is_file(), f"index.json missing under {INDEX_JSON}"
    payload = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    assert isinstance(payload, dict), "index.json root must be a JSON object"
    rockets = payload.get("rockets")
    assert isinstance(rockets, list), "index.json: 'rockets' missing or not a list"

    ids = [entry.get("id") for entry in rockets if isinstance(entry, dict)]
    assert "asmp_lite" in ids, (
        f"index.json: 'asmp_lite' missing from rockets[] (post-R10 fleet)"
    )
    assert "x43_lite" in ids, (
        f"index.json: 'x43_lite' missing from rockets[] (post-R10 fleet)"
    )

    assert len(rockets) == EXPECTED_ROCKET_COUNT_POST_R10, (
        f"index.json count drifted: expected "
        f"{EXPECTED_ROCKET_COUNT_POST_R10} active rockets after the R10 "
        f"propulsion upgrade and subsequent explicit product retirements, "
        f"got {len(rockets)}"
    )

    # Every id must map to an actual folder on disk so the wizard's
    # `?id=` query can resolve it.
    folder_set = {
        d.name for d in SSOT_BASE.iterdir()
        if d.is_dir() and not d.name.startswith("_")
    }
    missing_folders = sorted(set(ids) - folder_set)
    assert not missing_folders, (
        f"index.json lists ids with no matching folder: {missing_folders}"
    )


# ---------------------------------------------------------------------------
# Test 5 — JSON sidecars are in sync with the YAML SSOT
# ---------------------------------------------------------------------------

def test_regenerate_json_no_drift() -> None:
    """``tools/regenerate_rocket_json.py --check`` exits 0 with no drift.

    The C++ fleet runner (J-R3.13.2) reads the JSON sidecars rather than
    the YAML, so any drift between the two would silently feed stale
    propulsion physics into the simulator. The CI gate enforces this in
    out-of-process mode; we mirror the invocation here so the failure
    message names every drifted file directly.
    """
    result = subprocess.run(
        [sys.executable, str(REGENERATE_TOOL), "--check"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, (
        f"regenerate_rocket_json.py --check exited "
        f"{result.returncode}\n"
        f"stdout: {result.stdout}\n"
        f"stderr: {result.stderr}\n"
        f"Run `python3 tools/regenerate_rocket_json.py --write` to refresh."
    )
    assert "in sync" in result.stdout, result.stdout


# ---------------------------------------------------------------------------
# Test 6 — SSOT drift gate stays clean after the fleet additions
# ---------------------------------------------------------------------------

def test_check_rocket_ssot_passes() -> None:
    """``tools/check_rocket_ssot.py --check`` reports zero legacy-path
    violations after adding asmp_lite + x43_lite.

    The new rocket YAMLs were drafted by hand for the SSOT directly (no
    promotion needed), so their ``provenance.notes`` must NOT reference
    the three legacy data trees deleted in Session 4 of the SSOT
    migration. The gate would catch the regression; pinning it as a test
    avoids waiting for the CI run to surface it.
    """
    result = subprocess.run(
        [sys.executable, str(SSOT_GATE_TOOL), "--check"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, (
        f"check_rocket_ssot.py --check exited {result.returncode}\n"
        f"stdout: {result.stdout}\n"
        f"stderr: {result.stderr}"
    )
    assert "No violations found" in result.stdout, result.stdout


# ---------------------------------------------------------------------------
# Bonus invariant — the JSON Schema mirror still hash-matches the canonical
# ---------------------------------------------------------------------------

def test_schema_mirror_hash_matches_canonical() -> None:
    """``_schema/universal_spec_v2.json`` SHA-256 == canonical SHA-256.

    This is the same Check 5 enforced by
    ``test_web_public_schema.py::test_schema_folder_exists`` — we pin it
    here too so the ramjet/scramjet enum additions can't drift between
    the two copies inside one session.
    """
    assert CANONICAL_SCHEMA.is_file(), f"canonical schema missing: {CANONICAL_SCHEMA}"
    assert MIRRORED_SCHEMA.is_file(), f"mirrored schema missing: {MIRRORED_SCHEMA}"
    canonical = hashlib.sha256(CANONICAL_SCHEMA.read_bytes()).hexdigest()
    mirrored = hashlib.sha256(MIRRORED_SCHEMA.read_bytes()).hexdigest()
    assert canonical == mirrored, (
        f"schema mirror drift:\n"
        f"  canonical = sha256={canonical}\n"
        f"  mirrored  = sha256={mirrored}\n"
        f"Re-copy shared/schemas/universal_spec_v2.json into "
        f"web/public/data/rocket_models/_schema/."
    )


# ---------------------------------------------------------------------------
# Smoke — every new rocket carries its expected aero CSV + hardware files
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("rocket_id", ["asmp_lite", "x43_lite"])
def test_new_rockets_have_required_assets(rocket_id: str) -> None:
    """The required aero/thrust CSV references + hardware.yaml exist in SSOT.

    Mirrors ``test_web_public_schema.py::test_csv_files_preserved_for_all_rockets``
    + ``test_all_rockets_have_hardware_yaml`` for the two new rockets so
    a missing template asset shows up here directly.

    Layout note: multi-stage rockets can source assets from
    ``stages/<stage_id>/...`` files. We therefore validate every referenced
    CSV path in ``rocket_properties.yaml`` (aero + per-stage thrust curve)
    instead of forcing all files to be at the folder root.
    """
    folder = SSOT_BASE / rocket_id
    spec = _rocket_yaml(rocket_id)
    aero_cfg = spec.get("aero", {})
    stages = spec.get("stages", [])
    assert isinstance(stages, list) and stages, f"{rocket_id}: stages must be a list"

    expected_static_files = (
        "rocket_properties.yaml",
        "rocket_properties.json",
        "hardware.yaml",
    )
    missing = sorted(
        f for f in expected_static_files if not (folder / f).is_file()
    )

    expected_csv_paths: set[str] = set()
    for key in (
        "aero_coeffs_csv",
        "ca_3d_motor_on_csv",
        "ca_3d_motor_off_csv",
        "damping_coeffs_csv",
        "fin_deflection_csv",
        "fin_deflection_drag_csv",
        "roll_aero_csv",
        "launcher_support_caa_csv",
    ):
        value = aero_cfg.get(key)
        if isinstance(value, str):
            expected_csv_paths.add(value)

    for stage in stages:
        if not isinstance(stage, dict):
            continue
        for engine in ("solid", "liquid", "hybrid", "ramjet", "scramjet"):
            engine_cfg = stage.get(engine)
            if not isinstance(engine_cfg, dict):
                continue
            thrust_csv = engine_cfg.get("thrust_curve_csv")
            if isinstance(thrust_csv, str):
                expected_csv_paths.add(thrust_csv)

    missing.extend(
        sorted(p for p in expected_csv_paths if not (folder / p).is_file())
    )

    assert not missing, (
        f"{rocket_id}: missing required files under "
        f"{folder.relative_to(REPO_ROOT)}: {missing}"
    )
