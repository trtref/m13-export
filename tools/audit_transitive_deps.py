#!/usr/bin/env python3
"""J-R7.6.1 — Audit transitive_deps in .deps.yaml against actual #include chains.

For every flight_optional algorithm, scans the .cpp + .hpp for
``#include "jihad/..."`` directives and checks that every included
jihad header whose backing .cpp is *not* flight_essential is listed
in ``transitive_deps``.

Modes:
    --check   exit 0 if clean, exit 1 with details on gaps
    --report  human-readable table to stdout
    --json    machine-readable JSON

@req SR-DEPS-AUDIT-001
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_CPP = REPO_ROOT / "core_cpp"
SRC_ROOT = CORE_CPP / "src"
INCLUDE_ROOT = CORE_CPP / "include"

_INCLUDE_RE = re.compile(r'#include\s+"jihad/([^"]+)"')

_HEADER_TO_SRC: Dict[str, str] = {}
_CATEGORY_CACHE: Dict[str, str] = {}


def _build_header_to_src_map() -> None:
    if _HEADER_TO_SRC:
        return
    for cpp in SRC_ROOT.rglob("*.cpp"):
        rel = cpp.relative_to(CORE_CPP)
        stem = cpp.stem
        parent = cpp.parent.relative_to(SRC_ROOT)
        hpp_candidates = [
            f"jihad/{parent}/{stem}.hpp",
            f"jihad/{parent}/{stem}.h",
        ]
        for hpp in hpp_candidates:
            _HEADER_TO_SRC[hpp] = str(rel)


def _load_category(cpp_path: Path) -> Optional[str]:
    key = str(cpp_path)
    if key in _CATEGORY_CACHE:
        return _CATEGORY_CACHE[key]

    yaml_path = cpp_path.with_suffix(".deps.yaml")
    if not yaml_path.is_file():
        first_lines = []
        if cpp_path.is_file():
            with open(cpp_path, "r", encoding="utf-8", errors="replace") as f:
                first_lines = [f.readline() for _ in range(30)]
        for line in first_lines:
            if "CATEGORY:" in line:
                cat = line.split("CATEGORY:")[-1].strip()
                _CATEGORY_CACHE[key] = cat
                return cat
        return None

    import yaml
    with open(yaml_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    cat = data.get("category", None)
    _CATEGORY_CACHE[key] = cat
    return cat


def _collect_includes(file_path: Path) -> Set[str]:
    if not file_path.is_file():
        return set()
    includes: Set[str] = set()
    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = _INCLUDE_RE.search(line)
            if m:
                includes.add(f"jihad/{m.group(1)}")
    return includes


def _resolve_header_to_cpp(header: str) -> Optional[str]:
    _build_header_to_src_map()
    return _HEADER_TO_SRC.get(header)


def _get_declared_deps(yaml_path: Path) -> Set[str]:
    if not yaml_path.is_file():
        return set()
    import yaml
    with open(yaml_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    deps = data.get("transitive_deps", []) or []
    return {d["path"] for d in deps if isinstance(d, dict) and "path" in d}


def _flight_essential_cpps() -> Set[str]:
    result: Set[str] = set()
    for cpp in SRC_ROOT.rglob("*.cpp"):
        cat = _load_category(cpp)
        if cat == "flight_essential":
            result.add(str(cpp.relative_to(CORE_CPP)))
    return result


def audit_manifest(yaml_path: Path) -> List[Dict[str, str]]:
    import yaml
    with open(yaml_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    category = data.get("category", "")
    if category != "flight_optional":
        return []

    sources = data.get("sources", []) or []
    declared_deps = _get_declared_deps(yaml_path)
    essentials = _flight_essential_cpps()

    all_includes: Set[str] = set()
    for src in sources:
        src_path = CORE_CPP.parent / src if isinstance(src, str) else None
        if src_path and src_path.is_file():
            all_includes |= _collect_includes(src_path)
            hpp = src_path.with_suffix(".hpp")
            if not hpp.is_file():
                hpp_name = src_path.stem
                hpp_dir = src_path.parent.relative_to(SRC_ROOT)
                hpp = INCLUDE_ROOT / "jihad" / hpp_dir / f"{hpp_name}.hpp"
            all_includes |= _collect_includes(hpp)

    own_sources_raw = {s for s in sources if isinstance(s, str)}
    own_sources_normalized: Set[str] = set()
    for s in own_sources_raw:
        if s.startswith("core_cpp/"):
            own_sources_normalized.add(s[len("core_cpp/"):])
        own_sources_normalized.add(s)

    declared_normalized: Set[str] = set()
    for d in declared_deps:
        if d.startswith("core_cpp/"):
            declared_normalized.add(d[len("core_cpp/"):])
        declared_normalized.add(d)

    gaps: List[Dict[str, str]] = []
    for header in sorted(all_includes):
        backing_cpp = _resolve_header_to_cpp(header)
        if backing_cpp is None:
            continue
        if backing_cpp in essentials:
            continue
        if backing_cpp in declared_normalized:
            continue
        if backing_cpp in own_sources_normalized:
            continue
        src_rel = str(yaml_path.relative_to(SRC_ROOT))
        gaps.append({
            "manifest": src_rel,
            "algorithm": data.get("algorithm", "?"),
            "missing_dep": backing_cpp,
            "included_header": header,
        })

    return gaps


def audit_all() -> List[Dict[str, str]]:
    all_gaps: List[Dict[str, str]] = []
    for yaml_path in sorted(SRC_ROOT.rglob("*.deps.yaml")):
        all_gaps.extend(audit_manifest(yaml_path))
    return all_gaps


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit transitive_deps in .deps.yaml")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--report", action="store_true")
    group.add_argument("--json", action="store_true")
    args = parser.parse_args()

    gaps = audit_all()

    if args.json:
        print(json.dumps(gaps, indent=2))
        return 1 if gaps else 0

    if args.report:
        if not gaps:
            print("OK: all transitive_deps are consistent with #include chains.")
            return 0
        print(f"GAPS FOUND: {len(gaps)}\n")
        print(f"{'Manifest':<45} {'Algorithm':<30} {'Missing dep':<50} {'Header'}")
        print("-" * 160)
        for g in gaps:
            print(f"{g['manifest']:<45} {g['algorithm']:<30} {g['missing_dep']:<50} {g['included_header']}")
        return 1

    if args.check:
        if gaps:
            print(f"FAIL: {len(gaps)} missing transitive_deps:")
            for g in gaps:
                print(f"  {g['algorithm']}: needs {g['missing_dep']} (via {g['included_header']})")
            return 1
        print("OK: transitive_deps audit clean.")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
