"""Adversarial tests for the generated UI-control structural reach layer."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools/build_ui_control_structural_reach.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("build_ui_control_structural_reach", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def tool():
    return _load_tool()


def _definition(
    definition_id: str = "control",
    *,
    kind: str = "button",
    event: str = "toggleLocal",
    models: list[dict] | None = None,
    selector: str = "control-toggle",
) -> dict:
    return {
        "id": definition_id,
        "source": "web/src/Panel.vue",
        "line": 6,
        "column": 3,
        "tag": "input" if kind in {"numeric_field", "text_field"} else "button",
        "kind": kind,
        "layer": "native_control",
        "selector": {"name": "data-testid", "value": selector},
        "events": ([{"name": "click", "expression": event, "modifiers": []}] if event else []),
        "models": models or [],
    }


def _documents(definition: dict, scope: str, *, runtime_entries=None, board_entries=None):
    inventory = {
        "registry_type": "generated_ui_control_inventory",
        "inventory_sha256": "a" * 64,
        "definitions": [definition],
        "instances": [
            {
                "id": "instance-1",
                "definition_id": definition["id"],
                "route_context": "web/src/Panel.vue",
            }
        ],
    }
    classification = {
        "registry_type": "generated_ui_control_classification",
        "classification_sha256": "b" * 64,
        "definition_classifications": [
            {
                "definition_id": definition["id"],
                "effect_scope": scope,
                "semantic_key": definition["selector"]["value"],
            }
        ],
    }
    return {
        "inventory": inventory,
        "classification": classification,
        "runtime_reach": {"entries": runtime_entries or []},
        "influence": {"entries": []},
        "board_payload": {"entries": board_entries or []},
        "pipeline": {"entries": []},
    }


def _build(tool, tmp_path: Path, source: str, definition: dict, scope: str, **kwargs):
    target = tmp_path / "web/src/Panel.vue"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    docs = _documents(definition, scope, **kwargs)
    return tool.build_structural_reach(repo_root=tmp_path, **docs)


def test_positive_local_ui_transition_proves_non_interference(tool, tmp_path: Path) -> None:
    source = """<script setup lang=\"ts\">
import { ref } from 'vue'
const open = ref(false)
function toggleLocal() { open.value = !open.value }
</script>
<template>
<button data-testid=\"control-toggle\" @click=\"toggleLocal\">Toggle</button>
</template>
"""
    document, errors = _build(tool, tmp_path, source, _definition(), "ui_only")
    assert errors == []
    assert document["definition_reach"][0]["status"] == "non_interference_proven"


def test_negative_surface_without_trigger_is_orphan(tool, tmp_path: Path) -> None:
    definition = _definition(kind="event_surface", event="")
    definition["tag"] = "div"
    source = """<script setup lang=\"ts\"></script>
<template>
<div data-testid=\"control-toggle\">Decoration only</div>
</template>
"""
    document, errors = _build(tool, tmp_path, source, definition, "ui_only")
    assert errors == []
    assert document["definition_reach"][0]["status"] == "orphan"


def test_edge_readonly_runtime_field_is_wrong_consumer(tool, tmp_path: Path) -> None:
    definition = _definition(kind="numeric_field", event="")
    definition["line"] = 3
    source = """<script setup lang=\"ts\"></script>
<template>
<input readonly data-testid=\"control-toggle\" :value=\"42\" />
</template>
"""
    document, errors = _build(tool, tmp_path, source, definition, "simulation")
    assert errors == []
    row = document["definition_reach"][0]
    assert row["status"] == "wrong_consumer"
    assert row["reason_codes"] == ["readonly_display_classified_as_operator_effect"]


def test_negative_source_only_registry_join_never_claims_wired(tool, tmp_path: Path) -> None:
    source = """<script setup lang=\"ts\">
const draft = { gain: 1 }
</script>
<template>
<input data-testid=\"control-toggle\" v-model=\"draft.gain\" />
</template>
"""
    definition = _definition(
        kind="numeric_field",
        event="",
        models=[{"argument": "modelValue", "expression": "draft.gain", "modifiers": []}],
    )
    runtime = [
        {
            "id": "unrelated-field",
            "ui_location": "web/src/Panel.vue",
            "wire_field": "altitude_limit",
            "runtime_consumer": "core_cpp/src/sim/simulator.cpp::step",
            "status": "wired",
        }
    ]
    document, errors = _build(
        tool, tmp_path, source, definition, "simulation", runtime_entries=runtime
    )
    assert errors == []
    row = document["definition_reach"][0]
    assert row["status"] == "partial"
    assert row["runtime_reach"]["exact_refs"]["count"] == 0
    assert row["runtime_reach"]["source_only_candidates"]["count"] == 1


def test_positive_exact_model_anchor_reaches_simulation(tool, tmp_path: Path) -> None:
    source = """<script setup lang=\"ts\">
const runRequest = { maxAltitude: 1000 }
</script>
<template>
<input data-testid=\"max-altitude\" v-model=\"runRequest.maxAltitude\" />
</template>
"""
    definition = _definition(
        kind="numeric_field",
        event="",
        selector="max-altitude",
        models=[
            {"argument": "modelValue", "expression": "runRequest.maxAltitude", "modifiers": []}
        ],
    )
    runtime = [
        {
            "id": "simulation-max-altitude",
            "ui_location": "web/src/Panel.vue::runRequest",
            "wire_field": "max_altitude",
            "runtime_consumer": "core_cpp/src/sim/simulator.cpp::step",
            "status": "wired",
        }
    ]
    document, errors = _build(
        tool, tmp_path, source, definition, "simulation", runtime_entries=runtime
    )
    assert errors == []
    assert document["definition_reach"][0]["status"] == "wired"


def test_edge_flight_reach_requires_terminal_board_payload(tool, tmp_path: Path) -> None:
    source = """<script setup lang=\"ts\">
const flightCommand = { finCommandDeg: 0 }
</script>
<template>
<input data-testid=\"fin-command-deg\" v-model=\"flightCommand.finCommandDeg\" />
</template>
"""
    definition = _definition(
        kind="numeric_field",
        event="",
        selector="fin-command-deg",
        models=[
            {"argument": "modelValue", "expression": "flightCommand.finCommandDeg", "modifiers": []}
        ],
    )
    runtime = [
        {
            "id": "flight-fin-command",
            "ui_location": "web/src/Panel.vue::flightCommand",
            "wire_field": "fin_command_deg",
            "runtime_consumer": "embedded/runtime/flight_bindings.cpp::apply",
            "status": "wired",
        }
    ]
    partial, errors = _build(tool, tmp_path, source, definition, "flight", runtime_entries=runtime)
    assert errors == []
    assert partial["definition_reach"][0]["status"] == "partial"

    board = [
        {
            "id": "board-fin-command",
            "item": "fin command payload",
            "server_source": "fin_command_deg",
            "wire_mechanism": "fin command frame",
            "on_board_parser": "apply fin command",
            "status": "wired",
        }
    ]
    wired, errors = _build(
        tool,
        tmp_path,
        source,
        definition,
        "flight",
        runtime_entries=runtime,
        board_entries=board,
    )
    assert errors == []
    assert wired["definition_reach"][0]["status"] == "wired"


def test_exact_board_payload_pointer_wires_without_vocabulary_overlap(
    tool, tmp_path: Path
) -> None:
    source = """<script setup lang=\"ts\">
const flightCommand = { finCommandDeg: 0 }
</script>
<template>
<input data-testid=\"fin-command-deg\" v-model=\"flightCommand.finCommandDeg\" />
</template>
"""
    definition = _definition(
        kind="numeric_field",
        event="",
        selector="fin-command-deg",
        models=[
            {"argument": "modelValue", "expression": "flightCommand.finCommandDeg", "modifiers": []}
        ],
    )
    runtime = [
        {
            "id": "flight-fin-command",
            "ui_location": "web/src/Panel.vue::flightCommand",
            "wire_field": "fin_command_deg",
            "runtime_consumer": "embedded/runtime/flight_bindings.cpp::apply",
            "board_payload_ids": ["reviewed-board-wire"],
            "status": "wired",
        }
    ]
    board = [
        {
            "id": "reviewed-board-wire",
            "item": "opaque reviewed payload",
            "server_source": "sealed producer",
            "wire_mechanism": "binary transport",
            "on_board_parser": "fixed consumer",
            "status": "wired",
        }
    ]

    document, errors = _build(
        tool,
        tmp_path,
        source,
        definition,
        "flight",
        runtime_entries=runtime,
        board_entries=board,
    )

    assert errors == []
    row = document["definition_reach"][0]
    assert row["status"] == "wired"
    assert row["board_payload_refs"]["count"] == 1
    assert row["board_payload_refs"]["matches"][0]["id"] == "reviewed-board-wire"


def test_exact_board_payload_pointer_cannot_be_rescued_by_fuzzy_wired_match(
    tool, tmp_path: Path
) -> None:
    source = """<script setup lang=\"ts\">
const flightCommand = { finCommandDeg: 0 }
</script>
<template>
<input data-testid=\"fin-command-deg\" v-model=\"flightCommand.finCommandDeg\" />
</template>
"""
    definition = _definition(
        kind="numeric_field",
        event="",
        selector="fin-command-deg",
        models=[
            {"argument": "modelValue", "expression": "flightCommand.finCommandDeg", "modifiers": []}
        ],
    )
    runtime = [
        {
            "id": "flight-fin-command",
            "ui_location": "web/src/Panel.vue::flightCommand",
            "wire_field": "fin_command_deg",
            "runtime_consumer": "embedded/runtime/flight_bindings.cpp::apply",
            "board_payload_ids": ["reviewed-partial-wire"],
            "status": "wired",
        }
    ]
    board = [
        {
            "id": "reviewed-partial-wire",
            "item": "reviewed but incomplete",
            "server_source": "sealed producer",
            "wire_mechanism": "pending transport",
            "on_board_parser": "fixed consumer",
            "status": "partial",
        },
        {
            "id": "fuzzy-flight-fin-command",
            "item": "fin command payload",
            "server_source": "fin_command_deg",
            "wire_mechanism": "fin command frame",
            "on_board_parser": "apply fin command",
            "status": "wired",
        },
    ]

    document, errors = _build(
        tool,
        tmp_path,
        source,
        definition,
        "flight",
        runtime_entries=runtime,
        board_entries=board,
    )

    assert errors == []
    row = document["definition_reach"][0]
    assert row["status"] == "partial"
    assert row["board_payload_refs"]["count"] == 1
    assert row["board_payload_refs"]["matches"][0]["id"] == "reviewed-partial-wire"


def test_missing_exact_board_payload_pointer_fails_closed(tool, tmp_path: Path) -> None:
    source = """<script setup lang=\"ts\">
const flightCommand = { finCommandDeg: 0 }
</script>
<template>
<input data-testid=\"fin-command-deg\" v-model=\"flightCommand.finCommandDeg\" />
</template>
"""
    definition = _definition(
        kind="numeric_field",
        event="",
        selector="fin-command-deg",
        models=[
            {"argument": "modelValue", "expression": "flightCommand.finCommandDeg", "modifiers": []}
        ],
    )
    runtime = [
        {
            "id": "flight-fin-command",
            "ui_location": "web/src/Panel.vue::flightCommand",
            "wire_field": "fin_command_deg",
            "runtime_consumer": "embedded/runtime/flight_bindings.cpp::apply",
            "board_payload_ids": ["missing-board-wire"],
            "status": "wired",
        }
    ]

    document, errors = _build(
        tool, tmp_path, source, definition, "flight", runtime_entries=runtime
    )

    assert errors == ["board_payload_reference_missing:missing-board-wire"]
    assert document["definition_reach"][0]["status"] == "partial"


def test_negative_missing_semantic_classification_fails_closed(tool, tmp_path: Path) -> None:
    source = '<template><button data-testid="control-toggle">x</button></template>'
    definition = _definition(event="")
    docs = _documents(definition, "ui_only")
    docs["classification"]["definition_classifications"] = []
    target = tmp_path / "web/src/Panel.vue"
    target.parent.mkdir(parents=True)
    target.write_text(source, encoding="utf-8")
    document, errors = tool.build_structural_reach(repo_root=tmp_path, **docs)
    assert any("has no semantic classification" in error for error in errors)
    assert document["summary"]["definitions"] == 0


def test_smoke_live_repository_structural_reach_is_complete_inventory(tool) -> None:
    document = tool._load_yaml(tool.OUTPUT_PATH)
    inventory = tool._load_yaml(tool.INVENTORY_PATH)
    expected_instances = inventory["summary"]["instances"]
    assert document["summary"]["instances"] == expected_instances
    assert document["summary"]["errors"] == 0
    assert len(document["instance_reach"]) == expected_instances
