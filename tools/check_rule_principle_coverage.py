#!/usr/bin/env python3
"""Prove that seven-principle navigation preserves every canonical rule."""

from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path

import yaml

from rule_principles import (
    MANIFEST_REL,
    PRINCIPLES_REL,
    RulePrincipleConfigError,
    load_manifest,
    load_principles,
)


ROOT = Path(__file__).resolve().parent.parent
AGENTS_REL = Path("AGENTS.md")
CONTEXT_REL = Path("docs/system/RULES/_CONTEXT_MAP.yaml")
LOADER_REL = Path("tools/rules_for_paths.py")
RULES_REL = Path("docs/system/RULES")

EXPECTED_PRINCIPLE_IDS = [f"P{number}" for number in range(1, 8)]
EXPECTED_ALWAYS_LOAD = [11, 13, 15, 20, 120]
EXPECTED_AUTHORITIES = {
    "classification_role": "navigation_only",
    "rule_authority": "docs/system/RULES/rule_NN_*.md",
    "manifest_authority": str(MANIFEST_REL),
    "loading_authority": str(CONTEXT_REL),
}
REQUIRED_INVARIANTS = (
    "preserve_rule_ids",
    "every_manifest_rule_exactly_once",
    "principle_does_not_change_enforcement",
    "principle_does_not_change_context_loading",
    "cross_principle_relations_stay_in_rule_files",
)

_PRINCIPLE_HEADING = re.compile(r"^### Principle (P\d+)\b", re.MULTILINE)
_RULE_LINK = re.compile(r"`docs/system/RULES/rule_(\d+)_[^`\n]+\.md`")


def _load_context(root: Path, issues: list[str]) -> dict:
    path = root / CONTEXT_REL
    if not path.is_file():
        issues.append(f"{CONTEXT_REL}: missing loading authority")
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        issues.append(f"{CONTEXT_REL}: malformed YAML: {exc}")
        return {}
    return data if isinstance(data, dict) else {}


def audit(root: Path = ROOT) -> dict[str, object]:
    """Return coverage and loader-isolation findings without mutation."""
    issues: list[str] = []

    try:
        manifest = load_manifest(root)
    except RulePrincipleConfigError as exc:
        issues.append(str(exc))
        manifest = {}

    try:
        data = load_principles(root)
    except RulePrincipleConfigError as exc:
        issues.append(str(exc))
        data = {}

    if data.get("schema_version") != 1:
        issues.append(f"{PRINCIPLES_REL}: schema_version must be 1")
    for field, expected in EXPECTED_AUTHORITIES.items():
        if data.get(field) != expected:
            issues.append(
                f"{PRINCIPLES_REL}: {field} must be {expected!r}"
            )
    if data.get("always_load_rules") != EXPECTED_ALWAYS_LOAD:
        issues.append(
            f"{PRINCIPLES_REL}: always_load_rules must remain "
            f"{EXPECTED_ALWAYS_LOAD}"
        )

    invariants = data.get("invariants")
    if not isinstance(invariants, dict):
        issues.append(f"{PRINCIPLES_REL}: invariants must be a mapping")
        invariants = {}
    for name in REQUIRED_INVARIANTS:
        if invariants.get(name) is not True:
            issues.append(f"{PRINCIPLES_REL}: invariant {name} must be true")

    principles = data.get("principles")
    if not isinstance(principles, list):
        issues.append(f"{PRINCIPLES_REL}: principles must be a list")
        principles = []

    principle_ids: list[str] = []
    classified: list[int] = []
    for position, principle in enumerate(principles, start=1):
        if not isinstance(principle, dict):
            issues.append(
                f"{PRINCIPLES_REL}: principle #{position} must be a mapping"
            )
            continue
        principle_id = principle.get("id")
        if not isinstance(principle_id, str):
            issues.append(
                f"{PRINCIPLES_REL}: principle #{position} has invalid id"
            )
            continue
        principle_ids.append(principle_id)
        for field in ("title_ar", "title_en", "summary_ar"):
            value = principle.get(field)
            if not isinstance(value, str) or not value.strip():
                issues.append(
                    f"{PRINCIPLES_REL}: {principle_id}.{field} is required"
                )
        rules = principle.get("rules")
        if not isinstance(rules, list) or not rules:
            issues.append(
                f"{PRINCIPLES_REL}: {principle_id}.rules must be a non-empty list"
            )
            continue
        if any(not isinstance(number, int) for number in rules):
            issues.append(
                f"{PRINCIPLES_REL}: {principle_id}.rules must contain integers"
            )
            continue
        if principle.get("rule_count") != len(rules):
            issues.append(
                f"{PRINCIPLES_REL}: {principle_id}.rule_count does not match "
                f"its {len(rules)} rules"
            )
        classified.extend(rules)

    if principle_ids != EXPECTED_PRINCIPLE_IDS:
        issues.append(
            f"{PRINCIPLES_REL}: expected exactly ordered principles "
            f"{EXPECTED_PRINCIPLE_IDS}; found {principle_ids}"
        )

    counts = Counter(classified)
    duplicates = sorted(number for number, count in counts.items() if count > 1)
    if duplicates:
        issues.append(
            f"{PRINCIPLES_REL}: rules classified more than once: {duplicates}"
        )
    manifest_ids = set(manifest)
    classified_ids = set(classified)
    missing = sorted(manifest_ids - classified_ids)
    unknown = sorted(classified_ids - manifest_ids)
    if missing:
        issues.append(f"{PRINCIPLES_REL}: manifest rules missing: {missing}")
    if unknown:
        issues.append(f"{PRINCIPLES_REL}: unknown rules not in manifest: {unknown}")

    for number, (stem, _) in sorted(manifest.items()):
        path = root / RULES_REL / f"{stem}.md"
        if not path.is_file():
            issues.append(f"{MANIFEST_REL}: Rule #{number} file missing: {path.name}")

    context = _load_context(root, issues)
    areas = context.get("areas")
    if not isinstance(areas, dict):
        areas = {}
    always_area = areas.get("always")
    if not isinstance(always_area, dict):
        always_area = {}
    always = always_area.get("rules")
    if always != EXPECTED_ALWAYS_LOAD:
        issues.append(
            f"{CONTEXT_REL}: areas.always.rules must remain "
            f"{EXPECTED_ALWAYS_LOAD}; found {always}"
        )

    loader = root / LOADER_REL
    if not loader.is_file():
        issues.append(f"{LOADER_REL}: missing contextual loader")
    else:
        loader_text = loader.read_text(encoding="utf-8")
        if "_CONTEXT_MAP.yaml" not in loader_text:
            issues.append(f"{LOADER_REL}: no longer loads {CONTEXT_REL.name}")
        if "_PRINCIPLES.yaml" in loader_text or "rule_principles" in loader_text:
            issues.append(
                f"{LOADER_REL}: principle navigation must not influence loading"
            )

    agents = root / AGENTS_REL
    if not agents.is_file():
        issues.append(f"{AGENTS_REL}: missing")
        agents_text = ""
    else:
        agents_text = agents.read_text(encoding="utf-8")
        if f"`{PRINCIPLES_REL}`" not in agents_text:
            issues.append(f"{AGENTS_REL}: missing principle-map pointer")
    headings = _PRINCIPLE_HEADING.findall(agents_text)
    if headings != EXPECTED_PRINCIPLE_IDS:
        issues.append(
            f"{AGENTS_REL}: expected seven ordered principle headings; "
            f"found {headings}"
        )
    linked_counts = Counter(int(number) for number in _RULE_LINK.findall(agents_text))
    missing_links = sorted(manifest_ids - set(linked_counts))
    duplicate_links = sorted(
        number for number, count in linked_counts.items() if count > 1
    )
    if missing_links:
        issues.append(f"{AGENTS_REL}: rules missing from grouped index: {missing_links}")
    if duplicate_links:
        issues.append(
            f"{AGENTS_REL}: rules repeated in grouped index: {duplicate_links}"
        )

    return {
        "principles": len(principles),
        "manifest_rules": len(manifest),
        "classified_rules": len(classified),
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
        "Rule principle coverage: "
        f"{result['principles']} principles, "
        f"{result['classified_rules']}/{result['manifest_rules']} classified, "
        f"{len(issues)} issue(s)"
    )
    for issue in issues:
        print(f"ERROR: {issue}")
    if args.check and issues:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
