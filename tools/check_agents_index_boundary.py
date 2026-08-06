#!/usr/bin/env python3
"""Keep AGENTS.md a compact index and RULES/ the canonical detail source."""

from __future__ import annotations

import argparse
import re
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
AGENTS_REL = Path("AGENTS.md")
RULES_REL = Path("docs/system/RULES")
MAX_AGENTS_LINES = 500

REQUIRED_DETAIL_POINTERS = (
    RULES_REL / "_PRINCIPLES.yaml",
    RULES_REL / "_ENFORCEMENT.yaml",
    RULES_REL / "_CHECKLIST.md",
    RULES_REL / "_PARITY_AND_HOT_PATH.md",
    RULES_REL / "_WORKFLOW_AND_COMMUNICATION.md",
    RULES_REL / "_REPOSITORY_CONVENTIONS.md",
)

_RAW_RULE_HEADER = re.compile(r"^###\s+Rule\s+#\d+\b", re.MULTILINE)
_RULE_LINK = re.compile(
    r"`(docs/system/RULES/rule_(\d+)_[^`\n]+\.md)`"
)
_RULE_FILE = re.compile(r"^rule_(\d+)_.*\.md$")
_STALE_MIRROR_PHRASES = (
    "The canonical source remains `AGENTS.md`; this file is a mirror.",
)


def audit(root: Path = ROOT) -> dict[str, object]:
    """Return index/detail boundary findings without mutating the tree."""
    issues: list[str] = []
    agents = root / AGENTS_REL
    rules_dir = root / RULES_REL

    if not agents.is_file():
        issues.append(f"{AGENTS_REL}: missing compact rule index")
        agents_text = ""
    else:
        agents_text = agents.read_text(encoding="utf-8")
        line_count = len(agents_text.splitlines())
        if line_count > MAX_AGENTS_LINES:
            issues.append(
                f"{AGENTS_REL}: {line_count} lines exceeds compact-index "
                f"limit {MAX_AGENTS_LINES}"
            )
        match = _RAW_RULE_HEADER.search(agents_text)
        if match:
            line_number = agents_text.count("\n", 0, match.start()) + 1
            issues.append(
                f"{AGENTS_REL}:{line_number}: detailed Rule block is forbidden; "
                f"move it to {RULES_REL}"
            )

    for rel in REQUIRED_DETAIL_POINTERS:
        if f"`{rel}`" not in agents_text:
            issues.append(f"{AGENTS_REL}: missing detail pointer `{rel}`")
        if not (root / rel).is_file():
            issues.append(f"{rel}: missing canonical detail file")

    linked_paths: dict[int, list[Path]] = defaultdict(list)
    for match in _RULE_LINK.finditer(agents_text):
        rel = Path(match.group(1))
        number = int(match.group(2))
        linked_paths[number].append(rel)
        if not (root / rel).is_file():
            issues.append(f"{AGENTS_REL}: broken rule link `{rel}`")

    canonical_paths: dict[int, list[Path]] = defaultdict(list)
    if not rules_dir.is_dir():
        issues.append(f"{RULES_REL}: missing canonical rules directory")
    else:
        for path in sorted(rules_dir.glob("rule_*.md")):
            match = _RULE_FILE.match(path.name)
            if not match:
                continue
            number = int(match.group(1))
            rel = path.relative_to(root)
            canonical_paths[number].append(rel)
            text = path.read_text(encoding="utf-8")
            for phrase in _STALE_MIRROR_PHRASES:
                if phrase in text:
                    issues.append(
                        f"{rel}: stale AGENTS-as-canonical mirror header"
                    )
                    break

    for number, paths in sorted(canonical_paths.items()):
        if len(paths) > 1:
            joined = ", ".join(str(path) for path in paths)
            issues.append(f"Rule #{number}: duplicate canonical files: {joined}")
        for path in paths:
            if path not in linked_paths.get(number, []):
                issues.append(
                    f"{AGENTS_REL}: canonical rule missing from index `{path}`"
                )

    for number, paths in sorted(linked_paths.items()):
        if len(paths) > 1:
            joined = ", ".join(str(path) for path in paths)
            issues.append(f"{AGENTS_REL}: Rule #{number} linked more than once: {joined}")

    return {
        "agents_lines": len(agents_text.splitlines()),
        "canonical_rule_files": sum(len(paths) for paths in canonical_paths.values()),
        "linked_rule_files": sum(len(paths) for paths in linked_paths.values()),
        "issues": issues,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail on findings")
    mode.add_argument("--report", action="store_true", help="report only")
    args = parser.parse_args()

    result = audit()
    issues = result["issues"]
    assert isinstance(issues, list)
    print(
        "AGENTS index boundary: "
        f"{result['agents_lines']} lines, "
        f"{result['linked_rule_files']} index links, "
        f"{result['canonical_rule_files']} canonical rule files, "
        f"{len(issues)} issue(s)"
    )
    for issue in issues:
        print(f"ERROR: {issue}")

    if args.check and issues:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
