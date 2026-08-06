from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "tools" / "evidence_provenance.py"
SPEC = importlib.util.spec_from_file_location("evidence_provenance", MODULE)
assert SPEC is not None and SPEC.loader is not None
provenance = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = provenance
SPEC.loader.exec_module(provenance)


def test_file_hash_changes_with_content(tmp_path: Path):
    path = tmp_path / "input.txt"
    path.write_text("one", encoding="utf-8")
    before = provenance.path_sha256(path)
    path.write_text("two", encoding="utf-8")
    assert provenance.path_sha256(path) != before


def test_tree_hash_covers_relative_path_identity(tmp_path: Path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    (left / "a.txt").write_text("same", encoding="utf-8")
    (right / "b.txt").write_text("same", encoding="utf-8")
    assert provenance.path_sha256(left) != provenance.path_sha256(right)


def test_tree_hash_ignores_build_artifacts(tmp_path: Path):
    root = tmp_path / "tree"
    (root / "build").mkdir(parents=True)
    (root / "source.txt").write_text("stable", encoding="utf-8")
    (root / "build" / "x.bin").write_text("one", encoding="utf-8")
    before = provenance.path_sha256(root)
    (root / "build" / "x.bin").write_text("two", encoding="utf-8")
    assert provenance.path_sha256(root) == before


def test_manifest_rejects_duplicate_input_identity(tmp_path: Path):
    path = tmp_path / "x"
    path.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate provenance input"):
        provenance.build_input_manifest(tmp_path, [path, path])


def test_volatile_normalization_keeps_input_hashes():
    text = (
        "generated_utc: now\n"
        "git_sha: abc\n"
        "dirty_inputs: true\n"
        "inputs:\n  file: deadbeef\n"
    )
    assert provenance.strip_volatile_metadata(text) == "inputs:\n  file: deadbeef"
