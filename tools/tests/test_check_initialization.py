"""Rule #59 tests for the Rule #39 initialization gate."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_initialization.py"
SPEC = importlib.util.spec_from_file_location("check_initialization", GATE_PATH)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gate
SPEC.loader.exec_module(gate)


def _flight_source(root: Path, relative: str = "core_cpp/src/nav/sample.cpp") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "// SPDX-License-Identifier: Apache-2.0\n"
        "// CATEGORY: flight_essential\n"
        "int sample() { return 0; }\n",
        encoding="utf-8",
    )
    gate.source_category.cache_clear()
    return path


def _write_policy(root: Path) -> None:
    module = root / gate.POLICY_MODULE
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(
        "\n".join(
            (
                "check_cxx_compiler_flag(-ftrivial-auto-var-init=zero HAS_ZERO)",
                "add_compile_options(-Werror=uninitialized)",
                "add_compile_options(-Werror=maybe-uninitialized)",
                "add_compile_options(-Werror=sometimes-uninitialized)",
            )
        ),
        encoding="utf-8",
    )
    for caller in gate.POLICY_CALLERS:
        path = root / caller
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            'include("InitializationDiscipline.cmake")\n'
            "jihad_enable_initialization_discipline()\n",
            encoding="utf-8",
        )
    (root / gate.TIDY_CONFIG).write_text(
        "Checks: cppcoreguidelines-init-variables,"
        "cppcoreguidelines-pro-type-member-init\n"
        "WarningsAsErrors: cppcoreguidelines-init-variables,"
        "cppcoreguidelines-pro-type-member-init\n",
        encoding="utf-8",
    )


def _write_database(
    root: Path,
    source: Path,
    *,
    flags: tuple[str, ...] = (
        "-Werror=uninitialized",
        "-Werror=maybe-uninitialized",
    ),
) -> Path:
    database = root / "build" / "compile_commands.json"
    database.parent.mkdir(parents=True, exist_ok=True)
    payload = [
        {
            "directory": str(root),
            "file": str(source),
            "arguments": ["g++", *flags, "-c", str(source)],
        }
    ]
    database.write_text(json.dumps(payload), encoding="utf-8")
    return database


def _fake_tidy(tmp_path: Path, output: str, return_code: int = 0) -> Path:
    script = tmp_path / "fake-clang-tidy"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"sys.stdout.write({output!r})\n"
        f"raise SystemExit({return_code})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_scope_accepts_flight_and_rejects_design_tests_and_generated(
    tmp_path: Path,
) -> None:
    flight = _flight_source(tmp_path)
    design = _flight_source(tmp_path, "core_cpp/src/gnc/design.cpp")
    design.write_text("// CATEGORY: design_only\n", encoding="utf-8")
    test_file = _flight_source(tmp_path, "embedded/runtime/tests/test_x.cpp")
    generated = _flight_source(tmp_path, "core_cpp/src/nav/generated/x.cpp")
    gate.source_category.cache_clear()

    assert gate.is_enforced_path(flight, tmp_path)
    assert not gate.is_enforced_path(design, tmp_path)
    assert not gate.is_enforced_path(test_file, tmp_path)
    assert not gate.is_enforced_path(generated, tmp_path)


def test_parse_diagnostics_strips_ansi_and_preserves_location(tmp_path: Path) -> None:
    source = _flight_source(tmp_path)
    output = (
        f"\x1b[1m{source}:7:9: \x1b[0mwarning: variable 'x' is not initialized "
        "[cppcoreguidelines-init-variables]\n"
    )
    diagnostics = gate.parse_diagnostics(output, tmp_path)
    assert len(diagnostics) == 1
    assert diagnostics[0].path == source.resolve()
    assert diagnostics[0].line == 7


def test_malformed_compile_database_fails_loud(tmp_path: Path) -> None:
    database = tmp_path / "compile_commands.json"
    database.write_text("{not-json", encoding="utf-8")
    units, errors = gate.load_compile_units(tmp_path, [database])
    assert units == []
    assert any("malformed compile database" in error for error in errors)


def test_compile_command_without_maybe_uninitialized_is_rejected(
    tmp_path: Path,
) -> None:
    source = _flight_source(tmp_path)
    database = _write_database(
        tmp_path, source, flags=("-Werror=uninitialized",)
    )
    units, errors = gate.load_compile_units(tmp_path, [database])
    assert errors == []
    assert any(
        "-Werror=maybe-uninitialized" in error
        for error in gate.validate_compile_flags(units, tmp_path)
    )


def test_clang_compile_command_requires_sometimes_uninitialized(
    tmp_path: Path,
) -> None:
    source = _flight_source(tmp_path)
    unit = gate.CompileUnit(
        source=source,
        database_dir=tmp_path,
        arguments=("clang++", "-Werror=uninitialized"),
    )
    errors = gate.validate_compile_flags([unit], tmp_path)
    assert any("-Werror=sometimes-uninitialized" in error for error in errors)


def test_valid_policy_fixture_passes(tmp_path: Path) -> None:
    _write_policy(tmp_path)
    assert gate.validate_policy(tmp_path) == []


def test_policy_rejects_missing_firmware_activation(tmp_path: Path) -> None:
    _write_policy(tmp_path)
    firmware = tmp_path / "embedded/firmware/CMakeLists.txt"
    firmware.write_text("project(firmware)\n", encoding="utf-8")
    errors = gate.validate_policy(tmp_path)
    assert any("embedded/firmware/CMakeLists.txt" in error for error in errors)


def test_policy_rejects_warning_suppression(tmp_path: Path) -> None:
    _write_policy(tmp_path)
    cmake = tmp_path / "embedded/runtime/CMakeLists.txt"
    cmake.parent.mkdir(parents=True, exist_ok=True)
    cmake.write_text(
        "target_compile_options(runtime PRIVATE -Wno-uninitialized)\n",
        encoding="utf-8",
    )
    errors = gate.validate_policy(tmp_path)
    assert any("forbidden initialization suppression" in error for error in errors)


def test_tidy_warning_in_flight_source_blocks(tmp_path: Path) -> None:
    source = _flight_source(tmp_path)
    database = _write_database(tmp_path, source)
    units, errors = gate.load_compile_units(tmp_path, [database])
    assert errors == []
    tidy = _fake_tidy(
        tmp_path,
        f"{source}:3:5: warning: variable 'x' is not initialized "
        "[cppcoreguidelines-init-variables]\n",
    )
    findings = gate.run_tidy(units, tmp_path, str(tidy), 1)
    assert any("variable 'x' is not initialized" in item for item in findings)


def test_tidy_warning_in_design_only_header_is_ignored(tmp_path: Path) -> None:
    source = _flight_source(tmp_path)
    database = _write_database(tmp_path, source)
    units, errors = gate.load_compile_units(tmp_path, [database])
    assert errors == []
    header = tmp_path / "core_cpp/include/jihad/nav/design.hpp"
    header.parent.mkdir(parents=True, exist_ok=True)
    header.write_text("// CATEGORY: design_only\n", encoding="utf-8")
    gate.source_category.cache_clear()
    tidy = _fake_tidy(
        tmp_path,
        f"{header}:4:2: warning: constructor does not initialize field "
        "[cppcoreguidelines-pro-type-member-init]\n",
    )
    assert gate.run_tidy(units, tmp_path, str(tidy), 1) == []


def test_missing_clang_tidy_is_a_blocking_error(tmp_path: Path) -> None:
    source = _flight_source(tmp_path)
    unit = gate.CompileUnit(
        source=source,
        database_dir=tmp_path,
        arguments=(
            "g++",
            "-Werror=uninitialized",
            "-Werror=maybe-uninitialized",
        ),
    )
    errors = gate.run_tidy(
        [unit], tmp_path, "definitely-not-a-real-clang-tidy", 1
    )
    assert errors == [
        "clang-tidy executable not found: definitely-not-a-real-clang-tidy"
    ]


def test_live_repository_policy_and_cli_smoke() -> None:
    assert gate.validate_policy(REPO_ROOT) == []
    completed = subprocess.run(
        [
            sys.executable,
            str(GATE_PATH),
            "--check",
            "--policy-only",
            "--root",
            str(REPO_ROOT),
        ],
        cwd=REPO_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout
    assert "PASS (policy)" in completed.stdout
