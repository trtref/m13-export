#!/usr/bin/env python3
"""check_forbidden_stdlib.py — Rule #42 / J-R7.43.x CI gate.

Bans the 10 forbidden C++/Python standard-library APIs in DAL ≥ B scope per
JSF-AV §4.5.1 AV 16-25.

Forbidden APIs (per AGENTS.md §1 Rule #42):
    1. errno / <errno.h>           — global mutable across threads
    2. offsetof / <stddef.h> macro — implementation-defined layout
    3. <locale.h> / setlocale      — locale changes printf/scanf behaviour
    4. <setjmp.h> / setjmp/longjmp — jumps over RAII, unbounded unwinding
    5. <signal.h> / signal/raise   — async control flow
    6. <stdio.h> family            — free-text, no event_type (Rule #33)
    7. atoi/atof/atol/atoll        — silent fail returns 0
    8. abort/exit/getenv/system    — silent termination / config drift
    9. <time.h> family             — wall clock breaks Rule #20
   10. unsafe stdio (gets/sprintf/strcpy/strcat) — buffer overflow

Scope (DAL ≥ B):
    C++:
      core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,bridge,math,rt}/
      embedded/{drivers,runtime,rt,boards,bootloader,fc_stub,linux,stm32,rpi,px4,protocols}/
      py_glue/bindings/
    Python:
      py_glue/m13_py/server/*.py (excluding tests/)

Allow-list: docs/system/STDLIB_ALLOW_LIST.yaml.

Exit codes:
    0  no offending sites (or all covered by allow-list)
    1  one or more uncovered violations
    2  usage error or YAML schema error

Usage:
    python3 tools/check_forbidden_stdlib.py             # blocking mode
    python3 tools/check_forbidden_stdlib.py --report    # list all, exit 0
    python3 tools/check_forbidden_stdlib.py --check     # alias for blocking
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

try:
    import yaml  # PyYAML
except ImportError:
    print("error: PyYAML required (pip install pyyaml)", file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------------------
# Forbidden API patterns
# ---------------------------------------------------------------------------

# C++ patterns: (pattern_id, regex, description)
_CPP_FORBIDDEN = [
    ("errno",       re.compile(r"\berrno\b"),                              "errno (use std::expected/error-enum)"),
    ("offsetof",    re.compile(r"\boffsetof\s*\("),                        "offsetof macro (use static_assert(sizeof+offsetof check))"),
    ("setlocale",   re.compile(r"\bsetlocale\s*\("),                       "setlocale (use C locale defaults)"),
    ("setjmp",      re.compile(r"\bsetjmp\s*\("),                          "setjmp (use std::expected / error-code return)"),
    ("longjmp",     re.compile(r"\blongjmp\s*\("),                         "longjmp (use std::expected / error-code return)"),
    ("signal",      re.compile(r"\bsignal\s*\("),                          "signal() (apps/ only via allow-list)"),
    ("raise",       re.compile(r"(?<!\w)\braise\s*\("),                    "raise() (apps/ only via allow-list)"),
    ("printf",      re.compile(r"\b(?:std::)?printf\s*\("),                "printf (use structured_logger — Rule #33)"),
    ("fprintf",     re.compile(r"\b(?:std::)?fprintf\s*\("),               "fprintf (use structured_logger — Rule #33)"),
    ("sprintf",     re.compile(r"\b(?:std::)?sprintf\s*\("),               "sprintf (use snprintf bounded — see allow-list)"),
    ("scanf",       re.compile(r"\b(?:std::)?scanf\s*\("),                 "scanf (use std::from_chars)"),
    ("fopen",       re.compile(r"\b(?:std::)?fopen\s*\("),                 "fopen (use std::ifstream/ofstream)"),
    ("atoi",        re.compile(r"\b(?:std::)?atoi\s*\("),                  "atoi (silent fail — use std::from_chars)"),
    ("atof",        re.compile(r"\b(?:std::)?atof\s*\("),                  "atof (silent fail — use std::from_chars)"),
    ("atol",        re.compile(r"\b(?:std::)?atol\s*\("),                  "atol (silent fail — use std::from_chars)"),
    ("atoll",       re.compile(r"\b(?:std::)?atoll\s*\("),                 "atoll (silent fail — use std::from_chars)"),
    ("abort",       re.compile(r"\b(?:std::)?abort\s*\("),                 "abort (use JIHAD_ASSERT + audit + raise)"),
    ("exit",        re.compile(r"\b(?:std::)?_?[Ee]xit\s*\("),             "exit (use JIHAD_ASSERT + audit + return FAILED)"),
    ("getenv",      re.compile(r"\b(?:std::)?getenv\s*\("),                "getenv (use board config / DI)"),
    ("system",      re.compile(r"\b(?:std::)?system\s*\("),                "system() (use explicit argv subprocess)"),
    ("time",        re.compile(r"\b(?:std::)?time\s*\(\s*(?:NULL|nullptr|0)\s*\)"), "time(NULL) (use sim_clock — Rule #20)"),
    ("gmtime",      re.compile(r"\b(?:std::)?gmtime\s*\("),                "gmtime (use sim_clock)"),
    ("localtime",   re.compile(r"\b(?:std::)?localtime\s*\("),             "localtime (not thread-safe; use sim_clock)"),
    ("mktime",      re.compile(r"\b(?:std::)?mktime\s*\("),                "mktime (use sim_clock)"),
    ("gettimeofday", re.compile(r"\bgettimeofday\s*\("),                   "gettimeofday (use sim_clock — Rule #20)"),
    # snprintf is intentionally NOT banned — it's the bounded replacement for sprintf.
    # gets/strcpy/strcat: banned via separate set
    ("gets",        re.compile(r"\b(?:std::)?gets\s*\("),                  "gets() (removed in C++14, banned)"),
    ("strcpy",      re.compile(r"\b(?:std::)?strcpy\s*\("),                "strcpy (use std::span + snprintf)"),
    ("strcat",      re.compile(r"\b(?:std::)?strcat\s*\("),                "strcat (use std::string append or snprintf)"),
]

# Headers: ban the #include line, not just calls (catches usage by macro)
_CPP_FORBIDDEN_HEADERS = [
    ("setjmp_header",  re.compile(r'#\s*include\s*[<"](?:setjmp|csetjmp)\.?h?[>"]'),  "<setjmp.h> / <csetjmp>"),
    ("signal_header",  re.compile(r'#\s*include\s*[<"](?:signal|csignal)\.?h?[>"]'),  "<signal.h> / <csignal>"),
    ("locale_header",  re.compile(r'#\s*include\s*[<"](?:locale|clocale)\.?h?[>"]'),  "<locale.h> / <clocale>"),
]

# Python patterns: (pattern_id, regex, description)
_PY_FORBIDDEN = [
    ("py_print",       re.compile(r"^\s*print\s*\("),                                "print() (use logger / structured_logger — Rule #33)"),
    ("py_os_system",   re.compile(r"\bos\.system\s*\("),                             "os.system() (use subprocess.run with explicit argv)"),
    ("py_time_time",   re.compile(r"\btime\.time\s*\(\s*\)"),                        "time.time() in control flow (use sim_clock — Rule #20)"),
    ("py_datetime_now", re.compile(r"\bdatetime\.now\s*\("),                         "datetime.now() in control flow (use sim_clock — Rule #20)"),
]

# Special: os.environ.get must have JIHAD_* prefix
_PY_OS_ENVIRON = re.compile(r"\bos\.environ(?:\.get)?\s*\(\s*['\"]([A-Z_][A-Z0-9_]*)['\"]")


# ---------------------------------------------------------------------------
# Scope definition
# ---------------------------------------------------------------------------

_CPP_SCOPE = [
    "core_cpp/src/nav/", "core_cpp/src/gnc/", "core_cpp/src/dynamics/",
    "core_cpp/src/estimator/", "core_cpp/src/sim/", "core_cpp/src/fdir/",
    "core_cpp/src/control/", "core_cpp/src/bridge/", "core_cpp/src/math/",
    "core_cpp/src/rt/",
    "embedded/drivers/", "embedded/runtime/", "embedded/rt/",
    "embedded/boards/", "embedded/bootloader/", "embedded/fc_stub/",
    "embedded/linux/", "embedded/stm32/", "embedded/rpi/",
    "embedded/px4/", "embedded/protocols/", "embedded/hal/",
    "py_glue/bindings/",
]

_PY_SCOPE = [
    "py_glue/m13_py/server/",
]

# Files/dirs to skip even within scope
_SKIP_DIR_NAMES = frozenset({
    "tests", "test", "_deps", "build", "build-debug", "build-release",
    "node_modules", ".git", "__pycache__",
})

# File names to skip (test files, generated, etc.)
_SKIP_FILE_PATTERNS = [
    re.compile(r"_test\.(cpp|hpp|py)$"),
    re.compile(r"test_.*\.(cpp|hpp|py)$"),
    re.compile(r"_generated\.(cpp|hpp|py)$"),
    re.compile(r"\.generated\.(cpp|hpp|py)$"),
]

# Waiver comment (inline override)
_WAIVER_CPP = re.compile(r"//\s*allow-forbidden-stdlib:")
_WAIVER_PY = re.compile(r"#\s*allow-forbidden-stdlib:")

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Violation:
    path: Path
    line: int
    pattern_id: str
    description: str
    line_text: str


@dataclass(frozen=True)
class AllowEntry:
    id: str
    files: tuple[str, ...]  # normalised relative paths
    patterns: tuple[str, ...]
    lines: tuple[int, ...]  # if non-empty, restricts to specific lines
    prefix_pattern: str  # for JIHAD_* env entries
    remove_by_session: str | None


def _normalise_path(p: str) -> str:
    """Strip leading ./ and trailing /, normalise separators."""
    return p.lstrip("./").rstrip("/").replace("\\", "/")


def load_allow_list(repo_root: Path) -> list[AllowEntry]:
    yaml_path = repo_root / "docs" / "system" / "STDLIB_ALLOW_LIST.yaml"
    if not yaml_path.is_file():
        return []
    try:
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        print(f"error: failed to parse {yaml_path}: {e}", file=sys.stderr)
        sys.exit(2)
    if not isinstance(data, dict) or "allow_list" not in data:
        print(f"error: {yaml_path} missing 'allow_list' top-level key", file=sys.stderr)
        sys.exit(2)

    entries: list[AllowEntry] = []
    for raw in data["allow_list"]:
        if not isinstance(raw, dict):
            continue
        eid = raw.get("id", "")
        if not eid:
            print(f"error: allow-list entry missing 'id'", file=sys.stderr)
            sys.exit(2)
        files: list[str] = []
        if "file" in raw:
            files.append(_normalise_path(str(raw["file"])))
        if "files" in raw and isinstance(raw["files"], list):
            files.extend(_normalise_path(str(f)) for f in raw["files"])
        # pattern can be a single string OR not present (some entries only have prefix_pattern)
        patterns: list[str] = []
        if "pattern" in raw:
            p = raw["pattern"]
            if isinstance(p, str):
                patterns.append(p)
            elif isinstance(p, list):
                patterns.extend(str(x) for x in p)
        if "function" in raw:
            patterns.append(str(raw["function"]))
        lines = tuple(int(x) for x in raw.get("lines", []))
        prefix = str(raw.get("prefix_pattern", ""))
        rbs = raw.get("remove_by_session")
        permanent = raw.get("permanent", False)
        if not permanent and not rbs:
            print(
                f"error: allow-list entry '{eid}' must set either 'permanent: true' "
                f"or 'remove_by_session: J-RX.Y.Z'",
                file=sys.stderr,
            )
            sys.exit(2)
        entries.append(
            AllowEntry(
                id=eid,
                files=tuple(files),
                patterns=tuple(patterns),
                lines=lines,
                prefix_pattern=prefix,
                remove_by_session=str(rbs) if rbs else None,
            )
        )
    return entries


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------


def _is_in_scope(path: Path, scope_prefixes: list[str], repo_root: Path) -> bool:
    rel = str(path.relative_to(repo_root)).replace("\\", "/")
    if any(part in _SKIP_DIR_NAMES for part in rel.split("/")):
        return False
    if any(p.search(path.name) for p in _SKIP_FILE_PATTERNS):
        return False
    return any(rel.startswith(prefix) for prefix in scope_prefixes)


def _iter_files(repo_root: Path, scope_prefixes: list[str], exts: tuple[str, ...]) -> Iterable[Path]:
    for prefix in scope_prefixes:
        root = repo_root / prefix
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix not in exts:
                continue
            if not _is_in_scope(path, scope_prefixes, repo_root):
                continue
            yield path


def _strip_cpp_comment(line: str) -> str:
    idx = line.find("//")
    if idx == -1:
        return line
    return line[:idx]


def _strip_py_comment(line: str) -> str:
    # naive: don't strip inside strings — but for our patterns
    # the violation is usually at start of line not in a comment, so
    # the trade-off is acceptable.
    idx = line.find("#")
    if idx == -1:
        return line
    return line[:idx]


def _pattern_id_to_aliases(pid: str) -> tuple[str, ...]:
    """Expand a pattern_id like 'py_time_time' or 'fprintf' into all the
    spellings the allow-list might use (`time.time`, `time_time`, `time`,
    `fprintf`, `std::fprintf`, etc.)."""
    base = pid.replace("py_", "").replace("_header", "")
    aliases = {pid, base}
    # py_time_time → time.time, time_time, time
    if "_" in base:
        aliases.add(base.replace("_", "."))
    # add the last token alone (datetime.now → now is too generic; skip)
    return tuple(aliases)


def _violation_covered(v: Violation, entries: list[AllowEntry], repo_root: Path) -> bool:
    rel = str(v.path.relative_to(repo_root)).replace("\\", "/")
    aliases = _pattern_id_to_aliases(v.pattern_id)
    for entry in entries:
        if entry.files and rel not in entry.files:
            continue
        # Check pattern match — allow-list pattern can be a regex-friendly
        # alternation like "time.time|datetime.now" or a single symbol.
        if entry.patterns:
            ok = False
            for pat in entry.patterns:
                pat_norm = pat.lower().replace("std::", "").replace("(", "").replace(")", "").strip()
                # Split on | to handle "time.time|datetime.now"
                pat_parts = [p.strip() for p in pat_norm.split("|")]
                for alias in aliases:
                    alias_l = alias.lower()
                    for part in pat_parts:
                        if alias_l == part or alias_l in part or part in alias_l:
                            ok = True
                            break
                    if ok:
                        break
                if ok:
                    break
            if not ok:
                continue
        # Check line restriction
        if entry.lines and v.line not in entry.lines:
            continue
        return True
    return False


def _jihad_prefix_ok(name: str, entries: list[AllowEntry], path: Path, repo_root: Path) -> bool:
    if name.startswith("JIHAD_"):
        return True
    # Check if this file is in a JIHAD-prefix waiver entry
    rel = str(path.relative_to(repo_root)).replace("\\", "/")
    for entry in entries:
        if entry.prefix_pattern == "JIHAD_*" and rel in entry.files:
            return True
    return False


def scan_cpp(repo_root: Path, entries: list[AllowEntry]) -> list[Violation]:
    violations: list[Violation] = []
    for path in _iter_files(repo_root, _CPP_SCOPE, (".cpp", ".hpp", ".h", ".cc", ".cxx")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, raw_line in enumerate(text.splitlines(), start=1):
            if _WAIVER_CPP.search(raw_line):
                continue
            code = _strip_cpp_comment(raw_line)
            # Headers
            for pid, rx, desc in _CPP_FORBIDDEN_HEADERS:
                if rx.search(code):
                    v = Violation(path, lineno, pid, desc, raw_line.rstrip())
                    if not _violation_covered(v, entries, repo_root):
                        violations.append(v)
            # Functions
            for pid, rx, desc in _CPP_FORBIDDEN:
                if rx.search(code):
                    v = Violation(path, lineno, pid, desc, raw_line.rstrip())
                    if not _violation_covered(v, entries, repo_root):
                        violations.append(v)
    return violations


def scan_python(repo_root: Path, entries: list[AllowEntry]) -> list[Violation]:
    violations: list[Violation] = []
    for path in _iter_files(repo_root, _PY_SCOPE, (".py",)):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, raw_line in enumerate(text.splitlines(), start=1):
            if _WAIVER_PY.search(raw_line):
                continue
            code = _strip_py_comment(raw_line)
            # JIHAD_* env var check
            for m in _PY_OS_ENVIRON.finditer(code):
                name = m.group(1)
                if not _jihad_prefix_ok(name, entries, path, repo_root):
                    violations.append(
                        Violation(
                            path, lineno, "py_env_no_jihad_prefix",
                            f"os.environ.get('{name}') — name must start with JIHAD_",
                            raw_line.rstrip(),
                        )
                    )
            # Other patterns
            for pid, rx, desc in _PY_FORBIDDEN:
                if rx.search(code):
                    v = Violation(path, lineno, pid, desc, raw_line.rstrip())
                    if not _violation_covered(v, entries, repo_root):
                        violations.append(v)
    return violations


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="List violations without failing (exit 0)")
    parser.add_argument("--check", action="store_true", help="Blocking mode (default). Exit 1 on violations.")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--scope", choices=["cpp", "py", "all"], default="all")
    args = parser.parse_args()

    repo_root = args.repo_root.resolve()
    entries = load_allow_list(repo_root)

    violations: list[Violation] = []
    if args.scope in ("cpp", "all"):
        violations.extend(scan_cpp(repo_root, entries))
    if args.scope in ("py", "all"):
        violations.extend(scan_python(repo_root, entries))

    if not violations:
        print(f"OK: Rule #42 — no forbidden stdlib in DAL ≥ B scope ({len(entries)} allow-list entries cover legitimate uses)")
        return 0

    print("", file=sys.stderr)
    print(f"FAIL: Rule #42 — found {len(violations)} forbidden stdlib usage(s) in DAL ≥ B scope", file=sys.stderr)
    print(f"      See AGENTS.md §1 Rule #42 (JSF-AV §4.5.1 AV 16-25).", file=sys.stderr)
    print(f"      Add a justified entry to docs/system/STDLIB_ALLOW_LIST.yaml or use the alternative API.", file=sys.stderr)
    print("", file=sys.stderr)
    for v in violations[:200]:
        rel = v.path.relative_to(repo_root)
        print(f"  {rel}:{v.line}: [{v.pattern_id}] {v.description}", file=sys.stderr)
        print(f"      {v.line_text.strip()}", file=sys.stderr)
    if len(violations) > 200:
        print(f"  ... and {len(violations) - 200} more", file=sys.stderr)
    print("", file=sys.stderr)

    if args.report:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
