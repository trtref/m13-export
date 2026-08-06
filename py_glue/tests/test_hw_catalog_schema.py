"""
JIHAD — Hardware catalog validator + schema integrity tests (Sprint 0a).

Covers:
- Every schema file under data/hw_catalog/_schema/ parses + is well-formed.
- The validator accepts well-formed entries (positive cases).
- The validator rejects malformed entries (negative cases) — schema drift,
  bad SemVer, unknown enum value, broken cross-reference.
- SR-HW-CAT-002 pinning: pinned schema_version must match version.yaml.

Run::

    PYTHONPATH=py_glue python3 -m pytest py_glue/tests/test_hw_catalog_schema.py -v

@req SR-HW-CAT-001, SR-HW-CAT-002
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
SCHEMA_DIR = REPO_ROOT / "data" / "hw_catalog" / "_schema"


def _load_validator():
    """Import the catalog validator without polluting sys.path."""
    spec = importlib.util.spec_from_file_location(
        "_jihad_hw_catalog_validator",
        TOOLS_DIR / "hw_catalog_validate.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_jihad_hw_catalog_validator", mod)
    spec.loader.exec_module(mod)
    return mod


validator = _load_validator()


# ─────────────────────── Schema files exist ─────────────────────────

@pytest.mark.parametrize("schema_name", [
    "board_v1.yaml",
    "sensor_v1.yaml",
    "protocol_v1.yaml",
    "compatibility_v1.yaml",
    "version.yaml",
])
def test_schema_file_exists_and_parses(schema_name: str):
    """Every shipped schema file must exist and be valid YAML."""
    path = SCHEMA_DIR / schema_name
    assert path.is_file(), f"Schema file missing: {path}"
    with path.open("r", encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    assert isinstance(doc, dict), f"{schema_name} must be a dict"


def test_version_manifest_declares_all_four_schemas():
    """version.yaml must declare board / sensor / protocol / compatibility."""
    with (SCHEMA_DIR / "version.yaml").open("r", encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    schemas = doc["version_manifest"]["schemas"]
    for kind in ("board", "sensor", "protocol", "compatibility"):
        assert kind in schemas, f"version.yaml missing schemas.{kind}"
        entry = schemas[kind]
        assert "version" in entry, f"schemas.{kind}.version missing"
        assert entry["status"] == "shipped"


def test_validator_smoke_allow_empty():
    """With --allow-empty, validator must PASS regardless of catalog state."""
    rc = validator.validate_all(allow_empty=True, verbose=False)
    assert rc == 0


def test_real_catalog_validates():
    """The committed catalog under data/hw_catalog/ must validate.

    Sprint 2a populated boards.yaml + sensors.yaml + protocols.yaml +
    compatibility.yaml with the Pixhawk 6X entry + 8 sensors + 5 protocols.
    Any future commit that breaks schema or cross-references must fail
    this test.
    """
    rc = validator.validate_all(allow_empty=False, verbose=False)
    assert rc == 0, "Real hardware catalog failed validation"


def test_real_catalog_has_pixhawk_entry():
    """Sanity check: Pixhawk 6X must be present in boards.yaml."""
    boards_path = REPO_ROOT / "data" / "hw_catalog" / "boards.yaml"
    if not boards_path.is_file():
        pytest.skip("boards.yaml not present yet")
    with boards_path.open("r", encoding="utf-8") as f:
        boards = yaml.safe_load(f) or []
    catalog_ids = {b.get("catalog_id") for b in boards}
    assert "px4/fmu-v6x" in catalog_ids, (
        f"Pixhawk 6X missing from catalog: {sorted(catalog_ids)}"
    )


# ─────────────────────── Helpers ─────────────────────────

def _good_board_entry() -> dict:
    return {
        "schema_version": "1.0.0",
        "catalog_id": "px4/fmu-v6x",
        "l1_manifest_path": "embedded/boards/pixhawk-6x/board.yaml",
        "vendor": {"name": "Holybro", "type": "cots"},
        "product": {"name": "Pixhawk 6X", "family": "pixhawk"},
        "tier": 2,
        "dal_target": "B",
        "status": "software-closed",
        "capabilities": ["triple_imu", "fdcan"],
    }


def _good_sensor_entry() -> dict:
    return {
        "schema_version": "1.0.0",
        "catalog_id": "tdk/icm-45686",
        "vendor": {"name": "TDK InvenSense"},
        "product": {"name": "ICM-45686", "part_number": "ICM-45686"},
        "kind": "imu",
        "bus_options": [
            {"bus": "spi", "max_speed_hz": 24_000_000,
             "addr_or_cs": "cs", "drdy_required": True},
        ],
        "dal_target": "B",
        "status": "software-closed",
    }


def _good_protocol_entry() -> dict:
    return {
        "schema_version": "1.0.1",
        "catalog_id": "mavlink-v2",
        "kind": "telemetry",
        "transport": ["uart", "ethernet"],
        "driver_tokens": ["drivers_uart_telemetry_pending"],
        "dal_target": "B",
        "status": "software-closed",
        "protocols_md_section": "§3 MAVLink v2",
    }


def _good_compat_doc() -> dict:
    return {
        "schema_version": "1.0.0",
        "compatibility_matrix": {
            "board_sensor": [],
            "board_protocol": [],
        },
        "constraints": {
            "pin_uniqueness": {"enabled": True, "severity": "error"},
            "drdy_collision": {"enabled": True, "severity": "error"},
            "power_budget":   {"enabled": True, "severity": "warning",
                                "margin_pct": 20.0},
            "dal_mixing": {
                "enabled": True,
                "severity": "error",
                "rules": [
                    {"if_sensor_dal": "A", "then_bus_dal_min": "B"},
                ],
            },
        },
    }


def _version_manifest() -> dict:
    """Load the real version manifest (so SR-HW-CAT-002 pin matches)."""
    with (SCHEMA_DIR / "version.yaml").open("r", encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    return doc["version_manifest"]


# ─────────────────────── Positive cases ─────────────────────────

def test_good_board_entry_passes():
    schema = validator._load_schema("board")
    vm = _version_manifest()
    boards = validator.validate_boards(
        [_good_board_entry()], schema, version_manifest=vm
    )
    assert len(boards) == 1
    assert boards[0]["catalog_id"] == "px4/fmu-v6x"


def test_good_sensor_entry_passes():
    schema = validator._load_schema("sensor")
    vm = _version_manifest()
    sensors = validator.validate_sensors(
        [_good_sensor_entry()], schema, version_manifest=vm
    )
    assert len(sensors) == 1


def test_good_protocol_entry_passes():
    schema = validator._load_schema("protocol")
    vm = _version_manifest()
    protocols = validator.validate_protocols(
        [_good_protocol_entry()], schema, version_manifest=vm
    )
    assert len(protocols) == 1


def test_board_neutral_driver_mapping_and_xor7_pass():
    schema = validator._load_schema("protocol")
    vm = _version_manifest()
    protocol = _good_protocol_entry()
    protocol["catalog_id"] = "framed-servo-can-v1"
    protocol["kind"] = "actuator_output"
    protocol["transport"] = ["can", "fdcan"]
    protocol["driver_tokens"] = ["drivers_actuator_framed_servo_can"]
    protocol["driver_component_ids"] = {
        "drivers_actuator_framed_servo_can": ["fin-actuator-framed-servo-can"]
    }
    protocol["wire_summary"] = {
        "framing": "custom",
        "crc": "xor7",
        "authentication": "none",
        "encoding": "9-bit identifier and 14-bit position",
    }

    protocols = validator.validate_protocols(
        [protocol], schema, version_manifest=vm
    )
    assert protocols == [protocol]


def test_board_neutral_driver_mapping_must_cover_driver_tokens():
    schema = validator._load_schema("protocol")
    vm = _version_manifest()
    protocol = _good_protocol_entry()
    protocol["driver_component_ids"] = {"different_driver": ["component-id"]}

    with pytest.raises(validator.ValidationError, match="every driver token"):
        validator.validate_protocols([protocol], schema, version_manifest=vm)


def test_good_compat_doc_passes():
    schema = validator._load_schema("compatibility")
    vm = _version_manifest()
    compat = validator.validate_compat(
        _good_compat_doc(), schema, version_manifest=vm
    )
    assert compat is not None


# ─────────────────────── Negative cases ─────────────────────────

def test_bad_semver_rejected():
    """schema_version must match 1.x.y; '9.9.9' is rejected by SR-HW-CAT-002."""
    schema = validator._load_schema("board")
    vm = _version_manifest()
    bad = _good_board_entry()
    bad["schema_version"] = "9.9.9"
    with pytest.raises(validator.ValidationError, match="schema_version"):
        validator.validate_boards([bad], schema, version_manifest=vm)


def test_unpinned_version_rejected():
    """Pinned schema_version must exist in version.yaml manifest."""
    schema = validator._load_schema("board")
    vm = _version_manifest()
    bad = _good_board_entry()
    bad["schema_version"] = "1.99.99"  # not in manifest
    with pytest.raises(validator.ValidationError,
                        match="does not match shipped"):
        validator.validate_boards([bad], schema, version_manifest=vm)


def test_missing_required_field_rejected():
    """Removing a required field must trigger a schema violation."""
    schema = validator._load_schema("board")
    vm = _version_manifest()
    bad = _good_board_entry()
    del bad["dal_target"]
    with pytest.raises(validator.ValidationError):
        validator.validate_boards([bad], schema, version_manifest=vm)


def test_unknown_capability_rejected():
    """Unknown capability token must be rejected by the schema."""
    schema = validator._load_schema("board")
    vm = _version_manifest()
    bad = _good_board_entry()
    bad["capabilities"] = ["this-is-not-a-real-capability"]
    with pytest.raises(validator.ValidationError):
        validator.validate_boards([bad], schema, version_manifest=vm)


def test_invalid_dal_target_rejected():
    """dal_target must be one of A/B/C/D."""
    schema = validator._load_schema("board")
    vm = _version_manifest()
    bad = _good_board_entry()
    bad["dal_target"] = "Z"
    with pytest.raises(validator.ValidationError):
        validator.validate_boards([bad], schema, version_manifest=vm)


def test_duplicate_catalog_id_rejected():
    """Two entries with the same catalog_id must be rejected."""
    schema = validator._load_schema("board")
    vm = _version_manifest()
    a = _good_board_entry()
    b = _good_board_entry()  # same catalog_id
    with pytest.raises(validator.ValidationError, match="duplicate"):
        validator.validate_boards([a, b], schema, version_manifest=vm)


def test_bad_sensor_bus_rejected():
    """sensor.bus_options[].bus must be in the allowed set."""
    schema = validator._load_schema("sensor")
    vm = _version_manifest()
    bad = _good_sensor_entry()
    bad["bus_options"][0]["bus"] = "magic-bus"
    with pytest.raises(validator.ValidationError):
        validator.validate_sensors([bad], schema, version_manifest=vm)


# ─────────────────────── Cross-reference cases ─────────────────────────

def test_xref_l1_manifest_path_must_exist(tmp_path):
    """boards.yaml[].l1_manifest_path → file existence check."""
    bad = _good_board_entry()
    bad["l1_manifest_path"] = "embedded/boards/does-not-exist/board.yaml"
    with pytest.raises(validator.ValidationError, match="does not exist"):
        validator.validate_xrefs([bad], [], [], None)


def test_xref_unknown_protocol_in_sensor_rejected():
    """sensor.bus_options[].protocol must reference a known protocol_id."""
    s = _good_sensor_entry()
    s["bus_options"][0]["protocol"] = "non-existent"
    with pytest.raises(validator.ValidationError, match="unknown protocol"):
        validator.validate_xrefs([], [s], [], None)


def test_xref_unknown_board_in_compat_rejected():
    """compatibility.board_sensor[].board_id must reference a known board."""
    compat = _good_compat_doc()
    compat["compatibility_matrix"]["board_sensor"].append({
        "board_id": "ghost-board",
        "sensor_id": "*",
        "mode": "deny",
    })
    with pytest.raises(validator.ValidationError, match="unknown board"):
        validator.validate_xrefs([], [], [], compat)


def test_xref_unknown_sensor_in_compat_rejected():
    """compatibility.board_sensor[].sensor_id must reference a known sensor."""
    compat = _good_compat_doc()
    compat["compatibility_matrix"]["board_sensor"].append({
        "board_id": "*",
        "sensor_id": "ghost-sensor",
        "mode": "allow",
    })
    with pytest.raises(validator.ValidationError, match="unknown sensor"):
        validator.validate_xrefs([], [], [], compat)


def test_xref_wildcard_accepted():
    """The '*' wildcard must NOT be flagged as unknown."""
    compat = _good_compat_doc()
    compat["compatibility_matrix"]["board_sensor"].append({
        "board_id": "*",
        "sensor_id": "*",
        "mode": "allow",
    })
    # should not raise
    validator.validate_xrefs([], [], [], compat)


# ─────────────────────── Integration ─────────────────────────

def test_full_pipeline_with_temp_catalog(tmp_path: Path, monkeypatch):
    """End-to-end: synthesize a tiny good catalog and validate via validate_all."""
    fake_catalog = tmp_path / "hw_catalog"
    fake_catalog.mkdir()
    (fake_catalog / "_schema").mkdir()

    # Copy real schemas (we are testing the validator, not regenerating schemas)
    for name in ("board_v1.yaml", "sensor_v1.yaml",
                 "protocol_v1.yaml", "compatibility_v1.yaml",
                 "version.yaml"):
        (fake_catalog / "_schema" / name).write_bytes(
            (SCHEMA_DIR / name).read_bytes()
        )

    # Write good entries
    with (fake_catalog / "boards.yaml").open("w") as f:
        yaml.safe_dump([_good_board_entry()], f)
    with (fake_catalog / "sensors.yaml").open("w") as f:
        yaml.safe_dump([_good_sensor_entry()], f)
    with (fake_catalog / "protocols.yaml").open("w") as f:
        yaml.safe_dump([_good_protocol_entry()], f)
    with (fake_catalog / "compatibility.yaml").open("w") as f:
        yaml.safe_dump(_good_compat_doc(), f)

    # Redirect validator paths
    monkeypatch.setattr(validator, "CATALOG_DIR", fake_catalog)
    monkeypatch.setattr(validator, "SCHEMA_DIR",
                         fake_catalog / "_schema")
    monkeypatch.setattr(validator, "BOARDS_FILE",
                         fake_catalog / "boards.yaml")
    monkeypatch.setattr(validator, "SENSORS_FILE",
                         fake_catalog / "sensors.yaml")
    monkeypatch.setattr(validator, "PROTOCOLS_FILE",
                         fake_catalog / "protocols.yaml")
    monkeypatch.setattr(validator, "COMPAT_FILE",
                         fake_catalog / "compatibility.yaml")
    monkeypatch.setattr(validator, "VERSION_FILE",
                         fake_catalog / "_schema" / "version.yaml")

    rc = validator.validate_all(allow_empty=False, verbose=False)
    assert rc == 0
