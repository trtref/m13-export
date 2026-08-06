#!/usr/bin/env python3
"""Build and seal the deterministic optimized native FRG reference runner."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUILD_DIR = ROOT / "py_glue" / "build-frg-fast"
DEFAULT_EVIDENCE = (
    ROOT / "data" / "reference_baselines" / "frg_fast_native_build_v1.json"
)
REQUIRED_FP_FLAGS = {
    "-ffp-contract=off",
    "-fno-fast-math",
    "-fno-associative-math",
    "-frounding-math",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _run(command: list[str]) -> float:
    started = time.monotonic()
    environment = os.environ.copy()
    # A managed/sandboxed session may expose /usr/lib/ccache while making the
    # user's runtime cache directory read-only.  Disable that incidental cache:
    # it is not part of the sealed build and must never decide success/failure.
    environment["CCACHE_DISABLE"] = "1"
    subprocess.run(command, cwd=ROOT, env=environment, check=True)
    return time.monotonic() - started


def _cache_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith(("#", "//")) or "=" not in line:
            continue
        declaration, value = line.split("=", 1)
        key = declaration.split(":", 1)[0]
        values[key] = value
    return values


def _audit_compile_commands(path: Path) -> dict[str, Any]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    relevant = [
        (str(row.get("file", "")), str(row.get("command", "")))
        for row in rows
        if "/core_cpp/" in str(row.get("file", ""))
        or "/py_glue/bindings/" in str(row.get("file", ""))
    ]
    missing_o3 = [
        index
        for index, (source, command) in enumerate(relevant)
        if "/core_cpp/" in source and "-O3" not in command
    ]
    binding_wrong_optimization = [
        index
        for index, (source, command) in enumerate(relevant)
        if "/py_glue/bindings/" in source
        and (
            not re.findall(r"(?<!\S)-O(?:0|1|2|3|g|s|fast)(?!\S)", command)
            or re.findall(
                r"(?<!\S)-O(?:0|1|2|3|g|s|fast)(?!\S)", command
            )[-1]
            != "-O0"
        )
    ]
    contains_o0 = [
        index
        for index, (source, command) in enumerate(relevant)
        if "/core_cpp/" in source and "-O0" in command
    ]
    missing_fp = {
        flag: [
            index
            for index, (_, command) in enumerate(relevant)
            if flag not in command
        ]
        for flag in sorted(REQUIRED_FP_FLAGS)
    }
    missing_fp = {flag: indexes for flag, indexes in missing_fp.items() if indexes}
    passed = (
        bool(relevant)
        and not missing_o3
        and not binding_wrong_optimization
        and not contains_o0
        and not missing_fp
    )
    return {
        "status": "pass" if passed else "fail",
        "translation_units": len(relevant),
        "missing_o3_indexes": missing_o3,
        "binding_wrong_effective_optimization_indexes": binding_wrong_optimization,
        "contains_o0_indexes": contains_o0,
        "missing_deterministic_fp_flags": missing_fp,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def build(*, build_dir: Path, evidence_path: Path, jobs: int) -> dict[str, Any]:
    configure_command = [
        "cmake",
        # Re-probe thread support after an interrupted/managed build.  CMake
        # otherwise preserves a transient ccache permission failure as a false
        # negative in CMakeCache.txt forever.
        "-UCMAKE_HAVE_LIBC_PTHREAD",
        "-UCMAKE_HAVE_PTHREAD_H",
        "-UCMAKE_USE_PTHREADS_INIT",
        "-UThreads_FOUND",
        "-S",
        str(ROOT / "py_glue"),
        "-B",
        str(build_dir),
        "-GNinja",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_CXX_FLAGS_RELEASE=-O3 -DNDEBUG",
        "-DJIHAD_REFERENCE_FAST_RUNNER=ON",
        "-DJIHAD_BUILD_TESTS=OFF",
        # Reuse the repository's already-resolved dependency sources.  The
        # performance build must be reproducible offline and must not silently
        # fetch a newer dependency while creating its evidence.
        (
            "-DFETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON="
            + str(ROOT / "py_glue" / "build" / "_deps" / "nlohmann_json-src")
        ),
        (
            "-DFETCHCONTENT_SOURCE_DIR_PYBIND11="
            + str(ROOT / "py_glue" / "build" / "_deps" / "pybind11-src")
        ),
    ]
    build_command = [
        "cmake",
        "--build",
        str(build_dir),
        "--target",
        "jihad_py",
        "-j",
        str(jobs),
    ]
    configure_wall_s = _run(configure_command)
    build_wall_s = _run(build_command)

    compile_audit = _audit_compile_commands(build_dir / "compile_commands.json")
    modules = sorted((ROOT / "py_glue" / "m13_py").glob("jihad_py*.so"))
    if len(modules) != 1:
        raise RuntimeError(
            f"expected exactly one jihad_py module after build, found {len(modules)}"
        )
    module = modules[0]
    cache = _cache_values(build_dir / "CMakeCache.txt")
    report: dict[str, Any] = {
        "schema_version": 1,
        "gate_id": "J-FRG-GENERATED-REFERENCE-FAST-RUNNER-BUILD",
        "status": compile_audit["status"],
        "profile": "frg-optimized-deterministic-v2",
        "commands": {
            "configure": configure_command,
            "build": build_command,
        },
        "execution": {
            "configure_wall_time_s": configure_wall_s,
            "build_wall_time_s": build_wall_s,
        },
        "cache": {
            "build_type": cache.get("CMAKE_BUILD_TYPE"),
            "cxx_compiler": cache.get("CMAKE_CXX_COMPILER"),
            "cxx_compiler_version": cache.get("CMAKE_CXX_COMPILER_VERSION"),
            "cxx_flags_release": cache.get("CMAKE_CXX_FLAGS_RELEASE"),
            "fast_runner_enabled": cache.get("JIHAD_REFERENCE_FAST_RUNNER"),
        },
        "compile_command_audit": compile_audit,
        "module": {
            "path": str(module.relative_to(ROOT)),
            "size_bytes": module.stat().st_size,
            "sha256": _sha256(module),
        },
    }
    _write_json(evidence_path, report)
    if report["status"] != "pass":
        raise RuntimeError("optimized native compile-command audit failed")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, default=DEFAULT_BUILD_DIR)
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    try:
        report = build(
            build_dir=args.build_dir.resolve(),
            evidence_path=args.evidence.resolve(),
            jobs=args.jobs,
        )
    except (OSError, subprocess.CalledProcessError, RuntimeError) as exc:
        print(f"FRG fast native build failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
