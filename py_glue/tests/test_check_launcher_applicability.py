"""Unit + smoke coverage for `tools/check_launcher_applicability.py`
(J-R7.21.19 Rule #18 CI gate).

Locked invariants
-----------------
  * Running the gate against the live catalog returns exit 0.
  * A missing `applicable_launcher_types` field raises a Violation.
  * A non-canonical archetype string raises a Violation.
  * A mismatch between `launch.launcher_type` and the applicability
    list raises a `rule18_cross_field` Violation.
  * Stage YAMLs are skipped (no false positives for inherited meta).
  * The canonical archetype frozenset matches the migration tool's
    `LAUNCHER_ARCHETYPES` tuple byte-for-byte.

@req SR-LAUNCH-COMPAT-001 Rule #18 (Physics-Architecture Coupling)
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_launcher_applicability.py"
_MIGRATE_PATH = _REPO_ROOT / "tools" / "migrate_universal_spec_v2_to_v2_1_launcher.py"
_ROCKETS_DIR = _REPO_ROOT / "web" / "public" / "data" / "rocket_models"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gate():
    return _load("check_launcher_applicability", _TOOL_PATH)


@pytest.fixture(scope="module")
def migrate():
    return _load("_v2_1_migrate_for_gate_test", _MIGRATE_PATH)


# ---------------------------------------------------------------------------
# 1. SSOT parity — gate's frozenset matches the migration tool's tuple
# ---------------------------------------------------------------------------

def test_gate_canonical_set_matches_migration_tool(gate, migrate):
    assert frozenset(migrate.LAUNCHER_ARCHETYPES) == gate.CANONICAL_LAUNCHER_ARCHETYPES


# ---------------------------------------------------------------------------
# 2. Live catalog passes
# ---------------------------------------------------------------------------

def test_live_catalog_passes_gate():
    """`python3 tools/check_launcher_applicability.py` exits 0 on live tree."""
    res = subprocess.run(
        [sys.executable, str(_TOOL_PATH)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, (
        f"gate failed unexpectedly. stderr:\n{res.stderr}\nstdout:\n{res.stdout}"
    )


# ---------------------------------------------------------------------------
# 3. Synthetic fixtures — each violation type produces a Violation
# ---------------------------------------------------------------------------

def _write_rocket(dir_: Path, rocket_id: str, body: dict) -> Path:
    rocket_dir = dir_ / rocket_id
    rocket_dir.mkdir(parents=True, exist_ok=True)
    p = rocket_dir / "rocket_properties.yaml"
    p.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    return p


def test_missing_applicable_field_is_violation(gate, tmp_path):
    body = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {"id": "x", "display_name": "X", "family": "anti_tank_atgm"},
        "geometry": {"length_m": 1, "diameter_m": 0.1},
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        "launch": {"launcher_type": "soft_tube"},
    }
    p = _write_rocket(tmp_path, "broken", body)
    vios = gate.check_rocket(p)
    assert len(vios) == 1
    assert vios[0].kind == "missing_applicable"


def test_non_canonical_archetype_is_violation(gate, tmp_path):
    body = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {
            "id": "x", "display_name": "X", "family": "anti_tank_atgm",
            "applicable_launcher_types": ["soft_tube", "warp_drive"],
        },
        "geometry": {"length_m": 1, "diameter_m": 0.1},
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        "launch": {"launcher_type": "soft_tube"},
    }
    p = _write_rocket(tmp_path, "broken", body)
    vios = gate.check_rocket(p)
    kinds = [v.kind for v in vios]
    assert "non_canonical" in kinds


def test_rule18_cross_field_violation_detected(gate, tmp_path):
    body = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {
            "id": "x", "display_name": "X", "family": "anti_tank_atgm",
            "applicable_launcher_types": ["soft_tube", "tube"],
        },
        "geometry": {"length_m": 1, "diameter_m": 0.1},
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        # `tower` is canonical but not in the applicability list.
        "launch": {"launcher_type": "tower"},
    }
    p = _write_rocket(tmp_path, "broken", body)
    vios = gate.check_rocket(p)
    kinds = [v.kind for v in vios]
    assert "rule18_cross_field" in kinds


def test_compatible_rocket_passes(gate, tmp_path):
    body = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {
            "id": "x", "display_name": "X", "family": "anti_tank_atgm",
            "applicable_launcher_types": ["soft_tube", "tube"],
        },
        "geometry": {"length_m": 1, "diameter_m": 0.1},
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        "launch": {"launcher_type": "tube"},
    }
    p = _write_rocket(tmp_path, "ok", body)
    vios = gate.check_rocket(p)
    assert vios == []


def test_empty_applicable_list_is_violation(gate, tmp_path):
    body = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {
            "id": "x", "display_name": "X", "family": "anti_tank_atgm",
            "applicable_launcher_types": [],
        },
        "geometry": {"length_m": 1, "diameter_m": 0.1},
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        "launch": {"launcher_type": "soft_tube"},
    }
    p = _write_rocket(tmp_path, "broken", body)
    vios = gate.check_rocket(p)
    assert any(v.kind == "empty_applicable" for v in vios)


# ---------------------------------------------------------------------------
# 4. Stage YAML skip
# ---------------------------------------------------------------------------

def test_stage_yaml_is_skipped_by_path_filter(gate):
    """`_is_stage_yaml` filter prevents false positives from stage subdirs."""
    fake = Path("/some/where/aim9_lite/stages/booster/rocket_properties.yaml")
    assert gate._is_stage_yaml(fake) is True
    not_stage = Path("/some/where/aim9_lite/rocket_properties.yaml")
    assert gate._is_stage_yaml(not_stage) is False


# ---------------------------------------------------------------------------
# 5. CLI smoke — fixture catalog with a violation returns exit 1
# ---------------------------------------------------------------------------

def test_cli_returns_one_on_violation(gate, tmp_path):
    body = {
        "schema_version": {"major": 2, "minor": 1},
        "meta": {"id": "bad", "display_name": "B", "family": "anti_tank_atgm"},
        "geometry": {"length_m": 1, "diameter_m": 0.1},
        "stages": [{"stage_id": "main", "propellant": "solid"}],
        "launch": {"launcher_type": "soft_tube"},
        # No applicable_launcher_types → presence violation.
    }
    _write_rocket(tmp_path, "bad_rocket", body)

    res = subprocess.run(
        [sys.executable, str(_TOOL_PATH), "--rockets-dir", str(tmp_path)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1, res.stderr
    assert "missing_applicable" in res.stderr
