"""Rule #59 tests for ``tools/check_scheduler_rates_truth.py``.

The gate closes J-PIPELINE.E2E.12.1 by proving that
``FlightTasksConfig`` is the canonical source for the runtime scheduler
rates and that the YAML registry cannot drift from the C++ defaults.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_scheduler_rates_truth.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_scheduler_rates_truth", GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_header(tmp_path: Path, body: str) -> Path:
    header = tmp_path / "flight_tasks.hpp"
    header.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    return header


def _write_registry(
    tmp_path: Path,
    header: Path,
    *,
    production_paths: list[Path] | None = None,
) -> Path:
    registry = tmp_path / "SCHEDULER_RATES.yaml"
    header_path = header.relative_to(REPO_ROOT) if header.is_relative_to(REPO_ROOT) else header
    payload = {
        "schema_version": 1,
        "canonical_source": {
            "path": str(header_path),
            "struct": "FlightTasksConfig",
            "marker": "@canonical_source scheduler_rates",
        },
        "rates": [
            {"id": "nav_rate_hz", "default_hz": 1000},
            {"id": "guidance_rate_hz", "default_hz": 100},
            {"id": "control_rate_hz", "default_hz": 250},
            {"id": "telemetry_rate_hz", "default_hz": 50},
            {"id": "health_rate_hz", "default_hz": 10},
        ],
        "literal_scan": {
            "production_paths": [str(p) for p in (production_paths or [])],
        },
    }
    registry.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return registry


def test_live_registry_passes() -> None:
    gate = _load_gate()
    summary = gate.run_checks()
    assert summary["issues"] == []
    assert summary["rates_checked"] == 5
    assert summary["mdb_parameters_checked"] == 5


def test_positive_minimal_registry_matches_sources(tmp_path: Path) -> None:
    gate = _load_gate()
    header = _write_header(
        tmp_path,
        """
        // @canonical_source scheduler_rates
        struct FlightTasksConfig {
            uint32_t nav_rate_hz = 1000;
            uint32_t guidance_rate_hz = 100;
            uint32_t control_rate_hz = 250;
            uint32_t telemetry_rate_hz = 50;
            uint32_t health_rate_hz = 10;
        };
        """,
    )
    summary = gate.run_checks(_write_registry(tmp_path, header))
    assert summary["issues"] == []
    assert summary["rates_checked"] == 5


def test_negative_registry_cpp_default_drift(tmp_path: Path) -> None:
    gate = _load_gate()
    header = _write_header(
        tmp_path,
        """
        // @canonical_source scheduler_rates
        struct FlightTasksConfig {
            uint32_t nav_rate_hz = 500;
            uint32_t guidance_rate_hz = 100;
            uint32_t control_rate_hz = 250;
            uint32_t telemetry_rate_hz = 50;
            uint32_t health_rate_hz = 10;
        };
        """,
    )
    registry = _write_registry(tmp_path, header)
    summary = gate.run_checks(registry)
    assert any("nav_rate_hz" in issue and "1000" in issue for issue in summary["issues"])


def test_negative_missing_canonical_marker(tmp_path: Path) -> None:
    gate = _load_gate()
    header = _write_header(
        tmp_path,
        """
        struct FlightTasksConfig {
            uint32_t nav_rate_hz = 1000;
            uint32_t guidance_rate_hz = 100;
            uint32_t control_rate_hz = 250;
            uint32_t telemetry_rate_hz = 50;
            uint32_t health_rate_hz = 10;
        };
        """,
    )
    registry = _write_registry(tmp_path, header)
    summary = gate.run_checks(registry)
    assert any("canonical marker" in issue for issue in summary["issues"])


def test_negative_extra_cpp_rate_requires_registry_entry(tmp_path: Path) -> None:
    gate = _load_gate()
    header = _write_header(
        tmp_path,
        """
        // @canonical_source scheduler_rates
        struct FlightTasksConfig {
            uint32_t nav_rate_hz = 1000;
            uint32_t guidance_rate_hz = 100;
            uint32_t control_rate_hz = 250;
            uint32_t telemetry_rate_hz = 50;
            uint32_t health_rate_hz = 10;
            uint32_t payload_rate_hz = 5;
        };
        """,
    )
    registry = _write_registry(tmp_path, header)
    summary = gate.run_checks(registry)
    assert any("payload_rate_hz" in issue and "missing" in issue for issue in summary["issues"])


def test_negative_literal_scan_detects_production_mirror_drift(tmp_path: Path) -> None:
    gate = _load_gate()
    header = _write_header(
        tmp_path,
        """
        // @canonical_source scheduler_rates
        struct FlightTasksConfig {
            uint32_t nav_rate_hz = 1000;
            uint32_t guidance_rate_hz = 100;
            uint32_t control_rate_hz = 250;
            uint32_t telemetry_rate_hz = 50;
            uint32_t health_rate_hz = 10;
        };
        """,
    )
    mirror = tmp_path / "host_replay.hpp"
    mirror.write_text("double nav_rate_hz = 800.0;\n", encoding="utf-8")
    registry = _write_registry(tmp_path, header, production_paths=[mirror])
    summary = gate.run_checks(registry)
    assert any("literal-scan" in issue and "nav_rate_hz" in issue for issue in summary["issues"])


def test_cli_json_emits_summary() -> None:
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0
    assert '"rates_checked": 5' in result.stdout
    assert '"mdb_parameters_checked": 5' in result.stdout


def _write_mdb_variant(
    tmp_path: Path,
    mutate,
) -> Path:
    source = yaml.safe_load(
        (REPO_ROOT / "docs/system/MDB.yaml").read_text(encoding="utf-8")
    )
    mutate(source["parameters"])
    target = tmp_path / "MDB.yaml"
    target.write_text(yaml.safe_dump(source, sort_keys=False), encoding="utf-8")
    return target


def test_negative_scheduler_parameter_missing_from_mdb(tmp_path: Path) -> None:
    gate = _load_gate()
    mdb = _write_mdb_variant(
        tmp_path,
        lambda parameters: parameters.pop("scheduler.guidance_rate_hz"),
    )
    summary = gate.run_checks(mdb_path=mdb)
    assert any(
        "scheduler.guidance_rate_hz" in issue and "missing from MDB" in issue
        for issue in summary["issues"]
    )


def test_negative_scheduler_parameter_type_drift(tmp_path: Path) -> None:
    gate = _load_gate()
    mdb = _write_mdb_variant(
        tmp_path,
        lambda parameters: parameters["scheduler.telemetry_rate_hz"].update(
            {"type": "double"}
        ),
    )
    summary = gate.run_checks(mdb_path=mdb)
    assert any(
        "scheduler.telemetry_rate_hz" in issue and "uint32" in issue
        for issue in summary["issues"]
    )


def test_negative_scheduler_parameter_default_drift(tmp_path: Path) -> None:
    gate = _load_gate()
    mdb = _write_mdb_variant(
        tmp_path,
        lambda parameters: parameters["scheduler.health_rate_hz"].update(
            {"default": 20}
        ),
    )
    summary = gate.run_checks(mdb_path=mdb)
    assert any(
        "scheduler.health_rate_hz" in issue and "default" in issue
        for issue in summary["issues"]
    )


def test_negative_fixed_scheduler_range_must_be_exact(tmp_path: Path) -> None:
    gate = _load_gate()
    mdb = _write_mdb_variant(
        tmp_path,
        lambda parameters: parameters["scheduler.nav_rate_hz"].update(
            {"range": [1, 1000]}
        ),
    )
    summary = gate.run_checks(mdb_path=mdb)
    assert any(
        "scheduler.nav_rate_hz" in issue and "fixed rate" in issue
        for issue in summary["issues"]
    )


def test_negative_unregistered_mdb_scheduler_rate(tmp_path: Path) -> None:
    gate = _load_gate()

    def add_extra(parameters):
        parameters["scheduler.payload_rate_hz"] = {
            **parameters["scheduler.health_rate_hz"],
            "default": 5,
            "range": [1, 10],
        }

    mdb = _write_mdb_variant(tmp_path, add_extra)
    summary = gate.run_checks(mdb_path=mdb)
    assert any(
        "scheduler.payload_rate_hz" in issue and "missing from scheduler registry" in issue
        for issue in summary["issues"]
    )
