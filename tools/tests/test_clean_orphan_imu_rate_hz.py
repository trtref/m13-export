"""Rule #59 tests for ``tools/clean_orphan_imu_rate_hz.py``.

Phase 12.3 retires ``hardware.yaml::sensors.imu_rate_hz`` because the field
had no consumer. These tests keep the cleanup honest and regression-proof.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "clean_orphan_imu_rate_hz.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("clean_orphan_imu_rate_hz", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_hardware(root: Path, rel: str, body: str) -> Path:
    path = root / rel / "hardware.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    return path


def test_live_catalog_has_no_orphan_imu_rate_hz() -> None:
    tool = _load_tool()
    summary = tool.check_catalog()
    assert summary.files_scanned >= 40
    assert summary.files_with_legacy_field == []
    assert summary.issues == []


def test_check_mode_reports_legacy_sensor_rate(tmp_path: Path) -> None:
    tool = _load_tool()
    _write_hardware(
        tmp_path,
        "demo",
        """
        fleet_id: demo
        sensors:
          imu_kind: tactical_mems
          imu_rate_hz: 1000
        """,
    )

    summary = tool.check_catalog(tmp_path)

    assert summary.files_scanned == 1
    assert summary.files_with_legacy_field == [str(tmp_path / "demo" / "hardware.yaml")]
    assert "sensors.imu_rate_hz is retired" in summary.issues[0]


def test_write_mode_removes_only_sensors_imu_rate(tmp_path: Path) -> None:
    tool = _load_tool()
    path = _write_hardware(
        tmp_path,
        "demo",
        """
        fleet_id: demo
        sensors:
          imu_kind: tactical_mems
          # keep this nearby comment
          imu_rate_hz: 400
          gyro_bias_dps: 0.05
        notes: |
          The literal imu_rate_hz may appear in prose without being a field.
        """,
    )

    summary = tool.clean_catalog(tmp_path)
    text = path.read_text(encoding="utf-8")

    assert summary.removed_fields == 1
    assert summary.files_changed == [str(path)]
    assert "  imu_rate_hz:" not in text
    assert "# keep this nearby comment" in text
    assert "The literal imu_rate_hz may appear in prose" in text
    assert "gyro_bias_dps: 0.05" in text


def test_write_mode_is_idempotent(tmp_path: Path) -> None:
    tool = _load_tool()
    _write_hardware(
        tmp_path,
        "demo",
        """
        fleet_id: demo
        sensors:
          imu_kind: tactical_mems
          imu_rate_hz: 1000
        """,
    )

    first = tool.clean_catalog(tmp_path)
    second = tool.clean_catalog(tmp_path)

    assert first.removed_fields == 1
    assert second.removed_fields == 0
    assert second.files_changed == []
    assert second.issues == []


def test_cli_check_fails_on_legacy_field(tmp_path: Path) -> None:
    _write_hardware(
        tmp_path,
        "demo",
        """
        fleet_id: demo
        sensors:
          imu_kind: tactical_mems
          imu_rate_hz: 1000
        """,
    )

    result = subprocess.run(
        [
            sys.executable,
            str(TOOL_PATH),
            "--check",
            "--rockets-dir",
            str(tmp_path),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "sensors.imu_rate_hz is retired" in result.stdout
