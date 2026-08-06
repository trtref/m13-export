"""Current scheduler-rate reach contract for FlightGncPackage.

The retired Mission/Params host-replay claim is intentionally not restored.
This test pins the live simulation schema, signed parameter authority, and the
honest partial package-native board-equivalence status.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from pydantic import ValidationError

from m13_py.server import flight_packages
from m13_py.server.schemas import RunRequest


ROOT = Path(__file__).resolve().parents[2]


def _scheduler_rates(guidance_rate_hz: int) -> dict[str, int]:
    return {
        "nav_rate_hz": 1000,
        "guidance_rate_hz": guidance_rate_hz,
        "control_rate_hz": 250,
        "telemetry_rate_hz": 50,
        "health_rate_hz": 10,
    }


def test_package_native_board_equivalence_is_honestly_partial() -> None:
    registry = yaml.safe_load(
        (ROOT / "docs/system/PIPELINE_EQUIVALENCE_REGISTRY.yaml").read_text(
            encoding="utf-8"
        )
    )
    entry = next(
        item
        for item in registry["entries"]
        if item["id"] == "flight-gnc-scheduler-rate-execution"
    )
    assert entry["audience_field"] == "flight_gnc.scheduler_rates"
    assert entry["status"] == "partial"
    assert entry["test_path"] == "embedded/firmware/tests/test_flight_bindings.cpp"


def test_run_schema_accepts_150_hz_with_exact_lcm_step() -> None:
    request = RunRequest(
        dt=1.0 / 3000.0,
        launch_latitude_deg=0.0,
        launch_longitude_deg=0.0,
        scheduler_rates=_scheduler_rates(150),
    )
    assert request.scheduler_rates.guidance_rate_hz == 150


def test_run_schema_rejects_150_hz_at_one_khz_step() -> None:
    with pytest.raises(ValidationError, match="scheduler_rates"):
        RunRequest(
            dt=0.001,
            launch_latitude_deg=0.0,
            launch_longitude_deg=0.0,
            scheduler_rates=_scheduler_rates(150),
        )


def test_compiler_reads_guidance_rate_from_signed_parameter_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = {
        "scheduler.nav_rate_hz": 1000,
        "scheduler.guidance_rate_hz": 150,
        "scheduler.control_rate_hz": 250,
        "scheduler.telemetry_rate_hz": 50,
        "scheduler.health_rate_hz": 10,
    }
    monkeypatch.setattr(
        flight_packages.parameters,
        "get_info",
        lambda: SimpleNamespace(store_version=11),
    )
    monkeypatch.setattr(
        flight_packages.parameters,
        "list_parameters",
        lambda: [
            SimpleNamespace(
                id=parameter_id,
                kind="int",
                unit="Hz",
                value=value,
                range=[1, 5000],
            )
            for parameter_id, value in rows.items()
        ],
    )

    rates = flight_packages._scheduler_rates_from_parameter_store()

    assert rates.guidance_hz == 150.0
    assert rates.allocation_hz == rates.control_hz == 250.0
