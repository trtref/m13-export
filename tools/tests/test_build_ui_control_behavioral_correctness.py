from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from tools import build_ui_control_behavioral_correctness as builder


def _definition(*, semantic: str = "pid-kp", event: str = "setPid({ pid_kp: value })"):
    return {
        "id": "web/src/Test::surface::pid-kp::abc",
        "source": "web/src/Test.vue",
        "line": 10,
        "kind": "numeric_field",
        "selector": {"name": "data-testid", "value": semantic},
        "models": [],
        "events": [{"name": "change", "expression": event}],
    }


def _entry(*, entry_id: str = "pid-kp", field: str = "control_params.pid_kp"):
    return {
        "id": entry_id,
        "field": field,
        "status": "wired",
        "baseline_value": 1.0,
        "perturbed_value": 2.0,
        "observable_kpi": "pitch_moment",
        "expected_delta_threshold": 0.1,
        "test_path": "tests/evidence.py",
    }


def _inputs(*, evidence_status: str = "passed", structural_status: str = "partial"):
    definition = _definition()
    inventory = {
        "inventory_sha256": "inventory",
        "definitions": [definition],
        "instances": [
            {
                "id": "route::pid-kp",
                "definition_id": definition["id"],
                "route_context": "/test",
                "dynamic_family": None,
            }
        ],
    }
    classification = {
        "classification_sha256": "classification",
        "definition_classifications": [
            {
                "definition_id": definition["id"],
                "effect_scope": "simulation",
                "semantic_key": "pid-kp",
            }
        ],
    }
    structural = {
        "reach_sha256": "reach",
        "definition_reach": [{"definition_id": definition["id"], "status": structural_status}],
    }
    influence = {"schema_version": 2, "entries": [_entry()]}
    contracts = {"schema_version": 1, "bindings": [], "contracts": []}
    evidence = {
        "evidence_sha256": "evidence",
        "summary": {"tests": 1, "passed": 1, "failed": 0, "errors": 0, "skipped": 0},
        "suites": [
            {
                "test_path": "tests/evidence.py",
                "status": evidence_status,
                "tests": 1,
                "passed": int(evidence_status == "passed"),
                "failed": int(evidence_status == "failed"),
                "errors": 0,
                "failure_ids": [],
            }
        ],
    }
    return inventory, classification, structural, influence, contracts, evidence


def _build(inputs):
    return builder.build_document(*inputs)


def test_positive_passing_influence_remains_short_of_correctness():
    document = _build(_inputs())
    row = document["definition_correctness"][0]
    assert row["status"] == "influence_evidence_only"
    assert row["correctness_dimensions"]["differential_suite_passed"] is True
    assert row["correctness_dimensions"]["round_trip_a_b_a_proven"] is False
    assert document["summary"]["verified_correct_instances"] == 0


def test_negative_failed_evidence_is_reported_not_suppressed():
    document = _build(_inputs(evidence_status="failed"))
    row = document["definition_correctness"][0]
    assert row["status"] == "evidence_failed"
    assert "registered_evidence_suite_failed" in row["reason_codes"]


def test_edge_ambiguous_field_candidates_never_promote_to_proof():
    inputs = list(_inputs())
    inputs[3] = deepcopy(inputs[3])
    inputs[3]["entries"].append(_entry(entry_id="pid-kp-second"))
    document = _build(tuple(inputs))
    row = document["definition_correctness"][0]
    assert row["binding"]["candidate_count"] == 2
    assert row["status"] == "ambiguous_evidence"


def test_positive_reviewed_binding_disambiguates_without_claiming_correctness():
    inputs = list(_inputs())
    inputs[3] = deepcopy(inputs[3])
    inputs[3]["entries"].append(_entry(entry_id="pid-kp-second"))
    inputs[4] = {
        "schema_version": 1,
        "bindings": [
            {
                "definition_id": _definition()["id"],
                "field": "control_params.pid_kp",
                "influence_entry_id": "pid-kp",
                "reviewed_in_session": "TEST",
                "rationale": "The event writes the PID kp field.",
            }
        ],
        "contracts": [],
    }
    document = _build(tuple(inputs))
    row = document["definition_correctness"][0]
    assert row["binding"]["candidate_count"] == 2
    assert row["binding"]["selection_source"] == "reviewed_binding"
    assert row["binding"]["unique_candidate"]["id"] == "pid-kp"
    assert row["status"] == "influence_evidence_only"
    assert document["summary"]["ambiguous_candidate_definitions"] == 0


def test_negative_invalid_reviewed_binding_fails_closed():
    inputs = list(_inputs())
    inputs[3] = deepcopy(inputs[3])
    inputs[3]["entries"].append(_entry(entry_id="pid-kp-second"))
    inputs[4] = {
        "schema_version": 1,
        "bindings": [
            {
                "definition_id": _definition()["id"],
                "field": "control_params.pid_kp",
                "influence_entry_id": "pid-kp",
                "reviewed_in_session": "TEST",
            }
        ],
        "contracts": [],
    }
    document = _build(tuple(inputs))
    row = document["definition_correctness"][0]
    assert row["binding"]["unique_candidate"] is None
    assert row["status"] == "ambiguous_evidence"
    assert any("missing_binding_fields:rationale" in issue for issue in document["errors"])


def test_positive_verified_influence_entry_remains_eligible():
    inputs = list(_inputs())
    inputs[3] = deepcopy(inputs[3])
    inputs[3]["entries"][0]["status"] = "verified"
    document = _build(tuple(inputs))
    assert document["definition_correctness"][0]["status"] == "influence_evidence_only"


def test_positive_reviewed_dynamic_family_selects_all_registered_entries():
    inputs = list(_inputs())
    inputs[3] = {
        "schema_version": 3,
        "entries": [
            _entry(entry_id="pid-kp-roll", field="control_params.pid_kp_roll"),
            _entry(entry_id="pid-kp-pitch", field="control_params.pid_kp_pitch"),
        ],
    }
    inputs[4] = {
        "schema_version": 1,
        "bindings": [
            {
                "definition_id": _definition()["id"],
                "fields": ["control_params.pid_kp_roll", "control_params.pid_kp_pitch"],
                "influence_entry_ids": ["pid-kp-roll", "pid-kp-pitch"],
                "reviewed_in_session": "TEST",
                "rationale": "The reusable editor expands over two axes.",
            }
        ],
        "contracts": [],
    }
    document = _build(tuple(inputs))
    row = document["definition_correctness"][0]
    assert [candidate["id"] for candidate in row["binding"]["selected_candidates"]] == [
        "pid-kp-roll",
        "pid-kp-pitch",
    ]
    assert row["binding"]["unique_candidate"] is None
    assert row["status"] == "influence_evidence_only"


def test_negative_structural_wrong_consumer_takes_precedence():
    document = _build(_inputs(structural_status="wrong_consumer"))
    row = document["definition_correctness"][0]
    assert row["status"] == "wrong_consumer"


def test_positive_complete_reviewed_contract_can_verify_correctness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    test_source = tmp_path / "tests/evidence.py"
    test_source.parent.mkdir()
    test_source.write_text(
        "def test_pid_kp_correctness():\n"
        "    ui_to_runtime = 'ui_to_runtime'\n"
        "    round_trip = 'round_trip'\n"
        "    direction = 'direction'\n"
        "    magnitude = 'magnitude'\n"
        "    unit = 'unit'\n"
        "    frame = 'frame'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(builder, "REPO_ROOT", tmp_path)
    inputs = list(_inputs(structural_status="wired"))
    inputs[4] = {
        "schema_version": 1,
        "contracts": [
            {
                "definition_id": _definition()["id"],
                "field": "control_params.pid_kp",
                "influence_entry_id": "pid-kp",
                "test_path": "tests/evidence.py",
                "test_selector": "test_pid_kp_correctness",
                "baseline_value": 1.0,
                "perturbed_value": 2.0,
                "reset_value": 1.0,
                "observable": "pitch_moment",
                "expected_direction": "increase",
                "expected_min_delta": 0.1,
                "expected_max_delta": 2.0,
                "input_unit": "dimensionless",
                "input_frame": "not_applicable",
                "observable_unit": "N_m",
                "observable_frame": "body",
                "envelope": "nominal pitch regulation fixture",
                "assertion_tokens": {
                    "ui_to_runtime": "ui_to_runtime",
                    "round_trip": "round_trip",
                    "direction": "direction",
                    "magnitude": "magnitude",
                    "unit": "unit",
                    "frame": "frame",
                },
                "reviewed_in_session": "TEST",
            }
        ],
    }
    document = _build(tuple(inputs))
    row = document["definition_correctness"][0]
    assert row["status"] == "verified_correct"
    assert all(row["correctness_dimensions"].values())


def test_positive_multi_suite_contract_requires_ui_and_runtime_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ui_source = tmp_path / "web/src/Fleet.spec.ts"
    runtime_source = tmp_path / "tests/evidence.py"
    ui_source.parent.mkdir(parents=True)
    runtime_source.parent.mkdir(parents=True)
    ui_source.write_text(
        "it('wires the option', () => { const ui_to_runtime = true })\n",
        encoding="utf-8",
    )
    runtime_source.write_text(
        "def test_pid_kp_correctness():\n"
        "    round_trip = 'round_trip'\n"
        "    direction = 'direction'\n"
        "    magnitude = 'magnitude'\n"
        "    unit = 'unit'\n"
        "    frame = 'frame'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(builder, "REPO_ROOT", tmp_path)
    inputs = list(_inputs(structural_status="wired"))
    inputs[4] = {
        "schema_version": 1,
        "contracts": [
            {
                "definition_id": _definition()["id"],
                "field": "control_params.pid_kp",
                "influence_entry_id": "pid-kp",
                "test_suites": [
                    {
                        "role": "ui_wire",
                        "test_path": "web/src/Fleet.spec.ts",
                        "test_selector": "wires the option",
                        "assertion_tokens": {"ui_to_runtime": "ui_to_runtime"},
                    },
                    {
                        "role": "runtime_behavior",
                        "test_path": "tests/evidence.py",
                        "test_selector": "test_pid_kp_correctness",
                        "assertion_tokens": {
                            "round_trip": "round_trip",
                            "direction": "direction",
                            "magnitude": "magnitude",
                            "unit": "unit",
                            "frame": "frame",
                        },
                    },
                ],
                "baseline_value": 1.0,
                "perturbed_value": 2.0,
                "reset_value": 1.0,
                "observable": "pitch_moment",
                "expected_direction": "increase",
                "expected_min_delta": 0.1,
                "expected_max_delta": 2.0,
                "input_unit": "dimensionless",
                "input_frame": "not_applicable",
                "observable_unit": "N_m",
                "observable_frame": "body",
                "envelope": "nominal pitch regulation fixture",
                "reviewed_in_session": "TEST",
            }
        ],
    }
    inputs[5] = deepcopy(inputs[5])
    inputs[5]["suites"].append(
        {
            "test_path": "web/src/Fleet.spec.ts",
            "kind": "vitest",
            "status": "passed",
            "tests": 1,
            "passed": 1,
            "failed": 0,
            "errors": 0,
            "failure_ids": [],
        }
    )
    document = _build(tuple(inputs))
    row = document["definition_correctness"][0]
    assert row["status"] == "verified_correct"
    assert row["evidence"]["all_passed"] is True
    assert len(row["evidence"]["suites"]) == 2


def test_negative_multi_suite_contract_fails_when_one_role_is_missing() -> None:
    inputs = list(_inputs(structural_status="wired"))
    inputs[4] = {
        "schema_version": 1,
        "contracts": [
            {
                "definition_id": _definition()["id"],
                "field": "control_params.pid_kp",
                "influence_entry_id": "pid-kp",
                "test_suites": [],
                "baseline_value": 1.0,
                "perturbed_value": 2.0,
                "reset_value": 1.0,
                "observable": "pitch_moment",
                "expected_direction": "increase",
                "expected_min_delta": 0.1,
                "expected_max_delta": 2.0,
                "input_unit": "dimensionless",
                "input_frame": "not_applicable",
                "observable_unit": "N_m",
                "observable_frame": "body",
                "envelope": "nominal pitch regulation fixture",
                "reviewed_in_session": "TEST",
            }
        ],
    }
    row = _build(tuple(inputs))["definition_correctness"][0]
    assert row["status"] == "contract_incomplete"
    assert "test_suites_must_be_nonempty_mappings" in row["contract"]["issues"]


def test_negative_contract_cannot_override_partial_structural_reach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "tests/evidence.py"
    source.parent.mkdir()
    source.write_text(
        "def test_pid_kp_correctness():\n"
        "    ui_to_runtime = round_trip = direction = magnitude = unit = frame = True\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(builder, "REPO_ROOT", tmp_path)
    inputs = list(_inputs(structural_status="partial"))
    inputs[4] = {
        "schema_version": 1,
        "contracts": [
            {
                "definition_id": _definition()["id"],
                "field": "control_params.pid_kp",
                "influence_entry_id": "pid-kp",
                "test_path": "tests/evidence.py",
                "test_selector": "test_pid_kp_correctness",
                "baseline_value": 1.0,
                "perturbed_value": 2.0,
                "reset_value": 1.0,
                "observable": "pitch_moment",
                "expected_direction": "increase",
                "expected_min_delta": 0.1,
                "expected_max_delta": 2.0,
                "input_unit": "dimensionless",
                "input_frame": "not_applicable",
                "observable_unit": "N_m",
                "observable_frame": "body",
                "envelope": "nominal pitch regulation fixture",
                "assertion_tokens": {
                    "ui_to_runtime": "ui_to_runtime",
                    "round_trip": "round_trip",
                    "direction": "direction",
                    "magnitude": "magnitude",
                    "unit": "unit",
                    "frame": "frame",
                },
                "reviewed_in_session": "TEST",
            }
        ],
    }
    row = _build(tuple(inputs))["definition_correctness"][0]
    assert row["status"] == "contract_incomplete"
    assert "structural_reach_not_complete" in row["contract"]["issues"]


def test_edge_vitest_runner_is_scoped_to_web_test_file() -> None:
    path = "web/src/views/stage5/__tests__/fleet_acceptance_page.mount.spec.ts"
    assert builder._suite_kind(path) == "vitest"
    assert builder._suite_command(path) == [
        "npm",
        "run",
        "test",
        "--",
        "src/views/stage5/__tests__/fleet_acceptance_page.mount.spec.ts",
    ]


def test_negative_incomplete_contract_fails_closed():
    inputs = list(_inputs())
    inputs[4] = {
        "schema_version": 1,
        "contracts": [{"definition_id": _definition()["id"], "field": "x"}],
    }
    document = _build(tuple(inputs))
    row = document["definition_correctness"][0]
    assert row["status"] == "contract_incomplete"
    assert row["contract"]["issues"]


def test_edge_suite_discovery_requires_one_unique_candidate():
    inputs = list(_inputs())
    assert builder.discover_evidence_suites(inputs[0], inputs[1], inputs[3], inputs[4]) == [
        "tests/evidence.py"
    ]
    inputs[3] = deepcopy(inputs[3])
    inputs[3]["entries"].append(_entry(entry_id="duplicate"))
    assert builder.discover_evidence_suites(inputs[0], inputs[1], inputs[3], inputs[4]) == []
    inputs[4] = {
        "schema_version": 1,
        "bindings": [
            {
                "definition_id": _definition()["id"],
                "field": "control_params.pid_kp",
                "influence_entry_id": "pid-kp",
                "reviewed_in_session": "TEST",
                "rationale": "Exact event target.",
            }
        ],
        "contracts": [],
    }
    assert builder.discover_evidence_suites(inputs[0], inputs[1], inputs[3], inputs[4]) == [
        "tests/evidence.py"
    ]


def test_smoke_live_audit_covers_every_target_instance():
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

    def load(path: Path):
        return yaml.load(path.read_text(encoding="utf-8"), Loader=loader)

    document = builder.build_document(
        load(builder.INVENTORY_PATH),
        load(builder.CLASSIFICATION_PATH),
        load(builder.STRUCTURAL_PATH),
        load(builder.INFLUENCE_PATH),
        load(builder.CONTRACTS_PATH),
        load(builder.EVIDENCE_PATH),
    )
    target_definition_ids = {
        row["definition_id"]
        for row in load(builder.CLASSIFICATION_PATH)["definition_classifications"]
        if row["effect_scope"] in builder.TARGET_SCOPES
    }
    expected_instances = sum(
        row["definition_id"] in target_definition_ids
        for row in load(builder.INVENTORY_PATH)["instances"]
    )
    assert document["summary"]["target_instances"] == expected_instances
    # Phase 4.5 established the first exact multi-suite contracts (the two
    # Fleet matrix toggles). Keep that gain as a floor while allowing later
    # sessions to promote additional controls without rewriting this smoke test.
    assert document["summary"]["verified_correct_instances"] >= 2
    evidence = load(builder.EVIDENCE_PATH)
    assert document["summary"]["evidence_test_totals"]["failed"] == evidence["summary"]["failed"]
