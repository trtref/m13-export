"""
JIHAD — Board manifest validator + structural integrity tests.

Covers:
- Every board.yaml under embedded/boards/ parses + validates (R2.1.6).
- The validator rejects malformed manifests (positive + negative cases).
- DAL-A completeness rule fires on flight boards lacking pyro/wdg.
  (FTS-completeness check REMOVED 2026-05-12 — fire-and-forget tactical;
   see HARDWARE_MASTER_PLAN.md v1.15.)
- Pin-uniqueness rule (SR-DRV-009: arm_switch != double_vote).

Run::

    PYTHONPATH=py_glue python3 -m pytest py_glue/tests/test_board_manifests.py -v

@req SR-BRD-001, SR-BRD-002, SR-DRV-007, SR-DRV-009
"""

from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
BOARDS_DIR = REPO_ROOT / "embedded" / "boards"


def _load_validator():
    """Import the validator without polluting sys.path."""
    spec = importlib.util.spec_from_file_location(
        "_jihad_board_validator",
        TOOLS_DIR / "board_manifest_validator.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_jihad_board_validator", mod)
    spec.loader.exec_module(mod)
    return mod


validator = _load_validator()


def _minimal_valid_manifest() -> dict:
    """Smallest manifest that should pass: dev board, no flight subsystems."""
    return {
        "schema_version": 1,
        "board_id": "minimal-test",
        "profile": "mcu",               # Rule #8 — required by validator + schema
        "display_name": "Minimal Test Board",
        "status": "draft",
        "dal_target": "D",
        "mcu": {
            "family": "stm32h7",
            "part_number": "STM32H743ZIT6",
            "core": "cortex-m7",
            "fpu": "double-precision",
            "flash_kb": 2048,
            "sram_kb": 1024,
            "sysclk_hz": 480_000_000,
        },
        "clock_tree": {
            "source": "HSE",
            "source_hz": 8_000_000,
            "pll": {"m": 4, "n": 480, "p": 2},
        },
        "memory_map": {
            "flash": {"origin": "0x08000000", "length_kb": 2048},
            "ram":   {"origin": "0x24000000", "length_kb": 512},
        },
        "capabilities": [],
    }


def _minimal_flight_manifest() -> dict:
    """Smallest DAL-B manifest (must declare pyro+watchdog).

    The board contract contains pre-launch pyro arming and watchdog metadata;
    it has no post-launch stop-command block.
    """
    m = _minimal_valid_manifest()
    m["board_id"] = "flight-test"
    m["display_name"] = "Flight Test Board"
    m["dal_target"] = "B"
    m["watchdogs"] = {"iwdg_timeout_ms": 200}
    m["actuators"] = {
        "pyro": {
            "channels": 4,
            "driver": "irf7416-mosfet",
            "arm_switch_pin": "PD10",
            "double_vote_pin": "PD11",
        },
    }
    return m


# ─────────────────────── Positive cases ─────────────────────────

def test_minimal_valid_manifest_passes():
    validator.validate_manifest(_minimal_valid_manifest())


def test_minimal_flight_manifest_passes():
    validator.validate_manifest(_minimal_flight_manifest())


def test_power_monitor_calibration_facts_pass_both_validators():
    m = _minimal_valid_manifest()
    m["power"] = {
        "voltage_nominal_v": 28.0,
        "brownout_threshold_v": 18.0,
        "monitors": [
            {
                "rail": "POWER_MODULE_1",
                "part": "INA228",
                "shunt_ohms": 0.0005,
                "measurement_full_scale_a": 327.68,
            }
        ],
    }
    validator.validate_manifest(m)
    assert validator.jsonschema_errors(m) == []


def test_connector_power_envelope_passes_both_validators():
    m = _minimal_valid_manifest()
    m["communications"] = {
        "gps_primary": {
            "part": "Test GNSS",
            "bus": "UART5",
            "supply_voltage_v": 5.0,
            "connector_current_limit_a": 1.0,
            "connector_current_limit_basis": "connector_protection",
            "connector_current_limit_source": "docs/validation/test-gnss.md",
        }
    }
    validator.validate_manifest(m)
    assert validator.jsonschema_errors(m) == []


@pytest.mark.parametrize(
    "missing_field",
    [
        "supply_voltage_v",
        "connector_current_limit_a",
        "connector_current_limit_basis",
        "connector_current_limit_source",
    ],
)
def test_connector_power_envelope_rejects_partial_authority(missing_field: str):
    envelope = {
        "supply_voltage_v": 5.0,
        "connector_current_limit_a": 1.0,
        "connector_current_limit_basis": "connector_protection",
        "connector_current_limit_source": "docs/validation/test-gnss.md",
    }
    del envelope[missing_field]
    m = _minimal_valid_manifest()
    m["communications"] = {"gps_primary": envelope}
    with pytest.raises(validator.ValidationError, match=missing_field):
        validator.validate_manifest(m)
    assert validator.jsonschema_errors(m)


def test_connector_power_envelope_rejects_unknown_basis():
    m = _minimal_valid_manifest()
    m["communications"] = {
        "gps_primary": {
            "supply_voltage_v": 5.0,
            "connector_current_limit_a": 1.0,
            "connector_current_limit_basis": "manufacturer_typical",
            "connector_current_limit_source": "docs/validation/test-gnss.md",
        }
    }
    with pytest.raises(
        validator.ValidationError, match="connector_current_limit_basis"
    ):
        validator.validate_manifest(m)
    assert validator.jsonschema_errors(m)


def test_endpoint_power_allocation_passes_both_validators():
    m = _minimal_valid_manifest()
    m["power"] = {
        "voltage_nominal_v": 5.0,
        "brownout_threshold_v": 4.5,
        "endpoint_allocations": {
            "imu_primary": {
                "rail_id": "VDD_3V3_SENSORS3",
                "supply_voltage_v": 3.3,
                "current_limit_a": 0.25,
                "limit_basis": "reference_design_regulator_capacity",
                "reference_part": "LP5907-Q1 (preferred reference design)",
                "source": "docs/validation/test-sensor-rail.md",
            }
        },
    }
    validator.validate_manifest(m)
    assert validator.jsonschema_errors(m) == []


@pytest.mark.parametrize(
    "missing_field",
    ["rail_id", "supply_voltage_v", "current_limit_a", "limit_basis", "source"],
)
def test_endpoint_power_allocation_rejects_partial_authority(missing_field: str):
    allocation = {
        "rail_id": "VDD_3V3_SENSORS3",
        "supply_voltage_v": 3.3,
        "current_limit_a": 0.25,
        "limit_basis": "reference_design_regulator_capacity",
        "source": "docs/validation/test-sensor-rail.md",
    }
    del allocation[missing_field]
    m = _minimal_valid_manifest()
    m["power"] = {
        "voltage_nominal_v": 5.0,
        "brownout_threshold_v": 4.5,
        "endpoint_allocations": {"imu_primary": allocation},
    }
    with pytest.raises(validator.ValidationError, match=missing_field):
        validator.validate_manifest(m)
    assert validator.jsonschema_errors(m)


def test_endpoint_power_allocation_rejects_component_current_basis():
    m = _minimal_valid_manifest()
    m["power"] = {
        "voltage_nominal_v": 5.0,
        "brownout_threshold_v": 4.5,
        "endpoint_allocations": {
            "imu_primary": {
                "rail_id": "VDD_3V3_SENSORS3",
                "supply_voltage_v": 3.3,
                "current_limit_a": 0.25,
                "limit_basis": "manufacturer_typical",
                "source": "docs/validation/test-sensor-rail.md",
            }
        },
    }
    with pytest.raises(validator.ValidationError, match="limit_basis"):
        validator.validate_manifest(m)
    assert validator.jsonschema_errors(m)


def test_mpilot_ina228_manifest_matches_runtime_calibration_constants():
    import re

    import yaml

    board = yaml.safe_load((BOARDS_DIR / "mpilot-h753" / "board.yaml").read_text())
    monitors = {monitor["rail"]: monitor for monitor in board["power"]["monitors"]}
    pin_map = (BOARDS_DIR / "mpilot-h753" / "pin_map.hpp").read_text()

    def cpp_double(name: str) -> float:
        match = re.search(rf"\b{name}\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*;", pin_map)
        assert match is not None, f"missing mPilot runtime constant {name}"
        return float(match.group(1))

    for rail, prefix in (
        ("POWER_MODULE_1", "INA228_PM1"),
        ("POWER_MODULE_2", "INA228_PM2"),
    ):
        monitor = monitors[rail]
        shunt_ohms = float(monitor["shunt_ohms"])
        full_scale_a = float(monitor["measurement_full_scale_a"])
        assert shunt_ohms == cpp_double(f"{prefix}_SHUNT_OHMS")
        assert full_scale_a == cpp_double(f"{prefix}_MEASUREMENT_FULL_SCALE_A")
        current_lsb_a = full_scale_a / 524_288.0
        assert int(13_107_200_000.0 * current_lsb_a * shunt_ohms) == 4096


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("shunt_ohms", 0.0),
        ("shunt_ohms", -0.0005),
        ("shunt_ohms", True),
        ("measurement_full_scale_a", 0.0),
        ("measurement_full_scale_a", -1.0),
        ("measurement_full_scale_a", "327.68"),
    ],
)
def test_power_monitor_calibration_facts_fail_both_validators(field, value):
    m = _minimal_valid_manifest()
    m["power"] = {
        "voltage_nominal_v": 28.0,
        "brownout_threshold_v": 18.0,
        "monitors": [
            {
                "rail": "POWER_MODULE_1",
                "shunt_ohms": 0.0005,
                "measurement_full_scale_a": 327.68,
                field: value,
            }
        ],
    }
    with pytest.raises(validator.ValidationError, match=field):
        validator.validate_manifest(m)
    assert validator.jsonschema_errors(m)


def test_promoted_physical_level_requires_evidence():
    m = _minimal_valid_manifest()
    m["physical_validation_level"] = "pcb_fabricated"
    with pytest.raises(
        validator.ValidationError, match="physical_validation_evidence"
    ):
        validator.validate_manifest(m)


def test_catalog_only_remains_backward_compatible_without_evidence():
    m = _minimal_valid_manifest()
    m["physical_validation_level"] = "catalog_only"
    validator.validate_manifest(m)


def test_invalid_physical_validation_level_fails_loud():
    m = _minimal_valid_manifest()
    m["physical_validation_level"] = "bench_swd"
    with pytest.raises(
        validator.ValidationError, match="physical_validation_level"
    ):
        validator.validate_manifest(m)


def test_promoted_level_accepts_durable_validation_path():
    m = _minimal_valid_manifest()
    m["physical_validation_level"] = "pcb_fabricated"
    m["physical_validation_evidence"] = (
        "docs/validation/example/board_bench.md"
    )
    validator.validate_manifest(m)


@pytest.mark.parametrize("board_dir", [
    p for p in BOARDS_DIR.iterdir()
    if p.is_dir() and not p.name.startswith("_") and (p / "board.yaml").is_file()
] if BOARDS_DIR.is_dir() else [],
    ids=lambda p: p.name,
)
def test_real_board_manifest_validates(board_dir: Path):
    """Every committed board.yaml under embedded/boards/ must pass."""
    assert validator.validate_path(board_dir, verbose=False)


# ─────────────────────── Negative cases ─────────────────────────

def test_missing_required_top_level_fails():
    m = _minimal_valid_manifest()
    del m["mcu"]
    with pytest.raises(validator.ValidationError, match="missing required field 'mcu'"):
        validator.validate_manifest(m)


def test_wrong_schema_version_fails():
    m = _minimal_valid_manifest()
    m["schema_version"] = 2
    with pytest.raises(validator.ValidationError, match="schema_version"):
        validator.validate_manifest(m)


def test_invalid_status_fails():
    m = _minimal_valid_manifest()
    m["status"] = "ready"
    with pytest.raises(validator.ValidationError, match="status"):
        validator.validate_manifest(m)


def test_invalid_capability_fails():
    m = _minimal_valid_manifest()
    m["capabilities"] = ["fins", "flux-capacitor"]
    with pytest.raises(validator.ValidationError, match="flux-capacitor"):
        validator.validate_manifest(m)


def test_duplicate_capability_fails():
    m = _minimal_valid_manifest()
    m["capabilities"] = ["fins", "pyro", "fins"]
    with pytest.raises(validator.ValidationError, match="duplicate"):
        validator.validate_manifest(m)


def test_invalid_origin_fails():
    m = _minimal_valid_manifest()
    m["memory_map"]["flash"]["origin"] = "not-hex"
    with pytest.raises(validator.ValidationError, match="origin"):
        validator.validate_manifest(m)


def test_sysclk_out_of_range_fails():
    m = _minimal_valid_manifest()
    m["mcu"]["sysclk_hz"] = 5_000  # absurdly low
    with pytest.raises(validator.ValidationError, match="sysclk_hz"):
        validator.validate_manifest(m)


# ──────── DAL-A completeness rules ────────

def test_flight_board_without_pyro_fails():
    m = _minimal_flight_manifest()
    del m["actuators"]
    with pytest.raises(validator.ValidationError, match="pyro"):
        validator.validate_manifest(m)


# test_flight_board_without_fts_fails REMOVED 2026-05-12 —
# fire-and-forget tactical scope (HARDWARE_MASTER_PLAN.md v1.15).
# The DAL-B manifest no longer requires an `fts:` block; absence is
# now the expected steady state. Negative coverage:
# `test_flight_board_with_fts_block_fails` asserts the legacy block
# is rejected by `additionalProperties: false`.

def test_flight_board_with_fts_block_fails():
    """Legacy `fts:` block must be rejected post-v1.15 — the schema's
    top-level `additionalProperties: false` catches lingering uses."""
    m = _minimal_flight_manifest()
    m["fts"] = {
        "receiver": "XBee-Pro-900HP",
        "hmac_algo": "sha256",
        "abort_pin": "PC13",
    }
    with pytest.raises(validator.ValidationError):
        validator.validate_manifest(m)


def test_flight_board_without_watchdog_fails():
    m = _minimal_flight_manifest()
    del m["watchdogs"]
    with pytest.raises(validator.ValidationError, match="iwdg_timeout_ms"):
        validator.validate_manifest(m)


def test_dev_board_without_flight_subsystems_passes():
    """dal_target=D is not subject to flight-subsystem requirement."""
    m = _minimal_valid_manifest()
    # No pyro/watchdog on dev board — must pass
    validator.validate_manifest(m)


# ──────── Pin uniqueness (SR-DRV-009) ────────

def test_pyro_arm_pin_equals_double_vote_pin_fails():
    """SR-DRV-009: arm switch and double-vote pin must be independent."""
    m = _minimal_flight_manifest()
    m["actuators"]["pyro"]["arm_switch_pin"] = "PD10"
    m["actuators"]["pyro"]["double_vote_pin"] = "PD10"  # same pin!
    with pytest.raises(validator.ValidationError, match="double_vote_pin"):
        validator.validate_manifest(m)


def test_pyro_pins_different_passes():
    m = _minimal_flight_manifest()
    m["actuators"]["pyro"]["arm_switch_pin"] = "PD10"
    m["actuators"]["pyro"]["double_vote_pin"] = "PD11"
    validator.validate_manifest(m)


# ──────── Board id constraints ────────

def test_board_id_with_uppercase_fails():
    m = _minimal_valid_manifest()
    m["board_id"] = "Bad-Id"
    with pytest.raises(validator.ValidationError, match="board_id"):
        validator.validate_manifest(m)


def test_board_id_with_underscore_fails():
    m = _minimal_valid_manifest()
    m["board_id"] = "bad_id"
    with pytest.raises(validator.ValidationError, match="board_id"):
        validator.validate_manifest(m)


# HMAC algo enforcement tests REMOVED 2026-05-12 — the FTS block they
# exercised is gone (fire-and-forget tactical scope, see
# HARDWARE_MASTER_PLAN.md v1.15). HMAC enforcement on the downlink
# telemetry path is covered by tests in `core_cpp/tests/test_telemetry`.


# ──────── Structural sanity of the existing tree ────────

def test_boards_directory_has_at_least_one_board():
    """R2.1 acceptance gate: at least one board directory exists."""
    if not BOARDS_DIR.is_dir():
        pytest.skip("embedded/boards/ not yet populated")
    boards = [p for p in BOARDS_DIR.iterdir()
              if p.is_dir() and not p.name.startswith("_")
              and (p / "board.yaml").is_file()]
    assert len(boards) >= 1, \
        f"R2.1 expects at least one board; found {len(boards)}"


# ─────────────────────── SR-BRD-002 — pin uniqueness ───────────────

def test_two_sensors_same_cs_pin_fails():
    """SR-BRD-002: two distinct sensors cannot claim the same CS pin."""
    m = _minimal_flight_manifest()
    m["sensors"] = {
        "imu_primary": {"part": "ICM-42688-P", "bus": "spi", "cs_pin": "PB12"},
        "mag":         {"part": "RM3100",       "bus": "spi", "cs_pin": "PB12"},
    }
    with pytest.raises(validator.ValidationError, match="SR-BRD-002"):
        validator.validate_manifest(m)


def test_sensor_cs_collides_with_pyro_arm_pin_fails():
    """Cross-section collision (sensor vs actuator) is still a collision."""
    m = _minimal_flight_manifest()
    m["sensors"] = {
        "imu_primary": {"part": "ICM-42688-P", "bus": "spi",
                         "cs_pin": "PD10"},  # same as pyro.arm_switch_pin
    }
    with pytest.raises(validator.ValidationError, match="SR-BRD-002"):
        validator.validate_manifest(m)


def test_imu_redundant_array_pins_unique_passes():
    """Three IMUs with distinct CS / DRDY lines must validate."""
    m = _minimal_flight_manifest()
    m["sensors"] = {
        "imu_primary":   {"part": "ICM-42688-P", "bus": "spi",
                            "cs_pin": "PB12", "drdy_pin": "PE4"},
        "imu_redundant": [
            {"part": "ICM-42688-P", "bus": "spi",
             "cs_pin": "PB13", "drdy_pin": "PE5"},
            {"part": "BMI088",      "bus": "spi",
             "cs_pin": "PB14", "drdy_pin": "PE6"},
        ],
    }
    validator.validate_manifest(m)  # must not raise


def test_imu_redundant_collision_within_array_fails():
    """SR-BRD-002 catches collisions inside an array (not just between
    sections)."""
    m = _minimal_flight_manifest()
    m["sensors"] = {
        "imu_redundant": [
            {"part": "ICM-42688-P", "bus": "spi",
             "cs_pin": "PB13", "drdy_pin": "PE5"},
            {"part": "BMI088",      "bus": "spi",
             "cs_pin": "PB13", "drdy_pin": "PE6"},  # collides on PB13
        ],
    }
    with pytest.raises(validator.ValidationError, match="SR-BRD-002"):
        validator.validate_manifest(m)


def test_storage_cs_collides_with_sensor_cs_fails():
    """Storage devices share the GPIO namespace with sensors."""
    m = _minimal_flight_manifest()
    m["sensors"] = {
        "imu_primary": {"part": "ICM-42688-P", "bus": "spi",
                         "cs_pin": "PA4"},  # same as default storage.config_fram
    }
    m["storage"] = {
        "config_fram": {"part": "MB85RC256V", "bus": "spi",
                         "cs_pin": "PA4", "size_kb": 32},
    }
    with pytest.raises(validator.ValidationError, match="SR-BRD-002"):
        validator.validate_manifest(m)




# ─────────────────────── R2.2 Pixhawk 6X — SR-BRD-013 ──────────────


def test_pixhawk_6x_manifest_passes():
    """R2.2 acceptance gate: pixhawk-6x board.yaml validates cleanly."""
    p = BOARDS_DIR / "pixhawk-6x" / "board.yaml"
    if not p.is_file():
        pytest.skip("pixhawk-6x board.yaml not present")
    assert validator.validate_path(p.parent, verbose=False)


def test_pixhawk_6x_clock_math_yields_480mhz():
    """SR-BRD-013: PLL1 math (HSE/M*N/P) must produce 480 MHz SYSCLK.

    Transcription origin: PX4 boards/px4/fmu-v6x/nuttx-config/include/board.h
    (PROVENANCE.md §3 row 1).  Drift between board.yaml and the C++
    constants in clock_init.cpp would silently cause an over- or
    under-clock that can only be diagnosed on real silicon.
    """
    p = BOARDS_DIR / "pixhawk-6x" / "board.yaml"
    if not p.is_file():
        pytest.skip("pixhawk-6x board.yaml not present")
    import yaml
    m = yaml.safe_load(p.read_text())
    hse = int(m["clock_tree"]["source_hz"])
    pll = m["clock_tree"]["pll"]
    sysclk = (hse // int(pll["m"])) * int(pll["n"]) // int(pll["p"])
    assert sysclk == 480_000_000, \
        f"Pixhawk 6X PLL math yields {sysclk} Hz; SR-BRD-013 requires 480 MHz"
    declared_sysclk = int(m["mcu"]["sysclk_hz"])
    assert declared_sysclk == sysclk, \
        f"mcu.sysclk_hz ({declared_sysclk}) ≠ derived {sysclk} (manifest drift)"


def test_pixhawk_6x_clock_init_cpp_matches_yaml():
    """SR-BRD-013: clock_init.cpp constants and board.yaml MUST agree.

    Reads the C++ source as text and asserts the documented constants
    line up with the YAML.  Catches drift introduced by editing one
    file but not the other.
    """
    yaml_path = BOARDS_DIR / "pixhawk-6x" / "board.yaml"
    cpp_path  = BOARDS_DIR / "pixhawk-6x" / "clock_init.cpp"
    if not yaml_path.is_file() or not cpp_path.is_file():
        pytest.skip("pixhawk-6x not yet populated")
    import re, yaml
    m = yaml.safe_load(yaml_path.read_text())
    src = cpp_path.read_text()

    def _find_uint(name: str) -> int:
        match = re.search(rf"{name}\s*=\s*([\d_']+)u?\s*;", src)
        assert match is not None, f"could not find {name} in clock_init.cpp"
        return int(match.group(1).replace("_", "").replace("'", ""))

    assert _find_uint("HSE_HZ")  == int(m["clock_tree"]["source_hz"])
    assert _find_uint("PLL1_M")  == int(m["clock_tree"]["pll"]["m"])
    assert _find_uint("PLL1_N")  == int(m["clock_tree"]["pll"]["n"])
    assert _find_uint("PLL1_P")  == int(m["clock_tree"]["pll"]["p"])
    assert _find_uint("PLL1_Q")  == int(m["clock_tree"]["pll"]["q"])
    assert _find_uint("PLL1_R")  == int(m["clock_tree"]["pll"]["r"])
    assert _find_uint("AHB_DIV") == int(m["clock_tree"]["peripheral_dividers"]["ahb"])
    assert _find_uint("APB_DIV") == int(m["clock_tree"]["peripheral_dividers"]["apb1"])


def test_pixhawk_6x_flash_origin_after_px4_bootloader():
    """SR-BRD-013: linker.ld FLASH origin must be 0x08020000.

    PX4 bootloader occupies the first 128 KB of FLASH (0x08000000..
    0x0801FFFF) on Pixhawk 6X. The JIHAD application image MUST start
    at 0x08020000 or px_uploader.py refuses the upload.
    """
    linker = BOARDS_DIR / "pixhawk-6x" / "linker.ld"
    if not linker.is_file():
        pytest.skip("pixhawk-6x linker.ld not present")
    src = linker.read_text()
    import re
    match = re.search(
        r"FLASH\s*\(rx\)\s*:\s*ORIGIN\s*=\s*(0x[0-9A-Fa-f_]+)\s*,\s*"
        r"LENGTH\s*=\s*(\d+)K", src)
    assert match is not None, "FLASH region missing from linker.ld"
    origin = int(match.group(1).replace("_", ""), 16)
    length = int(match.group(2)) * 1024
    assert origin == 0x08020000, \
        f"FLASH origin must be 0x08020000 (after PX4 bootloader); got {origin:#x}"
    # J-CRT Phase 4B: multi-partition layout — app FLASH is 896K (sectors 1-7
    # bank 1), with 4×128K data sections in bank 2 (MISSION_SEC, PARAMS_SEC,
    # GAIN_TBL_SEC, CATALOG_SEC). Total usable = 896 + 512 = 1408K.
    assert length == 896 * 1024, \
        f"FLASH length must be 896K (multi-partition); got {length // 1024}K"


def test_pixhawk_6x_manifest_matches_runtime_variant_sensor_pins():
    """The family manifest's V6X_8 candidate matches the pinned variant catalog."""
    p = BOARDS_DIR / "pixhawk-6x" / "board.yaml"
    if not p.is_file():
        pytest.skip("pixhawk-6x board.yaml not present")
    import yaml
    m = yaml.safe_load(p.read_text())
    assert m.get("variant_catalog") == "variants.yaml"
    assert m.get("variant_detection", {}).get("authority") == "runtime_only"
    variants = yaml.safe_load((p.parent / m["variant_catalog"]).read_text())
    v6x8 = variants["variants"]["V6X_8"]["sensors"]
    sensors = m.get("sensors", {})
    primary = sensors.get("imu_primary", {})
    redundant = sensors.get("imu_redundant", [])
    authored = [primary, *redundant]
    assert len(authored) == len(v6x8) == 3
    assert [row.get("bus") for row in authored] == [row["position"] for row in v6x8]
    assert [row.get("cs_pin") for row in authored] == [row["cs_pin"] for row in v6x8]
    assert [row.get("drdy_pin") for row in authored] == [row["drdy_pin"] for row in v6x8]


def test_pixhawk_6x_pyro_requires_shield():
    """SR-BRD-013: DAL-A pyro on Pixhawk 6X is shield-mediated.

    Pixhawk 6X has NO on-FMU pyro driver.  The manifest must declare
    requires_shield.

    """
    p = BOARDS_DIR / "pixhawk-6x" / "board.yaml"
    if not p.is_file():
        pytest.skip("pixhawk-6x board.yaml not present")
    import yaml
    m = yaml.safe_load(p.read_text())
    pyro = m.get("actuators", {}).get("pyro", {})
    assert pyro.get("on_board") is False, \
        "Pixhawk 6X has no on-FMU pyro; on_board must be false"
    assert pyro.get("requires_shield") is True, \
        "Pixhawk 6X pyro must declare requires_shield: true (R2.5 deferred)"
    assert "fts" not in m, (
        "FTS block must not appear in pixhawk-6x manifest — fire-and-forget "
        "tactical scope (HARDWARE_MASTER_PLAN.md v1.15)."
    )


# ─────────────── Sentinel pin token handling (SR-BRD-002 amendment) ────


def test_sentinel_vendor_pin_does_not_collide():
    """SR-BRD-002 amendment: sentinel tokens are not real GPIO assignments.

    Multiple sensors with ``cs_pin: vendor`` must NOT trigger a pin
    uniqueness collision because ``vendor`` means "wired by the COTS
    board manufacturer; not in JIHAD's pin map".
    """
    m = _minimal_flight_manifest()
    m["sensors"] = {
        "imu_primary": {"part": "ICM-45686", "bus": "spi", "cs_pin": "vendor"},
        "imu_redundant": [
            {"part": "ICM-42688P", "bus": "spi", "cs_pin": "vendor"},
            {"part": "BMI088",     "bus": "spi", "cs_pin": "vendor"},
        ],
        "mag": {"part": "BMM150", "bus": "i2c", "cs_pin": "vendor"},
    }
    validator.validate_manifest(m)  # must not raise


def test_sentinel_external_and_absent_pin_do_not_collide():
    """SR-BRD-002 amendment: ``external``, ``absent``, ``none`` skipped too."""
    m = _minimal_flight_manifest()
    m["sensors"] = {
        "imu_primary": {"part": "ICM-42688P", "bus": "spi",
                        "cs_pin": "PB12", "drdy_pin": "PE4"},
        "gps":         {"part": "external",   "bus": "uart",
                        "cs_pin": "external"},
        "pitot":       {"part": "external",   "bus": "i2c",
                        "cs_pin": "absent"},
        "mag":         {"part": "BMM150",     "bus": "i2c",
                        "cs_pin": "none"},
    }
    validator.validate_manifest(m)  # must not raise


def test_real_pin_collision_still_caught_with_sentinels_present():
    """The sentinel exemption must NOT mask a real collision."""
    m = _minimal_flight_manifest()
    m["sensors"] = {
        "imu_primary":   {"part": "ICM-42688P", "bus": "spi",
                          "cs_pin": "vendor"},                # sentinel — skipped
        "imu_redundant": [{"part": "BMI088",    "bus": "spi",
                           "cs_pin": "PB12"}],                 # real
        "mag":           {"part": "BMM150",     "bus": "spi",
                          "cs_pin": "PB12"},                   # real — collides
    }
    with pytest.raises(validator.ValidationError, match="SR-BRD-002"):
        validator.validate_manifest(m)
