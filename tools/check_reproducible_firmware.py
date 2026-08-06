#!/usr/bin/env python3
"""Rule #20 gate: prove a real package-selected flight image is reproducible.

The gate resolves a canonical MCU mission slice, builds it in two isolated
trees with one explicit SOURCE_DATE_EPOCH, and compares the resulting
``jihad_firmware.bin`` byte-for-byte.  A hardware-preflight heartbeat is not
accepted as evidence: both builds must identify themselves as
``flight_firmware``.

@req SR-DEP-001 Firmware Build Reproducibility
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

import firmware_build
from dependency_resolver import (
    DependencyResolverError,
    discover_manifests,
    resolve,
)
from generate_cmake import generate_cmake_fragment
from check_binary_slim import SLICE_SYMBOL_SIGNATURES


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGET = "pixhawk-6x"
DEFAULT_SOURCE_DATE_EPOCH = firmware_build.DEFAULT_SOURCE_DATE_EPOCH
CANONICAL_ALGORITHMS = ("ekf15", "lqr_controller")
CANONICAL_AUTHORITY_KEYS = {
    "gnc": "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=",
    "board_event_binding": "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8=",
}

BuildRunner = Callable[..., dict[str, Any]]


class ReproducibilityGateError(RuntimeError):
    """Base class for a fail-loud Rule #20 verdict."""


class ReproducibilityMismatchError(ReproducibilityGateError):
    """Raised when two successfully built firmware images differ."""


def parse_source_date_epoch(raw: int | str) -> int:
    """Return a canonical non-negative epoch or reject the input."""
    if isinstance(raw, bool):
        raise ValueError("SOURCE_DATE_EPOCH must be a non-negative integer")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str) and raw.isascii() and raw.isdigit():
        value = int(raw)
    else:
        raise ValueError("SOURCE_DATE_EPOCH must be a non-negative integer")
    if value < 0:
        raise ValueError("SOURCE_DATE_EPOCH must be a non-negative integer")
    return value


def audit_source_contract(root: Path = ROOT) -> list[str]:
    """Check the static seams that make every firmware invocation deterministic."""
    cmake_path = root / "embedded" / "firmware" / "CMakeLists.txt"
    builder_path = root / "tools" / "firmware_build.py"
    server_builder_path = root / "py_glue" / "m13_py" / "server" / "hw_build.py"
    issues: list[str] = []
    if not cmake_path.is_file():
        issues.append(f"missing firmware CMake project: {cmake_path}")
    if not builder_path.is_file():
        issues.append(f"missing production firmware builder: {builder_path}")
    if not server_builder_path.is_file():
        issues.append(
            f"missing hardware-service firmware builder: {server_builder_path}"
        )

    cmake = (
        cmake_path.read_text(encoding="utf-8") if cmake_path.is_file() else ""
    )
    builder = (
        builder_path.read_text(encoding="utf-8")
        if builder_path.is_file()
        else ""
    )
    server_builder = (
        server_builder_path.read_text(encoding="utf-8")
        if server_builder_path.is_file()
        else ""
    )
    required_cmake_tokens = (
        "JIHAD_SOURCE_DATE_EPOCH",
        "ENV{SOURCE_DATE_EPOCH}",
        "-ffile-prefix-map=${CMAKE_SOURCE_DIR}=.",
        "-ffile-prefix-map=${CMAKE_BINARY_DIR}=.",
        "-fmacro-prefix-map=${CMAKE_SOURCE_DIR}=.",
        "-fmacro-prefix-map=${CMAKE_BINARY_DIR}=.",
        "-Werror=date-time",
    )
    for token in required_cmake_tokens:
        if token not in cmake:
            issues.append(f"firmware CMake missing reproducibility token: {token}")

    required_builder_tokens = (
        "reproducible_build_environment(source_date_epoch)",
        "SOURCE_DATE_EPOCH",
        "CCACHE_DISABLE",
        "-DJIHAD_SOURCE_DATE_EPOCH=",
    )
    for token in required_builder_tokens:
        if token not in builder:
            issues.append(f"firmware builder missing reproducibility token: {token}")
    required_server_builder_tokens = (
        "_FIRMWARE_SOURCE_DATE_EPOCH",
        'build_env["SOURCE_DATE_EPOCH"]',
        'build_env["CCACHE_DISABLE"]',
        "-DJIHAD_SOURCE_DATE_EPOCH=",
        "env=build_env",
    )
    for token in required_server_builder_tokens:
        if token not in server_builder:
            issues.append(
                f"hardware-service builder missing reproducibility token: {token}"
            )
    return issues


def canonical_include_defines() -> list[str]:
    """Slice every guarded algorithm except the canonical EKF15/LQR pair."""
    selected_macros = {
        "JIHAD_INCLUDE_"
        + "".join(char if char.isalnum() else "_" for char in algorithm).upper()
        for algorithm in CANONICAL_ALGORITHMS
    }
    unknown = selected_macros - set(SLICE_SYMBOL_SIGNATURES)
    if unknown:
        raise ReproducibilityGateError(
            "canonical algorithm has no sliced-binary signature: "
            + ", ".join(sorted(unknown))
        )
    return sorted(
        f"{macro}=0"
        for macro in SLICE_SYMBOL_SIGNATURES
        if macro not in selected_macros
    )


def canonical_flight_fragment(
    root: Path = ROOT,
    source_date_epoch: int = DEFAULT_SOURCE_DATE_EPOCH,
) -> tuple[str, int]:
    """Resolve a representative DAL-B GNC source slate deterministically."""
    epoch = parse_source_date_epoch(source_date_epoch)
    try:
        timestamp = datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError(
            f"SOURCE_DATE_EPOCH {epoch} cannot be represented as UTC"
        ) from exc

    manifests = discover_manifests(root / "core_cpp" / "src")
    try:
        resolved = resolve(list(CANONICAL_ALGORITHMS), "mcu", manifests)
    except DependencyResolverError as exc:
        raise ReproducibilityGateError(
            f"canonical flight-package dependency resolution failed: {exc}"
        ) from exc
    if resolved.total_sources <= 0:
        raise ReproducibilityGateError(
            "canonical flight package resolved no flight sources"
        )
    fragment = generate_cmake_fragment(
        resolved,
        list(CANONICAL_ALGORITHMS),
        "mcu",
        timestamp=timestamp,
    )
    return fragment, resolved.total_sources


def _artifact_bytes(
    result: dict[str, Any],
    *,
    label: str,
    expected_epoch: int,
) -> bytes:
    if result.get("artifact_role") != "flight_firmware":
        raise ReproducibilityGateError(
            f"{label} produced artifact_role={result.get('artifact_role')!r}; "
            "Rule #20 requires a real flight_firmware image"
        )
    if result.get("package_sliced") is not True:
        raise ReproducibilityGateError(
            f"{label} did not report package_sliced=true"
        )
    if result.get("source_date_epoch") != expected_epoch:
        raise ReproducibilityGateError(
            f"{label} did not preserve SOURCE_DATE_EPOCH={expected_epoch}"
        )
    raw_path = result.get("bin")
    if not isinstance(raw_path, str):
        raise ReproducibilityGateError(f"{label} did not report a .bin path")
    path = Path(raw_path)
    if not path.is_file():
        raise ReproducibilityGateError(
            f"{label} reported missing firmware binary: {path}"
        )
    payload = path.read_bytes()
    if not payload:
        raise ReproducibilityGateError(f"{label} produced an empty firmware binary")
    return payload


def _first_difference(first: bytes, second: bytes) -> int:
    for index, (left, right) in enumerate(zip(first, second)):
        if left != right:
            return index
    return min(len(first), len(second))


def run_reproducibility_check(
    *,
    target: str = DEFAULT_TARGET,
    source_date_epoch: int = DEFAULT_SOURCE_DATE_EPOCH,
    root: Path = ROOT,
    work_root: Path | None = None,
    build_runner: BuildRunner = firmware_build.run_build,
) -> dict[str, Any]:
    """Build twice and return the machine-readable Rule #20 verdict."""
    epoch = parse_source_date_epoch(source_date_epoch)
    issues = audit_source_contract(root)
    if issues:
        raise ReproducibilityGateError("; ".join(issues))
    fragment, source_count = canonical_flight_fragment(root, epoch)
    include_defs = canonical_include_defines()

    def _run(isolated_root: Path) -> dict[str, Any]:
        first = build_runner(
            target,
            build_dir=isolated_root / "build-a",
            flight_sources_cmake=fragment,
            include_defs=include_defs,
            authority_public_keys_b64=CANONICAL_AUTHORITY_KEYS,
            source_date_epoch=epoch,
        )
        second = build_runner(
            target,
            build_dir=isolated_root / "build-b",
            flight_sources_cmake=fragment,
            include_defs=include_defs,
            authority_public_keys_b64=CANONICAL_AUTHORITY_KEYS,
            source_date_epoch=epoch,
        )
        first_bytes = _artifact_bytes(
            first, label="build-a", expected_epoch=epoch
        )
        second_bytes = _artifact_bytes(
            second, label="build-b", expected_epoch=epoch
        )
        first_sha = hashlib.sha256(first_bytes).hexdigest()
        second_sha = hashlib.sha256(second_bytes).hexdigest()
        if first_bytes != second_bytes:
            offset = _first_difference(first_bytes, second_bytes)
            raise ReproducibilityMismatchError(
                "firmware binaries differ: "
                f"build-a sha256={first_sha} size={len(first_bytes)}, "
                f"build-b sha256={second_sha} size={len(second_bytes)}, "
                f"first_difference_offset={offset}"
            )
        return {
            "ok": True,
            "rule": 20,
            "target": target,
            "artifact_role": "flight_firmware",
            "source_date_epoch": epoch,
            "algorithms": list(CANONICAL_ALGORITHMS),
            "sliced_off_includes": include_defs,
            "resolved_source_count": source_count,
            "bin_size_bytes": len(first_bytes),
            "bin_sha256": f"sha256:{first_sha}",
            "isolated_builds": 2,
        }

    if work_root is not None:
        work_root.mkdir(parents=True, exist_ok=True)
        return _run(work_root)
    with tempfile.TemporaryDirectory(prefix="jihad-rule20-fw-") as temporary:
        return _run(Path(temporary))


def _epoch_argument(raw: str) -> int:
    try:
        return parse_source_date_epoch(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="blocking mode (the gate is blocking even when omitted)",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument("--target", default=DEFAULT_TARGET)
    parser.add_argument(
        "--source-date-epoch",
        type=_epoch_argument,
        default=DEFAULT_SOURCE_DATE_EPOCH,
    )
    args = parser.parse_args(argv)

    try:
        result = run_reproducibility_check(
            target=args.target,
            source_date_epoch=args.source_date_epoch,
        )
    except firmware_build.ToolchainMissingError as exc:
        print(f"Rule #20 BLOCKED: {exc}", file=sys.stderr)
        return 2
    except firmware_build.FirmwareBuildError as exc:
        print(
            f"Rule #20 FAIL: build stage={exc.stage} rc={exc.returncode}\n"
            f"{exc.stderr}",
            file=sys.stderr,
        )
        return 3
    except ReproducibilityGateError as exc:
        print(f"Rule #20 FAIL: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(
            "Rule #20 reproducible firmware: PASS "
            f"(target={result['target']} role={result['artifact_role']} "
            f"builds={result['isolated_builds']} "
            f"size={result['bin_size_bytes']} "
            f"sha256={result['bin_sha256']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
