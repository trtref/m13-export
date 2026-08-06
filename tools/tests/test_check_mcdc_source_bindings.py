from __future__ import annotations

import hashlib
from pathlib import Path

import yaml

from tools.check_mcdc_source_bindings import audit


def _fixture(tmp_path: Path) -> tuple[Path, Path, dict]:
    source = tmp_path / "source.cpp"
    source.write_text("bool gate(bool a) { return a; }\n", encoding="utf-8")
    evidence = tmp_path / "matrix.md"
    evidence.write_text("reviewed\n", encoding="utf-8")
    test = tmp_path / "test_source.cpp"
    test.write_text("TEST(Gate, Both) {}\n", encoding="utf-8")
    payload = {
        "schema_version": 1,
        "bindings": [
            {
                "id": "gate",
                "source": "source.cpp",
                "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "evidence": ["matrix.md"],
                "tests": ["test_source.cpp"],
                "review_required_after_change": True,
            }
        ],
    }
    manifest = tmp_path / "bindings.yaml"
    manifest.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return manifest, source, payload


def test_valid_binding_passes(tmp_path: Path) -> None:
    manifest, _source, _payload = _fixture(tmp_path)
    assert audit(tmp_path, manifest) == []


def test_source_edit_invalidates_hash(tmp_path: Path) -> None:
    manifest, source, _payload = _fixture(tmp_path)
    source.write_text("bool gate(bool a) { return !a; }\n", encoding="utf-8")
    assert any("source hash drift" in item for item in audit(tmp_path, manifest))


def test_malformed_hash_is_rejected(tmp_path: Path) -> None:
    manifest, _source, payload = _fixture(tmp_path)
    payload["bindings"][0]["source_sha256"] = "abc"
    manifest.write_text(yaml.safe_dump(payload), encoding="utf-8")
    assert any("64 lowercase hex" in item for item in audit(tmp_path, manifest))


def test_duplicate_id_is_rejected(tmp_path: Path) -> None:
    manifest, _source, payload = _fixture(tmp_path)
    payload["bindings"].append(dict(payload["bindings"][0]))
    manifest.write_text(yaml.safe_dump(payload), encoding="utf-8")
    assert any("duplicate id" in item for item in audit(tmp_path, manifest))


def test_missing_evidence_is_rejected(tmp_path: Path) -> None:
    manifest, _source, payload = _fixture(tmp_path)
    payload["bindings"][0]["evidence"] = ["missing.md"]
    manifest.write_text(yaml.safe_dump(payload), encoding="utf-8")
    assert any("evidence path missing" in item for item in audit(tmp_path, manifest))


def test_review_flag_must_be_true(tmp_path: Path) -> None:
    manifest, _source, payload = _fixture(tmp_path)
    payload["bindings"][0]["review_required_after_change"] = False
    manifest.write_text(yaml.safe_dump(payload), encoding="utf-8")
    assert any("review_required_after_change" in item for item in audit(tmp_path, manifest))


def test_live_repository_bindings_pass() -> None:
    root = Path(__file__).resolve().parents[2]
    manifest = root / "docs/system/standards/mcdc_source_bindings.yaml"
    assert audit(root, manifest) == []
