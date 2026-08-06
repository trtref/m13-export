"""Tests for the seven-principle rule-coverage gate."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_rule_principle_coverage as gate  # noqa: E402


RULES_BY_PRINCIPLE = {
    "P1": [1, 11],
    "P2": [2, 13],
    "P3": [3, 15],
    "P4": [4, 20],
    "P5": [5],
    "P6": [6],
    "P7": [7],
}


def _principle_data() -> dict:
    principles = []
    for principle_id, rules in RULES_BY_PRINCIPLE.items():
        principles.append(
            {
                "id": principle_id,
                "title_ar": f"المبدأ {principle_id}",
                "title_en": f"Principle {principle_id}",
                "summary_ar": "ملخص تنظيمي.",
                "rule_count": len(rules),
                "rules": rules,
            }
        )
    return {
        "schema_version": 1,
        **gate.EXPECTED_AUTHORITIES,
        "always_load_rules": gate.EXPECTED_ALWAYS_LOAD,
        "invariants": {
            name: True for name in gate.REQUIRED_INVARIANTS
        },
        "principles": principles,
    }


def _write_principles(root: Path, data: dict) -> None:
    path = root / gate.PRINCIPLES_REL
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _write_clean_tree(tmp_path: Path) -> dict:
    rules_dir = tmp_path / gate.RULES_REL
    rules_dir.mkdir(parents=True)
    all_rules = sorted(
        number
        for numbers in RULES_BY_PRINCIPLE.values()
        for number in numbers
    )
    manifest_lines = []
    for number in all_rules:
        stem = f"rule_{number:02d}_example"
        manifest_lines.append(f"{number}\t{stem}\tExample {number}")
        (rules_dir / f"{stem}.md").write_text(
            f"### Rule #{number} — Example\n",
            encoding="utf-8",
        )
    (tmp_path / gate.MANIFEST_REL).write_text(
        "\n".join(manifest_lines) + "\n",
        encoding="utf-8",
    )

    data = _principle_data()
    _write_principles(tmp_path, data)
    (tmp_path / gate.CONTEXT_REL).write_text(
        "areas:\n"
        "  always:\n"
        "    rules: [11, 13, 15, 20, 120]\n",
        encoding="utf-8",
    )

    tools_dir = tmp_path / "tools"
    tools_dir.mkdir(exist_ok=True)
    (tmp_path / gate.LOADER_REL).write_text(
        'CONTEXT_MAP = "_CONTEXT_MAP.yaml"\n',
        encoding="utf-8",
    )

    agents_lines = [
        "# AGENTS",
        "",
        f"`{gate.PRINCIPLES_REL}`",
        "",
    ]
    for principle in data["principles"]:
        agents_lines.append(
            f"### Principle {principle['id']} — {principle['title_en']}"
        )
        agents_lines.append("")
        for number in principle["rules"]:
            agents_lines.append(
                f"- **Rule #{number}** — Example · "
                f"`docs/system/RULES/rule_{number:02d}_example.md`"
            )
        agents_lines.append("")
    (tmp_path / gate.AGENTS_REL).write_text(
        "\n".join(agents_lines),
        encoding="utf-8",
    )
    return data


def test_clean_seven_principle_map_passes(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    assert gate.audit(tmp_path)["issues"] == []


def test_missing_manifest_rule_classification_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["principles"][0]["rules"].remove(1)
    changed["principles"][0]["rule_count"] -= 1
    _write_principles(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("manifest rules missing: [1]" in issue for issue in issues)


def test_duplicate_rule_across_principles_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["principles"][1]["rules"].append(1)
    changed["principles"][1]["rule_count"] += 1
    _write_principles(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("classified more than once: [1]" in issue for issue in issues)


def test_unknown_rule_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["principles"][6]["rules"].append(999)
    changed["principles"][6]["rule_count"] += 1
    _write_principles(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("unknown rules not in manifest: [999]" in issue for issue in issues)


def test_wrong_principle_order_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["principles"][0], changed["principles"][1] = (
        changed["principles"][1],
        changed["principles"][0],
    )
    _write_principles(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("expected exactly ordered principles" in issue for issue in issues)


def test_declared_rule_count_mismatch_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["principles"][4]["rule_count"] = 99
    _write_principles(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("rule_count does not match" in issue for issue in issues)


def test_context_always_load_change_fails(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    (tmp_path / gate.CONTEXT_REL).write_text(
        "areas:\n  always:\n    rules: [11, 13, 15]\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("areas.always.rules must remain" in issue for issue in issues)


def test_loader_dependency_on_principles_fails(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    (tmp_path / gate.LOADER_REL).write_text(
        'CONTEXT_MAP = "_CONTEXT_MAP.yaml"\n'
        'PRINCIPLES = "_PRINCIPLES.yaml"\n',
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("must not influence loading" in issue for issue in issues)


def test_malformed_principles_yaml_fails(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    (tmp_path / gate.PRINCIPLES_REL).write_text(
        "principles: [\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("malformed YAML" in issue for issue in issues)


def test_missing_agents_principle_heading_fails(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    agents = tmp_path / gate.AGENTS_REL
    agents.write_text(
        agents.read_text(encoding="utf-8").replace(
            "### Principle P7",
            "### Group P7",
        ),
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("seven ordered principle headings" in issue for issue in issues)


def test_live_repository_is_clean() -> None:
    result = gate.audit(ROOT)
    assert result["issues"] == [], result["issues"]
