"""Unit tests for `tools/check_json_schema_ts_parity.py` (Rule #59 + Rule #64).

The gate guards the json_schema_ts cross-language boundary: the catalog schema
`universal_spec_v2.json` ↔ its TS mirror `RocketYamlV2` in rocket.ts. It
compares the schema's top-level `properties` keys against the interface field
names and flags drift in either direction (allow-list for intentional gaps).

Rule #59 case classes:
  1. extract_schema_properties — top-level keys only
  2. extract_ts_interface_fields — strips `?`, returns field names
  3. extract_ts_interface_fields — brace walker ignores nested object keys
  4. extract_ts_interface_fields — missing interface raises (contract broken)
  5. negative: schema-only property → drift issue
  6. negative: ts-only field → drift issue
  7. positive: equal sets → ok, zero issues
  8. allow-list: schema_only entry suppresses the drift
  9. CLI --check exit 0 on the (now-clean) live repo + --json shape (live smoke)
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_json_schema_ts_parity as gate  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_json_schema_ts_parity.py"

_SCHEMA_AB = json.dumps(
    {
        "type": "object",
        "properties": {"alpha": {"type": "object"}, "beta": {"type": "string"}},
    }
)


def _write(p: Path, text: str) -> Path:
    p.write_text(text, encoding="utf-8")
    return p


# 1 ─────────────────────────────────────────────────────────────────────────
def test_extract_schema_properties_top_level_only():
    text = json.dumps(
        {
            "properties": {
                "meta": {"type": "object", "properties": {"id": {"type": "string"}}},
                "geometry": {"type": "object"},
            }
        }
    )
    props = gate.extract_schema_properties(text)
    assert props == {"meta", "geometry"}  # NOT 'id' (nested)


# 2 ─────────────────────────────────────────────────────────────────────────
def test_extract_ts_fields_strips_optional_marker():
    ts = "export interface Foo {\n  meta?: Meta\n  geometry: Geo\n}\n"
    assert gate.extract_ts_interface_fields(ts, "Foo") == {"meta", "geometry"}


# 3 ─────────────────────────────────────────────────────────────────────────
def test_extract_ts_fields_ignores_nested_object_literal_keys():
    ts = (
        "export interface Foo {\n"
        "  meta?: Meta\n"
        "  launch?: {\n"
        "    inner_key?: number\n"  # depth-2, must NOT be returned
        "  }\n"
        "  geometry?: Geo\n"
        "}\n"
    )
    assert gate.extract_ts_interface_fields(ts, "Foo") == {
        "meta",
        "launch",
        "geometry",
    }


# 4 ─────────────────────────────────────────────────────────────────────────
def test_extract_ts_fields_missing_interface_raises():
    try:
        gate.extract_ts_interface_fields("export interface Other {}\n", "Foo")
    except ValueError as exc:
        assert "Foo" in str(exc)
    else:
        raise AssertionError("expected ValueError for missing interface")


# 5 ─────────────────────────────────────────────────────────────────────────
def test_negative_schema_only_drift_detected(tmp_path):
    schema = _write(tmp_path / "s.json", _SCHEMA_AB)
    ts = _write(
        tmp_path / "r.ts", "export interface Foo {\n  alpha?: A\n}\n"
    )  # missing 'beta'
    res = gate.run_checks(schema_path=schema, ts_path=ts, interface="Foo")
    assert res["ok"] is False
    assert res["schema_only"] == ["beta"]
    assert any("beta" in i for i in res["issues"])


# 6 ─────────────────────────────────────────────────────────────────────────
def test_negative_ts_only_drift_detected(tmp_path):
    schema = _write(tmp_path / "s.json", _SCHEMA_AB)
    ts = _write(
        tmp_path / "r.ts",
        "export interface Foo {\n  alpha?: A\n  beta?: B\n  ghost?: G\n}\n",
    )
    res = gate.run_checks(schema_path=schema, ts_path=ts, interface="Foo")
    assert res["ok"] is False
    assert res["ts_only"] == ["ghost"]


# 7 ─────────────────────────────────────────────────────────────────────────
def test_positive_clean_when_sets_equal(tmp_path):
    schema = _write(tmp_path / "s.json", _SCHEMA_AB)
    ts = _write(
        tmp_path / "r.ts", "export interface Foo {\n  alpha?: A\n  beta?: B\n}\n"
    )
    res = gate.run_checks(schema_path=schema, ts_path=ts, interface="Foo")
    assert res["ok"] is True
    assert res["issues"] == []
    assert res["schema_property_count"] == 2 and res["ts_field_count"] == 2


# 8 ─────────────────────────────────────────────────────────────────────────
def test_allow_list_schema_only_suppresses_drift(tmp_path, monkeypatch):
    schema = _write(tmp_path / "s.json", _SCHEMA_AB)
    ts = _write(tmp_path / "r.ts", "export interface Foo {\n  alpha?: A\n}\n")
    allow = _write(
        tmp_path / "allow.yaml",
        "entries:\n  - property: beta\n    side: schema_only\n"
        "    rationale: deliberately not mirrored\n",
    )
    monkeypatch.setattr(gate, "ALLOW_LIST", allow)
    res = gate.run_checks(schema_path=schema, ts_path=ts, interface="Foo")
    assert res["ok"] is True
    assert res["allow_listed"] == 1


# 9 ─────────────────────────────────────────────────────────────────────────
def test_cli_check_clean_on_live_repo_and_json_shape():
    # The founding session fixed the only drift, so --check must exit 0.
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, f"live repo --check not clean:\n{r.stdout}\n{r.stderr}"

    j = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
    )
    payload = json.loads(j.stdout)
    assert payload["ok"] is True
    assert payload["schema_property_count"] == payload["ts_field_count"]
    assert payload["schema_property_count"] >= 16  # v2 catalog schema
