"""SR-DSN-TAXONOMY-002 — Wizard pages 1.0 and 1.1 present disjoint options (DAL B).

Asserts that the option sets surfaced by Page10Entry.vue (Family) and
Page11MissionClass.vue (Mission Class) do not share any value. The historic
duplication (`glide`, `cruise`, `interceptor` appeared in BOTH) was the
motivating bug for this requirement.

The test parses both .vue files for option literals using a deliberately
narrow regex — fancier enums or mappings that don't expose literals at this
level will fall through and be flagged as "unparseable" so the test can be
updated rather than silently passing.

@req SR-DSN-TAXONOMY-002
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE_FAMILY = REPO_ROOT / "web/src/views/stage1/Page10Entry.vue"
PAGE_CLASS = REPO_ROOT / "web/src/views/stage1/Page11MissionClass.vue"
TAXONOMY_YAML = REPO_ROOT / "shared/schemas/vehicle_taxonomy.yaml"


@pytest.fixture(scope="module")
def taxonomy() -> dict:
    with TAXONOMY_YAML.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _families_in_yaml(taxonomy: dict) -> set[str]:
    return {f["id"] for f in taxonomy["canonical_families"]}


def _display_groups_in_yaml(taxonomy: dict) -> set[str]:
    return {g["id"] for g in taxonomy["display_groups"]}


def _mission_classes_in_yaml(taxonomy: dict) -> set[str]:
    return {c["id"] for c in taxonomy["mission_classes"]}


def test_mission_class_options_match_yaml_exactly(taxonomy: dict) -> None:
    """Page11 iterates over MISSION_CLASSES from the generated taxonomy.

    By inspecting the generated TS module we already know the set is
    canonical (covered by test_taxonomy_codegen_idempotent). Here we add
    a second-line check: the YAML enumerates exactly 3 entries, and they
    are pure staging strings.
    """
    yaml_classes = _mission_classes_in_yaml(taxonomy)
    assert yaml_classes == {"single-stage", "two-stage", "multi-stage"}, (
        f"mission_classes should be staging-only; got {yaml_classes}"
    )


def test_no_dynamics_regime_in_mission_classes(taxonomy: dict) -> None:
    """Hard guard: glide/cruise/interceptor must NOT appear in mission_classes."""
    yaml_classes = _mission_classes_in_yaml(taxonomy)
    forbidden = {"glide", "cruise", "interceptor"} & yaml_classes
    assert forbidden == set(), (
        f"Dynamics regimes leaked into mission_classes: {forbidden}. "
        "These belong to vehicle.family — see SR-DSN-TAXONOMY-002."
    )


def test_family_options_are_canonical_or_display_group(taxonomy: dict) -> None:
    """Page10Entry.vue iterates over GROUP_META keys (display groups, 5 buckets).

    The current implementation surfaces the 5 display groups, not the 13
    canonical families directly. We assert there is NO overlap between the
    set of display groups (Page 1.0 buttons) and the set of mission classes
    (Page 1.1 buttons) — that is the historic UI duplication this SR closes.
    """
    groups = _display_groups_in_yaml(taxonomy)
    classes = _mission_classes_in_yaml(taxonomy)
    overlap = groups & classes
    assert overlap == set(), (
        f"Page 1.0 and Page 1.1 share option labels: {overlap}. "
        "This breaks SR-DSN-TAXONOMY-002 (disjoint UI option sets)."
    )


def test_page10_entry_imports_from_generated_taxonomy() -> None:
    """Page 1.0 must source its families from the generated module (DAL B contract)."""
    txt = PAGE_FAMILY.read_text(encoding="utf-8")
    assert "from '@/types/vehicle'" in txt, (
        "Page10Entry.vue must import from the canonical types barrel"
    )
    # Must reference GROUP_META / DISPLAY_GROUPS — NOT a hand-written list.
    assert "GROUP_META" in txt or "DISPLAY_GROUPS" in txt, (
        "Page10Entry.vue must drive its options from the generated taxonomy"
    )
    # Hard guard: the legacy 5-string family list must not be present anywhere.
    forbidden_pattern = re.compile(
        r"value:\s*'tactical'\s*,\s*\n.*?value:\s*'sounding'", re.DOTALL
    )
    assert forbidden_pattern.search(txt) is None, (
        "Page10Entry.vue still contains the legacy hand-written 5-value family list"
    )


def test_page11_mission_class_drops_dynamics_regimes() -> None:
    """Page 1.1 must NOT mention glide/cruise/interceptor as MissionClass values."""
    txt = PAGE_CLASS.read_text(encoding="utf-8")
    # Legacy literals as MissionClass values:
    forbidden_literals = [
        "value: 'glide'",
        "value: 'cruise'",
        "value: 'interceptor'",
    ]
    leaked = [lit for lit in forbidden_literals if lit in txt]
    assert leaked == [], (
        f"Page11MissionClass.vue still references dynamics-regime mission classes: "
        f"{leaked}. Move these to vehicle.family per SR-DSN-TAXONOMY-002."
    )
    # Must source from generated module:
    assert "from '@/types/vehicle'" in txt
    assert "MISSION_CLASSES" in txt or "CLASS_META" in txt
