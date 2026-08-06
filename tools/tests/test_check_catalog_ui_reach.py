"""Rule #59 tests for Rule #113's catalog-to-UI reach gate."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_catalog_ui_reach as gate  # noqa: E402


def _valid_entry() -> dict[str, object]:
    return {
        "id": "valid",
        "catalog_path": "web/public/data/rocket_models/rocket_canard_warhead_raj/rocket_properties.yaml:damping_units",
        "audience": "operator_authorable",
        "parser_field": "py_glue/m13_py/server/rockets.py:damping_units",
        "runtime_consumer": "py_glue/m13_py/server/presets.py:_damping_units_enum",
        "api_field": "web/src/api/rockets.ts:coefficient_rate_units",
        "ui_component": "web/src/views/stage1/Page17Aerodynamics.vue:damping_coeffs",
        "display_region": "damping table card",
        "source_field": "web/src/api/rockets.ts:coefficient_rate_units_source",
        "stage_binding": "web/src/views/stage1/Page17Aerodynamics.vue:activeStageIdx",
        "tests": ["py_glue/tests/test_damping_wire.py:per_degree"],
        "closed_in_session": "TEST",
    }


def _write_registry(path: Path, entries: list[dict[str, object]]) -> None:
    import yaml

    path.write_text(yaml.safe_dump({"entries": entries}), encoding="utf-8")


def test_negative_missing_required_field() -> None:
    entry = _valid_entry()
    entry.pop("ui_component")
    issues = gate._validate_entry(entry)
    assert any("missing required fields" in issue for issue in issues)


def test_negative_invalid_audience() -> None:
    entry = _valid_entry()
    entry["audience"] = "developer_only"
    issues = gate._validate_entry(entry)
    assert any("invalid audience" in issue for issue in issues)


def test_negative_missing_file_and_fragment() -> None:
    missing = gate._validate_path_ref("x", "api_field", "no/such/file.ts:field")
    assert any("does not exist" in issue for issue in missing)
    no_fragment = gate._validate_path_ref(
        "x", "api_field", "web/src/api/rockets.ts:not_a_real_fragment_113"
    )
    assert any("fragment" in issue and "absent" in issue for issue in no_fragment)


def test_negative_empty_tests() -> None:
    entry = _valid_entry()
    entry["tests"] = []
    issues = gate._validate_entry(entry)
    assert any("tests must contain" in issue for issue in issues)


def test_positive_valid_entry() -> None:
    assert gate._validate_entry(_valid_entry()) == []


def test_duplicate_id_is_rejected(tmp_path: Path) -> None:
    registry = tmp_path / "registry.yaml"
    _write_registry(registry, [_valid_entry(), _valid_entry()])
    result = gate.run_audit(registry)
    assert any("duplicate registry id" in issue for issue in result["issues"])


def test_cli_check_and_report_modes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    registry = tmp_path / "registry.yaml"
    broken = _valid_entry()
    broken.pop("runtime_consumer")
    _write_registry(registry, [broken])
    assert gate.main(["--check", "--registry", str(registry)]) == 1
    assert "F113" in capsys.readouterr().out
    assert gate.main(["--report", "--registry", str(registry)]) == 0


def test_live_repo_smoke() -> None:
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    assert result["summary"]["entries"] >= 1


# ── Rule #59: the auto-discovery guard must actually catch an unregistered,
#    physics-affecting catalog scalar (the founding-gap regression). ──────────


def _write_probe_catalog(root: Path, block: str, key: str) -> None:
    manifest = root / "probe_rocket" / "rocket_properties.yaml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    import yaml

    manifest.write_text(
        yaml.safe_dump({block: {key: 1.0}, "meta": {"id": "probe"}}),
        encoding="utf-8",
    )


def test_discovery_missing_section_is_flagged() -> None:
    issues, summary = gate._validate_discovery({}, entry_ids=set(), catalog_root=ROOT)
    assert any("missing the required 'discovery'" in issue for issue in issues)
    assert summary["discovered"] == 0


def test_discovery_unregistered_scalar_fails(tmp_path: Path) -> None:
    _write_probe_catalog(tmp_path, "aero", "__probe_unclassified__")
    doc = {"discovery": {"scanned_blocks": ["aero"], "classified": []}}
    issues, summary = gate._validate_discovery(doc, entry_ids=set(), catalog_root=tmp_path)
    assert summary["unregistered"] == 1
    assert any("aero.__probe_unclassified__" in issue for issue in issues)
    assert any("not classified" in issue for issue in issues)


def test_discovery_explicit_field_catches_cross_block_scalar(tmp_path: Path) -> None:
    _write_probe_catalog(tmp_path, "geometry", "ref_area_m2")
    doc = {
        "discovery": {
            "scanned_blocks": ["aero"],
            "scanned_fields": ["geometry.ref_area_m2"],
            "classified": [],
        }
    }
    issues, summary = gate._validate_discovery(
        doc, entry_ids=set(), catalog_root=tmp_path
    )
    assert summary["unregistered"] == 1
    assert any("geometry.ref_area_m2" in issue for issue in issues)


def test_discovery_classified_debt_scalar_passes(tmp_path: Path) -> None:
    _write_probe_catalog(tmp_path, "aero", "__probe_debt__")
    doc = {
        "discovery": {
            "scanned_blocks": ["aero"],
            "classified": [
                {
                    "key": "aero.__probe_debt__",
                    "disposition": "debt",
                    "rationale": "reaches runtime, no operator surface yet",
                    "remove_by_session": "J-TEST",
                }
            ],
        }
    }
    issues, summary = gate._validate_discovery(doc, entry_ids=set(), catalog_root=tmp_path)
    assert summary["unregistered"] == 0
    assert issues == []


def test_discovery_operator_disposition_requires_entry(tmp_path: Path) -> None:
    _write_probe_catalog(tmp_path, "aero", "__probe_op__")
    doc = {
        "discovery": {
            "scanned_blocks": ["aero"],
            "classified": [
                {"key": "aero.__probe_op__", "disposition": "operator_visible"}
            ],
        }
    }
    issues, _ = gate._validate_discovery(doc, entry_ids=set(), catalog_root=tmp_path)
    assert any("must reference an existing entries[].id" in issue for issue in issues)


def test_discovery_debt_requires_removal_session(tmp_path: Path) -> None:
    _write_probe_catalog(tmp_path, "aero", "__probe_debt2__")
    doc = {
        "discovery": {
            "scanned_blocks": ["aero"],
            "classified": [
                {
                    "key": "aero.__probe_debt2__",
                    "disposition": "debt",
                    "rationale": "reaches runtime",
                }
            ],
        }
    }
    issues, _ = gate._validate_discovery(doc, entry_ids=set(), catalog_root=tmp_path)
    assert any("remove_by_session" in issue for issue in issues)


def test_discovery_deferred_scope_requires_rationale_and_removal() -> None:
    issues = gate._validate_deferred([{"block": "propulsion"}])
    assert any("rationale" in issue for issue in issues)
    assert any("remove_by_session" in issue for issue in issues)


# ── Rule #61 coverage auto-derivation (task #2) ──────────────────────────────
def _coverage_doc() -> dict[str, object]:
    return {
        "discovery": {
            "classified": [
                {"key": "aero.a", "disposition": "operator_authorable", "entry": "e1"},
                {"key": "aero.b", "disposition": "operator_visible", "entry": "e2"},
                {"key": "aero.c", "disposition": "table_reference", "rationale": "x"},
                {"key": "aero.d", "disposition": "debt", "remove_by_session": "S"},
                {"key": "aero.e", "disposition": "debt", "remove_by_session": "S"},
            ]
        }
    }


def test_derive_coverage_counts_operator_and_debt() -> None:
    derived = gate.derive_coverage(_coverage_doc())
    # 2 operator surfaces wired, 2 debt pending, table_reference excluded.
    assert derived["wired_surfaces"] == 2
    assert derived["total_surfaces"] == 4
    assert derived["pending_surfaces"] == ["aero.d", "aero.e"]


def test_coverage_sync_flags_hand_authored_drift(tmp_path: Path) -> None:
    import yaml

    scope = tmp_path / "RULE_SCOPE_COVERAGE.yaml"
    scope.write_text(
        yaml.safe_dump(
            {
                "entries": [
                    {
                        "rule_number": 113,
                        "total_surfaces": 2,  # hand-faked; registry derives 4
                        "wired_surfaces": 1,  # hand-faked; registry derives 2
                        "pending_surfaces": [],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    issues = gate._validate_coverage_sync(_coverage_doc(), scope_path=scope)
    assert any("total_surfaces" in i for i in issues)
    assert any("wired_surfaces" in i for i in issues)
    assert any("pending_surfaces" in i for i in issues)


def test_coverage_sync_passes_when_numbers_match_registry(tmp_path: Path) -> None:
    import yaml

    scope = tmp_path / "RULE_SCOPE_COVERAGE.yaml"
    scope.write_text(
        yaml.safe_dump(
            {
                "entries": [
                    {
                        "rule_number": 113,
                        "total_surfaces": 4,
                        "wired_surfaces": 2,
                        "pending_surfaces": ["aero.d", "aero.e"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert gate._validate_coverage_sync(_coverage_doc(), scope_path=scope) == []


# ── Parser-reach axis (J-RULE113.PARSER-REACH): completeness is measured
#    against the fields the parser reads, NOT the fields a catalog happens to
#    author. A parser field with a default that no catalog sets still changes
#    the physics and must reach the operator. ──────────────────────────────


def _write_probe_parser(tmp_path: Path, body: str) -> Path:
    src = tmp_path / "rockets.py"
    src.write_text(body, encoding="utf-8")
    return src


def test_parser_discovery_extracts_all_read_patterns(tmp_path: Path) -> None:
    src = _write_probe_parser(
        tmp_path,
        "def _load_v2_props(raw):\n"
        "    aero = raw.get('aero', {})\n"
        "    dynamics = raw.get('dynamics', {})\n"
        "    if 'field_in' in aero:\n"
        "        pass\n"
        "    x = aero['field_sub']\n"
        "    y = dynamics.get('field_get', 'd')\n"
        "    return x, y\n",
    )
    fields, found = gate.discover_parser_fields(src, "_load_v2_props", ["aero", "dynamics"])
    assert found is True
    assert {"aero.field_in", "aero.field_sub", "dynamics.field_get"} <= fields


def test_parser_missing_function_fails() -> None:
    fields, found = gate.discover_parser_fields(
        gate.PARSER_SOURCE_PATH, "__no_such_function__", ["aero"]
    )
    assert found is False
    issues = gate._validate_parser_reach({}, fields, found)
    assert any("not found" in i for i in issues)


def test_parser_field_unclassified_fails() -> None:
    issues = gate._validate_parser_reach({}, {"aero.leaked"}, True)
    assert any("aero.leaked" in i for i in issues)


def test_parser_field_wrong_disposition_fails() -> None:
    classified = {"aero.x": {"disposition": "table_reference"}}
    issues = gate._validate_parser_reach(classified, {"aero.x"}, True)
    assert any("aero.x" in i for i in issues)


def test_parser_field_operator_disposition_passes() -> None:
    for disp in ("operator_authorable", "operator_visible", "debt"):
        classified = {"aero.x": {"disposition": disp}}
        assert gate._validate_parser_reach(classified, {"aero.x"}, True) == []
