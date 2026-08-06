"""Rule #59 — unit tests for `tools/check_recommended_gnc_parity.py`
(Rule #14 cross-format parity + Rule #38 honest enum validation, J-GNC.2.5).

The gate validates every rocket's ``recommended_gnc:`` block (in
``web/public/data/rocket_models/<id>/rocket_properties.yaml``) against
(a) the canonical GNC backend id enums loaded from
``py_glue/m13_py/server/enums/gnc_generated.py``, plus the design-time
sentinels ``ballistic`` (guidance) / ``passthrough`` (control) /
``ballistic-passthrough`` (allocation) for unguided archetypes, and
(b) the JSON sidecar's mirror block (the sidecar is generated; YAML is
the source). Skip-when-absent — a rocket without the block is a PASS.

The 5 mandatory test cases per Rule #59:
 1. negative — invalid backend id / invalid status enum are detected.
 2. positive — a fully-populated, enum-clean block passes silently.
 3. allow-list — design-time sentinels are accepted; rockets without
    the block are skipped (per the catalog incremental landing plan).
 4. edge — non-dict block, missing sub-blocks, empty scan-root directory,
    and JSON-sidecar parity divergences all surface deterministic errors.
 5. smoke — the gate's CLI runs against the live SSOT and exits 0 or 1
    (depending on whether the 38 rockets all already pass).
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_recommended_gnc_parity.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_recommended_gnc_parity", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


@pytest.fixture()
def valid_ids():
    """A schema-complete `valid` dict mirroring what
    ``load_valid_ids`` returns on the live repo (use literal frozensets
    so tests don't depend on the enum-codegen module being importable
    in the sandbox)."""
    return {
        "navigation": frozenset({"truth", "noisy", "ekf15", "ekf22", "ukf15", "ckf15", "chain"}),
        "guidance": frozenset({"pn", "apn", "pure-pursuit", "lambert", "ballistic"}),
        "control": frozenset({"pid-cascade", "three-loop", "lqr", "h-infinity", "passthrough"}),
        "allocation": frozenset({"fins", "tvc", "rcs", "blended", "ballistic-passthrough"}),
    }


def _clean_block() -> dict:
    """A schema-complete, enum-clean ``recommended_gnc`` block."""
    return {
        "navigation": "ekf15",
        "control": "lqr",
        "allocation": "fins",
        "guidance": {"boost": "pn", "coast": None, "terminal": "apn"},
        "status": "pass",
        "acceptance": {"intercept": "pass"},
        "engagement": {"target_ned": [1500.0, 0.0, -100.0], "success_radius_m": 5.0},
    }


# ---------------------------------------------------------------------------
# 1. Negative — invalid backend id / invalid status enum
# ---------------------------------------------------------------------------


def test_negative_invalid_navigation_backend_detected(gate, valid_ids) -> None:
    """A typo / unknown id in ``navigation`` MUST be flagged with the
    field name + the offending value + the allowed list."""
    block = _clean_block()
    block["navigation"] = "ekf99_typo"
    errors = gate.validate_block("test_rocket", block, valid_ids)
    assert any(
        "test_rocket" in e and "navigation" in e and "ekf99_typo" in e
        for e in errors
    ), f"navigation typo not flagged; got {errors}"


def test_negative_invalid_status_enum_detected(gate, valid_ids) -> None:
    """``status`` outside {pass, partial, fail} is a Rule #38 violation."""
    block = _clean_block()
    block["status"] = "great_success"
    errors = gate.validate_block("test_rocket", block, valid_ids)
    assert any("status" in e and "great_success" in e for e in errors), errors


def test_negative_invalid_guidance_tuning_detected(gate, valid_ids) -> None:
    """Performance-affecting catalog guidance tuning must be physically bounded."""
    block = _clean_block()
    block["guidance_tuning"] = {
        "pn_gain": 2.0,
        "accel_cmd_max": -1.0,
        "los_rate_filter_cutoff_hz": 5.0,
    }
    errors = gate.validate_block("test_rocket", block, valid_ids)
    assert any("guidance_tuning.pn_gain" in e for e in errors), errors
    assert any("guidance_tuning.accel_cmd_max" in e for e in errors), errors


def test_negative_invalid_guidance_law_detected(gate, valid_ids) -> None:
    """An unknown per-phase guidance id is flagged with the phase name."""
    block = _clean_block()
    block["guidance"] = {"boost": "warp_drive", "coast": None, "terminal": "pn"}
    errors = gate.validate_block("test_rocket", block, valid_ids)
    assert any("guidance.boost" in e and "warp_drive" in e for e in errors), errors


def test_negative_invalid_program_law_detected(gate, valid_ids) -> None:
    """J-GNC session 6 — an unknown ``law_id`` in a ``guidance.program``
    segment is flagged with the indexed path + the offending value."""
    block = _clean_block()
    block["guidance"] = {
        "program": [
            {"law_id": "warp_drive", "guard": "burnout", "guard_value": None},
            {"law_id": "apn", "guard": "manual", "guard_value": None},
        ]
    }
    errors = gate.validate_block("test_rocket", block, valid_ids)
    assert any(
        "guidance.program[0].law_id" in e and "warp_drive" in e for e in errors
    ), errors


def test_negative_invalid_program_guard_detected(gate, valid_ids) -> None:
    """An unknown transition ``guard`` in a program segment is flagged with
    the indexed path (the closed GuidanceGuard enum, Rule #24)."""
    block = _clean_block()
    block["guidance"] = {
        "program": [
            {"law_id": "pn", "guard": "warp_jump", "guard_value": None},
            {"law_id": "apn", "guard": "manual", "guard_value": None},
        ]
    }
    errors = gate.validate_block("test_rocket", block, valid_ids)
    assert any(
        "guidance.program[1].guard" not in e for e in errors
    )  # the bad guard is at index 0, not 1
    assert any(
        "guidance.program[0].guard" in e and "warp_jump" in e for e in errors
    ), errors


def test_negative_non_dict_program_segment_detected(gate, valid_ids) -> None:
    """A program segment that is not a mapping is flagged at its index."""
    block = _clean_block()
    block["guidance"] = {"program": ["pn", {"law_id": "apn", "guard": "manual"}]}
    errors = gate.validate_block("test_rocket", block, valid_ids)
    assert any("guidance.program[0]" in e and "mapping" in e for e in errors), errors


# ---------------------------------------------------------------------------
# 2. Positive — a fully clean block passes silently
# ---------------------------------------------------------------------------


def test_positive_clean_block_returns_no_errors(gate, valid_ids) -> None:
    """The schema-complete, enum-clean block produces zero errors."""
    assert gate.validate_block("test_rocket", _clean_block(), valid_ids) == []


def test_positive_clean_program_block_returns_no_errors(gate, valid_ids) -> None:
    """J-GNC session 6 — a block whose guidance is the new ordered
    ``program`` (valid law ids + valid guards) passes silently. This is the
    shape ``tools/write_recommended_gnc.py`` now emits."""
    block = _clean_block()
    block["guidance"] = {
        "program": [
            {"law_id": "pn", "guard": "burnout", "guard_value": None},
            {"law_id": "pn", "guard": "flight_phase_reached", "guard_value": 11},
            {"law_id": "apn", "guard": "manual", "guard_value": None},
        ]
    }
    assert gate.validate_block("test_rocket", block, valid_ids) == []


def test_positive_range_to_go_program_guard_matches_runtime_enum(
    gate, valid_ids
) -> None:
    """The catalog gate must accept the range guard consumed by the run wire.

    Qabthah1 uses this guard for its physical handoff to terminal PN. Keeping
    an older reduced allow-list here produces a false catalog failure even
    though Python, TypeScript, and C++ share the runtime primitive.
    """
    block = _clean_block()
    block["guidance"] = {
        "program": [
            {
                "law_id": "pn",
                "guard": "range_to_go_below",
                "guard_value": 750.0,
            },
            {"law_id": "apn", "guard": "manual", "guard_value": None},
        ]
    }
    assert gate.validate_block("test_rocket", block, valid_ids) == []


def test_positive_first_diff_equal_trees_returns_none(gate) -> None:
    """YAML/JSON parity: equal trees (incl. int vs float numeric equality)
    yield ``first_diff(...) == None``."""
    yaml_block = {"a": 1, "b": [1.0, 2.0], "c": {"k": "v"}}
    json_block = {"a": 1, "b": [1, 2], "c": {"k": "v"}}  # 1 == 1.0 natively
    assert gate.first_diff(yaml_block, json_block) is None


# ---------------------------------------------------------------------------
# 3. Allow-list — design-time sentinels + skip-when-absent
# ---------------------------------------------------------------------------


def test_allow_list_design_time_sentinels_accepted(gate, valid_ids) -> None:
    """An A7 ballistic-artillery / A9 SRBM block using the three
    documented design-time sentinels passes — the runtime backend ids
    enum is augmented with them in ``load_valid_ids``."""
    block = {
        "navigation": "ekf15",
        "control": "passthrough",  # design-time sentinel
        "allocation": "ballistic-passthrough",  # design-time sentinel
        "guidance": {"boost": "pn", "coast": "ballistic", "terminal": None},  # ballistic sentinel
        "status": "pass",
        "acceptance": {"intercept": "pass"},
        "engagement": {"target_ned": [1500.0, 0.0, -100.0], "success_radius_m": 5.0},
    }
    assert gate.validate_block("A9_srbm_test", block, valid_ids) == []


def test_allow_list_skip_when_absent_yields_zero_checked(gate, valid_ids, tmp_path: Path) -> None:
    """A rocket whose YAML has no ``recommended_gnc:`` block is skipped
    by ``run()`` (checked=0, no violations) — the block lands
    incrementally in the J-GNC campaign."""
    rocket_dir = tmp_path / "web" / "public" / "data" / "rocket_models" / "blank_rocket"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        yaml.safe_dump({"meta": {"id": "blank_rocket"}}), encoding="utf-8"
    )
    checked, violations = gate.run(tmp_path, valid_ids)
    assert checked == 0
    assert violations == []


# ---------------------------------------------------------------------------
# 4. Edge — non-dict, missing sub-blocks, empty root, parity divergence
# ---------------------------------------------------------------------------


def test_edge_non_dict_block_returns_single_error(gate, valid_ids) -> None:
    """A block that's a list / string / number is invalid at the root."""
    errors = gate.validate_block("rocket_x", ["pid-cascade"], valid_ids)
    assert len(errors) == 1
    assert "rocket_x" in errors[0] and "mapping" in errors[0]


def test_edge_missing_engagement_block_detected(gate, valid_ids) -> None:
    """When ``engagement`` is absent, the gate produces the documented
    'block missing or not a mapping' error (not a Python KeyError)."""
    block = _clean_block()
    del block["engagement"]
    errors = gate.validate_block("rocket_x", block, valid_ids)
    assert any("engagement block missing" in e for e in errors), errors


def test_edge_empty_scan_root_no_crash(gate, valid_ids, tmp_path: Path) -> None:
    """An empty ``--base`` (no rocket_models dir at all) yields no rockets
    + no violations — the gate exits 0 with 'skip-when-absent'."""
    checked, violations = gate.run(tmp_path, valid_ids)
    assert checked == 0
    assert violations == []


def test_edge_parity_mismatch_first_diff_reports_path(gate) -> None:
    """``first_diff`` returns a human-readable path through nested
    dicts/lists pointing at the first scalar disagreement."""
    yaml_block = {"acceptance": {"intercept": "pass"}}
    json_block = {"acceptance": {"intercept": "partial"}}
    diff = gate.first_diff(yaml_block, json_block)
    assert diff is not None
    assert "acceptance.intercept" in diff
    assert "pass" in diff and "partial" in diff


def test_edge_check_parity_detects_missing_sidecar(gate, tmp_path: Path) -> None:
    """If the ``.json`` sidecar is missing, ``check_parity`` reports the
    expected file path (not a Python OSError)."""
    yaml_path = tmp_path / "rocket_properties.yaml"
    yaml_path.write_text(yaml.safe_dump({"recommended_gnc": _clean_block()}), encoding="utf-8")
    errors = gate.check_parity("test_rocket", _clean_block(), yaml_path)
    assert any("sidecar not found" in e for e in errors), errors


def test_edge_check_parity_equal_yaml_and_json_returns_no_errors(gate, tmp_path: Path) -> None:
    """When both files exist and the blocks match, ``check_parity``
    returns []."""
    block = _clean_block()
    yaml_path = tmp_path / "rocket_properties.yaml"
    yaml_path.write_text(yaml.safe_dump({"recommended_gnc": block}), encoding="utf-8")
    json_path = tmp_path / "rocket_properties.json"
    json_path.write_text(json.dumps({"recommended_gnc": block}), encoding="utf-8")
    assert gate.check_parity("test_rocket", block, yaml_path) == []


# ---------------------------------------------------------------------------
# 5. Smoke — gate CLI runs against the live SSOT
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_does_not_crash() -> None:
    """The blocking CLI exits cleanly on the production SSOT (exit 0
    when every block is clean, 1 if any drifts — never a Python
    traceback)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode in (0, 1), (
        f"check_recommended_gnc_parity crashed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "Traceback" not in result.stderr
    assert "recommended_gnc parity gate" in result.stdout
