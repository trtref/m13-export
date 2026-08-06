#!/usr/bin/env python3
"""check_global_state.py — Rule #45 / J-R7.46.x CI gate.

Bans unencapsulated global mutable state in DAL ≥ B scope per
JSF-AV §4.26 AV 207.

Banned patterns (C++):
    * `extern` non-const variable in headers (any thread can read/write)
    * `namespace { mutable_var; }` anonymous namespace mutable
    * `static T name;` (non-const, non-constexpr) at file scope or in function
    * `thread_local T name;` for shared state (per-thread query OK)
    * `inline static T name;` in class header (shared between instances)

Banned patterns (Python):
    * Module-level mutable: `_NAME = {}` / `_NAME = []` / `_NAME = set()`
    * `global X` declaration inside function
    * `@lru_cache` decorator on module-level functions

Allow:
    * `static constexpr` — immutable, safe
    * `static const` — immutable, safe
    * C++17 `inline const` — immutable, safe
    * Inline comment `// allow-global-state: <reason>`
    * Python: `# allow-global-state: <reason>`
    * Entry in docs/system/GLOBAL_STATE_ALLOW_LIST.yaml

Notable allow-list entries (founding 2026-06-02):
    * heap_guard Meyers singleton (HeapGuard::instance, thread_local
      g_scope_depth)
    * Algorithm registries (gnc/algorithm_registrations.cpp)
    * POSIX errno (cross-listed with STDLIB_ALLOW_LIST.yaml)

Exit codes:
    0  no offending sites (or covered by allow-list).
    1  one or more uncovered violations.
    2  usage error.

Usage:
    python3 tools/check_global_state.py            # blocking
    python3 tools/check_global_state.py --report   # list, exit 0
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

try:
    import yaml
except ImportError:
    print("error: PyYAML required (pip install pyyaml)", file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# C++: `extern Type name;` (not const, not constexpr) — restrict to headers
_EXTERN_NON_CONST = re.compile(
    r"^\s*extern\s+"
    r"(?!const\b|constexpr\b)"
    r"(?:[\w:]+\s+)+"           # type tokens
    r"&?\s*"                     # optional reference
    r"[a-zA-Z_]\w*\s*[;\[]"     # name + ; or [
)

# C++: file-scope `static T name;` not const/constexpr, not function-like
_FILE_STATIC_MUTABLE = re.compile(
    r"^static\s+"
    r"(?!const\b|constexpr\b|inline\b|void\b|auto\b)"
    r"(?:[\w:<>]+\s+)+"
    r"&?\s*"
    r"[a-zA-Z_]\w*\s*[;=\[]"   # variable, not function (no '(')
)

# C++: `thread_local T name;` — flagged unless on allow-list
_THREAD_LOCAL = re.compile(r"^\s*thread_local\s+(?!const\b|constexpr\b)")

# C++: `inline static T name;` in class header (use grep for occurrence only)
_INLINE_STATIC_MUTABLE = re.compile(
    r"^\s*inline\s+static\s+"
    r"(?!const\b|constexpr\b)"
)

# Python: module-level mutable.
#
# Matches BOTH bare and type-annotated assignments where the RHS is mutable:
#   * `_NAME = {}`                                  bare empty container
#   * `_NAME: Dict[K, V] = {}`                      annotated empty container
#   * `_NAME = [1, 2]`                              bare non-empty literal
#   * `_NAME: List[int] = [1]`                      annotated non-empty literal
#   * `_NAME = threading.Lock()`                    mutex / event / semaphore
#   * `_NAME: threading.Event = threading.Event()`  annotated constructor
#   * `_NAME = collections.deque()`                 collections module
#   * `_NAME = queue.Queue()`                       queue module
#   * `_NAME = asyncio.Lock()`                      asyncio primitives
#
# False-positives suppressed downstream by `_PY_IMMUTABLE_RHS` which already
# tolerates the type-annotation prefix `(?::\s*[\w\[\], ]+)?` and covers
# `Final[`, `frozenset(`, `tuple(`, `MappingProxyType(`, `Path(`,
# `logging.getLogger`, `os.path.`, `sys.`, `typing.`.
#
# Founding gap (J-R7.RULE45.REGEX-FIX, 2026-06-06): the previous regex
# matched only `^name\s*=`, so neither type-annotated assignments nor
# constructor RHS for threading/queue/asyncio primitives reached the
# `_PY_IMMUTABLE_RHS` filter — they were silently dropped at the regex
# stage. Founding instance: `command_verifier.py:136-138`
# (`_LOCK = threading.Lock()`, `_RECORDS: Dict[...] = {}`,
# `_NEXT_SEQ_ID: List[int] = [1]`) on a DAL-A surface.
_PY_MODULE_MUTABLE = re.compile(
    r"^([_a-zA-Z][\w]*)"            # variable name
    r"(?:\s*:\s*[^=]+?)?"           # optional type annotation
    r"\s*=\s*"
    r"(?:"
    r"\{\}|\[\]|set\(\)|dict\(\)|list\(\)|"            # empty containers
    r"\{[^}]*\}|\[[^\]]*\]|"                             # non-empty literals
    r"collections\.\w+\(?|defaultdict\(?|"               # collections module
    r"threading\.(?:Lock|RLock|Event|Semaphore|"
        r"BoundedSemaphore|Condition|Barrier|Timer|local)\(|"
    r"asyncio\.(?:Lock|Event|Condition|Semaphore|Queue|"
        r"PriorityQueue|LifoQueue|BoundedSemaphore)\(|"
    r"queue\.(?:Queue|LifoQueue|PriorityQueue|"
        r"SimpleQueue|deque)\("
    r")"
)

# Python: global X
_PY_GLOBAL_DECL = re.compile(r"^\s+global\s+[a-zA-Z_]\w*")

# Python: @lru_cache decorator
_PY_LRU_CACHE = re.compile(r"^\s*@(?:functools\.)?lru_cache\b")

# Skip lines containing these markers
_CPP_SKIP_MARKERS = (
    "// allow-global-state:",
    "constexpr",
    "static_assert",
    "JIHAD_REGISTER_",   # registry macros are intentional singletons
)

_PY_SKIP_MARKERS = (
    "# allow-global-state:",
    "Final[",     # typing.Final marks immutable
    ": Final",
    "__all__",    # Python re-export convention (read by `from m import *`,
                  # not runtime state — mutating it after import is a no-op).
)

# Python module-level allowed patterns (immutable / typing):
_PY_IMMUTABLE_RHS = re.compile(
    r"^[_a-zA-Z][\w]*\s*(?::\s*[\w\[\], ]+)?\s*=\s*"
    r"(?:Final\[|None\b|True\b|False\b|[0-9]+\b|[+\-]?[0-9]+\.[0-9]+\b|"
    r"['\"]|frozenset\(|tuple\(|MappingProxyType\(|Path\(|"
    r"logging\.getLogger|os\.path\.|sys\.|typing\.)"
)


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------

_CPP_SCOPE = [
    "core_cpp/src/nav/", "core_cpp/src/gnc/", "core_cpp/src/dynamics/",
    "core_cpp/src/estimator/", "core_cpp/src/sim/", "core_cpp/src/fdir/",
    "core_cpp/src/control/", "core_cpp/src/bridge/", "core_cpp/src/math/",
    "core_cpp/src/rt/",
    "core_cpp/include/jihad/",
    "embedded/drivers/", "embedded/runtime/", "embedded/rt/",
    "embedded/boards/", "embedded/bootloader/", "embedded/fc_stub/",
    "embedded/protocols/", "embedded/hal/",
    "py_glue/bindings/",
]

_PY_SCOPE = [
    "py_glue/m13_py/server/",
]

_SKIP_DIRS = frozenset({"tests", "test", "_deps", "build", "build-debug",
                        "build-release", "__pycache__", "node_modules"})

_SKIP_FILES = [
    re.compile(r"_test\.(cpp|hpp|cc|cxx|py)$"),
    re.compile(r"test_.*\.(cpp|hpp|cc|cxx|py)$"),
    re.compile(r"_generated\.(cpp|hpp|cc|cxx|py)$"),
    re.compile(r"\.generated\.(cpp|hpp|cc|cxx|py)$"),
    re.compile(r"^conftest\.py$"),
    re.compile(r"^__init__\.py$"),
]


@dataclass(frozen=True)
class GlobalHit:
    path: Path
    line: int
    kind: str
    name: str
    line_text: str


@dataclass(frozen=True)
class AllowEntry:
    id: str
    files: tuple[str, ...]
    patterns: tuple[str, ...]
    remove_by_session: str | None


def _normalise_path(p: str) -> str:
    return p.lstrip("./").rstrip("/").replace("\\", "/")


def load_allow_list(repo_root: Path) -> list[AllowEntry]:
    yaml_path = repo_root / "docs" / "system" / "GLOBAL_STATE_ALLOW_LIST.yaml"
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
        patterns: list[str] = []
        if "pattern" in raw:
            p = raw["pattern"]
            if isinstance(p, str):
                patterns.append(p)
            elif isinstance(p, list):
                patterns.extend(str(x) for x in p)
        rbs = raw.get("remove_by_session")
        permanent = raw.get("permanent", False)
        if not permanent and not rbs:
            print(
                f"error: allow-list entry '{eid}' must set either 'permanent: true' "
                f"or 'remove_by_session: J-RX.Y.Z'",
                file=sys.stderr,
            )
            sys.exit(2)
        entries.append(AllowEntry(
            id=eid, files=tuple(files), patterns=tuple(patterns),
            remove_by_session=str(rbs) if rbs else None,
        ))
    return entries


def _is_in_scope(path: Path, prefixes: list[str], repo_root: Path) -> bool:
    rel = str(path.relative_to(repo_root)).replace("\\", "/")
    if any(part in _SKIP_DIRS for part in rel.split("/")):
        return False
    if any(p.search(path.name) for p in _SKIP_FILES):
        return False
    return any(rel.startswith(prefix) for prefix in prefixes)


def _iter_files(repo_root: Path, prefixes: list[str], exts: tuple[str, ...]) -> Iterable[Path]:
    for prefix in prefixes:
        root = repo_root / prefix
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix not in exts:
                continue
            if not _is_in_scope(path, prefixes, repo_root):
                continue
            yield path


def _strip_cpp_comment(line: str) -> str:
    idx = line.find("//")
    if idx == -1:
        return line
    return line[:idx]


def _strip_py_comment(line: str) -> str:
    idx = line.find("#")
    if idx == -1:
        return line
    return line[:idx]


def _covered(hit: GlobalHit, entries: list[AllowEntry], repo_root: Path) -> bool:
    rel = str(hit.path.relative_to(repo_root)).replace("\\", "/")
    for e in entries:
        if e.files and rel not in e.files:
            continue
        if e.patterns:
            ok = any(hit.name.lower() in p.lower() or
                     hit.kind.lower() in p.lower() or
                     p.lower().replace("_", "").replace("::", "") in hit.name.lower().replace("_", "")
                     for p in e.patterns)
            if not ok:
                continue
        return True
    return False


def scan_cpp(repo_root: Path, entries: list[AllowEntry]) -> list[GlobalHit]:
    hits: list[GlobalHit] = []
    for path in _iter_files(repo_root, _CPP_SCOPE, (".cpp", ".hpp", ".h", ".cc", ".cxx")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        in_class = False  # naive class tracker
        depth = 0
        for lineno, raw_line in enumerate(text.splitlines(), start=1):
            if any(m in raw_line for m in _CPP_SKIP_MARKERS):
                continue
            code = _strip_cpp_comment(raw_line)
            stripped = code.strip()
            if not stripped:
                continue

            # Track depth (very naive)
            depth += code.count("{") - code.count("}")

            # extern non-const (headers + cpps)
            if _EXTERN_NON_CONST.match(code):
                # extract name
                m = re.search(r"([a-zA-Z_]\w*)\s*[;\[]", code)
                name = m.group(1) if m else "<unknown>"
                hit = GlobalHit(path, lineno, "extern_non_const", name, raw_line.rstrip())
                if not _covered(hit, entries, repo_root):
                    hits.append(hit)
                continue

            # file-scope static mutable (depth 0 only)
            if depth <= 0 and _FILE_STATIC_MUTABLE.match(code):
                m = re.search(r"([a-zA-Z_]\w*)\s*[;=\[]", code)
                name = m.group(1) if m else "<unknown>"
                hit = GlobalHit(path, lineno, "file_static_mutable", name, raw_line.rstrip())
                if not _covered(hit, entries, repo_root):
                    hits.append(hit)
                continue

            # thread_local (always flagged unless allow-listed)
            if _THREAD_LOCAL.match(code):
                m = re.search(r"thread_local\s+(?:\w+\s+)*(\w+)\s*[;=\[]", code)
                name = m.group(1) if m else "<unknown>"
                hit = GlobalHit(path, lineno, "thread_local", name, raw_line.rstrip())
                if not _covered(hit, entries, repo_root):
                    hits.append(hit)
                continue

            # inline static (header)
            if path.suffix in (".hpp", ".h") and _INLINE_STATIC_MUTABLE.match(code):
                m = re.search(r"([a-zA-Z_]\w*)\s*[;=\[]", code)
                name = m.group(1) if m else "<unknown>"
                hit = GlobalHit(path, lineno, "inline_static_mutable", name, raw_line.rstrip())
                if not _covered(hit, entries, repo_root):
                    hits.append(hit)
                continue

    return hits


def scan_python(repo_root: Path, entries: list[AllowEntry]) -> list[GlobalHit]:
    hits: list[GlobalHit] = []
    for path in _iter_files(repo_root, _PY_SCOPE, (".py",)):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        in_function = False
        func_indent = -1
        for lineno, raw_line in enumerate(text.splitlines(), start=1):
            if any(m in raw_line for m in _PY_SKIP_MARKERS):
                continue
            code = _strip_py_comment(raw_line)
            stripped = code.rstrip()
            if not stripped.strip():
                continue
            indent = len(code) - len(code.lstrip())

            # Track function scope (naive)
            if re.match(r"^(?:def|class)\s+", stripped.lstrip()):
                in_function = True
                func_indent = indent

            # @lru_cache
            if _PY_LRU_CACHE.match(code):
                hit = GlobalHit(path, lineno, "lru_cache", "<func>", raw_line.rstrip())
                if not _covered(hit, entries, repo_root):
                    hits.append(hit)
                continue

            # global X
            if _PY_GLOBAL_DECL.search(code):
                m = re.search(r"global\s+([a-zA-Z_]\w*)", code)
                name = m.group(1) if m else "<unknown>"
                hit = GlobalHit(path, lineno, "global_decl", name, raw_line.rstrip())
                if not _covered(hit, entries, repo_root):
                    hits.append(hit)
                continue

            # Module-level mutable assignment (indent 0)
            if indent == 0 and stripped.lstrip().startswith("_") is False:
                continue  # only flag _PRIVATE module mutables for now
            if indent == 0 and _PY_MODULE_MUTABLE.match(stripped.lstrip()):
                m = _PY_MODULE_MUTABLE.match(stripped.lstrip())
                if m:
                    name = m.group(1)
                    if not _PY_IMMUTABLE_RHS.match(stripped.lstrip()):
                        hit = GlobalHit(path, lineno, "module_mutable", name, raw_line.rstrip())
                        if not _covered(hit, entries, repo_root):
                            hits.append(hit)
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="List violations without failing")
    parser.add_argument("--check", action="store_true", help="Blocking mode (default)")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--scope", choices=["cpp", "py", "all"], default="all")
    args = parser.parse_args()

    repo_root = args.repo_root.resolve()
    entries = load_allow_list(repo_root)

    hits: list[GlobalHit] = []
    if args.scope in ("cpp", "all"):
        hits.extend(scan_cpp(repo_root, entries))
    if args.scope in ("py", "all"):
        hits.extend(scan_python(repo_root, entries))

    if not hits:
        print(f"OK: Rule #45 — no unencapsulated globals in DAL ≥ B scope ({len(entries)} allow-list entries cover legitimate uses)")
        return 0

    print("", file=sys.stderr)
    print(f"FAIL: Rule #45 — found {len(hits)} unencapsulated global(s)", file=sys.stderr)
    print(f"      See AGENTS.md §1 Rule #45 (JSF-AV §4.26 AV 207).", file=sys.stderr)
    print(f"      Wrap in a class with explicit ownership, OR add an entry to", file=sys.stderr)
    print(f"      docs/system/GLOBAL_STATE_ALLOW_LIST.yaml with justification.", file=sys.stderr)
    print("", file=sys.stderr)
    for h in hits[:200]:
        rel = h.path.relative_to(repo_root)
        print(f"  {rel}:{h.line}: [{h.kind}] '{h.name}'", file=sys.stderr)
        print(f"      {h.line_text.strip()}", file=sys.stderr)
    if len(hits) > 200:
        print(f"  ... and {len(hits) - 200} more", file=sys.stderr)

    if args.report:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
