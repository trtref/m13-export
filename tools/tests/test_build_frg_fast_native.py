from __future__ import annotations

import json

import build_frg_fast_native as fast_build


def _write_compile_commands(
    path, commands: list[str], *, source_root: str = "/repo/core_cpp/src"
) -> None:
    path.write_text(
        json.dumps(
            [
                {
                    "directory": "/repo/build",
                    "file": f"{source_root}/unit_{index}.cpp",
                    "command": command,
                }
                for index, command in enumerate(commands)
            ]
        ),
        encoding="utf-8",
    )


def test_compile_audit_accepts_o3_with_all_deterministic_flags(tmp_path) -> None:
    compile_commands = tmp_path / "compile_commands.json"
    flags = " ".join(sorted(fast_build.REQUIRED_FP_FLAGS))
    _write_compile_commands(compile_commands, [f"c++ -O3 {flags} -c unit.cpp"])

    report = fast_build._audit_compile_commands(compile_commands)

    assert report["status"] == "pass"
    assert report["translation_units"] == 1


def test_compile_audit_rejects_o0_even_when_o3_is_also_present(tmp_path) -> None:
    compile_commands = tmp_path / "compile_commands.json"
    flags = " ".join(sorted(fast_build.REQUIRED_FP_FLAGS))
    _write_compile_commands(compile_commands, [f"c++ -O0 -O3 {flags} -c unit.cpp"])

    report = fast_build._audit_compile_commands(compile_commands)

    assert report["status"] == "fail"
    assert report["contains_o0_indexes"] == [0]


def test_compile_audit_rejects_missing_deterministic_flag(tmp_path) -> None:
    compile_commands = tmp_path / "compile_commands.json"
    flags = fast_build.REQUIRED_FP_FLAGS - {"-frounding-math"}
    _write_compile_commands(
        compile_commands,
        [f"c++ -O3 {' '.join(sorted(flags))} -c unit.cpp"],
    )

    report = fast_build._audit_compile_commands(compile_commands)

    assert report["status"] == "fail"
    assert report["missing_deterministic_fp_flags"] == {"-frounding-math": [0]}


def test_compile_audit_accepts_o0_for_conversion_only_pybind_wrapper(tmp_path) -> None:
    compile_commands = tmp_path / "compile_commands.json"
    flags = " ".join(sorted(fast_build.REQUIRED_FP_FLAGS))
    _write_compile_commands(
        compile_commands,
        [f"c++ -O3 -O0 -g0 {flags} -c unit.cpp"],
        source_root="/repo/py_glue/bindings",
    )

    report = fast_build._audit_compile_commands(compile_commands)

    assert report["status"] == "pass"
    assert report["binding_wrong_effective_optimization_indexes"] == []


def test_compile_audit_rejects_wrong_effective_pybind_optimization(tmp_path) -> None:
    compile_commands = tmp_path / "compile_commands.json"
    flags = " ".join(sorted(fast_build.REQUIRED_FP_FLAGS))
    _write_compile_commands(
        compile_commands,
        [f"c++ -O0 -O3 {flags} -c unit.cpp"],
        source_root="/repo/py_glue/bindings",
    )

    report = fast_build._audit_compile_commands(compile_commands)

    assert report["status"] == "fail"
    assert report["binding_wrong_effective_optimization_indexes"] == [0]
