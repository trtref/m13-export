#!/usr/bin/env python3
"""Build and run the instrumentation-backed Verify sanitizer campaign.

ASan/UBSan and TSan are intentionally built in separate CMake trees because
the runtimes are mutually incompatible.  A successful run is not inferred
from an exit code alone: every executable is inspected with ``readelf`` and
must name the expected sanitizer runtime before it is launched.  The final
machine-readable evidence line is consumed by ``server/verify.py`` and becomes
part of the canonical signed Verify report.

This is a host/instrumented-software gate.  It is not HIL or flight evidence.

@req SR-VER-005
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence


EVIDENCE_PREFIX = "JIHAD_SANITIZER_EVIDENCE="
INFRA_EXIT = 78
SCHEMA_VERSION = 1
RUNNER_VERSION = 1
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
NEEDED_RE = re.compile(r"\(NEEDED\).*\[([^\]]+)\]")


class InfrastructureError(RuntimeError):
    """The sanitizer campaign could not establish trustworthy evidence."""


@dataclass(frozen=True)
class Invocation:
    target: str
    relative_binary: Path
    arguments: tuple[str, ...] = ()
    discard_stdout: bool = False


@dataclass(frozen=True)
class Profile:
    name: str
    build_dir_name: str
    required_runtimes: tuple[str, ...]
    required_symbols: tuple[str, ...]
    invocations: tuple[Invocation, ...]


ASAN_UBSAN = Profile(
    name="asan-ubsan",
    build_dir_name="build-verify-asan-ubsan",
    required_runtimes=("libasan.so", "libubsan.so"),
    required_symbols=(),
    invocations=(
        Invocation(
            "test_simulator",
            Path("tests/test_simulator"),
            ("--gtest_brief=1",),
        ),
        Invocation(
            "test_simulator_convergence",
            Path("tests/test_simulator_convergence"),
            ("--gtest_brief=1",),
        ),
        Invocation(
            "test_three_loop_autopilot",
            Path("tests/test_three_loop_autopilot"),
            ("--gtest_brief=1",),
        ),
        Invocation(
            "test_three_loop_autopilot_q_normalised",
            Path("tests/test_three_loop_autopilot_q_normalised"),
            ("--gtest_brief=1",),
        ),
        Invocation(
            "test_engagement_2d",
            Path("tests/test_engagement_2d"),
            ("--gtest_brief=1",),
        ),
        Invocation(
            "test_closed_loop_runner",
            Path("tests/test_closed_loop_runner"),
            ("--gtest_brief=1",),
        ),
        Invocation(
            "fleet_runner",
            Path("fleet_runner"),
            (
                "--rocket=web/public/data/rocket_models/Qabthah1",
                "--steps=1000",
                "--dt=0.01",
                "--cmd=0.02,-0.02,0.02,-0.02",
            ),
            True,
        ),
    ),
)

TSAN = Profile(
    name="tsan",
    build_dir_name="build-verify-tsan-clang",
    required_runtimes=(),
    required_symbols=("__tsan_init", "__tsan_read8", "__tsan_write8"),
    invocations=(
        Invocation(
            "test_spsc_ring",
            Path("tests/test_spsc_ring"),
            ("--gtest_brief=1",),
        ),
        Invocation(
            "test_bridge_daemon",
            Path("tests/test_bridge_daemon"),
            ("--gtest_brief=1",),
        ),
        Invocation(
            "test_rt_clock_seqlock",
            Path("tests/test_rt_clock_seqlock"),
            ("--gtest_brief=1",),
        ),
    ),
)

PROFILES = (ASAN_UBSAN, TSAN)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_fingerprint(repo_root: Path) -> str:
    """Hash sanitizer-relevant C++ sources and the runner itself."""
    candidates: list[Path] = [
        repo_root / "core_cpp" / "CMakeLists.txt",
        repo_root / "core_cpp" / "tests" / "CMakeLists.txt",
        Path(__file__).resolve(),
    ]
    for directory in (repo_root / "core_cpp" / "include", repo_root / "core_cpp" / "src"):
        for path in directory.rglob("*"):
            if path.is_file() and path.suffix in {".cpp", ".cxx", ".cc", ".hpp", ".h"}:
                candidates.append(path)
    for invocation in {item.target for profile in PROFILES for item in profile.invocations}:
        test_source = repo_root / "core_cpp" / "tests" / f"{invocation}.cpp"
        if test_source.is_file():
            candidates.append(test_source)
    candidates.append(repo_root / "apps" / "fleet_runner" / "fleet_runner.cpp")

    digest = hashlib.sha256()
    for path in sorted(set(candidates), key=lambda item: str(item)):
        if not path.is_file():
            raise InfrastructureError(f"source input is missing: {path}")
        relative = path.resolve().relative_to(repo_root.resolve())
        digest.update(str(relative).encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def parse_needed_libraries(readelf_output: str) -> tuple[str, ...]:
    return tuple(NEEDED_RE.findall(readelf_output))


def parse_defined_symbols(nm_output: str) -> frozenset[str]:
    """Return exact defined symbol names from portable ``nm`` output."""
    return frozenset(
        fields[-1]
        for line in nm_output.splitlines()
        if len(fields := line.split()) >= 2
    )


def validate_instrumentation(
    binary: Path,
    required_runtimes: Sequence[str],
    required_symbols: Sequence[str] = (),
    *,
    inspect: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if not binary.is_file():
        raise InfrastructureError(
            f"sanitizer binary is missing; run --prepare first: {binary}"
        )
    if inspect is None:
        inspect = lambda argv: subprocess.run(  # noqa: E731
            argv, check=False, capture_output=True, text=True
        )
    result = inspect(("readelf", "--dynamic", str(binary)))
    if result.returncode != 0:
        raise InfrastructureError(
            f"readelf failed for {binary}: {(result.stderr or result.stdout).strip()}"
        )
    needed = parse_needed_libraries(result.stdout)
    missing = [
        runtime
        for runtime in required_runtimes
        if not any(name.startswith(runtime) for name in needed)
    ]
    if missing:
        raise InfrastructureError(
            f"{binary} is not instrumentation-backed; missing ELF runtimes: "
            f"{', '.join(missing)}"
        )
    matched_symbols: tuple[str, ...] = ()
    if required_symbols:
        symbol_result = inspect(("nm", "--defined-only", str(binary)))
        if symbol_result.returncode != 0:
            raise InfrastructureError(
                f"nm failed for {binary}: "
                f"{(symbol_result.stderr or symbol_result.stdout).strip()}"
            )
        defined = parse_defined_symbols(symbol_result.stdout)
        missing_symbols = [
            symbol for symbol in required_symbols if symbol not in defined
        ]
        if missing_symbols:
            raise InfrastructureError(
                f"{binary} is not instrumentation-backed; missing static "
                f"runtime symbols: {', '.join(missing_symbols)}"
            )
        matched_symbols = tuple(required_symbols)
    if not required_runtimes and not required_symbols:
        raise InfrastructureError(
            "sanitizer profile defines no instrumentation probes"
        )
    return needed, matched_symbols


def _run_checked(argv: Sequence[str], *, cwd: Path) -> None:
    print(f"[sanitizer] $ {' '.join(argv)}", file=sys.stderr, flush=True)
    result = subprocess.run(argv, cwd=cwd, check=False)
    if result.returncode != 0:
        raise InfrastructureError(
            f"build command exited {result.returncode}: {' '.join(argv)}"
        )


def prepare(repo_root: Path, profiles: Iterable[Profile], jobs: int) -> None:
    source_dir = repo_root / "core_cpp"
    for profile in profiles:
        build_dir = source_dir / profile.build_dir_name
        configure_argv = [
            "cmake",
            "-S",
            str(source_dir),
            "-B",
            str(build_dir),
            "-GNinja",
            "-DCMAKE_BUILD_TYPE=RelWithDebInfo",
            "-DJIHAD_BUILD_TESTS=ON",
            "-DJIHAD_BUILD_PYBIND=OFF",
            f"-DJIHAD_SANITIZER_PROFILE={profile.name}",
        ]
        if profile.name == "tsan":
            # GCC 11's TSan runtime aborts during GoogleTest discovery on
            # current PIE/ASLR Linux kernels with "unexpected memory mapping".
            # Clang's independent runtime is the supported host verifier here;
            # keep it in a distinct build tree so compiler caches cannot mix.
            clangxx = shutil.which("clang++")
            if clangxx is None:
                raise InfrastructureError(
                    "clang++ is required for the TSan verification profile"
                )
            configure_argv.append(f"-DCMAKE_CXX_COMPILER={clangxx}")
        # A developer tree normally already has the pinned FetchContent
        # sources from the regular build. Reuse those immutable checkouts to
        # avoid a needless network clone; clean CI remains free to fetch them.
        shared_deps = source_dir / "build" / "_deps"
        for cmake_name, directory_name in (
            ("NLOHMANN_JSON", "nlohmann_json-src"),
            ("GOOGLETEST", "googletest-src"),
        ):
            dependency_source = shared_deps / directory_name
            if dependency_source.is_dir():
                configure_argv.append(
                    f"-DFETCHCONTENT_SOURCE_DIR_{cmake_name}={dependency_source}"
                )
        _run_checked(
            configure_argv,
            cwd=repo_root,
        )
        targets = tuple(dict.fromkeys(item.target for item in profile.invocations))
        _run_checked(
            (
                "cmake",
                "--build",
                str(build_dir),
                "--parallel",
                str(jobs),
                "--target",
                *targets,
            ),
            cwd=repo_root,
        )


def _sanitizer_environment(profile: Profile) -> dict[str, str]:
    env = os.environ.copy()
    if profile.name == "asan-ubsan":
        env["ASAN_OPTIONS"] = (
            "detect_leaks=1:halt_on_error=1:abort_on_error=1:"
            "allocator_may_return_null=0"
        )
        env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
    elif profile.name == "tsan":
        env["TSAN_OPTIONS"] = (
            "halt_on_error=1:second_deadlock_stack=1:history_size=7"
        )
    return env


def _compiler_evidence(build_dir: Path) -> dict[str, str]:
    cache = build_dir / "CMakeCache.txt"
    if not cache.is_file():
        raise InfrastructureError(f"CMake cache is missing: {cache}")
    values: dict[str, str] = {}
    for line in cache.read_text(encoding="utf-8", errors="replace").splitlines():
        key_and_type, separator, value = line.partition("=")
        if not separator:
            continue
        key, type_separator, _cache_type = key_and_type.partition(":")
        if not type_separator:
            continue
        if key == "CMAKE_CXX_COMPILER":
            # A compiler supplied with -D can remain UNINITIALIZED in the
            # cache even after CMake has identified it.  The value is still
            # the authoritative executable path.
            values["path"] = value
        elif key == "CMAKE_CXX_COMPILER_ID":
            values["id"] = value
        elif key == "CMAKE_CXX_COMPILER_VERSION":
            values["version"] = value
    compiler = values.get("path")
    if not compiler:
        raise InfrastructureError(f"compiler identity is missing from {cache}")
    version = subprocess.run(
        (compiler, "--version"), check=False, capture_output=True, text=True
    )
    if version.returncode != 0:
        raise InfrastructureError(f"cannot query compiler version: {compiler}")
    values["banner"] = version.stdout.splitlines()[0]
    values["cmake_cache_sha256"] = sha256_file(cache)
    return values


def run_campaign(repo_root: Path, profiles: Iterable[Profile]) -> dict[str, object]:
    profile_evidence: list[dict[str, object]] = []
    total_started = time.perf_counter()
    for profile in profiles:
        build_dir = repo_root / "core_cpp" / profile.build_dir_name
        binary_evidence: list[dict[str, object]] = []
        for invocation in profile.invocations:
            binary = build_dir / invocation.relative_binary
            needed, runtime_symbols = validate_instrumentation(
                binary,
                profile.required_runtimes,
                profile.required_symbols,
            )
            executor: tuple[str, ...] = ()
            if profile.name == "tsan":
                setarch = shutil.which("setarch")
                if setarch is None:
                    raise InfrastructureError(
                        "setarch is required to establish the TSan shadow map"
                    )
                executor = (setarch, os.uname().machine, "-R")
            argv = (*executor, str(binary), *invocation.arguments)
            print(
                f"[sanitizer:{profile.name}] $ {' '.join(argv)}",
                file=sys.stderr,
                flush=True,
            )
            started = time.perf_counter()
            result = subprocess.run(
                argv,
                cwd=repo_root,
                env=_sanitizer_environment(profile),
                check=False,
                stdout=(subprocess.DEVNULL if invocation.discard_stdout else sys.stderr),
                stderr=sys.stderr,
            )
            duration_s = time.perf_counter() - started
            if result.returncode != 0:
                raise RuntimeError(
                    f"{profile.name}:{invocation.target} exited "
                    f"{result.returncode}"
                )
            binary_evidence.append(
                {
                    "target": invocation.target,
                    "sha256": sha256_file(binary),
                    "needed_sanitizer_runtimes": sorted(
                        name
                        for name in needed
                        if any(
                            name.startswith(runtime)
                            for runtime in profile.required_runtimes
                        )
                    ),
                    "defined_sanitizer_symbols": list(runtime_symbols),
                    "arguments": list(invocation.arguments),
                    "executor": list(executor),
                    "duration_s": round(duration_s, 6),
                }
            )
        profile_evidence.append(
            {
                "name": profile.name,
                "required_runtimes": list(profile.required_runtimes),
                "required_symbols": list(profile.required_symbols),
                "compiler": _compiler_evidence(build_dir),
                "binaries": binary_evidence,
            }
        )

    evidence: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "runner_version": RUNNER_VERSION,
        "instrumentation_verified": True,
        "host_only": True,
        "physical_validation": False,
        "source_fingerprint": source_fingerprint(repo_root),
        "profiles": profile_evidence,
        "binary_count": sum(
            len(profile["binaries"]) for profile in profile_evidence
        ),
        "duration_s": round(time.perf_counter() - total_started, 6),
    }
    return evidence


def validate_evidence_shape(evidence: dict[str, object]) -> None:
    """Self-check the exact evidence contract before publishing it."""
    if evidence.get("schema_version") != SCHEMA_VERSION:
        raise InfrastructureError("sanitizer evidence schema version drifted")
    if evidence.get("instrumentation_verified") is not True:
        raise InfrastructureError("sanitizer evidence is not instrumentation-backed")
    if not HEX64_RE.fullmatch(str(evidence.get("source_fingerprint", ""))):
        raise InfrastructureError("sanitizer source fingerprint is invalid")
    profiles = evidence.get("profiles")
    if not isinstance(profiles, list):
        raise InfrastructureError("sanitizer evidence profiles are missing")
    if {item.get("name") for item in profiles if isinstance(item, dict)} != {
        "asan-ubsan",
        "tsan",
    }:
        raise InfrastructureError("both ASan/UBSan and TSan evidence are required")
    for profile in profiles:
        if not isinstance(profile, dict):
            raise InfrastructureError("sanitizer profile evidence is invalid")
        required_runtimes = profile.get("required_runtimes")
        required_symbols = profile.get("required_symbols")
        if (
            not isinstance(required_runtimes, list)
            or not isinstance(required_symbols, list)
            or not (required_runtimes or required_symbols)
        ):
            raise InfrastructureError(
                "sanitizer profile instrumentation probes are missing"
            )
        for binary in profile.get("binaries", []):
            if not isinstance(binary, dict):
                raise InfrastructureError("sanitizer binary evidence is invalid")
            linked = binary.get("needed_sanitizer_runtimes")
            symbols = binary.get("defined_sanitizer_symbols")
            if not isinstance(linked, list) or not isinstance(symbols, list):
                raise InfrastructureError(
                    "sanitizer binary instrumentation evidence is missing"
                )
            if any(
                not any(str(name).startswith(str(runtime)) for name in linked)
                for runtime in required_runtimes
            ) or any(symbol not in symbols for symbol in required_symbols):
                raise InfrastructureError(
                    "sanitizer binary instrumentation evidence is incomplete"
                )
    binaries = [
        binary
        for profile in profiles
        if isinstance(profile, dict)
        for binary in profile.get("binaries", [])
        if isinstance(binary, dict)
    ]
    if evidence.get("binary_count") != len(binaries) or not binaries:
        raise InfrastructureError("sanitizer binary evidence count is inconsistent")
    if any(not HEX64_RE.fullmatch(str(item.get("sha256", ""))) for item in binaries):
        raise InfrastructureError("sanitizer binary SHA-256 evidence is invalid")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--prepare", action="store_true", help="configure and build both profiles")
    parser.add_argument("--run", action="store_true", help="validate ELF linkage and execute the campaign")
    # Eigen-heavy sanitizer translation units can exceed 2 GiB each under GCC;
    # cap the safe default at two concurrent compilers to avoid OOM-killed,
    # partially evidenced builds on 8–16 GiB hosts.
    parser.add_argument("--jobs", type=int, default=min(2, os.cpu_count() or 1))
    args = parser.parse_args(argv)
    repo_root = args.root.resolve()
    run_requested = args.run or not args.prepare

    if args.jobs < 1 or args.jobs > 64:
        print("JIHAD_SANITIZER_INFRA_ERROR: --jobs must be within [1, 64]", file=sys.stderr)
        return INFRA_EXIT
    if not (repo_root / "core_cpp" / "CMakeLists.txt").is_file():
        print(f"JIHAD_SANITIZER_INFRA_ERROR: invalid repository root: {repo_root}", file=sys.stderr)
        return INFRA_EXIT

    try:
        if args.prepare:
            prepare(repo_root, PROFILES, args.jobs)
        if run_requested:
            evidence = run_campaign(repo_root, PROFILES)
            validate_evidence_shape(evidence)
            print(
                EVIDENCE_PREFIX
                + json.dumps(evidence, sort_keys=True, separators=(",", ":")),
                file=sys.stderr,
                flush=True,
            )
    except InfrastructureError as exc:
        print(f"JIHAD_SANITIZER_INFRA_ERROR: {exc}", file=sys.stderr, flush=True)
        return INFRA_EXIT
    except (OSError, RuntimeError) as exc:
        print(f"JIHAD_SANITIZER_TEST_FAILURE: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
