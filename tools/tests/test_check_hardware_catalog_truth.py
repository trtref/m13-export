from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
GENERATOR_PATH = ROOT / "tools" / "generate_hardware_catalog.py"
GATE_PATH = ROOT / "tools" / "check_hardware_catalog_truth.py"


def _load_module(path: Path, name: str):
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _write_minimal_truth_tree(root: Path) -> None:
    _write_yaml(
        root / "embedded" / "boards" / "demo-h743" / "board.yaml",
        {
            "schema_version": 1,
            "board_id": "demo-h743",
            "profile": "mcu",
            "display_name": "Demo H743",
            "status": "draft",
            "driver_coverage_percent": 100.0,
            "mcu": {
                "part_number": "STM32H743VIT6",
                "sysclk_hz": 480000000,
            },
        },
    )
    _write_yaml(
        root / "embedded" / "drivers" / "imu" / "demoimu" / "metadata.yaml",
        {
            "schema_version": 1,
            "id": "imu-demoimu",
            "category": "imu",
            "chip_name": "DemoIMU",
            "manufacturer": "Demo",
            "mass_g": 1.0,
            "dimensions_mm": [1.0, 2.0, 3.0],
            "interface": "SPI",
            "nominal_rate_hz": 1000,
            "stats": {"accel_range_g": 16},
        },
    )
    _write_yaml(
        root / "data" / "components" / "_non_driver" / "battery" / "battery-demo.yaml",
        {
            "schema_version": 1,
            "id": "battery-demo",
            "category": "battery",
            "name": "Demo Battery",
            "mass_g": 10.0,
            "stats": {"voltage_v": 12.0},
        },
    )
    evidence = root / "docs" / "validation" / "demo" / "bench.md"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("bench evidence\n", encoding="utf-8")
    _write_yaml(
        root
        / "data"
        / "components"
        / "_catalog_only"
        / "imu"
        / "imu-observed.yaml",
        {
            "schema_version": 1,
            "id": "imu-observed",
            "category": "imu",
            "name": "Observed IMU",
            "mass_g": 0.0,
            "catalog_status": "prototyped",
            "physical_validation_level": "catalog_only",
            "evidence_ref": "docs/validation/demo/bench.md",
            "stats": {"interface": "SPI"},
        },
    )


def test_live_hardware_catalog_truth_gate_passes() -> None:
    gate = _load_module(GATE_PATH, "check_hardware_catalog_truth_live")
    summary = gate.run_checks(ROOT)
    assert summary["issues"] == []
    assert summary["board_count"] >= 3
    assert summary["driver_count"] == 22


def test_generated_catalog_is_deterministic() -> None:
    generator = _load_module(GENERATOR_PATH, "generate_hardware_catalog_live")
    expected = generator.render_catalog(generator.build_catalog(ROOT))
    actual = (ROOT / "data" / "components" / "index.generated.json").read_text(
        encoding="utf-8"
    )
    assert actual == expected


def test_negative_legacy_static_index_is_blocked(tmp_path: Path) -> None:
    gate = _load_module(GATE_PATH, "check_hardware_catalog_truth_legacy")
    generator = _load_module(GENERATOR_PATH, "generate_hardware_catalog_legacy")
    _write_minimal_truth_tree(tmp_path)
    out = tmp_path / "data" / "components" / "index.generated.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        generator.render_catalog(generator.build_catalog(tmp_path)),
        encoding="utf-8",
    )
    (tmp_path / "data" / "components" / "index.json").write_text(
        "{}\n",
        encoding="utf-8",
    )

    summary = gate.run_checks(tmp_path)
    assert any("legacy mock catalog still exists" in issue for issue in summary["issues"])


def test_negative_forbidden_component_is_blocked(tmp_path: Path) -> None:
    gate = _load_module(GATE_PATH, "check_hardware_catalog_truth_forbidden")
    generator = _load_module(GENERATOR_PATH, "generate_hardware_catalog_forbidden")
    _write_minimal_truth_tree(tmp_path)
    catalog = generator.build_catalog(tmp_path)
    catalog["components"].append(
        {
            "id": "fc-pixhawk-6c",
            "category": "fc",
            "name": "Pixhawk 6C",
            "mass_g": 1,
            "stats": {},
        }
    )
    out = tmp_path / "data" / "components" / "index.generated.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(catalog, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    summary = gate.run_checks(tmp_path)
    assert any("forbidden retired component" in issue for issue in summary["issues"])


def test_negative_stale_generated_catalog_is_blocked(tmp_path: Path) -> None:
    gate = _load_module(GATE_PATH, "check_hardware_catalog_truth_stale")
    generator = _load_module(GENERATOR_PATH, "generate_hardware_catalog_stale")
    _write_minimal_truth_tree(tmp_path)
    catalog = generator.build_catalog(tmp_path)
    catalog["components"][0]["name"] = "Stale board label"
    out = tmp_path / "data" / "components" / "index.generated.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(catalog, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    summary = gate.run_checks(tmp_path)
    assert any("index.generated.json is stale" in issue for issue in summary["issues"])


def test_negative_every_driver_metadata_category_is_enforced(tmp_path: Path) -> None:
    gate = _load_module(GATE_PATH, "check_hardware_catalog_truth_all_categories")
    generator = _load_module(GENERATOR_PATH, "generate_hardware_catalog_all_categories")
    _write_minimal_truth_tree(tmp_path)
    _write_yaml(
        tmp_path / "embedded" / "drivers" / "storage" / "fram" / "metadata.yaml",
        {
            "schema_version": 1,
            "id": "storage-fram",
            "category": "storage",
            "chip_name": "FRAM",
            "manufacturer": "Demo",
            "mass_g": 0.0,
            "dimensions_mm": [0.0, 0.0, 0.0],
            "interface": "SPI",
            "stats": {"capacity_kb": 64},
        },
    )
    _write_yaml(
        tmp_path / "embedded" / "drivers" / "pyro" / "relay" / "metadata.yaml",
        {
            "schema_version": 1,
            "id": "pyro-relay",
            "category": "pyro",
            "chip_name": "Relay",
            "manufacturer": "Demo",
            "mass_g": 0.0,
            "dimensions_mm": [0.0, 0.0, 0.0],
            "interface": "CAN",
            "stats": {"driver_interface": "IPyro"},
        },
    )
    catalog = generator.build_catalog(tmp_path)
    catalog["components"] = [
        item for item in catalog["components"] if item["id"] != "pyro-relay"
    ]
    out = tmp_path / "data" / "components" / "index.generated.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        generator.render_catalog(catalog),
        encoding="utf-8",
    )

    summary = gate.run_checks(tmp_path)
    assert any(
        "driver metadata component missing: pyro-relay" in issue
        for issue in summary["issues"]
    )


def test_catalog_only_component_requires_existing_evidence(tmp_path: Path) -> None:
    generator = _load_module(
        GENERATOR_PATH, "generate_hardware_catalog_missing_evidence"
    )
    _write_minimal_truth_tree(tmp_path)
    (tmp_path / "docs" / "validation" / "demo" / "bench.md").unlink()

    try:
        generator.build_catalog(tmp_path)
    except generator.CatalogBuildError as exc:
        assert "evidence_ref does not exist" in str(exc)
    else:
        raise AssertionError("missing catalog-only evidence was accepted")


def test_catalog_only_component_rejects_unknown_validation_level(
    tmp_path: Path,
) -> None:
    generator = _load_module(
        GENERATOR_PATH, "generate_hardware_catalog_invalid_validation_level"
    )
    _write_minimal_truth_tree(tmp_path)
    metadata = (
        tmp_path
        / "data"
        / "components"
        / "_catalog_only"
        / "imu"
        / "imu-observed.yaml"
    )
    raw = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    raw["physical_validation_level"] = "bench_observed"
    _write_yaml(metadata, raw)

    try:
        generator.build_catalog(tmp_path)
    except generator.CatalogBuildError as exc:
        assert "physical_validation_level must be one of" in str(exc)
    else:
        raise AssertionError("unknown physical validation level was accepted")


def test_catalog_only_component_rejects_evidence_path_escape(
    tmp_path: Path,
) -> None:
    generator = _load_module(
        GENERATOR_PATH, "generate_hardware_catalog_evidence_escape"
    )
    _write_minimal_truth_tree(tmp_path)
    metadata = (
        tmp_path
        / "data"
        / "components"
        / "_catalog_only"
        / "imu"
        / "imu-observed.yaml"
    )
    raw = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    raw["evidence_ref"] = "../../outside.md"
    _write_yaml(metadata, raw)

    try:
        generator.build_catalog(tmp_path)
    except generator.CatalogBuildError as exc:
        assert "must stay below docs/validation/" in str(exc)
    else:
        raise AssertionError("escaping catalog evidence path was accepted")


def test_catalog_only_component_missing_from_generated_catalog_is_blocked(
    tmp_path: Path,
) -> None:
    gate = _load_module(GATE_PATH, "check_hardware_catalog_truth_catalog_only")
    generator = _load_module(
        GENERATOR_PATH, "generate_hardware_catalog_catalog_only"
    )
    _write_minimal_truth_tree(tmp_path)
    catalog = generator.build_catalog(tmp_path)
    catalog["components"] = [
        item for item in catalog["components"] if item["id"] != "imu-observed"
    ]
    out = tmp_path / "data" / "components" / "index.generated.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(generator.render_catalog(catalog), encoding="utf-8")

    summary = gate.run_checks(tmp_path)
    assert any(
        "catalog-only component missing: imu-observed" in issue
        for issue in summary["issues"]
    )
