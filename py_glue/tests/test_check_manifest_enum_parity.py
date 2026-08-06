"""Unit tests for ``tools/check_manifest_enum_parity.py`` — the
Rule #14 / J-R7.8.2 CI gate.

Locked invariants
-----------------
  * Canonical-only values pass.
  * UI-label values (resolved via the TS lookup table) pass.
  * Unknown values fail with a clear, actionable diagnostic.
  * Tampered manifest values are caught at the record level.
  * The live gate (no synthetic fixtures) reports zero drift on the
    project HEAD.

@req SR-SCHEMA-PARITY-002 (this gate's contract)
@req Rule #14
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_manifest_enum_parity.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "check_manifest_enum_parity", _TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_manifest_enum_parity"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


# ---------------------------------------------------------------------------
# 1. TS label-map parser
# ---------------------------------------------------------------------------

def test_ts_label_map_extracts_keys(tool, tmp_path):
    src = """
    // some preamble
    const FAMILY_LABEL_TO_CANONICAL: Readonly<Record<string, VehicleFamily>> = {
      tactical: 'single_stage_tactical',
      glide: 'hypersonic_glide_vehicle',
    }
    """
    p = tmp_path / "x.ts"
    p.write_text(src, encoding="utf-8")
    keys = tool._load_ts_label_map(p, "FAMILY_LABEL_TO_CANONICAL")
    assert keys == {"tactical", "glide"}


def test_ts_label_map_handles_quoted_keys(tool, tmp_path):
    src = """
    const M = {
      'odd-key': 'foo',
      "another": 'bar',
      plain: 'baz',
    }
    """
    p = tmp_path / "x.ts"
    p.write_text(src, encoding="utf-8")
    keys = tool._load_ts_label_map(p, "M")
    assert "another" in keys
    assert "plain" in keys


def test_ts_label_map_returns_empty_when_const_missing(tool, tmp_path):
    p = tmp_path / "x.ts"
    p.write_text("// empty file", encoding="utf-8")
    assert tool._load_ts_label_map(p, "NOT_THERE") == set()


# ---------------------------------------------------------------------------
# 2. Walk + record-value helpers
# ---------------------------------------------------------------------------

def test_walk_records_returns_list_at_path(tool):
    data = {"rockets": [{"id": "a"}, {"id": "b"}]}
    out = tool._walk_records(data, ("rockets",))
    assert len(out) == 2


def test_walk_records_returns_empty_on_missing(tool):
    assert tool._walk_records({"x": 1}, ("missing",)) == []
    assert tool._walk_records(None, ("x",)) == []


def test_record_value_descends_dotted_path(tool):
    rec = {"id": "a", "spec": {"family": "tactical"}}
    assert tool._record_value(rec, ("spec", "family")) == "tactical"
    assert tool._record_value(rec, ("nonexistent",)) is None


# ---------------------------------------------------------------------------
# 3. End-to-end on a synthetic manifest
# ---------------------------------------------------------------------------

def _make_synthetic_repo(
    tmp_path: Path,
    family_value: str,
) -> tuple[Path, Path]:
    """Build a tiny stand-in for the real repo that the gate can scan."""
    manifest = tmp_path / "web/public/data/rocket_models/index.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({
        "version": 1,
        "rockets": [
            {"id": "Synth1", "name": "Synth1",
             "family": family_value, "config": "tail",
             "stages": 1, "status": "draft", "description": ""},
        ],
    }), encoding="utf-8")

    # Stub the Python canonical module — write a fake one with a known
    # tuple of canonical values.
    canonical = tmp_path / "py_glue/m13_py/server"
    canonical.mkdir(parents=True, exist_ok=True)
    (tmp_path / "py_glue/m13_py").mkdir(parents=True, exist_ok=True)
    (tmp_path / "py_glue/m13_py/__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "py_glue/m13_py/server/__init__.py").write_text("", encoding="utf-8")
    (canonical / "vehicle_taxonomy_generated.py").write_text(
        "CANONICAL_FAMILIES = ('single_stage_tactical', 'hypersonic_glide_vehicle')\n",
        encoding="utf-8",
    )

    # Stub the TS label-map file.
    ts = tmp_path / "web/src/composers/specToDraft.ts"
    ts.parent.mkdir(parents=True, exist_ok=True)
    ts.write_text(
        "const MANIFEST_LABEL_TO_CANONICAL = {\n"
        "  tactical: 'single_stage_tactical',\n"
        "  glide: 'hypersonic_glide_vehicle',\n"
        "}\n",
        encoding="utf-8",
    )
    return manifest, ts


def test_canonical_value_passes(tool, tmp_path, monkeypatch):
    _make_synthetic_repo(tmp_path, family_value="single_stage_tactical")
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    binding = tool.EnumBinding(
        manifest_glob="web/public/data/rocket_models/index.json",
        path=("family",),
        record_root=("rockets",),
        canonical_module="m13_py.server.vehicle_taxonomy_generated",
        canonical_name="CANONICAL_FAMILIES",
        label_map_ts="web/src/composers/specToDraft.ts",
        label_map_const="MANIFEST_LABEL_TO_CANONICAL",
    )
    drifts = tool._scan_binding(binding)
    assert drifts == []


def test_label_mapped_value_passes(tool, tmp_path, monkeypatch):
    _make_synthetic_repo(tmp_path, family_value="tactical")
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    binding = tool.EnumBinding(
        manifest_glob="web/public/data/rocket_models/index.json",
        path=("family",),
        record_root=("rockets",),
        canonical_module="m13_py.server.vehicle_taxonomy_generated",
        canonical_name="CANONICAL_FAMILIES",
        label_map_ts="web/src/composers/specToDraft.ts",
        label_map_const="MANIFEST_LABEL_TO_CANONICAL",
    )
    drifts = tool._scan_binding(binding)
    assert drifts == []


def test_unknown_value_fails(tool, tmp_path, monkeypatch):
    _make_synthetic_repo(tmp_path, family_value="ghost_family")
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    binding = tool.EnumBinding(
        manifest_glob="web/public/data/rocket_models/index.json",
        path=("family",),
        record_root=("rockets",),
        canonical_module="m13_py.server.vehicle_taxonomy_generated",
        canonical_name="CANONICAL_FAMILIES",
        label_map_ts="web/src/composers/specToDraft.ts",
        label_map_const="MANIFEST_LABEL_TO_CANONICAL",
    )
    drifts = tool._scan_binding(binding)
    assert len(drifts) == 1
    assert drifts[0].value == "ghost_family"
    assert drifts[0].record_id == "Synth1"


# ---------------------------------------------------------------------------
# 4. Live gate — project HEAD must be clean
# ---------------------------------------------------------------------------

def test_live_gate_zero_drift(tool):
    """Run the unmodified bindings against the real repo."""
    drifts = tool.run()
    assert drifts == [], (
        "Rule #14 manifest enum parity drift found in HEAD:\n"
        + "\n".join(
            f"  [{d.manifest}] {d.field}=`{d.value}` (record `{d.record_id}`)"
            for d in drifts
        )
    )
