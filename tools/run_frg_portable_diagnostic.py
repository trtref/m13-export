#!/usr/bin/env python3
"""Build and run the legacy portable harness as diagnostic-only evidence.

The lane is intentionally unable to emit an oracle/parity verdict.  It builds
in a temporary copy and stops before unsafe legacy reads when required inputs
are absent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from frg_runtime_io_closure import capture_runtime_io_closure, runtime_io_summary


ROOT = Path(__file__).resolve().parents[1]
DECISION = Path("docs/system/FRG_G0_RECOVERY_DECISION.yaml")
HARNESS = Path("tools/legacy_trace_harness/legacy_trace_main.cpp")
ENTRYPOINT = Path("tools/run_frg_portable_diagnostic.py")
RUNTIME_IO_SCANNER = Path("tools/frg_runtime_io_closure.py")
DYNAMIC_IO_PROVENANCE = Path(
    "docs/system/FRG_PORTABLE_DIAGNOSTIC_DYNAMIC_IO_PROVENANCE.yaml"
)
SHIM_DIR = Path("tools/legacy_trace_harness/include")
LEGACY_SUFFIX = "simulator_rajeh_v4"
REQUIRED_RUNTIME_INPUTS = ("target3.dat", "launchp.dat")

# Windows resolved these spellings case-insensitively.  Linux aliases are
# declared rather than inferred so any new portability dependency fails loud.
CASE_ALIASES = {
    "m273n.h": "M273N.H",
    "MAT_DEF.H": "MAT_DEF.h",
    "guidance.h": "GUIDANCE.H",
    "ACC_V8.h": "ACC_V8.H",
    "MAT_DEF.CPP": "MAT_DEF.cpp",
    "MAT_MUL.CPP": "MAT_MUL.cpp",
    "MAT_SUM.CPP": "MAT_SUM.cpp",
    "MAT_TRAN.CPP": "MAT_TRAN.cpp",
    "GUIDANCE.CPP": "GUIDANCE.cpp",
    "aplt.CPP": "aplt.cpp",
    "data.CPP": "data.cpp",
    "PMOTOR.dat": "PMOTOR.DAT",
    "CAMOTOR.dat": "CAMOTOR.DAT",
    "k_acc9.dat": "K_ACC9.dat",
    "k_acc8.dat": "K_ACC8.DAT",
    "cep.dat": "CEP.DAT",
    "ercep.dat": "ERCEP.DAT",
    "tetac.dat": "TETAC.DAT",
    "zm.dat": "zm.DAT",
    "position.dat": "POSITION.DAT",
    "sl1.dat": "SL1.DAT",
    "guidance.dat": "GUIDANCE.DAT",
    "char.dat": "CHAR.DAT",
    "laun.dat": "LAUN.DAT",
    "error.dat": "ERROR.DAT",
    "input_tf.dat": "INPUT_TF.DAT",
    "atmo.bin": "ATMO.BIN",
}
COMPILE_FLAGS = (
    "-std=c++17",
    "-O0",
    "-g0",
    "-fno-fast-math",
    "-ffp-contract=off",
)
SOURCE_CLOSURE_ROLES = ("compile_dependency", "case_alias_target")
ALIAS_ROLES = ("compile_case_compatibility", "runtime_data_case_compatibility")


class DiagnosticError(ValueError):
    """Malformed or contradictory diagnostic input."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def discover_legacy_root(root: Path) -> Path:
    matches = sorted(path for path in root.iterdir() if path.is_dir() and path.name.endswith(LEGACY_SUFFIX))
    if len(matches) != 1:
        raise DiagnosticError(f"expected one legacy directory ending {LEGACY_SUFFIX!r}; found {len(matches)}")
    return matches[0]


def load_g0(root: Path) -> dict[str, Any]:
    value = yaml.safe_load((root / DECISION).read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("g0_status") != "BLOCKED_INDEFINITE":
        raise DiagnosticError("G0 decision must exist and remain BLOCKED_INDEFINITE")
    secondary = value.get("secondary_evidence")
    if not isinstance(secondary, dict) or secondary.get("role") != "diagnostic_only":
        raise DiagnosticError("G0 decision must classify portable evidence as diagnostic_only")
    return value


def load_dynamic_io_provenance(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    path = root / DYNAMIC_IO_PROVENANCE
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("manifest_id") != (
        "J-FRG-PORTABLE-DIAGNOSTIC-DYNAMIC-IO-PROVENANCE"
    ):
        raise DiagnosticError("dynamic I/O provenance manifest identity is invalid")
    if value.get("claim_class") != "diagnostic_only":
        raise DiagnosticError("dynamic I/O provenance must remain diagnostic_only")
    scope = value.get("scope")
    closure = value.get("closure")
    if not isinstance(scope, dict) or not isinstance(closure, dict):
        raise DiagnosticError("dynamic I/O provenance scope and closure are required")
    entries = closure.get("entries")
    count = closure.get("dynamic_callsite_count")
    summary_fields = (
        "captured",
        "aggregate_sha256",
        "dynamic_callsite_count",
        "classified_callsite_count",
        "provenance_status_counts",
        "reachability_counts",
        "execution_safe",
    )
    if (
        any(field not in closure for field in summary_fields)
        or closure.get("captured") is not True
        or not isinstance(entries, list)
        or not isinstance(count, int)
        or count != len(entries)
        or closure.get("classified_callsite_count") != count
        or closure.get("execution_safe") is not False
    ):
        raise DiagnosticError("dynamic I/O provenance closure is incomplete or unsafe policy drifted")
    summary = {
        field: closure[field] for field in summary_fields
    }
    summary["runtime_io_aggregate_sha256"] = scope.get("runtime_io_aggregate_sha256")
    summary["source_closure_aggregate_sha256"] = scope.get(
        "source_closure_aggregate_sha256"
    )
    return value, summary


def base_report(root: Path, launch: int, target: int) -> tuple[dict[str, Any], Path]:
    decision = load_g0(root)
    _, dynamic_io_summary = load_dynamic_io_provenance(root)
    legacy = discover_legacy_root(root)
    compiler = shutil.which("g++")
    compiler_version = None
    if compiler is not None:
        version = subprocess.run(
            [compiler, "--version"], text=True, capture_output=True, timeout=10, check=False
        )
        if version.returncode != 0:
            raise DiagnosticError(f"compiler version probe failed with exit {version.returncode}")
        compiler_version = version.stdout.splitlines()[0] if version.stdout else ""
    missing_runtime = [name for name in REQUIRED_RUNTIME_INPUTS if not (legacy / name).is_file()]
    missing_alias_targets = [target_name for target_name in CASE_ALIASES.values() if not (legacy / target_name).is_file()]
    report: dict[str, Any] = {
        "schema_version": 1,
        "diagnostic_id": "J-FRG-PORTABLE-DIAGNOSTIC-INSTRUMENTATION",
        "lane": "portable_diagnostic",
        "claim_class": "diagnostic_only",
        "g0_status": decision["g0_status"],
        "oracle_eligible": False,
        "parity_eligible": False,
        "milestone_a_eligible": False,
        "invocation": {"launch_index": launch, "target_index": target},
        "source": {
            "legacy_directory_name": legacy.name,
            "mex_sim_h_sha256": sha256(legacy / "mex_sim.h"),
            "harness_sha256": sha256(root / HARNESS),
            "tool_sha256": sha256(root / ENTRYPOINT),
            "runtime_io_scanner_sha256": sha256(root / RUNTIME_IO_SCANNER),
            "dynamic_io_provenance_sha256": sha256(root / DYNAMIC_IO_PROVENANCE),
        },
        "compiler": {"path": compiler, "version": compiler_version, "flags": list(COMPILE_FLAGS)},
        "case_aliases": CASE_ALIASES,
        "preflight": {
            "required_runtime_inputs": list(REQUIRED_RUNTIME_INPUTS),
            "missing_runtime_inputs": missing_runtime,
            "missing_alias_targets": missing_alias_targets,
        },
        "build": {"attempted": False, "returncode": None, "binary_sha256": None},
        "source_closure": {
            "captured": False,
            "aggregate_sha256": None,
            "file_count": 0,
            "alias_count": 0,
            "files": [],
            "aliases": [],
        },
        "runtime_io_closure": {
            "captured": False,
            "aggregate_sha256": None,
            "callsite_count": 0,
            "literal_path_count": 0,
            "dynamic_path_count": 0,
            "missing_literal_inputs": [],
            "escaping_literal_paths": [],
            "execution_safe": False,
        },
        "dynamic_io_provenance": dynamic_io_summary,
        "run": {"attempted": False, "returncode": None, "stdout_sha256": None, "stderr_sha256": None},
        "status": "preflight_ready",
        "blockers": [],
    }
    if compiler is None:
        report["blockers"].append("compiler_unavailable")
    if missing_alias_targets:
        report["blockers"].append("case_alias_target_missing")
    if missing_runtime:
        report["blockers"].append("historical_runtime_inputs_missing")
        report["status"] = "run_blocked"
    return report, legacy


def _bounded_hash(value: str, substitutions: tuple[tuple[str, str], ...] = ()) -> str:
    for source, replacement in substitutions:
        value = value.replace(source, replacement)
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


def _source_location(root: Path, legacy: Path, legacy_copy: Path, dependency: Path) -> tuple[str, Path]:
    candidate = dependency if dependency.is_absolute() else legacy_copy / dependency
    resolved = candidate.resolve()
    legacy_copy_resolved = legacy_copy.resolve()
    root_resolved = root.resolve()
    if resolved.is_relative_to(legacy_copy_resolved):
        relative = resolved.relative_to(legacy_copy_resolved)
        source = legacy / relative
        return f"legacy:{relative.as_posix()}", source
    if resolved.is_relative_to(root_resolved):
        relative = resolved.relative_to(root_resolved)
        return f"repo:{relative.as_posix()}", resolved
    raise DiagnosticError(f"compiler dependency escapes declared roots: {resolved}")


def capture_source_closure(root: Path, legacy: Path, legacy_copy: Path, depfile: Path) -> dict[str, Any]:
    try:
        dependency_text = depfile.read_text(encoding="utf-8").replace("\\\n", " ")
        _, dependency_payload = dependency_text.split(":", 1)
        dependencies = [Path(token) for token in shlex.split(dependency_payload)]
    except (OSError, UnicodeError, ValueError) as exc:
        raise DiagnosticError(f"cannot parse compiler depfile: {type(exc).__name__}: {exc}") from exc
    if not dependencies:
        raise DiagnosticError("compiler depfile contains no dependencies")

    files_by_location: dict[str, dict[str, Any]] = {}

    def add_file(location: str, source: Path, role: str) -> None:
        if role not in SOURCE_CLOSURE_ROLES:
            raise DiagnosticError(f"unknown source-closure role: {role}")
        if not source.is_file():
            raise DiagnosticError(f"source-closure input is missing: {location}")
        entry = files_by_location.setdefault(
            location,
            {
                "location": location,
                "sha256": sha256(source),
                "size_bytes": source.stat().st_size,
                "roles": [],
            },
        )
        if role not in entry["roles"]:
            entry["roles"].append(role)

    for dependency in dependencies:
        location, source = _source_location(root, legacy, legacy_copy, dependency)
        add_file(location, source, "compile_dependency")

    aliases: list[dict[str, str]] = []
    for alias_name, target_name in sorted(CASE_ALIASES.items()):
        target_location = f"legacy:{target_name}"
        alias_role = (
            "runtime_data_case_compatibility"
            if Path(alias_name).suffix.lower() in {".bin", ".dat"}
            else "compile_case_compatibility"
        )
        add_file(target_location, legacy / target_name, "case_alias_target")
        aliases.append({"alias": alias_name, "target": target_location, "role": alias_role})

    files = sorted(files_by_location.values(), key=lambda entry: entry["location"])
    for entry in files:
        entry["roles"].sort()
    canonical = {"files": files, "aliases": aliases}
    aggregate = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "captured": True,
        "aggregate_sha256": aggregate,
        "file_count": len(files),
        "alias_count": len(aliases),
        **canonical,
    }


def execute(
    root: Path,
    mode: str,
    launch: int,
    target: int,
    *,
    include_source_closure_entries: bool = False,
    include_runtime_io_entries: bool = False,
) -> dict[str, Any]:
    report, legacy = base_report(root, launch, target)
    if mode == "preflight":
        return report
    if report["compiler"]["path"] is None or report["preflight"]["missing_alias_targets"]:
        report["status"] = "build_blocked"
        return report

    with tempfile.TemporaryDirectory(prefix="frg-portable-diagnostic-") as temp_name:
        temp = Path(temp_name)
        legacy_copy = temp / "legacy"
        shutil.copytree(legacy, legacy_copy)
        for alias_name, target_name in CASE_ALIASES.items():
            alias = legacy_copy / alias_name
            if not alias.exists():
                alias.symlink_to(target_name)
        binary = temp / "legacy_trace"
        depfile = temp / "legacy_trace.d"
        command = [
            report["compiler"]["path"],
            *COMPILE_FLAGS,
            f"-I{root / SHIM_DIR}",
            f"-I{legacy_copy}",
            "-MMD",
            "-MF",
            str(depfile),
            "-MT",
            "legacy_trace",
            str(root / HARNESS),
            "-o",
            str(binary),
        ]
        built = subprocess.run(command, cwd=legacy_copy, text=True, capture_output=True, timeout=60, check=False)
        stable_paths = ((str(temp), "<TEMP>"), (str(root), "<REPO>"))
        report["build"] = {
            "attempted": True,
            "returncode": built.returncode,
            "binary_sha256": sha256(binary) if built.returncode == 0 and binary.is_file() else None,
            "stdout_sha256": _bounded_hash(built.stdout, stable_paths),
            "stderr_sha256": _bounded_hash(built.stderr, stable_paths),
        }
        if built.returncode != 0:
            report["status"] = "build_blocked"
            report["blockers"].append("portable_compile_failed")
            return report
        full_closure = capture_source_closure(root, legacy, legacy_copy, depfile)
        if include_source_closure_entries:
            report["source_closure"] = full_closure
        else:
            report["source_closure"] = {
                field: full_closure[field]
                for field in ("captured", "aggregate_sha256", "file_count", "alias_count")
            }
        runtime_io = capture_runtime_io_closure(root, legacy, full_closure, CASE_ALIASES)
        provenance = report["dynamic_io_provenance"]
        if provenance["runtime_io_aggregate_sha256"] != runtime_io["aggregate_sha256"]:
            raise DiagnosticError("dynamic I/O provenance runtime-I/O aggregate drift")
        if provenance["source_closure_aggregate_sha256"] != full_closure["aggregate_sha256"]:
            raise DiagnosticError("dynamic I/O provenance source-closure aggregate drift")
        report["runtime_io_closure"] = (
            runtime_io if include_runtime_io_entries else runtime_io_summary(runtime_io)
        )
        if runtime_io["missing_literal_inputs"]:
            report["blockers"].append("runtime_io_static_input_missing")
        if runtime_io["dynamic_path_count"]:
            report["blockers"].append("runtime_io_dynamic_path_unresolved")
        if runtime_io["escaping_literal_paths"]:
            report["blockers"].append("runtime_io_literal_path_escape")
        if not runtime_io["execution_safe"]:
            report["status"] = "run_blocked"
        if report["preflight"]["missing_runtime_inputs"]:
            report["status"] = "run_blocked"
            return report
        if not runtime_io["execution_safe"]:
            return report
        if mode == "build-probe":
            report["status"] = "build_probe_complete"
            return report

        run = subprocess.run(
            [str(binary), str(launch), str(target)],
            cwd=legacy_copy,
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
        report["run"] = {
            "attempted": True,
            "returncode": run.returncode,
            "stdout_sha256": _bounded_hash(run.stdout),
            "stderr_sha256": _bounded_hash(run.stderr),
        }
        if run.returncode == 0 and "LEGACY_FINAL " in run.stdout:
            report["status"] = "diagnostic_run_complete"
        else:
            report["status"] = "run_blocked"
            report["blockers"].append("portable_runtime_failed")
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--mode", choices=("preflight", "build-probe", "run"), default="preflight")
    parser.add_argument("--launch", type=int, default=5)
    parser.add_argument("--target", type=int, default=1)
    parser.add_argument(
        "--output", choices=("report", "source-closure", "runtime-io-closure"), default="report"
    )
    args = parser.parse_args(argv)
    if args.launch < 0 or args.target < 0:
        parser.error("launch and target must be non-negative")
    try:
        report = execute(
            args.root.resolve(),
            args.mode,
            args.launch,
            args.target,
            include_source_closure_entries=args.output == "source-closure",
            include_runtime_io_entries=args.output == "runtime-io-closure",
        )
    except (DiagnosticError, OSError, subprocess.SubprocessError, yaml.YAMLError) as exc:
        print(f"FRG portable diagnostic: FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.output == "source-closure":
        closure = report.get("source_closure")
        if not isinstance(closure, dict) or closure.get("captured") is not True:
            print("FRG portable diagnostic: source closure was not captured", file=sys.stderr)
            return 1
        print(json.dumps(closure, indent=2, sort_keys=True))
        return 0
    if args.output == "runtime-io-closure":
        closure = report.get("runtime_io_closure")
        if not isinstance(closure, dict) or closure.get("captured") is not True:
            print("FRG portable diagnostic: runtime I/O closure was not captured", file=sys.stderr)
            return 1
        print(json.dumps(closure, indent=2, sort_keys=True))
        return 0
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] in {"preflight_ready", "build_probe_complete", "diagnostic_run_complete"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
