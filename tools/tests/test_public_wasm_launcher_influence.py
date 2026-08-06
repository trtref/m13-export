"""Black-box physics tests against the exact browser artifact."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from wasm_source_fingerprint import compute_fingerprint  # noqa: E402


def _probe() -> dict[str, object]:
    result = subprocess.run(
        ["node", "tools/probe_public_wasm_launcher.mjs"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def test_public_wasm_is_built_from_current_physics_source() -> None:
    assert _probe()["fingerprint"] == compute_fingerprint(ROOT)


def test_tube_pressure_changes_real_release_speed_by_large_margin() -> None:
    result = _probe()
    zero = result["zeroPressure"]["releaseSpeedMps"]
    nominal = result["nominalPressure"]["releaseSpeedMps"]
    high = result["highPressure"]["releaseSpeedMps"]
    assert nominal > zero * 5
    assert high > nominal * 5


def test_tube_pressure_changes_full_trajectory_apogee() -> None:
    result = _probe()
    zero = result["zeroPressure"]["maxAltitudeM"]
    nominal = result["nominalPressure"]["maxAltitudeM"]
    high = result["highPressure"]["maxAltitudeM"]
    assert nominal > zero + 25
    assert high > nominal + 250


def test_release_metric_equals_realized_snapshot_speed() -> None:
    result = _probe()
    for key in ("zeroPressure", "nominalPressure", "highPressure"):
        case = result[key]
        assert case["metrics"]["exitVelocityMps"] == case["releaseSpeedMps"]


def test_pressure_can_change_release_event_timing() -> None:
    result = _probe()
    nominal_time = result["nominalPressure"]["metrics"]["releaseTimeS"]
    high_time = result["highPressure"]["metrics"]["releaseTimeS"]
    assert high_time < nominal_time
