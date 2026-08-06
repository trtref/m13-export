#!/usr/bin/env python3
"""Resolve which rule files to load for a given set of changed paths.

Usage:
    python3 tools/rules_for_paths.py path1 [path2 ...]
    python3 tools/rules_for_paths.py $(git diff --name-only HEAD)

Prints rule file paths (relative to repo root) to stdout, one per line.
The union of rules from all matching areas is printed, deduplicated,
sorted by rule number.

Designed to be cheap so an AI agent can call it before reading rule files.
"""
from __future__ import annotations

import fnmatch
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP_PATH = ROOT / "docs" / "system" / "RULES" / "_CONTEXT_MAP.yaml"
RULES_DIR = ROOT / "docs" / "system" / "RULES"


def parse_yaml_minimal(text: str) -> dict:
    """Tiny YAML parser for the subset we use (no PyYAML dep).
    Handles: top-level keys, nested dicts, lists with - prefix, inline [a, b].
    """
    # Use PyYAML if available (more robust)
    try:
        import yaml  # type: ignore
        return yaml.safe_load(text) or {}
    except ImportError:
        pass
    raise SystemExit("PyYAML required: pip install pyyaml")


def load_map() -> dict:
    data = parse_yaml_minimal(MAP_PATH.read_text(encoding="utf-8"))
    return data.get("areas", {}) or {}


def pattern_matches(pattern: str, path: str) -> bool:
    """Match a path against a glob pattern.

    Supports `**` (any depth, including zero) and `*` (single segment).
    Treats a trailing `dir/**` as a prefix match (dir + anything inside).
    """
    p = pattern.replace("\\", "/").rstrip("/")
    s = path.replace("\\", "/")

    # Special-case: pattern ends with /** — prefix match on directory
    if p.endswith("/**"):
        prefix = p[:-3]
        return s == prefix or s.startswith(prefix + "/")

    # Build a regex
    # `**` -> `.*` (matches across /), `*` -> `[^/]*`, escape other regex chars
    out = []
    i = 0
    while i < len(p):
        if p[i:i + 2] == "**":
            out.append(".*")
            i += 2
        elif p[i] == "*":
            out.append("[^/]*")
            i += 1
        elif p[i] in ".+?()[]{}|^$\\":
            out.append("\\" + p[i])
            i += 1
        else:
            out.append(p[i])
            i += 1
    regex = "".join(out)
    return re.fullmatch(regex, s) is not None


def resolve_rules(paths: list[str], areas: dict) -> list[int]:
    matched_rule_ids: set[int] = set()
    for path in paths:
        p = path.replace("\\", "/")
        for area_name, area in areas.items():
            patterns = area.get("file_patterns", []) or []
            for pat in patterns:
                if pattern_matches(pat, p):
                    for r in area.get("rules", []) or []:
                        matched_rule_ids.add(int(r))
                    break  # one pattern match is enough for this area
    return sorted(matched_rule_ids)


def rule_files_for_ids(rule_ids: list[int]) -> list[Path]:
    files = []
    for rid in rule_ids:
        # find rule_NN_*.md
        matches = sorted(RULES_DIR.glob(f"rule_{rid:02d}_*.md"))
        if matches:
            files.append(matches[0])
        else:
            print(f"# WARN: no file for rule #{rid}", file=sys.stderr)
    return files


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    areas = load_map()
    rule_ids = resolve_rules(argv[1:], areas)
    files = rule_files_for_ids(rule_ids)
    for f in files:
        try:
            rel = f.relative_to(ROOT)
        except ValueError:
            rel = f
        print(rel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
