"""Rule #59 adversarial tests for UI semantic-scope classification."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "classify_ui_control_effects.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("classify_ui_control_effects", GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def gate():
    return _load_gate()


def _definition(
    definition_id: str,
    *,
    source: str = "web/src/views/stage1/Page16Mass.vue",
    kind: str = "numeric_field",
    selector_name: str = "data-testid",
    selector_value: str = "dry-mass-kg",
    event: str = "patchMass($event)",
) -> dict:
    return {
        "id": definition_id,
        "source": source,
        "line": 10,
        "tag": "input" if kind != "button" else "button",
        "kind": kind,
        "selector": {"name": selector_name, "value": selector_value},
        "events": ([{"name": "click", "expression": event, "modifiers": []}] if event else []),
        "models": [],
    }


def _inventory(definitions: list[dict], *, repeat_first: bool = False) -> dict:
    instances = [
        {
            "id": f"instance:{index}",
            "definition_id": definition["id"],
            "source": definition["source"],
        }
        for index, definition in enumerate(definitions)
    ]
    if repeat_first:
        instances.append(
            {
                "id": "instance:reused",
                "definition_id": definitions[0]["id"],
                "source": definitions[0]["source"],
            }
        )
    return {
        "registry_type": "generated_ui_control_inventory",
        "inventory_sha256": "a" * 64,
        "definitions": definitions,
        "instances": instances,
    }


def _classification(document: dict, definition_id: str) -> dict:
    return next(
        item
        for item in document["definition_classifications"]
        if item["definition_id"] == definition_id
    )


def test_positive_vehicle_physics_field_targets_simulation_and_flight(gate) -> None:
    document, errors = gate.build_classification(_inventory([_definition("mass")]))
    assert errors == []
    result = _classification(document, "mass")
    assert result["effect_scope"] == "simulation_and_flight"
    assert result["verification_status"] == "not_started"
    assert "simulation" in result["expected_consumer"]


def test_edge_disclosure_inside_physical_page_remains_ui_only(gate) -> None:
    definition = _definition(
        "summary",
        kind="disclosure_toggle",
        selector_name="tag",
        selector_value="summary",
        event="",
    )
    document, errors = gate.build_classification(_inventory([definition]))
    assert errors == []
    assert _classification(document, "summary")["effect_scope"] == "ui_only"


def test_edge_readonly_value_inside_runtime_page_is_ui_only(gate) -> None:
    definition = _definition("derived-mass", event="")
    definition["readonly"] = True
    document, errors = gate.build_classification(_inventory([definition]))
    assert errors == []
    result = _classification(document, "derived-mass")
    assert result["effect_scope"] == "ui_only"
    assert result["classification_rule"] == "readonly-presentation-value"


def test_flight_authority_map_links_remain_presentation_only(gate) -> None:
    definition = _definition(
        "authority-link",
        source="web/src/views/execution/FlightAuthorityMap.vue",
        kind="link",
        selector_name="href",
        selector_value="#flight-gnc-step",
        event="",
    )
    document, errors = gate.build_classification(_inventory([definition]))
    assert errors == []
    result = _classification(document, "authority-link")
    assert result["effect_scope"] == "ui_only"
    assert result["source_policy"] == "flight-authority-presentation"


def test_negative_physical_capture_area_and_burn_time_are_not_external_actions(gate) -> None:
    definitions = [
        _definition("capture", selector_value="capture-area-m2", event="patchCaptureArea($event)"),
        _definition("burn", selector_value="burn-time-s", event="patchBurnTime($event)"),
    ]
    document, errors = gate.build_classification(_inventory(definitions))
    assert errors == []
    assert {
        _classification(document, definition_id)["effect_scope"]
        for definition_id in ("capture", "burn")
    } == {"simulation_and_flight"}


def test_positive_upload_is_external_but_demo_injection_is_simulation(gate) -> None:
    definitions = [
        _definition(
            "upload",
            source="web/src/views/stage8/Page84Upload.vue",
            kind="button",
            selector_value="firmware-upload",
            event="uploadFirmware()",
        ),
        _definition(
            "demo",
            source="web/src/views/GcsLiveView.vue",
            kind="button",
            selector_value="gcs-demo-inject-btn",
            event="openDemoConfirm()",
        ),
    ]
    document, errors = gate.build_classification(_inventory(definitions))
    assert errors == []
    assert _classification(document, "upload")["effect_scope"] == "external_side_effect"
    assert _classification(document, "demo")["effect_scope"] == "simulation"


def test_edge_reused_definition_classifies_every_instance(gate) -> None:
    document, errors = gate.build_classification(
        _inventory([_definition("shared")], repeat_first=True)
    )
    assert errors == []
    assert document["summary"]["definitions"] == 1
    assert document["summary"]["instances"] == 2
    assert document["summary"]["unclassified_instances"] == 0


def test_negative_unknown_source_fails_closed_without_default_guess(gate) -> None:
    definition = _definition("unknown", source="web/src/future/UnknownPanel.vue")
    document, errors = gate.build_classification(_inventory([definition]))
    assert any("source policy missing or ambiguous" in error for error in errors)
    assert document["summary"]["unclassified_definitions"] == 1
    assert document["summary"]["unclassified_instances"] == 1


def test_negative_runtime_word_in_test_id_does_not_override_non_runtime_handler(gate) -> None:
    definition = _definition(
        "warning-toggle",
        source="web/src/components/verify/RunWarningsBanner.vue",
        kind="button",
        selector_value="run-warnings-summary-toggle",
        event="toggleSummary()",
    )
    document, errors = gate.build_classification(_inventory([definition]))
    assert errors == []
    assert _classification(document, "warning-toggle")["effect_scope"] == "ui_only"


def test_positive_signal_explorer_controls_are_presentation_only(gate) -> None:
    definition = _definition(
        "explore-transform",
        source="web/src/components/gnc/GncSignalExplorer.vue",
        kind="button",
        selector_value="explore-transform-abs",
        event="transform = 'abs'",
    )
    document, errors = gate.build_classification(_inventory([definition]))
    assert errors == []
    result = _classification(document, "explore-transform")
    assert result["source_policy"] == "gnc-presentation"
    assert result["effect_scope"] == "ui_only"


def test_smoke_live_repository_classification_report() -> None:
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"unclassified_instances": 0' in result.stdout
