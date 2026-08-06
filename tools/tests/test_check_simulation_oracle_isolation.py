"""Rule #59 tests for the Rule #112 simulation-oracle isolation gate."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "oracle_gate", ROOT / "tools/check_simulation_oracle_isolation.py")
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


def _write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _flight_config() -> dict:
    return {
        "path": "navigation.hpp",
        "struct": "FlightNavInput",
        "required_fields": ["imu_valid", "gps_valid"],
        "forbidden_fields": ["mass", "position", "truth"],
        "forbidden_field_fragments": ["plant", "oracle"],
    }


def test_sensor_only_flight_input_passes(tmp_path: Path) -> None:
    _write(tmp_path, "navigation.hpp", "struct FlightNavInput { bool imu_valid; bool gps_valid; };\n")
    assert gate.check_flight_input(_flight_config(), tmp_path) == []


def test_plant_truth_field_in_flight_input_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "navigation.hpp", "struct FlightNavInput { bool imu_valid; bool gps_valid; double plant_position; };\n")
    issues = gate.check_flight_input(_flight_config(), tmp_path)
    assert any("plant_position" in issue for issue in issues)


def test_truth_source_in_flight_archive_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "CMakeLists.txt", "add_library(jihad_core_flight STATIC src/gnc/navigation.cpp src/gnc/truth_navigation.cpp)\n")
    issues = gate.check_source_set({
        "path": "CMakeLists.txt",
        "target": "jihad_core_flight",
        "forbidden_sources": ["src/gnc/truth_navigation.cpp"],
        "design_only_required_sources": ["src/gnc/truth_navigation.cpp"],
    }, tmp_path)
    assert any("flight target contains" in issue for issue in issues)


def test_truth_backend_in_board_dispatch_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "dispatch.cpp", 'const char* ids[] = {"ekf15", "truth"};\n')
    issues = gate.check_dispatch({
        "path": "dispatch.cpp",
        "forbidden_backend_ids": ["truth"],
        "required_backend_ids": ["ekf15"],
    }, tmp_path)
    assert any("forbidden backend" in issue for issue in issues)


def test_wrapped_stale_srs_truth_bootstrap_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "SRS.yaml", "- id: SR-NAV-ORACLE-ISO-001\n  text: filter shall bootstrap\n    from `truth` on first tick\n")
    issues = gate.check_srs({
        "path": "SRS.yaml",
        "required_requirement_ids": ["SR-NAV-ORACLE-ISO-001"],
        "forbidden_phrases": ["bootstrap from truth"],
    }, tmp_path)
    assert any("simulation-oracle use" in issue for issue in issues)


def test_comments_do_not_create_false_oracle_occurrence(tmp_path: Path) -> None:
    _write(tmp_path, "embedded/runtime/task.cpp", "// SimSnapshot is forbidden in production\nint safe = 1;\n")
    registry = {
        "protected_globs": ["embedded/**/*.cpp"],
        "excluded_globs": [],
        "oracle_identifiers": ["SimSnapshot"],
    }
    assert gate.check_protected_sources(registry, set(), tmp_path) == []


def test_unlisted_oracle_occurrence_fails_but_exact_allow_entry_passes(tmp_path: Path) -> None:
    _write(tmp_path, "embedded/runtime/task.cpp", "SimSnapshot sample;\n")
    registry = {
        "protected_globs": ["embedded/**/*.cpp"],
        "excluded_globs": [],
        "oracle_identifiers": ["SimSnapshot"],
    }
    assert gate.check_protected_sources(registry, set(), tmp_path)
    allowed = {("embedded/runtime/task.cpp", "SimSnapshot")}
    assert gate.check_protected_sources(registry, allowed, tmp_path) == []


def test_allow_list_requires_reason_owner_and_sunset(tmp_path: Path) -> None:
    _write(tmp_path, "task.cpp", "SimSnapshot sample;\n")
    raw = {
        "schema_version": 1,
        "rule_number": 112,
        "entries": [{"path": "task.cpp", "identifier": "SimSnapshot", "reason": "short"}],
    }
    _, issues = gate.validate_allow_list(raw, tmp_path)
    assert issues


def test_malformed_registry_fails_loud(tmp_path: Path) -> None:
    registry = _write(tmp_path, "registry.yaml", "[not: valid")
    allow = _write(tmp_path, "allow.yaml", yaml.safe_dump({"schema_version": 1, "rule_number": 112, "entries": []}))
    issues = gate.run_checks(registry, allow, tmp_path)
    assert issues and "malformed YAML" in issues[0]


def _truth_scalar_config() -> dict:
    return {
        "scalar_fields": ["mass", "thrust"],
        "scanned_globs": ["src/**/*.cpp"],
        "excluded_globs": ["**/tests/**"],
        "acknowledged_consumers": [{"path": "src/allocation.cpp", "fields": ["thrust"]}],
        "guard_tokens": [
            {"path": "flight_bindings.cpp", "required_tokens": ["thrust_source_unavailable = true"]},
        ],
    }


def test_acknowledged_thrust_consumer_passes(tmp_path: Path) -> None:
    _write(tmp_path, "src/allocation.cpp", "auto d = nav.thrust * k;\n")
    _write(tmp_path, "flight_bindings.cpp", "report.thrust_source_unavailable = true;\n")
    assert gate.check_truth_scalar_consumers(_truth_scalar_config(), tmp_path) == []


def test_unregistered_oracle_scalar_consumer_is_rejected(tmp_path: Path) -> None:
    # A NEW flight-reachable file reading nav.mass must be caught (Rule #15).
    _write(tmp_path, "src/allocation.cpp", "auto d = nav.thrust * k;\n")
    _write(tmp_path, "src/new_consumer.cpp", "double m = nav.mass;\n")
    _write(tmp_path, "flight_bindings.cpp", "report.thrust_source_unavailable = true;\n")
    issues = gate.check_truth_scalar_consumers(_truth_scalar_config(), tmp_path)
    assert any("new_consumer.cpp" in issue and "nav.mass" in issue for issue in issues)


def test_unacknowledged_field_on_known_consumer_is_rejected(tmp_path: Path) -> None:
    # allocation.cpp is registered for `thrust` only; reading nav.mass there
    # must still fail until the field is acknowledged.
    _write(tmp_path, "src/allocation.cpp", "auto d = nav.thrust; double m = nav.mass;\n")
    _write(tmp_path, "flight_bindings.cpp", "report.thrust_source_unavailable = true;\n")
    issues = gate.check_truth_scalar_consumers(_truth_scalar_config(), tmp_path)
    assert any("nav.mass" in issue and "not acknowledged" in issue for issue in issues)


def test_missing_arm_time_guard_token_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "src/allocation.cpp", "auto d = nav.thrust * k;\n")
    _write(tmp_path, "flight_bindings.cpp", "// gate removed\n")
    issues = gate.check_truth_scalar_consumers(_truth_scalar_config(), tmp_path)
    assert any("truth-scalar guard token missing" in issue for issue in issues)


def test_commented_oracle_scalar_read_is_not_flagged(tmp_path: Path) -> None:
    _write(tmp_path, "src/allocation.cpp", "auto d = nav.thrust * k;\n")
    _write(tmp_path, "src/note.cpp", "// historical: nav.mass used to leak here\nint x = 1;\n")
    _write(tmp_path, "flight_bindings.cpp", "report.thrust_source_unavailable = true;\n")
    assert gate.check_truth_scalar_consumers(_truth_scalar_config(), tmp_path) == []


def test_live_repository_passes() -> None:
    assert gate.run_checks() == []
