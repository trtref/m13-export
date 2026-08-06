from __future__ import annotations

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "codegen_hardware_configuration.py"


def _module():
    spec = importlib.util.spec_from_file_location("hardware_configuration_codegen", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_schema_is_draft_2020_12_and_forbids_extra_fields() -> None:
    schema = json.loads(_module().render_schema())
    assert schema["$schema"].endswith("2020-12/schema")
    assert schema["additionalProperties"] is False
    assert schema["properties"]["schema_version"]["const"] == 2


def test_schema_covers_every_required_configuration_section() -> None:
    schema = json.loads(_module().render_schema())
    assert set(schema["properties"]) == {
        "schema_version",
        "configuration_purpose",
        "identity",
        "board",
        "components",
        "assignments",
        "power",
        "applicability",
        "validation",
    }


def test_typescript_has_transport_and_profile_closed_unions() -> None:
    text = _module().render_typescript()
    assert '"spi"' in text and '"fdcan"' in text and '"gpio"' in text
    assert '"mcu" | "linux" | "accelerated"' in text
    assert "export type ComponentCategory =" in text
    assert '"fin-actuator"' in text and '"propulsion-interface"' in text
    assert '"single_stage_tactical"' in text
    assert "Record<string, unknown>" not in text


def test_typescript_is_derived_from_schema_properties(monkeypatch) -> None:
    module = _module()

    class _SchemaProbe:
        @staticmethod
        def model_json_schema():
            return {
                "title": "HardwareConfigurationV2",
                "$defs": {
                    "InjectedContract": {
                        "type": "object",
                        "properties": {
                            "server_added_field": {"type": "string"},
                        },
                    }
                },
                "type": "object",
                "properties": {
                    "injected": {"$ref": "#/$defs/InjectedContract"},
                },
            }

    monkeypatch.setattr(module, "_load_model", lambda: _SchemaProbe)
    text = module.render_typescript()
    assert "export interface InjectedContract" in text
    assert "server_added_field: string;" in text
    assert "injected: InjectedContract;" in text


def test_typescript_renders_named_enum_definitions(monkeypatch) -> None:
    module = _module()

    class _SchemaProbe:
        @staticmethod
        def model_json_schema():
            return {
                "title": "HardwareConfigurationV2",
                "$defs": {
                    "ClosedRole": {"type": "string", "enum": ["imu", "gps"]},
                },
                "type": "object",
                "properties": {
                    "role": {"$ref": "#/$defs/ClosedRole"},
                },
            }

    monkeypatch.setattr(module, "_load_model", lambda: _SchemaProbe)
    text = module.render_typescript()
    assert 'export type ClosedRole = "imu" | "gps";' in text
    assert "role: ClosedRole;" in text


def test_check_detects_missing_or_stale_output(tmp_path: Path, monkeypatch) -> None:
    module = _module()
    missing = tmp_path / "missing.json"
    assert module._check(missing, "expected") is False
    missing.write_text("stale", encoding="utf-8")
    assert module._check(missing, "expected") is False


def test_live_generated_outputs_are_current() -> None:
    module = _module()
    assert module.main(["--check"]) == 0
