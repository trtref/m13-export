from __future__ import annotations

import json
from pathlib import Path

import pytest

from m13_py.server.batch_runs import build_fleet_catalog_run_request


ROOT = Path(__file__).resolve().parents[2]


def test_bm21_fleet_request_replays_campaign_execution_inputs() -> None:
    """Fleet must replay the catalog campaign, not RunRequest defaults."""
    status = json.loads(
        (ROOT / "docs/system/MISSION_STATUS_MAP.json").read_text(encoding="utf-8")
    )
    campaign = next(row for row in status["results"] if row["rocket"] == "bm21_lite")
    source = campaign["request"]

    request = build_fleet_catalog_run_request("bm21_lite")

    assert request.dt == pytest.approx(source["dt"])
    assert request.duration == pytest.approx(source["duration"])
    assert request.history_min_dt == pytest.approx(source["history_min_dt"])
    assert request.success_radius_m == pytest.approx(source["success_radius_m"])
    assert request.launch_latitude_deg == pytest.approx(source["launch_latitude_deg"])
    assert request.launch_longitude_deg == pytest.approx(source["launch_longitude_deg"])
    assert request.launch_altitude_m == pytest.approx(source["launch_altitude_m"])
    assert request.target_pose is not None
    assert request.target_pose.position_ned == pytest.approx(
        source["target_pose"]["position_ned"]
    )


def test_dart_fleet_request_preserves_tower_release_and_verified_gnc() -> None:
    request = build_fleet_catalog_run_request("dart_lite")

    assert request.launch_mode is not None
    assert request.launch_mode.launcher_type == "tower"
    assert request.launch_mode.launcher_config is not None
    assert request.launch_mode.launcher_config["trigger"] == {
        "kind": "time", "threshold": 0.01, "fallback_time_s": 7.0,
    }
    assert request.control_backend == "pid-cascade"
    assert request.allocation_backend == "blended"
    assert request.launch_heading_deg == pytest.approx(0.0)
