#!/usr/bin/env python3
"""Rule #39 initialization-discipline gate.

The gate has two independent halves:

* policy/compile-command audit: every production CMake root imports the same
  warning contract and every discovered flight translation unit actually
  receives the mandatory compiler flags;
* AST analysis: clang-tidy checks local variables and record/class members in
  the complete DAL >= B scope.

Only ``flight_essential`` and ``flight_optional`` files are findings. Tests,
generated code, and ``design_only`` translation units are deliberately outside
the claim. Semantic suitability of an initial value remains engineering review;
the mechanically enforceable invariant is that no indeterminate value exists.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

CHECKS = (
    "cppcoreguidelines-init-variables",
    "cppcoreguidelines-pro-type-member-init",
)
FLIGHT_CATEGORIES = frozenset({"flight_essential", "flight_optional"})
CORE_DOMAINS = frozenset(
    {"nav", "gnc", "dynamics", "estimator", "sim", "fdir", "control", "math"}
)
DEFAULT_DATABASES = (
    Path("core_cpp/build-rule39/compile_commands.json"),
    Path("embedded/build-rule39/compile_commands.json"),
)
POLICY_CALLERS = (
    Path("core_cpp/CMakeLists.txt"),
    Path("embedded/CMakeLists.txt"),
    Path("embedded/firmware/CMakeLists.txt"),
)
POLICY_MODULE = Path("cmake/InitializationDiscipline.cmake")
TIDY_CONFIG = Path(".clang-tidy")
CATEGORY_RE = re.compile(
    r"^\s*//\s*CATEGORY:\s*(flight_essential|flight_optional|design_only)\s*$"
)
DIAGNOSTIC_RE = re.compile(
    r"^(?P<path>.*?):(?P<line>\d+):(?P<column>\d+): "
    r"(?P<level>warning|error|fatal error): (?P<message>.*)$"
)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
FORBIDDEN_SUPPRESSION_RE = re.compile(
    r"-Wno-(?:maybe-|sometimes-)?uninitialized"
    r"|-ftrivial-auto-var-init=uninitialized"
)


@dataclass(frozen=True)
class CompileUnit:
    source: Path
    database_dir: Path
    arguments: tuple[str, ...]


@dataclass(frozen=True)
class Diagnostic:
    path: Path
    line: int
    column: int
    level: str
    message: str

    def render(self, root: Path) -> str:
        try:
            display = self.path.relative_to(root)
        except ValueError:
            display = self.path
        return (
            f"{display}:{self.line}:{self.column}: "
            f"{self.level}: {self.message}"
        )


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path}: source is not valid UTF-8") from exc


@lru_cache(maxsize=None)
def source_category(path: Path) -> str | None:
    if not path.is_file():
        return None
    lines = _read_text(path).splitlines()[:60]
    for line in lines:
        match = CATEGORY_RE.match(line)
        if match:
            return match.group(1)
    return None


def is_rule_scope_path(path: Path, root: Path) -> bool:
    """Return whether *path* is in the structural Rule #39 source scope."""

    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    parts = rel.parts
    if any(part in {"tests", "generated", "_deps"} for part in parts):
        return False
    if len(parts) >= 4 and parts[:2] == ("core_cpp", "src"):
        return parts[2] in CORE_DOMAINS
    if len(parts) >= 5 and parts[:3] == ("core_cpp", "include", "jihad"):
        return parts[3] in CORE_DOMAINS
    return len(parts) >= 3 and parts[0] == "embedded" and parts[1] in {
        "drivers",
        "runtime",
        "rt",
    }


def is_enforced_path(path: Path, root: Path) -> bool:
    return (
        is_rule_scope_path(path, root)
        and source_category(path.resolve()) in FLIGHT_CATEGORIES
    )


def parse_diagnostics(output: str, cwd: Path) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    clean = ANSI_RE.sub("", output)
    for line in clean.splitlines():
        match = DIAGNOSTIC_RE.match(line.strip())
        if not match:
            continue
        raw_path = Path(match.group("path"))
        path = raw_path if raw_path.is_absolute() else cwd / raw_path
        diagnostics.append(
            Diagnostic(
                path=path.resolve(),
                line=int(match.group("line")),
                column=int(match.group("column")),
                level=match.group("level"),
                message=match.group("message"),
            )
        )
    return diagnostics


def _entry_arguments(entry: dict[str, object]) -> tuple[str, ...]:
    arguments = entry.get("arguments")
    if isinstance(arguments, list) and all(isinstance(item, str) for item in arguments):
        return tuple(arguments)
    command = entry.get("command")
    if isinstance(command, str):
        return tuple(shlex.split(command))
    raise ValueError("compile_commands entry needs string 'command' or string-list 'arguments'")


def load_compile_units(
    root: Path, databases: Sequence[Path]
) -> tuple[list[CompileUnit], list[str]]:
    units_by_source: dict[Path, CompileUnit] = {}
    errors: list[str] = []
    for database in databases:
        db_path = database if database.is_absolute() else root / database
        if not db_path.is_file():
            errors.append(f"missing compile database: {db_path}")
            continue
        try:
            payload = json.loads(_read_text(db_path))
        except (json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{db_path}: malformed compile database: {exc}")
            continue
        if not isinstance(payload, list):
            errors.append(f"{db_path}: compile database root must be a list")
            continue
        for index, entry in enumerate(payload):
            if not isinstance(entry, dict):
                errors.append(f"{db_path}: entry {index} is not an object")
                continue
            directory = entry.get("directory")
            file_value = entry.get("file")
            if not isinstance(directory, str) or not isinstance(file_value, str):
                errors.append(
                    f"{db_path}: entry {index} needs string directory/file fields"
                )
                continue
            source = Path(file_value)
            if not source.is_absolute():
                source = Path(directory) / source
            source = source.resolve()
            if source.suffix not in {".cc", ".cpp", ".cxx"}:
                continue
            if not is_enforced_path(source, root):
                continue
            try:
                arguments = _entry_arguments(entry)
            except ValueError as exc:
                errors.append(f"{db_path}: entry {index}: {exc}")
                continue
            units_by_source.setdefault(
                source,
                CompileUnit(
                    source=source,
                    database_dir=db_path.parent.resolve(),
                    arguments=arguments,
                ),
            )
    units = sorted(units_by_source.values(), key=lambda item: str(item.source))
    if not errors and not units:
        errors.append("compile databases contain no Rule #39 flight translation units")
    return units, errors


def validate_compile_flags(units: Iterable[CompileUnit], root: Path) -> list[str]:
    errors: list[str] = []
    for unit in units:
        args = set(unit.arguments)
        missing: list[str] = []
        if "-Werror=uninitialized" not in args:
            missing.append("-Werror=uninitialized")
        compiler = Path(unit.arguments[0]).name if unit.arguments else ""
        if "clang" in compiler:
            if "-Werror=sometimes-uninitialized" not in args:
                missing.append("-Werror=sometimes-uninitialized")
        elif "-Werror=maybe-uninitialized" not in args:
            missing.append("-Werror=maybe-uninitialized")
        if missing:
            try:
                display = unit.source.relative_to(root)
            except ValueError:
                display = unit.source
            errors.append(
                f"{display}: compile command missing {', '.join(missing)}"
            )
    return errors


def validate_policy(root: Path) -> list[str]:
    errors: list[str] = []
    module = root / POLICY_MODULE
    config = root / TIDY_CONFIG
    required_module_tokens = (
        "-Werror=uninitialized",
        "-Werror=maybe-uninitialized",
        "-Werror=sometimes-uninitialized",
        "-ftrivial-auto-var-init=zero",
        "check_cxx_compiler_flag",
    )
    try:
        module_text = _read_text(module)
    except (OSError, ValueError) as exc:
        return [f"{module}: cannot read initialization policy: {exc}"]
    for token in required_module_tokens:
        if token not in module_text:
            errors.append(f"{POLICY_MODULE}: missing required token {token!r}")

    for caller in POLICY_CALLERS:
        path = root / caller
        try:
            text = _read_text(path)
        except (OSError, ValueError) as exc:
            errors.append(f"{path}: cannot read CMake caller: {exc}")
            continue
        if "InitializationDiscipline.cmake" not in text:
            errors.append(f"{caller}: does not import InitializationDiscipline.cmake")
        if "jihad_enable_initialization_discipline()" not in text:
            errors.append(f"{caller}: does not activate Rule #39")

    try:
        tidy_text = _read_text(config)
    except (OSError, ValueError) as exc:
        errors.append(f"{config}: cannot read clang-tidy policy: {exc}")
    else:
        for check in CHECKS:
            if check not in tidy_text:
                errors.append(f"{TIDY_CONFIG}: missing check {check}")
        if "WarningsAsErrors:" not in tidy_text:
            errors.append(f"{TIDY_CONFIG}: initialization checks are not errors")

    for anchor in (root / "core_cpp", root / "embedded", root / "cmake"):
        if not anchor.exists():
            errors.append(f"missing policy scan root: {anchor}")
            continue
        for path in sorted(anchor.rglob("*")):
            if not path.is_file() or path.suffix not in {".cmake", ".txt"}:
                continue
            if any(part in {"build", "_deps"} or part.startswith("build-") for part in path.parts):
                continue
            try:
                text = _read_text(path)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            match = FORBIDDEN_SUPPRESSION_RE.search(text)
            if match:
                errors.append(
                    f"{path.relative_to(root)}: forbidden initialization "
                    f"suppression {match.group(0)!r}"
                )
    return errors


def _run_tidy(unit: CompileUnit, executable: str) -> tuple[list[Diagnostic], str | None]:
    command = [
        executable,
        "--use-color=false",
        "-quiet",
        f"-checks=-*,{','.join(CHECKS)}",
        "-warnings-as-errors=",
        f"-p={unit.database_dir}",
        str(unit.source),
    ]
    completed = subprocess.run(
        command,
        cwd=unit.database_dir,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        env={**os.environ, "TERM": "dumb", "NO_COLOR": "1"},
    )
    output = completed.stdout or ""
    diagnostics = parse_diagnostics(output, unit.database_dir)
    if completed.returncode != 0 and not any(
        item.level in {"error", "fatal error"} for item in diagnostics
    ):
        detail = "\n".join(output.splitlines()[-8:])
        return diagnostics, (
            f"{unit.source}: clang-tidy exited {completed.returncode}"
            + (f"\n{detail}" if detail else "")
        )
    return diagnostics, None


def run_tidy(
    units: Sequence[CompileUnit], root: Path, executable: str, jobs: int
) -> list[str]:
    resolved = shutil.which(executable) if not Path(executable).is_file() else executable
    if not resolved:
        return [f"clang-tidy executable not found: {executable}"]
    findings: set[str] = set()
    infrastructure_errors: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = {
            pool.submit(_run_tidy, unit, str(resolved)): unit for unit in units
        }
        for future in concurrent.futures.as_completed(futures):
            diagnostics, error = future.result()
            if error:
                infrastructure_errors.append(error)
            for diagnostic in diagnostics:
                if diagnostic.level in {"error", "fatal error"}:
                    infrastructure_errors.append(diagnostic.render(root))
                elif is_enforced_path(diagnostic.path, root):
                    findings.add(diagnostic.render(root))
    return sorted(set(infrastructure_errors)) + sorted(findings)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="blocking mode")
    parser.add_argument(
        "--policy-only",
        action="store_true",
        help="validate CMake/.clang-tidy policy without compile databases",
    )
    parser.add_argument(
        "--compile-commands",
        action="append",
        type=Path,
        dest="databases",
        help="compile_commands.json path; repeat for multiple build trees",
    )
    parser.add_argument("--clang-tidy", default="clang-tidy")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    errors = validate_policy(root)
    unit_count = 0
    if not args.policy_only:
        databases = tuple(args.databases or DEFAULT_DATABASES)
        units, db_errors = load_compile_units(root, databases)
        errors.extend(db_errors)
        unit_count = len(units)
        if not db_errors:
            errors.extend(validate_compile_flags(units, root))
            errors.extend(run_tidy(units, root, args.clang_tidy, args.jobs))

    if errors:
        print(f"Rule #39 initialization gate: FAIL ({len(errors)} finding(s))")
        for error in errors:
            print(f"  - {error}")
        return 1
    suffix = "policy" if args.policy_only else f"{unit_count} flight translation units"
    print(f"Rule #39 initialization gate: PASS ({suffix})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
