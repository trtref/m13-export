"""Rule #59 tests for the instrumentation-backed sanitizer runner."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import run_verify_sanitizers as runner  # noqa: E402


def _inspector(
    dynamic_stdout: str,
    *,
    symbols_stdout: str = "",
    returncode: int = 0,
):
    def inspect(argv):
        return subprocess.CompletedProcess(
            args=list(argv),
            returncode=returncode,
            stdout=(symbols_stdout if argv[0] == "nm" else dynamic_stdout),
            stderr="bad",
        )

    return inspect


def test_parse_needed_libraries_extracts_dynamic_dependencies() -> None:
    output = """
 0x0000000000000001 (NEEDED) Shared library: [libasan.so.6]
 0x0000000000000001 (NEEDED) Shared library: [libubsan.so.1]
"""
    assert runner.parse_needed_libraries(output) == (
        "libasan.so.6",
        "libubsan.so.1",
    )


def test_validate_instrumentation_accepts_both_asan_and_ubsan(
    tmp_path: Path,
) -> None:
    binary = tmp_path / "instrumented"
    binary.write_bytes(b"ELF")
    needed, symbols = runner.validate_instrumentation(
        binary,
        ("libasan.so", "libubsan.so"),
        inspect=_inspector(
            "(NEEDED) Shared library: [libasan.so.6]\n"
            "(NEEDED) Shared library: [libubsan.so.1]\n"
        ),
    )
    assert needed == ("libasan.so.6", "libubsan.so.1")
    assert symbols == ()


def test_validate_instrumentation_accepts_static_tsan_runtime(
    tmp_path: Path,
) -> None:
    binary = tmp_path / "instrumented"
    binary.write_bytes(b"ELF")
    needed, symbols = runner.validate_instrumentation(
        binary,
        (),
        ("__tsan_init", "__tsan_read8", "__tsan_write8"),
        inspect=_inspector(
            "(NEEDED) Shared library: [libstdc++.so.6]\n",
            symbols_stdout=(
                "0001 T __tsan_init\n"
                "0002 T __tsan_read8\n"
                "0003 T __tsan_write8\n"
            ),
        ),
    )
    assert needed == ("libstdc++.so.6",)
    assert symbols == ("__tsan_init", "__tsan_read8", "__tsan_write8")


def test_validate_instrumentation_rejects_uninstrumented_binary(
    tmp_path: Path,
) -> None:
    binary = tmp_path / "plain"
    binary.write_bytes(b"ELF")
    with pytest.raises(runner.InfrastructureError, match="missing ELF runtimes"):
        runner.validate_instrumentation(
            binary,
            ("libtsan.so",),
            inspect=_inspector("(NEEDED) Shared library: [libstdc++.so.6]\n"),
        )


def test_validate_instrumentation_rejects_missing_binary(tmp_path: Path) -> None:
    with pytest.raises(runner.InfrastructureError, match="run --prepare first"):
        runner.validate_instrumentation(
            tmp_path / "missing",
            ("libtsan.so",),
            inspect=_inspector(""),
        )


def test_evidence_shape_requires_both_profiles_and_valid_hashes() -> None:
    good_binary = {
        "target": "test",
        "sha256": "a" * 64,
        "needed_sanitizer_runtimes": ["libasan.so.6"],
        "defined_sanitizer_symbols": [],
    }
    evidence = {
        "schema_version": 1,
        "instrumentation_verified": True,
        "source_fingerprint": "b" * 64,
        "binary_count": 2,
        "profiles": [
            {
                "name": "asan-ubsan",
                "required_runtimes": ["libasan.so"],
                "required_symbols": [],
                "binaries": [good_binary],
            },
            {
                "name": "tsan",
                "required_runtimes": [],
                "required_symbols": ["__tsan_init"],
                "binaries": [{
                    **good_binary,
                    "sha256": "c" * 64,
                    "needed_sanitizer_runtimes": [],
                    "defined_sanitizer_symbols": ["__tsan_init"],
                }],
            },
        ],
    }
    runner.validate_evidence_shape(evidence)
    evidence["source_fingerprint"] = "not-a-hash"
    with pytest.raises(runner.InfrastructureError, match="fingerprint"):
        runner.validate_evidence_shape(evidence)


@pytest.mark.parametrize("cache_type", ["FILEPATH", "UNINITIALIZED"])
def test_compiler_evidence_accepts_cmake_cache_types(
    tmp_path: Path,
    cache_type: str,
) -> None:
    cache = tmp_path / "CMakeCache.txt"
    cache.write_text(
        f"CMAKE_CXX_COMPILER:{cache_type}={sys.executable}\n",
        encoding="utf-8",
    )

    evidence = runner._compiler_evidence(tmp_path)

    assert evidence["path"] == sys.executable
    assert evidence["banner"].startswith("Python ")
    assert len(evidence["cmake_cache_sha256"]) == 64


def test_cli_fails_loudly_for_invalid_repository_root(tmp_path: Path) -> None:
    assert runner.main(["--root", str(tmp_path), "--run"]) == runner.INFRA_EXIT
