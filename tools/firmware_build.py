"""tools/firmware_build.py — Phase 15 J-15.2 real cross-compile driver.

Wraps the ``embedded/firmware/`` CMake project in a single Python
entry point for CI and hardware-stage build callers. Produces a real
``.elf`` + ``.bin`` for the requested MCU profile via
``arm-none-eabi-gcc``.

Why a Python wrapper rather than a shell script?
------------------------------------------------
* Build callers need structured failure modes
  (toolchain missing → 503 vs configure error → 500 vs build
  failure → 422). Python lets us emit JSON for each branch.
* The wrapper is the single place where we *enforce* determinism
  + extract metadata (toolchain version, source SHA, flags). The
  J-15.2-gate parity test reads exactly this metadata.
* CI uses the same module to perform the reproducibility check
  (build twice → assert ``.bin`` SHA matches).

Usage
-----
::

    python -m tools.firmware_build --target stm32h7 --output build/fw

prints a JSON record to stdout::

    {
      "target": "stm32h7",
      "elf": "/home/.../jihad_firmware.elf",
      "bin": "/home/.../jihad_firmware.bin",
      "bin_sha256": "...",
      "bin_size_bytes": 84,
      "toolchain_version": "arm-none-eabi-gcc 10.3.1",
      "configure_seconds": 1.42,
      "build_seconds": 0.81,
      "ok": true
    }

Programmatic API
----------------
``run_build(target, build_dir)`` returns the same dict as the CLI.
``ToolchainMissingError`` is raised when the cross compiler is not
on PATH so callers can report an actionable toolchain failure.

@req SR-DEP-001  Firmware Build Reproducibility
"""
from __future__ import annotations

import argparse
import base64
import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

# ---------------------------------------------------------------------------
# Public exceptions
# ---------------------------------------------------------------------------


class ToolchainMissingError(RuntimeError):
    """Raised when ``arm-none-eabi-gcc`` (or a sibling) is not on PATH.

    Callers can map this to an actionable toolchain-unavailable result
    instead of a generic traceback.
    """


class FirmwareBuildError(RuntimeError):
    """Raised when configure or build fails. ``stage`` is one of
    ``'configure'`` / ``'build'``; ``stdout`` + ``stderr`` carry the
    raw compiler/linker output for forensics."""

    def __init__(self, stage: str, returncode: int,
                 stdout: str, stderr: str) -> None:
        super().__init__(
            f"firmware {stage} failed (rc={returncode}): "
            f"{stderr.splitlines()[-1] if stderr.strip() else 'no stderr'}"
        )
        self.stage = stage
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


# ---------------------------------------------------------------------------
# Targets
# ---------------------------------------------------------------------------
#
# The generated board-catalog snapshot is the target source of truth. Keeping
# discovery here lets CI run without importing the FastAPI application.


@dataclasses.dataclass(frozen=True)
class FirmwareTarget:
    id: str
    mcu_profile: str  # passed as -DJIHAD_TARGET_MCU (mcu profile only)
    title: str
    # R8.0.1: the target's hardware profile. One of:
    #   "mcu"          — Cortex-M, arm-none-eabi.cmake, freestanding
    #   "linux"        — POSIX aarch64, aarch64-linux.cmake (J-R8.0.1)
    #   "accelerated"  — linux + CUDA/Hexagon (reserved for R8.7)
    # Defaults to "mcu" so snapshot-loaded production boards retain the
    # established freestanding toolchain profile.
    profile: str = "mcu"


def _load_real_boards_from_snapshot() -> Dict[str, FirmwareTarget]:
    """Pull the 4 real board manifests from the J-R7.1.4 snapshot.

    Reads the generated board-catalog snapshot directly and stays in a
    standalone tool (no FastAPI / Pydantic imports) so this module
    keeps working from CI containers that don't have the full
    server stack available.

    Returns an empty dict on any I/O / parse failure — the CI gate
    (`tools/sync_board_catalog.py --check`) prevents that in
    practice.
    """
    import json
    from pathlib import Path

    snapshot = (
        Path(__file__).resolve().parents[1]
        / "shared" / "schemas" / "board_catalog.generated.json"
    )
    if not snapshot.is_file():
        return {}
    try:
        with snapshot.open("r", encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}

    out: Dict[str, FirmwareTarget] = {}
    for entry in payload.get("boards", []) or []:
        if not isinstance(entry, dict):
            continue
        board_id = entry.get("target")
        if not board_id:
            continue
        mcu_profile = board_id.replace("-", "_")
        out[board_id] = FirmwareTarget(
            id=board_id,
            mcu_profile=mcu_profile,
            title=str(entry.get("title", board_id)),
        )
    return out


# R8.0.1 (J-R8.0.1): developer-only horizontal-expansion targets that the
# production hardware selector does NOT expose today. The toolchain is real
# (aarch64-linux-gnu-gcc) and the entry routes the CLI through
# ``embedded/cmake/aarch64-linux.cmake``; the wizard wiring + board
# manifests land in J-R8.2 / J-R8.3.
_LINUX_TARGETS: Dict[str, FirmwareTarget] = {
    "linux-aarch64": FirmwareTarget(
        id="linux-aarch64",
        mcu_profile="",  # unused for the linux profile; toolchain owns flags
        title="Linux aarch64 (RPi5 / Jetson Nano)",
        profile="linux",
    ),
}

_TARGETS: Dict[str, FirmwareTarget] = {
    **_load_real_boards_from_snapshot(),
    **_LINUX_TARGETS,
}


def list_targets() -> List[FirmwareTarget]:
    """Return production MCU targets from the board snapshot.

    Filters out developer-only cross-compile targets such as
    ``linux-aarch64`` (added in J-R8.0.1) so the operator-facing target
    list remains limited to manifested boards. Callers needing full enumeration
    (CI, ``--check-toolchain``) read :data:`_TARGETS` directly.
    """
    return [t for t in _TARGETS.values() if t.profile == "mcu"]


# ---------------------------------------------------------------------------
# Filesystem layout helpers
# ---------------------------------------------------------------------------


def _repo_root() -> Path:
    """Walk up from this file until we find ``embedded/firmware``.

    Keeps the tool runnable from any CWD for both server-side build callers
    and CI.
    """
    cur = Path(__file__).resolve()
    for parent in [cur, *cur.parents]:
        if (parent / "embedded" / "firmware" / "CMakeLists.txt").exists():
            return parent
    raise RuntimeError(
        "could not locate embedded/firmware relative to "
        f"{cur} — is the repo layout intact?"
    )


_REPO = _repo_root()
_FIRMWARE_SRC = _REPO / "embedded" / "firmware"
_TOOLCHAIN_DIR = _REPO / "embedded" / "cmake"
_TOOLCHAIN_FILE = _TOOLCHAIN_DIR / "arm-none-eabi.cmake"  # legacy alias

# A fixed, explicit epoch is a build input rather than ambient wall-clock
# state.  Callers may override it deliberately, but an omitted value always
# resolves to the same canonical value on every machine and CI runner.
DEFAULT_SOURCE_DATE_EPOCH = 0


def reproducible_build_environment(source_date_epoch: int) -> Dict[str, str]:
    """Return the fail-closed environment shared by configure and build."""
    if isinstance(source_date_epoch, bool) or source_date_epoch < 0:
        raise ValueError("source_date_epoch must be a non-negative integer")
    env = os.environ.copy()
    env["SOURCE_DATE_EPOCH"] = str(source_date_epoch)
    env["LC_ALL"] = "C"
    env["TZ"] = "UTC"
    env["CCACHE_DISABLE"] = "1"
    return env


# R8.0.1: profile → (toolchain.cmake filename, compiler binary).
# Keep this dict tight — the parent CMake project only honours one
# JIHAD_PROFILE per build; mixing profiles in a single tree is
# explicitly out of scope (see arm-none-eabi.cmake header).
_PROFILE_TOOLCHAIN: Dict[str, tuple] = {
    "mcu":   ("arm-none-eabi.cmake", "arm-none-eabi-gcc"),
    "linux": ("aarch64-linux.cmake", "aarch64-linux-gnu-gcc"),
}


def _toolchain_for(target: FirmwareTarget) -> Path:
    """Return the cmake toolchain file path for ``target``.

    Branches on :attr:`FirmwareTarget.profile` so a single
    ``run_build`` call routes real MCU boards to ``arm-none-eabi.cmake``
    and ``linux-aarch64`` to ``aarch64-linux.cmake``. Unknown profiles
    raise ``ValueError`` rather than silently falling back to ARM.
    """
    entry = _PROFILE_TOOLCHAIN.get(target.profile)
    if entry is None:
        raise ValueError(
            f"target '{target.id}' has unknown profile "
            f"'{target.profile}'; valid: {sorted(_PROFILE_TOOLCHAIN)}"
        )
    return _TOOLCHAIN_DIR / entry[0]


def _compiler_for(target: FirmwareTarget) -> str:
    """Return the compiler binary name expected for ``target``.

    Used by :func:`toolchain_available` + ``--check-toolchain``. The
    env-var overrides honoured by the cmake toolchain
    (``AARCH64_LINUX_GNU_GCC`` for the linux profile) are NOT
    consulted here — this probe answers "is the default compiler on
    PATH?" which is the simplest predicate the CI step can use.
    """
    entry = _PROFILE_TOOLCHAIN.get(target.profile)
    if entry is None:
        raise ValueError(
            f"target '{target.id}' has unknown profile '{target.profile}'"
        )
    return entry[1]


def _has_board_manifest(target_id: str) -> bool:
    """``True`` iff ``embedded/boards/{target_id}/board.yaml`` exists.

    Developer-only targets without a board manifest do not receive
    ``-DJIHAD_BOARD``.
    """
    return (_REPO / "embedded" / "boards" / target_id / "board.yaml").is_file()


# ---------------------------------------------------------------------------
# Toolchain discovery
# ---------------------------------------------------------------------------


def toolchain_available(target: FirmwareTarget | str | None = None) -> bool:
    """``True`` iff the cross compiler for ``target`` is on PATH.

    Parameters
    ----------
    target : FirmwareTarget | str | None
        If ``None`` (default), probes ``arm-none-eabi-gcc`` — the
        default MCU probe used by callers without a target. If a
        ``FirmwareTarget`` (or its id), probes the compiler
        appropriate to its profile (``aarch64-linux-gnu-gcc`` for
        the linux profile, etc.).
    """
    if target is None:
        return shutil.which("arm-none-eabi-gcc") is not None
    info = target if isinstance(target, FirmwareTarget) else _TARGETS[target]
    return shutil.which(_compiler_for(info)) is not None


def toolchain_version(target: FirmwareTarget | str | None = None) -> str:
    """Return the first line of ``<compiler> --version`` so build metadata
    pins the *exact* toolchain that produced the bytes.

    See :func:`toolchain_available` for the ``target`` semantics.
    """
    if target is None:
        compiler = "arm-none-eabi-gcc"
        install_hint = (
            "install with 'sudo apt install gcc-arm-none-eabi' "
            "(Debian/Ubuntu) or the Arch 'arm-none-eabi-gcc' package."
        )
    else:
        info = target if isinstance(target, FirmwareTarget) else _TARGETS[target]
        compiler = _compiler_for(info)
        install_hint = (
            f"install with 'sudo apt install gcc-{compiler.removesuffix('-gcc')}' "
            "(Debian/Ubuntu) or the equivalent toolchain package."
        )
    if shutil.which(compiler) is None:
        raise ToolchainMissingError(
            f"{compiler} not on PATH — {install_hint}"
        )
    out = subprocess.run(
        [compiler, "--version"],
        check=True, capture_output=True, text=True,
    ).stdout
    return out.splitlines()[0].strip()


# ---------------------------------------------------------------------------
# Build driver
# ---------------------------------------------------------------------------


def _run(cmd: List[str], stage: str, cwd: Path | None = None,
         env: Dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run a subprocess + raise :class:`FirmwareBuildError` on failure.

    Captures stdout/stderr separately so callers can surface compiler
    diagnostics verbatim.
    """
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise FirmwareBuildError(
            stage=stage,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
    return proc


def run_build(
    target: str,
    build_dir: Path | None = None,
    flight_sources_cmake: str | None = None,
    include_defs: list[str] | None = None,
    hardware_config_source: Path | None = None,
    authority_public_keys_b64: Dict[str, str] | None = None,
    source_date_epoch: int = DEFAULT_SOURCE_DATE_EPOCH,
) -> Dict[str, Any]:
    """Drive ``cmake configure`` + ``cmake --build`` for one target.

    Parameters
    ----------
    target : str
        Real board target id (for example ``'pixhawk-6x'``). Must be a key of
        :data:`_TARGETS`.
    build_dir : Path | None
        Where to put the build tree. Defaults to
        ``<repo>/build/firmware/<target>``.
    flight_sources_cmake : str | None
        Optional CMake fragment (from ``generate_cmake_fragment``)
        defining ``JIHAD_FLIGHT_PACKAGE_SOURCES``. When provided, the build
        compiles the package-sliced flight image. When absent, the build is
        explicitly a Stage-6 hardware-preflight image and cannot claim a
        flight runtime. Written to
        ``<build_dir>/sources.cmake`` before configure.

    Returns
    -------
    dict
        Artefact metadata. Always carries ``ok=True`` on success;
        callers detect failure via the raised exceptions, not a
        bool flag.
    """
    if target not in _TARGETS:
        raise ValueError(
            f"unknown target '{target}'; valid: {sorted(_TARGETS)}"
        )
    info = _TARGETS[target]
    if not toolchain_available(info):
        raise ToolchainMissingError(
            f"{_compiler_for(info)} not on PATH — cannot run real builds."
        )
    build_env = reproducible_build_environment(source_date_epoch)

    build_dir = (
        build_dir
        if build_dir is not None
        else _REPO / "build" / "firmware" / target
    )
    build_dir.mkdir(parents=True, exist_ok=True)

    if flight_sources_cmake is not None:
        sources_path = build_dir / "sources.cmake"
        sources_path.write_text(flight_sources_cmake, encoding="utf-8")
    if flight_sources_cmake is not None and authority_public_keys_b64 is None:
        raise FirmwareBuildError(
            stage="flight-authority-keys",
            returncode=0,
            stdout="",
            stderr=(
                "flight firmware requires the active GNC Ed25519 trust root"
            ),
        )
    authority_public_key_header: Path | None = None
    if authority_public_keys_b64 is not None:
        # Phase 5B has exactly two active board package authorities:
        # FlightGncPackage and BoardEventBindingPackage. FlightExecution v2 and
        # Operations v1 are contained historical contracts and cannot become
        # build prerequisites.
        required_authorities = ("gnc", "board_event_binding")
        if set(authority_public_keys_b64) != set(required_authorities):
            raise FirmwareBuildError(
                stage="flight-authority-keys", returncode=0, stdout="",
                stderr=(
                    "authority_public_keys_b64 must contain exactly the "
                    "active gnc and board-event-binding trust roots"
                ),
            )
        decoded_authorities: Dict[str, bytes] = {}
        for authority in required_authorities:
            try:
                key = base64.b64decode(
                    authority_public_keys_b64[authority], validate=True
                )
            except (ValueError, TypeError) as exc:
                raise FirmwareBuildError(
                    stage="flight-authority-keys", returncode=0, stdout="",
                    stderr=f"{authority} authority key is not valid base64",
                ) from exc
            if len(key) != 32 or not any(key):
                raise FirmwareBuildError(
                    stage="flight-authority-keys", returncode=0, stdout="",
                    stderr=(
                        f"{authority} authority key must be exactly 32 "
                        "non-zero bytes"
                    ),
                )
            decoded_authorities[authority] = key
        generated_dir = build_dir / "generated"
        generated_dir.mkdir(parents=True, exist_ok=True)
        authority_public_key_header = (
            generated_dir / "flight_authority_keys.generated.hpp"
        )

        def _array(name: str, key: bytes) -> str:
            literals = ", ".join(f"0x{byte:02x}U" for byte in key)
            return (
                "inline constexpr std::array<std::uint8_t, 32> "
                f"{name} = {{{literals}}};\n"
            )

        authority_public_key_header.write_text(
            "// Generated by tools/firmware_build.py; do not edit.\n"
            "#pragma once\n#include <array>\n#include <cstdint>\n"
            "namespace jihad::runtime {\n"
            + _array("kFlightGncAuthorityPublicKey", decoded_authorities["gnc"])
            + _array(
                "kBoardEventBindingAuthorityPublicKey",
                decoded_authorities["board_event_binding"],
            )
            + "}\n",
            encoding="ascii",
        )
    resolved_hardware_config_source: Path | None = None
    if hardware_config_source is not None:
        resolved_hardware_config_source = hardware_config_source.resolve()
        if (
            not resolved_hardware_config_source.is_file()
            or resolved_hardware_config_source.name
            != "hardware_configuration.generated.cpp"
        ):
            raise FirmwareBuildError(
                stage="hardware-configuration",
                returncode=0,
                stdout="",
                stderr=(
                    "hardware_config_source must name an existing "
                    "hardware_configuration.generated.cpp file; got "
                    f"{resolved_hardware_config_source}"
                ),
            )

    # ── Configure ────────────────────────────────────────────────────────
    configure_cmd = [
        "cmake",
        "-S", str(_FIRMWARE_SRC),
        "-B", str(build_dir),
        f"-DCMAKE_TOOLCHAIN_FILE={_toolchain_for(info)}",
        "-DCMAKE_BUILD_TYPE=Release",
        f"-DJIHAD_SOURCE_DATE_EPOCH={source_date_epoch}",
    ]
    if flight_sources_cmake is not None:
        configure_cmd.append(
            "-DJIHAD_FLIGHT_PACKAGE_SOURCES_FILE="
            + str(build_dir / "sources.cmake")
        )
    # J-PIPELINE.E2E.24.1 — sliced-binary include flags. Each entry is a
    # ``JIHAD_INCLUDE_<ALGO>=0`` token for a dormant estimator/controller/
    # guidance law; CMake receives them as one semicolon-separated list value
    # and applies them via add_compile_definitions (see firmware CMakeLists).
    # Empty/None ⇒ all-ON ⇒ bit-exact fat binary.
    if include_defs:
        configure_cmd.append("-DJIHAD_INCLUDE_DEFS=" + ";".join(include_defs))
    if resolved_hardware_config_source is not None:
        configure_cmd.append(
            "-DJIHAD_HARDWARE_CONFIG_SOURCE="
            + str(resolved_hardware_config_source)
        )
    if authority_public_key_header is not None:
        configure_cmd.append(
            "-DJIHAD_FLIGHT_AUTHORITY_KEYS_HEADER="
            + str(authority_public_key_header)
        )
    # JIHAD_TARGET_MCU is only meaningful on the mcu profile (the
    # arm-none-eabi.cmake parser branches on it). The linux profile's
    # board flags live in JIHAD_BOARD + the bsp.cpp, not in MCU id.
    if info.profile == "mcu" and info.mcu_profile:
        configure_cmd.append(f"-DJIHAD_TARGET_MCU={info.mcu_profile}")
    if _has_board_manifest(target):
        configure_cmd.append(f"-DJIHAD_BOARD={target}")
    t0 = time.perf_counter()
    _run(configure_cmd, stage="configure", env=build_env)
    configure_seconds = time.perf_counter() - t0

    # ── Build ────────────────────────────────────────────────────────────
    # ``--parallel 1`` gives reproducibility a fighting chance on
    # systems where job scheduling perturbs link ordering. The .bin
    # is tiny (≈100B) so there's no wall-clock cost.
    build_cmd = ["cmake", "--build", str(build_dir), "--parallel", "1"]
    t0 = time.perf_counter()
    _run(build_cmd, stage="build", env=build_env)
    build_seconds = time.perf_counter() - t0

    # ── Locate artefacts ─────────────────────────────────────────────────
    elf = build_dir / "jihad_firmware.elf"
    bin_ = build_dir / "jihad_firmware.bin"
    if not elf.exists():
        raise FirmwareBuildError(
            stage="post-build",
            returncode=0,
            stdout="",
            stderr=f"expected .elf at {elf} but it is missing",
        )
    if not bin_.exists():
        raise FirmwareBuildError(
            stage="post-build",
            returncode=0,
            stdout="",
            stderr=f"expected .bin at {bin_} but it is missing — "
                   "objcopy step did not run?",
        )

    bin_bytes = bin_.read_bytes()
    result = {
        "ok": True,
        "target": target,
        "profile": info.profile,
        "mcu_profile": info.mcu_profile,
        "elf": str(elf),
        "bin": str(bin_),
        "bin_size_bytes": len(bin_bytes),
        "bin_sha256": "sha256:" + hashlib.sha256(bin_bytes).hexdigest(),
        "toolchain_version": toolchain_version(info),
        "source_date_epoch": source_date_epoch,
        "configure_seconds": round(configure_seconds, 3),
        "build_seconds": round(build_seconds, 3),
        "package_sliced": flight_sources_cmake is not None,
        "artifact_role": (
            "flight_firmware" if flight_sources_cmake is not None
            else "hardware_preflight"
        ),
        # J-PIPELINE.E2E.24.1 — sliced-binary include flags applied to this
        # build (empty ⇒ all-ON fat binary). Recorded for cert traceability.
        "include_defs": sorted(include_defs) if include_defs else [],
        "hardware_config_source_sha256": (
            hashlib.sha256(resolved_hardware_config_source.read_bytes()).hexdigest()
            if resolved_hardware_config_source is not None
            else None
        ),
        "flight_authority_key_sha256": (
            {
                authority: hashlib.sha256(key).hexdigest()
                for authority, key in decoded_authorities.items()
            }
            if authority_public_keys_b64 is not None else None
        ),
    }

    # J-PIPELINE.E2E.24.1 — DCE self-check (Rule #13 fail-loud). When this is a
    # real slice, assert via `nm` that every -DJIHAD_INCLUDE_<ALGO>=0 algorithm
    # left NO symbol in the ELF — i.e. the #if guards let the linker dead-code-
    # eliminate the TU. A leak means a guard was bypassed (e.g. a new
    # unconditional dispatch row): the binary still works but the slice silently
    # failed to shrink, regrowing cert scope. Skipped if `nm` is unavailable.
    if include_defs:
        nm_bin = _compiler_for(info).rsplit("-", 1)[0] + "-nm" \
            if _compiler_for(info).endswith("-gcc") else "nm"
        if shutil.which(nm_bin) is not None:
            from tools.check_binary_slim import check_slim
            slim = check_slim(elf, list(include_defs), nm_bin=nm_bin)
            result["slim_check"] = {
                "passed": slim.passed,
                "leaked": [{"macro": m, "symbols": s} for m, s in slim.leaked],
                "unknown_macros": slim.unknown_macros,
            }
            if not slim.passed:
                detail = "; ".join(
                    f"{m}: {', '.join(s)}" for m, s in slim.leaked
                ) or f"unknown slice macros: {slim.unknown_macros}"
                raise FirmwareBuildError(
                    stage="slim-check",
                    returncode=0,
                    stdout="",
                    stderr=(
                        "sliced-out algorithm symbol(s) still present in the "
                        f"ELF — DCE regression (J-PIPELINE.E2E.24.1): {detail}"
                    ),
                )
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Cross-compile JIHAD firmware (Phase 15 J-15.2)",
    )
    parser.add_argument(
        "--target",
        choices=sorted(_TARGETS),
        help="MCU target id (required unless --check-toolchain)",
    )
    parser.add_argument(
        "--output", type=Path, default=None,
        help="build directory (defaults to <repo>/build/firmware/<target>)",
    )
    parser.add_argument(
        "--check-toolchain", action="store_true",
        help=(
            "exit 0 if the appropriate cross compiler is on PATH, "
            "2 otherwise. Probes arm-none-eabi-gcc by default; "
            "consults --target when set (e.g. --target linux-aarch64 "
            "probes aarch64-linux-gnu-gcc, per J-R8.0.1)."
        ),
    )
    parser.add_argument(
        "--flight-sources-cmake", type=Path, default=None,
        help=(
            "path to a generated sources.cmake "
            "(JIHAD_FLIGHT_PACKAGE_SOURCES). When set, builds the "
            "package-selected subset instead of the full "
            "jihad_core_flight library."
        ),
    )
    parser.add_argument(
        "--source-date-epoch",
        type=int,
        default=DEFAULT_SOURCE_DATE_EPOCH,
        help=(
            "non-negative Unix epoch supplied as SOURCE_DATE_EPOCH to both "
            "configure and build (default: 0)"
        ),
    )
    for authority in ("gnc",):
        parser.add_argument(
            f"--{authority}-authority-public-key-b64",
            default=None,
            help=(
                f"base64 32-byte active {authority} Ed25519 trust root; "
                "required with --flight-sources-cmake"
            ),
        )
    parser.add_argument(
        "--include-def", action="append", default=[], metavar="MACRO=0",
        dest="include_defs",
        help=(
            "J-PIPELINE.E2E.24.1 sliced-binary include flag, e.g. "
            "JIHAD_INCLUDE_UKF15=0. Repeatable. Applied via "
            "add_compile_definitions so the #if guards drop the algorithm."
        ),
    )
    args = parser.parse_args(argv)

    if args.check_toolchain:
        # When --target is set we probe that target's compiler;
        # otherwise we fall back to the historical arm-none-eabi
        # probe so callers without a target keep working.
        info = _TARGETS[args.target] if args.target else None
        ok = toolchain_available(info)
        print(json.dumps({
            "available": ok,
            "target": args.target,
            "profile": info.profile if info is not None else "mcu",
            "compiler": _compiler_for(info) if info is not None else "arm-none-eabi-gcc",
            "version": toolchain_version(info) if ok else None,
        }, indent=2))
        return 0 if ok else 2

    if not args.target:
        parser.error("--target is required (unless --check-toolchain)")

    flight_sources_cmake_text = (
        args.flight_sources_cmake.read_text(encoding="utf-8")
        if args.flight_sources_cmake is not None else None
    )
    try:
        authority_keys = {
            authority: getattr(args, f"{authority}_authority_public_key_b64")
            for authority in ("gnc",)
            if getattr(args, f"{authority}_authority_public_key_b64") is not None
        }
        result = run_build(
            args.target, args.output,
            flight_sources_cmake=flight_sources_cmake_text,
            include_defs=args.include_defs or None,
            authority_public_keys_b64=authority_keys or None,
            source_date_epoch=args.source_date_epoch,
        )
    except ToolchainMissingError as exc:
        print(json.dumps({"ok": False, "error": "toolchain_missing",
                          "detail": str(exc)}, indent=2), file=sys.stderr)
        return 3
    except FirmwareBuildError as exc:
        print(json.dumps({
            "ok": False, "error": exc.stage,
            "returncode": exc.returncode,
            "stderr_tail": "\n".join(exc.stderr.splitlines()[-20:]),
        }, indent=2), file=sys.stderr)
        return 4

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
