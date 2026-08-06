"""Tests for the AGENTS compact-index boundary gate."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import build_rules_index  # noqa: E402
import check_agents_index_boundary as gate  # noqa: E402


def _write_clean_tree(tmp_path: Path) -> tuple[Path, Path]:
    rules = tmp_path / gate.RULES_REL
    rules.mkdir(parents=True)
    rule = rules / "rule_01_example.md"
    rule.write_text(
        "> Canonical detailed rule for selective loading.\n\n"
        "### Rule #1 — Example\n",
        encoding="utf-8",
    )
    for rel in gate.REQUIRED_DETAIL_POINTERS:
        path = tmp_path / rel
        path.write_text("# Canonical detail\n", encoding="utf-8")
    agents = tmp_path / gate.AGENTS_REL
    pointers = "\n".join(f"`{rel}`" for rel in gate.REQUIRED_DETAIL_POINTERS)
    agents.write_text(
        "# AGENTS\n\n"
        f"{pointers}\n\n"
        "- **Rule #1** — Example · "
        "`docs/system/RULES/rule_01_example.md`\n",
        encoding="utf-8",
    )
    return agents, rule


def test_clean_compact_index_passes(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    assert gate.audit(tmp_path)["issues"] == []


def test_oversized_agents_fails(tmp_path: Path) -> None:
    agents, _ = _write_clean_tree(tmp_path)
    agents.write_text(
        agents.read_text(encoding="utf-8")
        + "\n".join("detail" for _ in range(gate.MAX_AGENTS_LINES)),
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("compact-index limit" in issue for issue in issues)


def test_raw_rule_block_in_agents_fails(tmp_path: Path) -> None:
    agents, _ = _write_clean_tree(tmp_path)
    agents.write_text(
        agents.read_text(encoding="utf-8")
        + "\n### Rule #2 — Detail returned to index\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("detailed Rule block" in issue for issue in issues)


def test_missing_required_detail_pointer_fails(tmp_path: Path) -> None:
    agents, _ = _write_clean_tree(tmp_path)
    missing = gate.REQUIRED_DETAIL_POINTERS[0]
    agents.write_text(
        agents.read_text(encoding="utf-8").replace(f"`{missing}`\n", ""),
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("missing detail pointer" in issue for issue in issues)


def test_broken_rule_link_fails(tmp_path: Path) -> None:
    agents, _ = _write_clean_tree(tmp_path)
    agents.write_text(
        agents.read_text(encoding="utf-8").replace(
            "rule_01_example.md", "rule_01_missing.md"
        ),
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("broken rule link" in issue for issue in issues)


def test_stale_agents_canonical_header_fails(tmp_path: Path) -> None:
    _, rule = _write_clean_tree(tmp_path)
    rule.write_text(
        "> The canonical source remains `AGENTS.md`; this file is a mirror.\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("stale AGENTS-as-canonical" in issue for issue in issues)


def test_duplicate_canonical_rule_number_fails(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    duplicate = tmp_path / gate.RULES_REL / "rule_01_duplicate.md"
    duplicate.write_text("### Rule #1 — Duplicate\n", encoding="utf-8")
    issues = gate.audit(tmp_path)["issues"]
    assert any("duplicate canonical files" in issue for issue in issues)


def test_index_generator_replaces_only_index_block() -> None:
    source = (
        "# Header\n"
        f"{build_rules_index.INDEX_BEGIN_MARKER}\n"
        "- **Rule #1** — Old\n"
        f"{build_rules_index.INDEX_END_MARKER}\n"
        "Tail\n"
    )
    updated = build_rules_index.replace_agents_index(
        source,
        "- **Rule #1** — Current\n",
    )
    assert updated == (
        "# Header\n"
        f"{build_rules_index.INDEX_BEGIN_MARKER}\n\n"
        "- **Rule #1** — Current\n"
        f"\n{build_rules_index.INDEX_END_MARKER}\n"
        "Tail\n"
    )


def test_index_generator_rejects_missing_markers() -> None:
    with pytest.raises(ValueError, match="markers"):
        build_rules_index.replace_agents_index("# AGENTS\n", "index\n")


def test_live_repository_is_clean() -> None:
    result = gate.audit(ROOT)
    assert result["issues"] == [], result["issues"]
