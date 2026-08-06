"""Rule #59 tests for the Rule #28 type-safety gate."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_type_safety.py"
SPEC = importlib.util.spec_from_file_location("check_type_safety", GATE_PATH)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gate
SPEC.loader.exec_module(gate)


def _flight_file(root: Path, relative: str, body: str = "int sample() { return 0; }\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "// SPDX-License-Identifier: Apache-2.0\n// CATEGORY: flight_essential\n" + body,
        encoding="utf-8",
    )
    gate.source_category.cache_clear()
    return path


def _write_policy(root: Path) -> None:
    module = root / gate.POLICY_MODULE
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(
        "\n".join((*gate.MANDATORY_FLAGS, "JIHAD_TYPE_SAFETY_DISCIPLINE_ENABLED")),
        encoding="utf-8",
    )
    for caller in gate.POLICY_CALLERS:
        path = root / caller
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            'include("TypeSafetyDiscipline.cmake")\njihad_enable_type_safety_discipline()\n',
            encoding="utf-8",
        )
    workflow = root / gate.WORKFLOW_PATH
    workflow.parent.mkdir(parents=True, exist_ok=True)
    workflow.write_text(
        "type-safety-discipline:\n"
        "  run: python3 tools/check_type_safety.py --check\n"
        "  tests: tools/tests/test_check_type_safety.py\n"
        "Build pybind11 bindings\n"
        "cmake --build py_glue/build\n",
        encoding="utf-8",
    )


def _write_database(
    root: Path,
    source: Path,
    *,
    flags: tuple[str, ...] = gate.MANDATORY_FLAGS,
) -> Path:
    database = root / "build" / "compile_commands.json"
    database.parent.mkdir(parents=True, exist_ok=True)
    database.write_text(
        json.dumps(
            [
                {
                    "directory": str(root),
                    "file": str(source),
                    "arguments": ["g++", *flags, "-c", str(source)],
                }
            ]
        ),
        encoding="utf-8",
    )
    return database


def test_scope_includes_declared_flight_and_excludes_design_and_tests(
    tmp_path: Path,
) -> None:
    flight = _flight_file(tmp_path, "core_cpp/src/nav/live.cpp")
    design = _flight_file(tmp_path, "core_cpp/src/gnc/design.cpp")
    design.write_text("// CATEGORY: design_only\n", encoding="utf-8")
    test = _flight_file(tmp_path, "embedded/runtime/tests/test_live.cpp")
    header = _flight_file(tmp_path, "core_cpp/include/jihad/gnc/live.hpp", "struct Live {};\n")
    gate.source_category.cache_clear()

    assert gate.is_source_scope(flight, tmp_path)
    assert not gate.is_enforced_path(design, tmp_path)
    assert not gate.is_enforced_path(test, tmp_path)
    assert gate.is_header_scope(header, tmp_path)


def test_malformed_compile_database_fails_loud(tmp_path: Path) -> None:
    database = tmp_path / "compile_commands.json"
    database.write_text("{not-json", encoding="utf-8")
    units, errors = gate.load_compile_units(tmp_path, [database])
    assert units == []
    assert any("malformed compile database" in error for error in errors)


def test_missing_mandatory_flag_is_rejected(tmp_path: Path) -> None:
    source = _flight_file(tmp_path, "core_cpp/src/nav/live.cpp")
    database = _write_database(
        tmp_path,
        source,
        flags=tuple(flag for flag in gate.MANDATORY_FLAGS if flag != "-Wconversion"),
    )
    units, errors = gate.load_compile_units(tmp_path, [database])
    assert errors == []
    _, by_source = gate.select_units(units, tmp_path)
    findings = gate.validate_compile_contract(by_source, {source.resolve()}, tmp_path)
    assert any("-Wconversion" in finding for finding in findings)


def test_source_without_compile_coverage_is_rejected(tmp_path: Path) -> None:
    source = _flight_file(tmp_path, "embedded/runtime/live.cpp")
    findings = gate.validate_compile_contract({}, {source.resolve()}, tmp_path)
    assert findings == ["embedded/runtime/live.cpp: no compile-command coverage"]


def test_valid_policy_fixture_passes(tmp_path: Path) -> None:
    _write_policy(tmp_path)
    assert gate.validate_policy(tmp_path) == []


def test_policy_rejects_suppression(tmp_path: Path) -> None:
    _write_policy(tmp_path)
    cmake = tmp_path / "embedded/runtime/CMakeLists.txt"
    cmake.parent.mkdir(parents=True, exist_ok=True)
    cmake.write_text(
        "target_compile_options(runtime PRIVATE -Wno-conversion)\n",
        encoding="utf-8",
    )
    errors = gate.validate_policy(tmp_path)
    assert any("forbidden Rule #28 suppression" in error for error in errors)


def test_diagnostic_becomes_stable_finding(tmp_path: Path) -> None:
    source = _flight_file(
        tmp_path,
        "core_cpp/src/nav/live.cpp",
        "int live(int* ptr) { return *(ptr + 1); }\n",
    )
    output = (
        f"{source}:3:30: warning: do not use pointer arithmetic "
        "[cppcoreguidelines-pro-bounds-pointer-arithmetic]\n"
    )
    diagnostics = gate.parse_diagnostics(output, tmp_path)
    finding = gate._to_finding(diagnostics[0], tmp_path)
    assert finding is not None
    assert finding.path == "core_cpp/src/nav/live.cpp"
    assert finding.source_line == "int live(int* ptr) { return *(ptr + 1); }"


def test_baseline_is_order_independent() -> None:
    first = gate.Finding("a.cpp", "check-a", "message", "line")
    second = gate.Finding("b.cpp", "check-b", "message", "line")
    assert gate.baseline_payload([first, second]) == gate.baseline_payload([second, first])


def test_baseline_requires_matching_rule7_debt(tmp_path: Path) -> None:
    payload = gate.baseline_payload([])
    baseline = tmp_path / gate.BASELINE_PATH
    baseline.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_text(json.dumps(payload), encoding="utf-8")
    debt = tmp_path / gate.DEBT_PATH
    debt.write_text("entries: []\n", encoding="utf-8")
    errors = gate.validate_baseline(tmp_path, payload)
    assert any("type-safety-debt" in error for error in errors)


def test_header_include_mapping_handles_all_roots(tmp_path: Path) -> None:
    assert (
        gate._header_include(tmp_path / "core_cpp/include/jihad/gnc/a.hpp", tmp_path)
        == "jihad/gnc/a.hpp"
    )
    assert (
        gate._header_include(tmp_path / "embedded/runtime/include/jihad/runtime/a.hpp", tmp_path)
        == "jihad/runtime/a.hpp"
    )
    assert (
        gate._header_include(tmp_path / "embedded/drivers/imu/a.hpp", tmp_path)
        == "embedded/drivers/imu/a.hpp"
    )


def test_live_repository_policy_smoke() -> None:
    completed = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check", "--policy-only"],
        cwd=REPO_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout
