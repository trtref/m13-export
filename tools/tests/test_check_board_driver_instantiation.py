from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools" / "check_board_driver_instantiation.py"

spec = importlib.util.spec_from_file_location("check_board_driver_instantiation", MODULE_PATH)
assert spec and spec.loader
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def _write_board(root: Path, board_id: str, *, status: str, coverage: float) -> None:
    board_dir = root / "embedded" / "boards" / board_id
    board_dir.mkdir(parents=True)
    (board_dir / "board.yaml").write_text(
        "\n".join(
            [
                "schema_version: 1",
                f"board_id: {board_id}",
                "profile: mcu",
                f'display_name: "{board_id}"',
                f"status: {status}",
                f"driver_coverage_percent: {coverage:.2f}",
                "mcu:",
                "  family: stm32h7",
                "  part_number: STM32H743VIT6",
                "  core: cortex-m7",
                "  flash_kb: 2048",
                "  sram_kb: 1024",
                "  sysclk_hz: 480000000",
                "clock_tree:",
                "  source: HSE",
                "  source_hz: 8000000",
                "  pll: {m: 1, n: 120, p: 2}",
                "memory_map:",
                "  flash: {origin: '0x08000000', length_kb: 2048}",
                "  ram: {origin: '0x24000000', length_kb: 512}",
                "capabilities: []",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _write_bsp(root: Path, board_id: str, drivers: dict[str, str]) -> None:
    board_dir = root / "embedded" / "boards" / board_id
    board_dir.mkdir(parents=True, exist_ok=True)
    lines = ["schema_version: 1", f"board_id: {board_id}", "drivers:"]
    for slot, token in drivers.items():
        lines.append(f"  {slot}: {token}")
    (board_dir / "default.bsp").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_mock_debt(root: Path, *ids: str) -> Path:
    path = root / "docs" / "system" / "MOCK_DEBT.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not ids:
        path.write_text("entries: []\n", encoding="utf-8")
        return path
    rows = ["entries:"]
    for debt_id in ids:
        rows.extend(
            [
                f"  - id: {debt_id}",
                "    kind: deferred_feature",
                "    status: open",
                "    remove_by_session: J-TEST",
            ]
        )
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def _write_inventory(root: Path, board_id: str, body: str) -> Path:
    path = root / "docs" / "system" / "BOARD_PAYLOAD_INVENTORY.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""schema_version: 1
board_driver_coverage:
  schema_version: 1
  threshold_percent: 80.0
  boards:
    {board_id}:
{body}
entries: []
""",
        encoding="utf-8",
    )
    return path


def test_complete_board_passes_strict_threshold(tmp_path: Path) -> None:
    _write_board(tmp_path, "demo-h743", status="production", coverage=100.0)
    _write_bsp(tmp_path, "demo-h743", {"imu_primary": "drivers_imu_demo"})
    inventory = _write_inventory(
        tmp_path,
        "demo-h743",
        """      declared_slots: 1
      wired_slots: 1
      coverage_percent: 100.0
      mock_debt_id: null
      slots:
        imu_primary:
          declared_driver: drivers_imu_demo
          coverage: wired
          evidence: embedded/boards/demo-h743/sensor_buses_init.cpp
""",
    )
    mock_debt = _write_mock_debt(tmp_path)

    summary = gate.run_checks(
        tmp_path,
        inventory,
        mock_debt,
        strict_production_threshold=True,
    )
    assert summary["issues"] == []
    assert summary["boards"]["demo-h743"]["coverage_percent"] == 100.0


def test_missing_registry_row_fails(tmp_path: Path) -> None:
    _write_board(tmp_path, "demo-h743", status="draft", coverage=0.0)
    _write_bsp(tmp_path, "demo-h743", {"imu_primary": "drivers_imu_demo"})
    inventory = _write_inventory(
        tmp_path,
        "demo-h743",
        """      declared_slots: 1
      wired_slots: 0
      coverage_percent: 0.0
      mock_debt_id: board-driver-coverage-incomplete-demo-h743
      slots: {}
""",
    )
    mock_debt = _write_mock_debt(tmp_path, "board-driver-coverage-incomplete-demo-h743")

    summary = gate.run_checks(tmp_path, inventory, mock_debt)
    assert any("missing BSP slots" in issue for issue in summary["issues"])


def test_driver_token_mismatch_fails(tmp_path: Path) -> None:
    _write_board(tmp_path, "demo-h743", status="draft", coverage=100.0)
    _write_bsp(tmp_path, "demo-h743", {"imu_primary": "drivers_imu_real"})
    inventory = _write_inventory(
        tmp_path,
        "demo-h743",
        """      declared_slots: 1
      wired_slots: 1
      coverage_percent: 100.0
      mock_debt_id: null
      slots:
        imu_primary:
          declared_driver: drivers_imu_other
          coverage: wired
          evidence: embedded/boards/demo-h743/sensor_buses_init.cpp
""",
    )
    mock_debt = _write_mock_debt(tmp_path)

    summary = gate.run_checks(tmp_path, inventory, mock_debt)
    assert any("does not match default.bsp token" in issue for issue in summary["issues"])


def test_strict_threshold_blocks_tracked_production_gap(tmp_path: Path) -> None:
    _write_board(tmp_path, "demo-h743", status="production", coverage=50.0)
    _write_bsp(
        tmp_path,
        "demo-h743",
        {"imu_primary": "drivers_imu_demo", "gps": "drivers_gps_demo"},
    )
    inventory = _write_inventory(
        tmp_path,
        "demo-h743",
        """      declared_slots: 2
      wired_slots: 1
      coverage_percent: 50.0
      mock_debt_id: board-driver-coverage-incomplete-demo-h743
      slots:
        imu_primary:
          declared_driver: drivers_imu_demo
          coverage: wired
          evidence: embedded/boards/demo-h743/sensor_buses_init.cpp
        gps:
          declared_driver: drivers_gps_demo
          coverage: pending
          mock_debt_id: board-driver-coverage-incomplete-demo-h743
""",
    )
    mock_debt = _write_mock_debt(tmp_path, "board-driver-coverage-incomplete-demo-h743")

    advisory = gate.run_checks(tmp_path, inventory, mock_debt)
    assert advisory["issues"] == []
    assert advisory["warnings"]

    strict = gate.run_checks(
        tmp_path,
        inventory,
        mock_debt,
        strict_production_threshold=True,
    )
    assert any("status=production" in issue for issue in strict["issues"])


def test_live_repo_registry_matches_default_bsp() -> None:
    summary = gate.run_checks(ROOT)
    assert summary["issues"] == []
    assert summary["total_slots"] == 57
    assert summary["wired_slots"] == 14
    assert summary["boards"]["pixhawk-6x"]["coverage_percent"] == 19.05
    assert summary["boards"]["micoair-h743"]["coverage_percent"] == 31.58
    assert summary["boards"]["badr3-h753"]["coverage_percent"] == 23.53


def test_live_repo_strict_threshold_has_no_undercovered_production_claims() -> None:
    summary = gate.run_checks(ROOT, strict_production_threshold=True)
    assert summary["issues"] == []
    assert summary["warnings"] == []
    assert summary["boards"]["pixhawk-6x"]["status"] == "prototyped"
    assert summary["boards"]["micoair-h743"]["status"] == "prototyped"
