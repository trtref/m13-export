#!/usr/bin/env python3
"""Rule #28 type-safety gate for DAL >= B C++ surfaces.

The gate deliberately separates three claims:

* every in-scope translation unit is present in a real compile database and
  receives the shared compiler-warning contract;
* clang-tidy checks the AST-representable parts of Rule #28 (casts, narrowing,
  pointer arithmetic, null paths, virtual lifetime/calls, and ignored results);
* existing findings are sealed by a deterministic baseline.  A new finding,
  a silently removed finding, or a changed finding all fail until the baseline
  and its Rule #7 debt record are reviewed together.

The pybind translation unit is intentionally not passed through clang-tidy: its
single generated-style binding function takes several minutes to analyse and
duplicates all core-header diagnostics.  It is still in scope through the
compiler flags, the zero-debt ``-Werror=old-style-cast`` build, and the CI build
of the real ``jihad_py`` target.  Semantic judgement such as whether an
arbitrary custom return type represents an error/result remains review guidance;
ignored values already carrying ``[[nodiscard]]`` are mechanically enforced.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt

CHECKS = (
    "cppcoreguidelines-pro-type-cstyle-cast",
    "cppcoreguidelines-pro-type-const-cast",
    "cppcoreguidelines-pro-type-reinterpret-cast",
    "cppcoreguidelines-pro-type-static-cast-downcast",
    "cppcoreguidelines-pro-type-union-access",
    "cppcoreguidelines-narrowing-conversions",
    "cppcoreguidelines-pro-bounds-pointer-arithmetic",
    "cppcoreguidelines-virtual-class-destructor",
    "bugprone-virtual-near-miss",
    "bugprone-unused-return-value",
    "clang-analyzer-core.NullDereference",
    "clang-analyzer-optin.cplusplus.VirtualCall",
)
MANDATORY_FLAGS = (
    "-Werror=old-style-cast",
    "-Wnarrowing",
    "-Wconversion",
    "-Wnull-dereference",
    "-Wnon-virtual-dtor",
    "-Wunused-result",
)
FLIGHT_CATEGORIES = frozenset({"flight_essential", "flight_optional"})
CORE_SOURCE_DOMAINS = frozenset(
    {"nav", "gnc", "dynamics", "estimator", "sim", "fdir", "control", "math"}
)
DEFAULT_DATABASES = (
    Path("core_cpp/build-rule28/compile_commands.json"),
    Path("embedded/build-rule28/compile_commands.json"),
    Path("py_glue/build-rule28/compile_commands.json"),
    Path("build/firmware/rule28/compile_commands.json"),
)
POLICY_CALLERS = (
    Path("core_cpp/CMakeLists.txt"),
    Path("embedded/CMakeLists.txt"),
    Path("embedded/firmware/CMakeLists.txt"),
    Path("py_glue/CMakeLists.txt"),
)
POLICY_MODULE = Path("cmake/TypeSafetyDiscipline.cmake")
BASELINE_PATH = Path("docs/system/TYPE_SAFETY_BASELINE.json")
DEBT_PATH = Path("docs/system/MOCK_DEBT.yaml")
WORKFLOW_PATH = Path(".github/workflows/test.yml")
PYBIND_PATH = Path("py_glue/bindings/jihad_py_module.cpp")

CATEGORY_RE = re.compile(r"^\s*//\s*CATEGORY:\s*(flight_essential|flight_optional|design_only)\s*$")
DIAGNOSTIC_RE = re.compile(
    r"^(?P<path>.*?):(?P<line>\d+):(?P<column>\d+): "
    r"(?P<level>warning|error|fatal error): (?P<message>.*?)"
    r"(?: \[(?P<check>[^\]]+)\])?$"
)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
FORBIDDEN_SUPPRESSION_RE = re.compile(
    r"-Wno-(?:old-style-cast|narrowing|conversion|null-dereference|"
    r"non-virtual-dtor|unused-result)"
    r"|NOLINT(?:NEXTLINE|BEGIN)?\([^)]*(?:cppcoreguidelines-pro-type|"
    r"cppcoreguidelines-narrowing-conversions|"
    r"cppcoreguidelines-pro-bounds-pointer-arithmetic|"
    r"cppcoreguidelines-virtual-class-destructor|"
    r"bugprone-virtual-near-miss|bugprone-unused-return-value|"
    r"clang-analyzer-core.NullDereference|"
    r"clang-analyzer-optin.cplusplus.VirtualCall)"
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
    check: str


@dataclass(frozen=True)
class Finding:
    path: str
    check: str
    message: str
    source_line: str

    def canonical(self) -> str:
        return "\0".join((self.path, self.check, self.message, self.source_line))

    def render(self) -> str:
        return f"{self.path} [{self.check}] {self.message} :: {self.source_line}"


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path}: source is not valid UTF-8") from exc


@lru_cache(maxsize=None)
def source_category(path: Path) -> str | None:
    if not path.is_file():
        return None
    for line in _read_text(path).splitlines()[:60]:
        match = CATEGORY_RE.match(line)
        if match:
            return match.group(1)
    return None


def _relative(path: Path, root: Path) -> Path | None:
    try:
        return path.resolve().relative_to(root.resolve())
    except ValueError:
        return None


def _is_generated_or_test(rel: Path) -> bool:
    return any(part in {"tests", "generated", "_deps"} for part in rel.parts)


def is_source_scope(path: Path, root: Path) -> bool:
    rel = _relative(path, root)
    if rel is None or _is_generated_or_test(rel):
        return False
    parts = rel.parts
    if len(parts) >= 4 and parts[:2] == ("core_cpp", "src"):
        return parts[2] in CORE_SOURCE_DOMAINS
    if len(parts) >= 3 and parts[0] == "embedded":
        return parts[1] in {"drivers", "runtime", "rt"}
    return rel == PYBIND_PATH


def is_header_scope(path: Path, root: Path) -> bool:
    rel = _relative(path, root)
    if rel is None or _is_generated_or_test(rel):
        return False
    parts = rel.parts
    if len(parts) >= 4 and parts[:3] == ("core_cpp", "include", "jihad"):
        return True
    if len(parts) >= 3 and parts[0] == "embedded":
        return parts[1] in {"drivers", "runtime", "rt"}
    return False


def is_enforced_path(path: Path, root: Path) -> bool:
    if path.resolve() == (root / PYBIND_PATH).resolve():
        return True
    return (is_source_scope(path, root) or is_header_scope(path, root)) and source_category(
        path.resolve()
    ) in FLIGHT_CATEGORIES


def is_carrier_source(path: Path, root: Path) -> bool:
    """A TU may carry diagnostics for an in-scope header outside src domains."""

    rel = _relative(path, root)
    if rel is None or _is_generated_or_test(rel):
        return False
    parts = rel.parts
    is_core = len(parts) >= 3 and parts[:2] == ("core_cpp", "src")
    is_embedded = (
        len(parts) >= 3 and parts[0] == "embedded" and parts[1] in {"drivers", "runtime", "rt"}
    )
    return (is_core or is_embedded) and source_category(path) in FLIGHT_CATEGORIES


def discover_scope(root: Path) -> tuple[set[Path], set[Path], list[str]]:
    sources: set[Path] = {(root / PYBIND_PATH).resolve()}
    headers: set[Path] = set()
    errors: list[str] = []
    roots = (
        root / "core_cpp/src",
        root / "core_cpp/include/jihad",
        root / "embedded/drivers",
        root / "embedded/runtime",
        root / "embedded/rt",
    )
    for anchor in roots:
        if not anchor.is_dir():
            errors.append(f"missing Rule #28 scope root: {anchor}")
            continue
        for path in sorted(anchor.rglob("*")):
            if not path.is_file() or path.suffix not in {
                ".cpp",
                ".cc",
                ".cxx",
                ".hpp",
                ".hh",
                ".h",
            }:
                continue
            rel = path.relative_to(root)
            if _is_generated_or_test(rel):
                continue
            category = source_category(path.resolve())
            if category is None:
                errors.append(f"{rel}: missing Rule #6 CATEGORY declaration")
                continue
            if category not in FLIGHT_CATEGORIES:
                continue
            if path.suffix in {".cpp", ".cc", ".cxx"}:
                if is_source_scope(path, root):
                    sources.add(path.resolve())
            elif is_header_scope(path, root):
                headers.add(path.resolve())
    return sources, headers, errors


def _entry_arguments(entry: dict[str, object]) -> tuple[str, ...]:
    arguments = entry.get("arguments")
    if isinstance(arguments, list) and all(isinstance(item, str) for item in arguments):
        return tuple(arguments)
    command = entry.get("command")
    if isinstance(command, str):
        return tuple(shlex.split(command))
    raise ValueError("entry needs string 'command' or string-list 'arguments'")


def load_compile_units(
    root: Path, databases: Sequence[Path]
) -> tuple[list[CompileUnit], list[str]]:
    units: list[CompileUnit] = []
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
                errors.append(f"{db_path}: entry {index} needs directory/file strings")
                continue
            source = Path(file_value)
            if not source.is_absolute():
                source = Path(directory) / source
            source = source.resolve()
            if source.suffix not in {".cpp", ".cc", ".cxx"}:
                continue
            try:
                args = _entry_arguments(entry)
            except ValueError as exc:
                errors.append(f"{db_path}: entry {index}: {exc}")
                continue
            units.append(
                CompileUnit(
                    source=source,
                    database_dir=db_path.parent.resolve(),
                    arguments=args,
                )
            )
    if not errors and not units:
        errors.append("compile databases contain no C++ translation units")
    return units, errors


def select_units(
    units: Sequence[CompileUnit], root: Path
) -> tuple[list[CompileUnit], dict[Path, CompileUnit]]:
    by_source: dict[Path, CompileUnit] = {}
    for unit in units:
        by_source.setdefault(unit.source, unit)
    carriers = sorted(
        (unit for unit in by_source.values() if is_carrier_source(unit.source, root)),
        key=lambda item: str(item.source),
    )
    return carriers, by_source


def validate_compile_contract(
    units_by_source: dict[Path, CompileUnit],
    scoped_sources: set[Path],
    root: Path,
    all_units: Sequence[CompileUnit] | None = None,
) -> list[str]:
    errors: list[str] = []
    missing_sources = sorted(scoped_sources - set(units_by_source), key=str)
    for source in missing_sources:
        errors.append(f"{source.relative_to(root)}: no compile-command coverage")
    relevant_units = (
        [unit for unit in all_units if unit.source in scoped_sources]
        if all_units is not None
        else [
            units_by_source[source]
            for source in sorted(scoped_sources & set(units_by_source), key=str)
        ]
    )
    for unit in relevant_units:
        source = unit.source
        args = set(unit.arguments)
        missing = [flag for flag in MANDATORY_FLAGS if flag not in args]
        if missing:
            errors.append(
                f"{source.relative_to(root)} via {unit.database_dir}: "
                "compile command missing " + ", ".join(missing)
            )
    return errors


def validate_policy(root: Path) -> list[str]:
    errors: list[str] = []
    module = root / POLICY_MODULE
    try:
        module_text = _read_text(module)
    except (OSError, ValueError) as exc:
        return [f"{module}: cannot read Rule #28 CMake policy: {exc}"]
    for token in (*MANDATORY_FLAGS, "JIHAD_TYPE_SAFETY_DISCIPLINE_ENABLED"):
        if token not in module_text:
            errors.append(f"{POLICY_MODULE}: missing required token {token!r}")

    for caller in POLICY_CALLERS:
        path = root / caller
        try:
            text = _read_text(path)
        except (OSError, ValueError) as exc:
            errors.append(f"{path}: cannot read CMake caller: {exc}")
            continue
        if "TypeSafetyDiscipline.cmake" not in text:
            errors.append(f"{caller}: does not import TypeSafetyDiscipline.cmake")
        if "jihad_enable_type_safety_discipline()" not in text:
            errors.append(f"{caller}: does not activate Rule #28")

    scan_roots = (
        root / "cmake",
        root / "core_cpp",
        root / "embedded",
        root / "py_glue",
    )
    for anchor in scan_roots:
        for path in sorted(anchor.rglob("*")):
            if not path.is_file() or path.suffix not in {
                ".cmake",
                ".txt",
                ".cpp",
                ".hpp",
                ".h",
            }:
                continue
            if any(
                part == "_deps" or part == "build" or part.startswith("build-")
                for part in path.parts
            ):
                continue
            match = FORBIDDEN_SUPPRESSION_RE.search(_read_text(path))
            if match:
                errors.append(
                    f"{path.relative_to(root)}: forbidden Rule #28 suppression {match.group(0)!r}"
                )

    workflow = root / WORKFLOW_PATH
    try:
        workflow_text = _read_text(workflow)
    except (OSError, ValueError) as exc:
        errors.append(f"{workflow}: cannot read CI workflow: {exc}")
    else:
        for token in (
            "type-safety-discipline:",
            "tools/check_type_safety.py --check",
            "tools/tests/test_check_type_safety.py",
            "Build pybind11 bindings",
            "cmake --build py_glue/build",
        ):
            if token not in workflow_text:
                errors.append(f"{WORKFLOW_PATH}: missing Rule #28 CI token {token!r}")
    return errors


def parse_diagnostics(output: str, cwd: Path) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for raw in ANSI_RE.sub("", output).splitlines():
        match = DIAGNOSTIC_RE.match(raw.strip())
        if not match:
            continue
        path = Path(match.group("path"))
        if not path.is_absolute():
            path = cwd / path
        diagnostics.append(
            Diagnostic(
                path=path.resolve(),
                line=int(match.group("line")),
                column=int(match.group("column")),
                level=match.group("level"),
                message=match.group("message"),
                check=match.group("check") or "compiler",
            )
        )
    return diagnostics


def _source_line(path: Path, line: int) -> str:
    try:
        lines = _read_text(path).splitlines()
    except (OSError, ValueError):
        return "<unavailable>"
    if not 1 <= line <= len(lines):
        return "<unavailable>"
    return " ".join(lines[line - 1].strip().split())


def _to_finding(diagnostic: Diagnostic, root: Path) -> Finding | None:
    if diagnostic.level != "warning" or not is_enforced_path(diagnostic.path, root):
        return None
    rel = diagnostic.path.relative_to(root).as_posix()
    return Finding(
        path=rel,
        check=diagnostic.check,
        message=" ".join(diagnostic.message.split()),
        source_line=_source_line(diagnostic.path, diagnostic.line),
    )


def _run_tidy(unit: CompileUnit, executable: str) -> tuple[list[Diagnostic], str | None]:
    command = [
        executable,
        "--use-color=false",
        "-quiet",
        "-header-filter=.*",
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
    diagnostics = parse_diagnostics(completed.stdout or "", unit.database_dir)
    if completed.returncode != 0 and not any(
        item.level in {"error", "fatal error"} for item in diagnostics
    ):
        tail = "\n".join((completed.stdout or "").splitlines()[-8:])
        return diagnostics, (
            f"{unit.source}: clang-tidy exited {completed.returncode}"
            + (f"\n{tail}" if tail else "")
        )
    return diagnostics, None


def run_tidy(
    units: Sequence[CompileUnit],
    root: Path,
    executable: str,
    jobs: int,
) -> tuple[set[Finding], list[str]]:
    resolved = shutil.which(executable) if not Path(executable).is_file() else executable
    if not resolved:
        return set(), [f"clang-tidy executable not found: {executable}"]
    findings: set[Finding] = set()
    errors: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = {pool.submit(_run_tidy, unit, str(resolved)): unit for unit in units}
        for future in concurrent.futures.as_completed(futures):
            diagnostics, error = future.result()
            if error:
                errors.append(error)
            for diagnostic in diagnostics:
                if diagnostic.level in {"error", "fatal error"}:
                    rel = _relative(diagnostic.path, root)
                    where = rel if rel is not None else diagnostic.path
                    errors.append(
                        f"{where}:{diagnostic.line}:{diagnostic.column}: {diagnostic.message}"
                    )
                    continue
                finding = _to_finding(diagnostic, root)
                if finding is not None:
                    findings.add(finding)
    return findings, sorted(set(errors))


def _dependency_command(unit: CompileUnit) -> list[str]:
    command: list[str] = []
    skip_next = False
    for arg in unit.arguments:
        if skip_next:
            skip_next = False
            continue
        if arg == "-c":
            continue
        if arg == "-o":
            skip_next = True
            continue
        if arg.startswith("-o") and len(arg) > 2:
            continue
        if not arg.startswith("-"):
            try:
                if Path(arg).resolve() == unit.source:
                    continue
            except OSError:
                pass
        command.append(arg)
    return [*command, "-MM", str(unit.source)]


def collect_header_dependencies(
    units: Sequence[CompileUnit], root: Path, jobs: int
) -> tuple[set[Path], list[str]]:
    covered: set[Path] = set()
    errors: list[str] = []

    def run(unit: CompileUnit) -> tuple[CompileUnit, subprocess.CompletedProcess[str]]:
        completed = subprocess.run(
            _dependency_command(unit),
            cwd=unit.database_dir,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        return unit, completed

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        for unit, completed in pool.map(run, units):
            if completed.returncode != 0:
                errors.append(
                    f"{unit.source}: dependency preprocessing failed: "
                    + "\n".join(completed.stderr.splitlines()[-5:])
                )
                continue
            output = completed.stdout.replace("\\\n", " ")
            body = output.split(":", 1)[1] if ":" in output else ""
            for token in shlex.split(body):
                path = Path(token)
                if not path.is_absolute():
                    path = unit.database_dir / path
                if _relative(path, root) is not None:
                    covered.add(path.resolve())
    return covered, errors


def _header_include(path: Path, root: Path) -> str:
    rel = path.relative_to(root)
    if rel.parts[:2] == ("core_cpp", "include"):
        return Path(*rel.parts[2:]).as_posix()
    if rel.parts[:3] == ("embedded", "runtime", "include"):
        return Path(*rel.parts[3:]).as_posix()
    return rel.as_posix()


def run_header_probe(
    headers: Sequence[Path], root: Path, executable: str
) -> tuple[set[Finding], list[str]]:
    if not headers:
        return set(), []
    resolved = shutil.which(executable) if not Path(executable).is_file() else executable
    if not resolved:
        return set(), [f"clang-tidy executable not found: {executable}"]
    with tempfile.TemporaryDirectory(prefix="jihad-rule28-") as directory:
        probe = Path(directory) / "type_safety_header_probe.cpp"
        probe.write_text(
            "// Rule #28 generated header coverage probe.\n"
            + "\n".join(f'#include "{_header_include(path, root)}"' for path in headers)
            + "\n",
            encoding="utf-8",
        )
        command = [
            str(resolved),
            str(probe),
            "--use-color=false",
            "-quiet",
            "-header-filter=.*",
            f"-checks=-*,{','.join(CHECKS)}",
            "-warnings-as-errors=",
            "--",
            "-x",
            "c++",
            "-std=c++17",
            f"-I{root}",
            f"-I{root / 'core_cpp/include'}",
            f"-I{root / 'embedded'}",
            f"-I{root / 'embedded/runtime/include'}",
            "-I/usr/include/eigen3",
        ]
        completed = subprocess.run(
            command,
            cwd=root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            env={**os.environ, "TERM": "dumb", "NO_COLOR": "1"},
        )
        diagnostics = parse_diagnostics(completed.stdout or "", root)
        errors: list[str] = []
        findings: set[Finding] = set()
        for diagnostic in diagnostics:
            if diagnostic.level in {"error", "fatal error"}:
                errors.append(
                    f"{diagnostic.path}:{diagnostic.line}:{diagnostic.column}: {diagnostic.message}"
                )
            else:
                finding = _to_finding(diagnostic, root)
                if finding is not None:
                    findings.add(finding)
        if completed.returncode != 0 and not errors:
            errors.append(
                f"header probe clang-tidy exited {completed.returncode}: "
                + "\n".join((completed.stdout or "").splitlines()[-8:])
            )
        return findings, errors


def baseline_payload(findings: Iterable[Finding]) -> dict[str, object]:
    ordered = sorted(item.canonical() for item in findings)
    digest = hashlib.sha256("\n".join(ordered).encode("utf-8")).hexdigest()
    counts = Counter(item.check for item in findings)
    return {
        "schema_version": 1,
        "algorithm": "sha256(sorted(path\\0check\\0message\\0source_line))",
        "finding_count": len(ordered),
        "sha256": digest,
        "check_counts": dict(sorted(counts.items())),
    }


def validate_baseline(root: Path, current: dict[str, object]) -> list[str]:
    path = root / BASELINE_PATH
    try:
        expected = json.loads(_read_text(path))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return [f"{path}: cannot read type-safety baseline: {exc}"]
    if expected != current:
        return [
            f"{BASELINE_PATH}: current findings do not match sealed baseline",
            "expected=" + json.dumps(expected, sort_keys=True),
            "current=" + json.dumps(current, sort_keys=True),
        ]

    try:
        debt = load_mock_debt(root / DEBT_PATH, include_archive=True)
    except (OSError, ValueError) as exc:
        return [f"{root / DEBT_PATH}: cannot read Rule #7 debt register: {exc}"]
    row = next(
        (
            entry
            for entry in debt.get("entries", [])
            if isinstance(entry, dict) and entry.get("id") == "type-safety-debt"
        ),
        {},
    )
    required = {
        "id": "type-safety-debt",
        "kind": "type_safety_debt",
        "baseline_finding_count": current["finding_count"],
        "baseline_sha256": current["sha256"],
        "remove_by_session": "J-R7.RULE28.DEBT-BURN-DOWN",
    }
    return [
        f"{DEBT_PATH}: type-safety debt field {field!r} must equal {value!r}"
        for field, value in required.items()
        if row.get(field) != value
    ]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="blocking mode")
    parser.add_argument(
        "--policy-only",
        action="store_true",
        help="validate CMake/CI policy without compile databases or clang-tidy",
    )
    parser.add_argument(
        "--print-baseline",
        action="store_true",
        help="print current baseline JSON after successful analysis",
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
    findings: set[Finding] = set()
    header_probe_count = 0

    if not args.policy_only:
        scoped_sources, scoped_headers, scope_errors = discover_scope(root)
        errors.extend(scope_errors)
        databases = tuple(args.databases or DEFAULT_DATABASES)
        units, db_errors = load_compile_units(root, databases)
        errors.extend(db_errors)
        carriers, units_by_source = select_units(units, root)
        unit_count = len(carriers)
        if not db_errors:
            errors.extend(
                validate_compile_contract(units_by_source, scoped_sources, root, all_units=units)
            )
            covered_headers, dependency_errors = collect_header_dependencies(
                carriers, root, args.jobs
            )
            errors.extend(dependency_errors)
            uncovered_headers = sorted(scoped_headers - covered_headers, key=str)
            header_probe_count = len(uncovered_headers)
            tidy_findings, tidy_errors = run_tidy(carriers, root, args.clang_tidy, args.jobs)
            findings.update(tidy_findings)
            errors.extend(tidy_errors)
            probe_findings, probe_errors = run_header_probe(
                uncovered_headers, root, args.clang_tidy
            )
            findings.update(probe_findings)
            errors.extend(probe_errors)

        current = baseline_payload(findings)
        if args.print_baseline:
            print(json.dumps(current, indent=2, sort_keys=True))
        elif not errors:
            errors.extend(validate_baseline(root, current))

    if errors:
        print(f"Rule #28 type-safety gate: FAIL ({len(errors)} issue(s))")
        for error in errors:
            print(f"  - {error}")
        return 1
    if args.policy_only:
        print("Rule #28 type-safety gate: PASS (policy)")
    else:
        print(
            "Rule #28 type-safety gate: PASS "
            f"({unit_count} carrier TUs, {header_probe_count} orphan headers, "
            f"{len(findings)} sealed findings)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
