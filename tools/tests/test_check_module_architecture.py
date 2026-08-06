from __future__ import annotations

from pathlib import Path

import yaml

from tools.check_module_architecture import audit


def _fixture(tmp_path: Path) -> tuple[Path, Path, dict]:
    server = tmp_path / "server"
    server.mkdir()
    (server / "a.py").write_text("from . import b\nVALUE = 'aaaaaaaaaa'\n", encoding="utf-8")
    (server / "b.py").write_text("from . import a\n", encoding="utf-8")
    size_a = (server / "a.py").stat().st_size
    payload = {
        "schema_version": 1,
        "scope": "server",
        "new_module_max_bytes": 24,
        "legacy_oversized_modules": {"a.py": size_a},
        "import_cycle_ratchet": {
            "max_cyclic_modules": 2,
            "acknowledged_components": [["a", "b"]],
        },
    }
    baseline = tmp_path / "baseline.yaml"
    baseline.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return baseline, server, payload


def test_valid_ratchet_passes(tmp_path: Path) -> None:
    baseline, _server, _payload = _fixture(tmp_path)
    assert audit(tmp_path, baseline) == []


def test_new_oversized_module_is_rejected(tmp_path: Path) -> None:
    baseline, server, _payload = _fixture(tmp_path)
    (server / "large.py").write_text("x = '" + "z" * 80 + "'\n", encoding="utf-8")
    assert any("unapproved oversized" in item for item in audit(tmp_path, baseline))


def test_legacy_module_growth_is_rejected(tmp_path: Path) -> None:
    baseline, server, _payload = _fixture(tmp_path)
    with (server / "a.py").open("a", encoding="utf-8") as stream:
        stream.write("MORE = True\n")
    assert any("grew beyond" in item for item in audit(tmp_path, baseline))


def test_legacy_module_shrink_requires_lower_cap(tmp_path: Path) -> None:
    baseline, server, _payload = _fixture(tmp_path)
    (server / "a.py").write_text("from . import b\n", encoding="utf-8")
    assert any("lower stale ratchet" in item for item in audit(tmp_path, baseline))


def test_new_cycle_is_rejected(tmp_path: Path) -> None:
    baseline, server, payload = _fixture(tmp_path)
    (server / "c.py").write_text("from . import d\n", encoding="utf-8")
    (server / "d.py").write_text("from . import c\n", encoding="utf-8")
    payload["new_module_max_bytes"] = 100
    baseline.write_text(yaml.safe_dump(payload), encoding="utf-8")
    assert any("new or expanded import cycle" in item for item in audit(tmp_path, baseline))


def test_baseline_cap_cannot_increase_against_base(tmp_path: Path) -> None:
    baseline, _server, payload = _fixture(tmp_path)
    base_text = yaml.safe_dump(payload)
    payload["legacy_oversized_modules"]["a.py"] += 1
    baseline.write_text(yaml.safe_dump(payload), encoding="utf-8")
    findings = audit(tmp_path, baseline, base_baseline_text=base_text)
    assert any("legacy cap increased" in item for item in findings)


def test_new_legacy_exemption_is_rejected_against_base(tmp_path: Path) -> None:
    baseline, server, payload = _fixture(tmp_path)
    base_text = yaml.safe_dump(payload)
    (server / "c.py").write_text("x = '" + "z" * 40 + "'\n", encoding="utf-8")
    payload["legacy_oversized_modules"]["c.py"] = (server / "c.py").stat().st_size
    baseline.write_text(yaml.safe_dump(payload), encoding="utf-8")
    assert any(
        "new legacy oversized exemption" in item
        for item in audit(tmp_path, baseline, base_baseline_text=base_text)
    )


def test_live_repository_ratchet_passes() -> None:
    root = Path(__file__).resolve().parents[2]
    baseline = root / "docs/system/MODULE_ARCHITECTURE_BASELINE.yaml"
    assert audit(root, baseline) == []
