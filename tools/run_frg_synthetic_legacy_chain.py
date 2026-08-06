#!/usr/bin/env python3
"""Run the recovered legacy 3 -> 4 -> 5 chain as a synthetic experiment.

This lane is deliberately separate from the historical-oracle lane.  It uses
declared substitute inputs and compatibility fixes in a temporary copy only.
It can produce engineering observations, never a historical parity verdict.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from run_frg_portable_diagnostic import CASE_ALIASES, discover_legacy_root, sha256


HARNESS = Path("tools/legacy_trace_harness/synthetic_chain_main.cpp")
TARGET_SOURCE = Path("data/reference_oracles/raj_v4_bl5t1/raw/target3.dat")
BORROWED_SOURCE = Path(
    "/home/yoga/FULL/sim/hgv/hgv/R2000_Rl/R2000_Rl/"
    "simulator_2 - mex - Copy"
)
SOURCE_HASHES = {
    "TRANS2.CPP": "62fe02c999c8e953817a76f8ed100e8c6edfcbe29cceeafb1c31d5abee99766e",
    "AERO.CPP": "e61b9ec3809b70ea990b3d1436f12cb9ccca3fde1ec2759e169bad0a284dbaa1",
    "SUBM.CPP": "35eded4a3fa3409d9b345b058f5d95eb7579b923c23dcd79207e9d7907b66949",
}
INJECTED_INPUTS = {
    "target3.dat": ("repo_recovered_reference", TARGET_SOURCE),
    "launchp.dat": ("borrowed_sibling_legacy", BORROWED_SOURCE / "launchp.dat"),
    "tr1300.dat": ("borrowed_sibling_renamed", BORROWED_SOURCE / "tr1300.txt"),
    "tr1300w.dat": ("borrowed_sibling_renamed", BORROWED_SOURCE / "tr1300w.txt"),
}
GENERATED_FILES = (
    "tetac.dat",
    "psic.dat",
    "zm.dat",
    "position.dat",
    "guidance.dat",
    "sl1.dat",
    "BurnOutVelocity.dat",
)
SEALED_OUTPUT_CANDIDATES = GENERATED_FILES + (
    "LAUN.DAT",
    "ERROR.DAT",
    "Available_targets.dat",
)
PHASE3_GENERATED_FILES = (
    "tetac.dat",
    "psic.dat",
    "zm.dat",
    "position.dat",
    "sl1.dat",
    "BurnOutVelocity.dat",
)
STALE_GENERATED_FILES = GENERATED_FILES + ("Available_targets.dat",)
COMPILE_FLAGS = (
    "-std=c++17",
    "-O0",
    "-g",
    "-fno-fast-math",
    "-ffp-contract=off",
    "-fsanitize=address,undefined",
    "-fno-omit-frame-pointer",
)
SANITIZER_MARKERS = (
    "ERROR: AddressSanitizer",
    "runtime error:",
    "SUMMARY: AddressSanitizer",
    "SUMMARY: UndefinedBehaviorSanitizer",
)
PHASE_RESULT = re.compile(
    r"LEGACY_PHASE_RESULT choice=(?P<choice>\d+) launch=(?P<launch>\d+) "
    r"target=(?P<target>\d+) tuning=(?P<tuning>\d+) "
    r"time_s=(?P<time>[-+\deE.]+) range_m=(?P<range>[-+\deE.]+) "
    r"target_azimuth_deg=(?P<target_azimuth>[-+\deE.]+) "
    r"launch_elevation_deg=(?P<launch_elevation>[-+\deE.]+) "
    r"aiming_deg=(?P<aiming>[-+\deE.]+) teta0_deg=(?P<teta0>[-+\deE.]+) "
    r"rmf=\((?P<rmf_x>[-+\deE.]+),(?P<rmf_y>[-+\deE.]+),(?P<rmf_z>[-+\deE.]+)\) "
    r"rtf=\((?P<rtf_x>[-+\deE.]+),(?P<rtf_y>[-+\deE.]+),(?P<rtf_z>[-+\deE.]+)\)"
)
ITERATION_RESULT = re.compile(
    r"(?:iteration|iter)\s*=\s*(?P<iteration>\d+).*?xerr\s*=\s*(?P<xerr>[-+\deE.]+)"
    r".*?zerr\s*=\s*(?P<zerr>[-+\deE.]+)",
    re.IGNORECASE,
)
RUNTIME_IO_OPEN = re.compile(
    r"^FRG_SYNTHETIC_IO_OPEN path=(?P<path>.+) mode=(?P<mode>[^ ]+)$"
)
RUNTIME_IO_FAIL = re.compile(
    r"^FRG_SYNTHETIC_IO_FAIL path=(?P<path>.+) mode=(?P<mode>[^ ]+)$"
)


class SyntheticChainError(ValueError):
    """A declared precondition or experimental safety condition failed."""


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


def _replace_exact(text: str, old: str, new: str, expected: int, label: str) -> str:
    actual = text.count(old)
    if actual != expected:
        raise SyntheticChainError(f"{label}: expected {expected} matches, found {actual}")
    return text.replace(old, new)


def patch_trans2(text: str) -> tuple[str, dict[str, Any]]:
    text = _replace_exact(
        text,
        "  int i=0,j=0,flg2=1;",
        "  int i=0,j=0,flg2=1;\n  char table_label[32] = {};",
        1,
        "TRANS2 label buffer",
    )
    replacements = 0
    for stream in ("jdvl1", "jdvl2"):
        old = f'fscanf({stream},"%s",s);'
        new = f'fscanf({stream},"%31s",table_label);'
        count = text.count(old)
        if count != 5:
            raise SyntheticChainError(f"TRANS2 {stream}: expected 5 unsafe label reads, found {count}")
        text = text.replace(old, new)
        replacements += count
    return text, {
        "patch_id": "trans2_table_label_memory_safety",
        "unsafe_reads_replaced": replacements,
    }


def _patch_aero_reader(text: str, function_name: str, next_function: str) -> str:
    start = text.find(f"int {function_name}(")
    end = text.find(f"int {next_function}", start + 1)
    if start < 0 or end < 0:
        raise SyntheticChainError(f"cannot isolate {function_name}")
    body = text[start:end]
    body = _replace_exact(
        body,
        "   char s[30];",
        "   char s[30];\n   constexpr int storage_nz = 7;",
        1,
        f"{function_name} storage bound",
    )
    body = _replace_exact(
        body,
        "      az[k] = temp1;",
        "      if (k < storage_nz) az[k] = temp1;",
        1,
        f"{function_name} axis loop",
    )
    body = _replace_exact(
        body,
        "   az[nk - 1] = temp1;",
        "   if (nk - 1 < storage_nz) az[nk - 1] = temp1;",
        1,
        f"{function_name} axis tail",
    )
    body = _replace_exact(
        body,
        "            f_xyz[i][j][k] = temp1;",
        "            if (k < storage_nz) f_xyz[i][j][k] = temp1;",
        1,
        f"{function_name} data loop",
    )
    body = _replace_exact(
        body,
        "         f_xyz[i][nj - 1][k] = temp1;",
        "         if (k < storage_nz) f_xyz[i][nj - 1][k] = temp1;",
        1,
        f"{function_name} data tail",
    )
    body = _replace_exact(
        body,
        "   *nz = nk;",
        "   *nz = nk < storage_nz ? nk : storage_nz;",
        1,
        f"{function_name} reported bound",
    )
    return text[:start] + body + text[end:]


def patch_aero(text: str) -> tuple[str, dict[str, Any]]:
    text = _patch_aero_reader(text, "ReadFile3Dcw", "ReadFile3Dcwf")
    text = _patch_aero_reader(text, "ReadFile3Dcwf", "ReadFile3D_7x12x5")
    return text, {
        "patch_id": "aero_reynolds_dimension_memory_safety",
        "file_layers_consumed": 9,
        "stored_layers": 7,
        "readers_patched": 2,
    }


def patch_subm(text: str) -> tuple[str, dict[str, Any]]:
    old = 'sprintf(filepath,"%s\\\\%s",folderpath,filename);'
    new = 'sprintf(filepath,"%s/%s",folderpath,filename);'
    text = _replace_exact(text, old, new, 3, "SUBM portable path separator")
    return text, {"patch_id": "subm_portable_workdir_separator", "paths_patched": 3}


PATCHERS = {
    "TRANS2.CPP": patch_trans2,
    "AERO.CPP": patch_aero,
    "SUBM.CPP": patch_subm,
}


def apply_compatibility_patches(legacy_copy: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for name, expected_hash in SOURCE_HASHES.items():
        path = legacy_copy / name
        actual_hash = sha256(path)
        if actual_hash != expected_hash:
            raise SyntheticChainError(
                f"{name} source drift: expected {expected_hash}, found {actual_hash}"
            )
        original = path.read_text(encoding="utf-8", errors="strict")
        patched, details = PATCHERS[name](original)
        path.write_text(patched, encoding="utf-8")
        records.append(
            {
                "source": name,
                "original_sha256": actual_hash,
                "patched_sha256": sha256(path),
                **details,
            }
        )
    return records


def parse_numeric_table(path: Path, minimum_rows: int) -> dict[str, Any]:
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        fields = line.split()
        if not fields:
            continue
        if len(fields) != 3:
            raise SyntheticChainError(f"{path}: row {line_number} does not contain three values")
        try:
            row = tuple(float(field) for field in fields)
        except ValueError as exc:
            raise SyntheticChainError(f"{path}: row {line_number} is not numeric") from exc
        if not all(math.isfinite(value) for value in row):
            raise SyntheticChainError(f"{path}: row {line_number} contains a non-finite value")
        rows.append(row)
    if len(rows) < minimum_rows:
        raise SyntheticChainError(f"{path}: requires {minimum_rows} rows, found {len(rows)}")
    return {"row_count": len(rows), "minimum_rows": minimum_rows}


def create_case_aliases(legacy_copy: Path) -> None:
    for alias, target in CASE_ALIASES.items():
        alias_path = legacy_copy / alias
        target_path = legacy_copy / target
        if not target_path.is_file():
            if alias.casefold() in {name.casefold() for name in STALE_GENERATED_FILES}:
                # A fresh authoring run must create this output itself.  A
                # compatibility symlink to a quarantined historical answer
                # would reintroduce the circular input we just removed.
                continue
            raise SyntheticChainError(f"case alias target is missing: {target}")
        if alias_path.exists() or alias_path.is_symlink():
            continue
        alias_path.symlink_to(target)


def quarantine_generated_answers(legacy_copy: Path, quarantine_root: Path) -> list[dict[str, Any]]:
    """Remove prior answers from a copied legacy tree without deleting evidence.

    Windows treated the historical filenames case-insensitively, so matching
    only the lowercase spellings would leave stale uppercase answers in the
    Linux compatibility copy.  Every exact basename match is moved out of the
    runnable tree before aliases are created.
    """

    forbidden = {name.casefold() for name in STALE_GENERATED_FILES}
    candidates = sorted(
        (
            path
            for path in legacy_copy.rglob("*")
            if (path.is_file() or path.is_symlink()) and path.name.casefold() in forbidden
        ),
        key=lambda path: str(path.relative_to(legacy_copy)),
    )
    records: list[dict[str, Any]] = []
    for source in candidates:
        relative = source.relative_to(legacy_copy)
        destination = quarantine_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            raise SyntheticChainError(f"quarantine collision: {relative}")
        source_hash = sha256(source) if source.is_file() else None
        shutil.move(str(source), str(destination))
        records.append(
            {
                "path": str(relative),
                "sha256": source_hash,
                "quarantined_to": str(destination.relative_to(quarantine_root)),
            }
        )
    remaining = sorted(
        str(path.relative_to(legacy_copy))
        for path in legacy_copy.rglob("*")
        if (path.is_file() or path.is_symlink()) and path.name.casefold() in forbidden
    )
    if remaining:
        raise SyntheticChainError(f"stale generated answers remain in runnable clone: {remaining}")
    return records


def inject_inputs(root: Path, legacy_copy: Path) -> dict[str, Any]:
    records: dict[str, Any] = {}
    for destination, (role, declared_source) in INJECTED_INPUTS.items():
        source = root / declared_source if not declared_source.is_absolute() else declared_source
        if not source.is_file():
            raise SyntheticChainError(f"declared substitute input is missing: {source}")
        destination_path = legacy_copy / destination
        shutil.copy2(source, destination_path)
        records[destination] = {
            "role": role,
            "source": str(declared_source),
            "sha256": sha256(source),
            "size_bytes": source.stat().st_size,
        }
    records["launchp.dat"]["validation"] = parse_numeric_table(legacy_copy / "launchp.dat", 28)
    records["target3.dat"]["validation"] = parse_numeric_table(legacy_copy / "target3.dat", 194)
    return records


def parse_phase_result(stdout: str) -> dict[str, Any]:
    matches = list(PHASE_RESULT.finditer(stdout))
    if len(matches) != 1:
        raise SyntheticChainError(f"expected one phase result, found {len(matches)}")
    values = matches[0].groupdict()
    integer_fields = {"choice", "launch", "target", "tuning"}
    result: dict[str, Any] = {}
    for name, value in values.items():
        result[name] = int(value) if name in integer_fields else float(value)
    if not all(
        math.isfinite(value)
        for name, value in result.items()
        if name not in integer_fields
    ):
        raise SyntheticChainError("phase result contains a non-finite value")
    delta_x_m = result["rmf_x"] - result["rtf_x"]
    delta_y_m = result["rmf_y"] - result["rtf_y"]
    delta_z_m = result["rmf_z"] - result["rtf_z"]
    result["terminal_error_m"] = math.sqrt(
        delta_x_m * delta_x_m + delta_y_m * delta_y_m + delta_z_m * delta_z_m
    )
    return result


def parse_last_iteration(stdout: str) -> dict[str, Any] | None:
    matches = list(ITERATION_RESULT.finditer(stdout))
    if not matches:
        return None
    values = matches[-1].groupdict()
    x_error = float(values["xerr"])
    z_error = float(values["zerr"])
    return {
        "iteration": int(values["iteration"]),
        "x_error_m": x_error,
        "z_error_m": z_error,
        "within_100_m_horizontal_criterion": abs(x_error) < 100.0,
    }


def parse_runtime_io(stderr: str) -> dict[str, list[dict[str, str]]]:
    """Parse the harness-owned, successful C stdio open ledger.

    The harness rejects absolute paths and parent traversal before calling the
    legacy source, so every recorded path is package-local and reproducible.
    """

    opened: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
    for line in stderr.splitlines():
        open_match = RUNTIME_IO_OPEN.fullmatch(line)
        fail_match = RUNTIME_IO_FAIL.fullmatch(line)
        if open_match is not None:
            opened.append(open_match.groupdict())
        elif fail_match is not None:
            failed.append(fail_match.groupdict())
    return {"opened": opened, "failed": failed}


def _dependency_paths(depfile: Path, *, base_dir: Path) -> list[Path]:
    try:
        text = depfile.read_text(encoding="utf-8").replace("\\\n", " ")
        _, payload = text.split(":", 1)
        dependencies = [
            (
                Path(value)
                if Path(value).is_absolute()
                else base_dir / Path(value)
            )
            for value in shlex.split(payload)
        ]
    except (OSError, UnicodeError, ValueError) as exc:
        raise SyntheticChainError(
            f"cannot parse synthetic-chain compiler depfile: {type(exc).__name__}: {exc}"
        ) from exc
    if not dependencies:
        raise SyntheticChainError("synthetic-chain compiler depfile is empty")
    return dependencies


def _runtime_path(work: Path, raw_path: str) -> Path:
    candidate = Path(raw_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise SyntheticChainError(
            f"runtime I/O escaped the synthetic work directory: {raw_path}"
        )
    resolved = (work / candidate).resolve()
    if not resolved.is_relative_to(work.resolve()):
        raise SyntheticChainError(
            f"runtime I/O resolved outside the synthetic work directory: {raw_path}"
        )
    return resolved


def _snapshot_phase_outputs(
    *,
    work: Path,
    destination: Path,
    runtime_io: dict[str, list[dict[str, str]]],
) -> list[str]:
    relative_paths = {
        entry["path"]
        for entry in runtime_io["opened"]
        if entry["mode"].startswith(("w", "a")) or "+" in entry["mode"]
    }
    relative_paths.update(
        name for name in SEALED_OUTPUT_CANDIDATES if (work / name).is_file()
    )
    copied: list[str] = []
    for raw_path in sorted(relative_paths):
        source = _runtime_path(work, raw_path)
        if not source.is_file():
            continue
        relative = Path(raw_path)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=True)
        copied.append(relative.as_posix())
    return copied


def _copy_sealed_file(
    *,
    source: Path,
    destination: Path,
    package_root: Path,
    role: str,
    entries: list[dict[str, Any]],
) -> None:
    if not source.is_file():
        raise SyntheticChainError(f"sealed {role} is missing: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination, follow_symlinks=True)
    entries.append(
        {
            "path": destination.relative_to(package_root).as_posix(),
            "role": role,
            "sha256": sha256(destination),
            "size_bytes": destination.stat().st_size,
        }
    )


def seal_reproducible_package(
    *,
    root: Path,
    work: Path,
    initial_work: Path,
    binary: Path,
    depfile: Path,
    phase_snapshots: dict[str, Path],
    report: dict[str, Any],
    package_dir: Path,
) -> dict[str, Any]:
    """Persist the exact new-run binary, sources, inputs, and phase outputs."""

    if package_dir.exists():
        raise SyntheticChainError(
            f"sealed package destination already exists: {package_dir}"
        )
    package_dir.mkdir(parents=True)
    entries: list[dict[str, Any]] = []
    _copy_sealed_file(
        source=binary,
        destination=package_dir / "binary/synthetic_chain",
        package_root=package_dir,
        role="executed_binary",
        entries=entries,
    )

    work_root = work.resolve()
    repo_root = root.resolve()
    source_locations: list[dict[str, Any]] = []
    for dependency in _dependency_paths(depfile, base_dir=work):
        resolved = dependency.resolve()
        if resolved.is_relative_to(work_root):
            relative = resolved.relative_to(work_root)
            destination = package_dir / "sources/legacy" / relative
            location = f"legacy:{relative.as_posix()}"
        elif resolved.is_relative_to(repo_root):
            relative = resolved.relative_to(repo_root)
            destination = package_dir / "sources/repo" / relative
            location = f"repo:{relative.as_posix()}"
        else:
            raise SyntheticChainError(
                f"compiler dependency escaped declared roots: {resolved}"
            )
        _copy_sealed_file(
            source=resolved,
            destination=destination,
            package_root=package_dir,
            role="compile_dependency",
            entries=entries,
        )
        source_locations.append(
            {
                "location": location,
                "package_path": destination.relative_to(package_dir).as_posix(),
            }
        )

    read_paths = {
        entry["path"]
        for phase in report["phases"]
        for entry in phase["runtime_io"]["opened"]
        if entry["mode"].startswith("r") or "+" in entry["mode"]
    }
    initial_inputs: list[dict[str, Any]] = []
    generated_before_read: list[str] = []
    for raw_path in sorted(read_paths):
        source = _runtime_path(initial_work, raw_path)
        if not source.is_file():
            generated_before_read.append(raw_path)
            continue
        destination = package_dir / "inputs" / Path(raw_path)
        _copy_sealed_file(
            source=source,
            destination=destination,
            package_root=package_dir,
            role="initial_runtime_input",
            entries=entries,
        )
        initial_inputs.append(
            {
                "runtime_path": raw_path,
                "package_path": destination.relative_to(package_dir).as_posix(),
            }
        )

    phase_outputs: dict[str, list[str]] = {}
    for phase_name, snapshot in sorted(phase_snapshots.items()):
        copied: list[str] = []
        for source in sorted(path for path in snapshot.rglob("*") if path.is_file()):
            relative = source.relative_to(snapshot)
            destination = package_dir / "outputs" / phase_name / relative
            _copy_sealed_file(
                source=source,
                destination=destination,
                package_root=package_dir,
                role=f"{phase_name}_output",
                entries=entries,
            )
            copied.append(relative.as_posix())
        phase_outputs[phase_name] = copied

    entries.sort(key=lambda entry: entry["path"])
    root_sha256 = hashlib.sha256(
        json.dumps(
            entries,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    package = {
        "schema_version": 1,
        "claim": (
            "reproducible new run of the recovered Raj source; not the unknown "
            "historical producer of archived BL5T1"
        ),
        "root_sha256": root_sha256,
        "file_count": len(entries),
        "files": entries,
        "source_locations": source_locations,
        "initial_runtime_inputs": initial_inputs,
        "generated_before_read": generated_before_read,
        "phase_outputs": phase_outputs,
    }
    report["sealed_package"] = package
    manifest = package_dir / "manifest.json"
    manifest.write_text(
        json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return package


def run_phase(
    binary: Path,
    work: Path,
    choice: int,
    launch: int,
    target: int,
    tuning: int,
    timeout_s: int,
    tuning_gains: tuple[float, float, float] | None = None,
    aiming_offset_deg: float | None = None,
    launch_elevation_offset_deg: float | None = None,
    aimpoint_bias_m: tuple[float, float, float] | None = None,
    state_trace_path: str | None = None,
    actuator_trace_path: str | None = None,
) -> dict[str, Any]:
    command = [str(binary), str(choice), str(launch), str(target), str(tuning)]
    if tuning:
        selected_gains = tuning_gains if tuning_gains is not None else (1.0, 1.0, 1.0)
        command.extend(format(value, ".17g") for value in selected_gains)
        if aiming_offset_deg is not None:
            command.append(format(aiming_offset_deg, ".17g"))
            if launch_elevation_offset_deg is not None:
                command.append(format(launch_elevation_offset_deg, ".17g"))
                if aimpoint_bias_m is not None:
                    command.extend(format(value, ".17g") for value in aimpoint_bias_m)
    execution_env = {
        **__import__("os").environ,
        "ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1",
    }
    if state_trace_path is not None:
        execution_env["FRG_LEGACY_STATE_TRACE"] = state_trace_path
    if actuator_trace_path is not None:
        execution_env["FRG_LEGACY_ACTUATOR_TRACE"] = actuator_trace_path
    completed = subprocess.run(
        command,
        cwd=work,
        text=True,
        capture_output=True,
        timeout=timeout_s,
        check=False,
        env=execution_env,
    )
    sanitizer_hits = [marker for marker in SANITIZER_MARKERS if marker in completed.stderr]
    record: dict[str, Any] = {
        "choice": choice,
        "tuning_requested": bool(tuning),
        "returncode": completed.returncode,
        "stdout_sha256": _hash_text(completed.stdout),
        "stderr_sha256": _hash_text(completed.stderr),
        "sanitizer_findings": sanitizer_hits,
        "result": None,
        "runtime_io": parse_runtime_io(completed.stderr),
    }
    if completed.returncode != 0 or sanitizer_hits:
        stderr_tail = completed.stderr.splitlines()[-12:]
        record["stderr_tail"] = stderr_tail
        raise SyntheticChainError(f"phase {choice} tuning={tuning} failed: {record}")
    record["result"] = parse_phase_result(completed.stdout)
    if choice == 3:
        record["trajectory_iteration"] = parse_last_iteration(completed.stdout)
    return record


def artifact_manifest(
    work: Path, required_files: tuple[str, ...] = GENERATED_FILES
) -> dict[str, Any]:
    manifest: dict[str, Any] = {}
    for name in required_files:
        path = work / name
        if not path.is_file() or path.stat().st_size == 0:
            raise SyntheticChainError(f"generated artifact is missing or empty: {name}")
        manifest[name] = {"sha256": sha256(path), "size_bytes": path.stat().st_size}
    return manifest


def tuning_effect(nominal: dict[str, Any], requested: dict[str, Any]) -> dict[str, Any]:
    ignored = {"tuning"}
    comparable = sorted(set(nominal) - ignored)
    changed = [name for name in comparable if nominal[name] != requested[name]]
    return {
        "input_effective": bool(changed),
        "changed_result_fields": changed,
        "assessment": "effective" if changed else "blocked_disconnected_tuning_channel",
        "evidence": (
            "the current mex source reads the tuning flag but exposes no active gain consumer"
            if not changed
            else "the tuning request changed at least one reported physical result"
        ),
    }


def execute(
    root: Path,
    launch: int,
    target: int,
    timeout_s: int,
    *,
    package_dir: Path | None = None,
) -> dict[str, Any]:
    if launch < 0 or launch >= 28 or target < 0 or target >= 194:
        raise SyntheticChainError("launch must be 0..27 and target must be 0..193")
    legacy = discover_legacy_root(root)
    compiler = shutil.which("g++")
    if compiler is None:
        raise SyntheticChainError("g++ is unavailable")
    report: dict[str, Any] = {
        "schema_version": 1,
        "experiment_id": "J-FRG-SYNTHETIC-LEGACY-CHAIN-3-4-5",
        "lane": "synthetic_experiment",
        "claim_class": "engineering_observation_only",
        "oracle_eligible": False,
        "parity_eligible": False,
        "historical_equivalence_claimed": False,
        "sequence": [3, 4, 5],
        "invocation": {"launch_index": launch, "target_index": target},
        "source": {
            "legacy_directory_name": legacy.name,
            "legacy_header_sha256": sha256(legacy / "mex_sim.h"),
            "harness_sha256": sha256(root / HARNESS),
            "runner_sha256": sha256(Path(__file__)),
        },
        "compiler": {
            "path": compiler,
            "flags": list(COMPILE_FLAGS),
            "source_date_epoch": "0",
        },
        "substitute_inputs": {},
        "temporary_compatibility_patches": [],
        "phases": [],
        "generated_artifacts": {},
        "control_tuning": {},
        "status": "started",
    }
    with tempfile.TemporaryDirectory(prefix="frg_synthetic_chain_") as temp_name:
        temp_root = Path(temp_name)
        work = temp_root / "legacy"
        shutil.copytree(legacy, work, symlinks=False)
        report["quarantined_stale_answers"] = quarantine_generated_answers(
            work, temp_root / "quarantine"
        )
        create_case_aliases(work)
        report["substitute_inputs"] = inject_inputs(root, work)
        report["temporary_compatibility_patches"] = apply_compatibility_patches(work)
        initial_work = temp_root / "initial_work"
        shutil.copytree(work, initial_work, symlinks=True)
        harness_copy = work / "_sealed_harness/synthetic_chain_main.cpp"
        harness_copy.parent.mkdir(parents=True)
        shutil.copy2(root / HARNESS, harness_copy)
        shutil.copytree(
            root / "tools/legacy_trace_harness/include",
            work / "_sealed_harness/include",
        )
        binary = temp_root / "synthetic_chain"
        depfile = temp_root / "synthetic_chain.d"
        reproducible_flags = [
            f"-ffile-prefix-map={temp_root}=/frg-sealed-build",
            f"-fdebug-prefix-map={temp_root}=/frg-sealed-build",
            f"-fmacro-prefix-map={temp_root}=/frg-sealed-build",
            f"-ffile-prefix-map={root}=/repo",
            f"-fdebug-prefix-map={root}=/repo",
            f"-fmacro-prefix-map={root}=/repo",
        ]
        report["compiler"]["reproducible_path_flags"] = [
            "-ffile-prefix-map=<TEMP>=/frg-sealed-build",
            "-fdebug-prefix-map=<TEMP>=/frg-sealed-build",
            "-fmacro-prefix-map=<TEMP>=/frg-sealed-build",
            "-ffile-prefix-map=<REPO>=/repo",
            "-fdebug-prefix-map=<REPO>=/repo",
            "-fmacro-prefix-map=<REPO>=/repo",
        ]
        build_env = {
            **os.environ,
            "CCACHE_DISABLE": "1",
            "LC_ALL": "C",
            "SOURCE_DATE_EPOCH": "0",
            "TZ": "UTC",
        }
        build = subprocess.run(
            [
                compiler,
                *COMPILE_FLAGS,
                *reproducible_flags,
                "-MMD",
                "-MF",
                str(depfile),
                "-MT",
                "synthetic_chain",
                "-I",
                ".",
                "-I",
                "_sealed_harness/include",
                "_sealed_harness/synthetic_chain_main.cpp",
                "-o",
                str(binary),
            ],
            cwd=work,
            text=True,
            capture_output=True,
            timeout=180,
            check=False,
            env=build_env,
        )
        report["build"] = {
            "returncode": build.returncode,
            "stdout_sha256": _hash_text(build.stdout),
            "stderr_sha256": _hash_text(build.stderr),
            "binary_sha256": sha256(binary) if binary.is_file() else None,
        }
        if build.returncode != 0:
            raise SyntheticChainError(f"sanitized build failed: {build.stderr[-4000:]}")

        phase_snapshots: dict[str, Path] = {}
        for choice in (3, 4, 5):
            phase = run_phase(binary, work, choice, launch, target, 0, timeout_s)
            report["phases"].append(phase)
            phase_name = f"choice{choice}"
            snapshot = temp_root / "phase_snapshots" / phase_name
            copied = _snapshot_phase_outputs(
                work=work,
                destination=snapshot,
                runtime_io=phase["runtime_io"],
            )
            phase["sealed_output_paths"] = copied
            phase_snapshots[phase_name] = snapshot
            if choice == 3:
                report["generated_artifacts_after_choice3"] = artifact_manifest(
                    work, PHASE3_GENERATED_FILES
                )
            elif choice == 4:
                report["generated_artifacts"] = artifact_manifest(work)

        tuned = run_phase(binary, work, 5, launch, target, 1, timeout_s)
        report["phases"].append(tuned)
        nominal_result = report["phases"][2]["result"]
        tuned_result = tuned["result"]
        report["control_tuning"] = tuning_effect(nominal_result, tuned_result)
        report["generated_artifacts"] = artifact_manifest(work)
        report["status"] = (
            "chain_complete"
            if report["control_tuning"]["input_effective"]
            else "chain_complete_tuning_disconnected"
        )
        if package_dir is not None:
            seal_reproducible_package(
                root=root,
                work=work,
                initial_work=initial_work,
                binary=binary,
                depfile=depfile,
                phase_snapshots=phase_snapshots,
                report=report,
                package_dir=package_dir,
            )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--launch", type=int, default=5)
    parser.add_argument("--target", type=int, default=1)
    parser.add_argument("--timeout-seconds", type=int, default=420)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--package-dir",
        type=Path,
        help=(
            "new destination for a sealed reproducible binary/source/input/"
            "output package; existing paths are rejected"
        ),
    )
    args = parser.parse_args(argv)
    if args.timeout_seconds < 1:
        parser.error("timeout must be positive")
    try:
        report = execute(
            args.root.resolve(),
            args.launch,
            args.target,
            args.timeout_seconds,
            package_dir=(
                args.package_dir.resolve()
                if args.package_dir is not None
                else None
            ),
        )
    except (OSError, SyntheticChainError, subprocess.SubprocessError) as exc:
        print(f"FRG synthetic legacy chain: FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if report["status"] in {"chain_complete", "chain_complete_tuning_disconnected"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
