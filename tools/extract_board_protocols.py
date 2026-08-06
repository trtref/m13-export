#!/usr/bin/env python3
"""Generate board protocol slots from board BSP truth sources.

Inputs:
  * embedded/boards/<board>/board.yaml
  * embedded/boards/<board>/default.bsp
  * embedded/boards/<board>/pin_map.hpp

Output:
  * data/components/board_protocols.generated.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - environment failure
    print("extract_board_protocols.py requires PyYAML", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = ROOT / "data" / "components" / "board_protocols.generated.json"

SLOT_CATEGORY = {
    "fc": "fc",
    "imu_primary": "imu",
    "imu_redundant_0": "imu",
    "imu_redundant_1": "imu",
    "gps": "gps",
    "gps_primary": "gps",
    "gps_redundant": "gps",
    "baro": "baro",
    "mag": "mag",
    "pitot": "pitot",
    "seeker": "seeker",
    "servo": "fin-actuator",
    "servo_can": "fin-actuator",
    "can_bus": "fin-actuator",
    "motor_esc": "motor",
    "power_monitor": "power-monitor",
    "power_monitor_pm1": "power-monitor",
    "power_monitor_pm2": "power-monitor",
    "voltage_monitor": "power-monitor",
    "battery_bms": "bms",
    "telemetry": "radio",
    "serial": "radio",
    "pyro": "pyro",
    "spi": "board-bus",
    "i2c": "board-bus",
    "gpio": "board-bus",
    "adc": "board-bus",
    "timer": "board-bus",
    "watchdog": "board-bus",
    "config_fram": "storage",
    "config_eeprom": "storage",
    "flight_log_sd": "storage",
    "secure_element": "board-bus",
    "servo_command": "fin-actuator",
    "servo_feedback": "fin-actuator",
    "fuze": "pyro",
    "ignition": "pyro",
    # A soldered Ethernet PHY is MCU/carrier plumbing, not an external radio
    # installation. Boards may expose the resulting network service elsewhere,
    # but the PHY silicon itself is never operator-authored.
    "ethernet": "board-bus",
    "io_coprocessor": "board-bus",
}

TOKEN_COMPONENT_IDS = {
    "drivers_imu_icm45686": ["imu-icm45686"],
    "drivers_imu_icm42688p": ["imu-icm42688p"],
    "drivers_imu_bmi088": ["imu-bmi088"],
    "drivers_imu_bmi270": ["imu-bmi270"],
    "drivers_imu_icm20649": ["imu-icm20649"],
    "drivers_imu_icm42670p": ["imu-icm42670p"],
    "drivers_imu_iim42652": ["imu-iim42652"],
    "drivers_imu_iim42653": ["imu-iim42653"],
    "drivers_imu_adis16470": ["imu-adis16470"],
    "drivers_baro_bmp388": ["baro-bmp388"],
    "drivers_baro_dps310": ["baro-dps310"],
    "drivers_baro_icp201": ["baro-icp201xx"],
    "drivers_gps_ublox": ["gps-ubx"],
    "drivers_gps_navdata160": ["gps-navdata160"],
    "drivers_gps_dronecan_fix2": ["gps-dronecan-fix2"],
    "drivers_mag_bmm150": ["mag-bmm150"],
    "drivers_mag_ist8310": ["mag-ist8310"],
    "drivers_pitot_ms4525do": ["pitot-ms4525do"],
    "drivers_seeker_serial": ["seeker-gimbal-ir-serial"],
    "drivers_servo_pwm_dshot": ["fin-actuator-pwm-dshot"],
    "drivers_servo_pending": ["fin-actuator-pwm-dshot"],
    "drivers_fdcan": ["fin-actuator-xqpower-can"],
    "drivers_servo_xqpower_can": ["fin-actuator-xqpower-can"],
    "drivers_uart_telemetry": ["radio-rfd900x"],
    "drivers_power_bq40z80": ["bms-bq40z80"],
    "drivers_power_ina226": ["power-monitor-ina226"],
    "drivers_power_ina228": ["power-monitor-ina228"],
    "drivers_storage_fm25v05": ["storage-fm25v05"],
    "drivers_pyro_can_relay_sa": ["pyro-can-relay-sa"],
    # The production tokens intentionally also match a legacy `_pending`
    # suffix through startswith(), so historical BSP fixtures retain their
    # catalog part identity without granting runtime authority.
    "drivers_imu_lins688bf": ["imu-lins688bf"],
    "drivers_storage_24lc64_pending": ["storage-24lc64"],
    "drivers_storage_sdmmc2_pending": ["storage-sdmmc2-card"],
    "drivers_actuator_ac160_uart": ["fin-actuator-ac160"],
    "drivers_actuator_ac160_uart_pending": ["fin-actuator-ac160"],
    "drivers_actuator_ac160_feedback_uart_pending": ["fin-actuator-ac160"],
    "drivers_actuator_framed_servo_can": ["fin-actuator-framed-servo-can"],
    "drivers_fuze_l431_fdcan": ["pyro-l431-fuze"],
    "drivers_ignition_l431_fdcan_pending": ["pyro-l431-ignition"],
    "drivers_eth_lan8742": ["radio-lan8742"],
    "drivers_eth_lan8742_pending": ["radio-lan8742"],
}

DATA_READY_ROLES = {"imu", "baro", "mag", "pitot"}
DATA_READY_TOKEN_MARKERS = {
    # The Pixhawk rev-A SPI1 net retains the upstream ICM20649 label while
    # the authored component is ICM-45686 on that same immutable net.
    "drivers_imu_icm45686": ("ICM20649_DRDY",),
    "drivers_imu_icm42688p": ("ICM42688P_DRDY",),
    "drivers_imu_bmi088": ("BMI088",),
    "drivers_baro_bmp388": ("BMP388_DRDY",),
}


class ProtocolBuildError(RuntimeError):
    pass


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ProtocolBuildError(f"{_rel(path, ROOT)} must contain a YAML mapping")
    return data


def _parse_bsp(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    rows: list[dict[str, Any]] = []
    in_drivers = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        if line.strip() == "drivers:":
            in_drivers = True
            continue
        if not in_drivers:
            continue
        if line and not line.startswith((" ", "\t", "#")):
            break
        match = re.match(r"^\s{2,}([A-Za-z0-9_]+):\s*([^\s#]+)\s*(?:#\s*(.*))?$", line)
        if not match:
            continue
        slot, token, comment = match.groups()
        if token == "absent":
            continue
        rows.append(
            {
                "slot": slot,
                "driver_token": token,
                "comment": (comment or "").strip(),
                "source_line": lineno,
            }
        )
    return rows


def _driver_matrix(path: Path, field: str) -> dict[str, list[str]]:
    raw = _load_yaml(path)
    matrix = raw.get(field, {})
    if not isinstance(matrix, dict):
        raise ProtocolBuildError(f"{_rel(path, ROOT)} {field} must be a mapping")
    result: dict[str, list[str]] = {}
    for slot, tokens in matrix.items():
        if not isinstance(slot, str) or not slot:
            raise ProtocolBuildError(f"{_rel(path, ROOT)} {field} has an invalid slot")
        if (
            not isinstance(tokens, list)
            or not tokens
            or not all(isinstance(token, str) and token for token in tokens)
            or len(set(tokens)) != len(tokens)
        ):
            raise ProtocolBuildError(
                f"{_rel(path, ROOT)} {field}.{slot} must be a non-empty unique string list"
            )
        result[slot] = list(tokens)
    return result


def _driver_binding_contracts(
    path: Path,
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Return compatible drivers and the physical binding domain per slot.

    ``onboard_drivers`` is silicon soldered to every supported instance of a
    board. ``variant_drivers`` is silicon fitted only to a detected board
    revision. ``installation_drivers`` describes operator-selectable external
    equipment. A slot may belong to exactly one domain; overlap would turn a
    removable device into board identity or make fixed silicon configurable.
    """

    onboard = _driver_matrix(path, "onboard_drivers")
    variants = _driver_matrix(path, "variant_drivers")
    installations = _driver_matrix(path, "installation_drivers")
    multi_driver_onboard = sorted(slot for slot, tokens in onboard.items() if len(tokens) != 1)
    if multi_driver_onboard:
        raise ProtocolBuildError(
            f"{_rel(path, ROOT)} onboard slots must bind exactly one driver: "
            + ", ".join(multi_driver_onboard)
        )
    domain_sets = {
        "onboard": set(onboard),
        "variant": set(variants),
        "installation": set(installations),
    }
    overlap = sorted(
        slot
        for slot in set().union(*domain_sets.values())
        if sum(slot in slots for slots in domain_sets.values()) > 1
    )
    if overlap:
        raise ProtocolBuildError(
            f"{_rel(path, ROOT)} driver compatibility domains overlap for " + ", ".join(overlap)
        )
    binding_domains = {slot: domain for domain, slots in domain_sets.items() for slot in slots}
    return {**onboard, **variants, **installations}, binding_domains


def _required_peer_endpoints(path: Path) -> dict[str, list[str]]:
    """Return endpoint peers that must be authored as one runtime fabric."""

    peers = _driver_matrix(path, "required_peer_endpoints")
    for slot, required_slots in peers.items():
        if slot in required_slots:
            raise ProtocolBuildError(
                f"{_rel(path, ROOT)} required_peer_endpoints.{slot} cannot reference itself"
            )
        for required_slot in required_slots:
            if slot not in peers.get(required_slot, []):
                raise ProtocolBuildError(
                    f"{_rel(path, ROOT)} required peer relation "
                    f"{slot}<->{required_slot} must be reciprocal"
                )
    return peers


def _component_ids(token: str) -> list[str]:
    for prefix, ids in TOKEN_COMPONENT_IDS.items():
        if token.startswith(prefix):
            return ids
    return []


def _pin_symbols(pin_map_text: str, contains: str) -> list[str]:
    symbols: list[str] = []
    for line in pin_map_text.splitlines():
        if contains not in line:
            continue
        match = re.search(r"\b([A-Z0-9_]+)\s*\{", line)
        if match:
            symbols.append(match.group(1))
    return sorted(set(symbols))


def _manifest_sensor(manifest: dict[str, Any], slot: str) -> dict[str, Any]:
    sensors = manifest.get("sensors")
    if not isinstance(sensors, dict):
        return {}
    if slot == "imu_primary":
        entry = sensors.get("imu_primary")
        return entry if isinstance(entry, dict) else {}
    if slot.startswith("imu_redundant_"):
        idx = int(slot.rsplit("_", 1)[1])
        entries = sensors.get("imu_redundant")
        if isinstance(entries, list) and idx < len(entries) and isinstance(entries[idx], dict):
            return entries[idx]
        return {}
    aliases = {
        "baro": ("baro", "baro_primary"),
        "mag": ("mag", "mag_internal"),
        "gps": ("gps",),
        "gps_primary": ("gps_primary", "gps"),
        "gps_redundant": ("gps_redundant", "gps"),
        "pitot": ("pitot",),
        "seeker": ("seeker",),
    }
    for key in aliases.get(slot, (slot,)):
        entry = sensors.get(key)
        if isinstance(entry, dict):
            return entry
        if isinstance(entry, list) and slot.startswith("gps_"):
            index = 0 if slot == "gps_primary" else 1
            if index < len(entry) and isinstance(entry[index], dict):
                return entry[index]
    return {}


def _servo_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    actuators = manifest.get("actuators")
    if not isinstance(actuators, dict):
        return {}
    servos = actuators.get("servos")
    return servos if isinstance(servos, dict) else {}


def _power_monitor_manifest(manifest: dict[str, Any], slot: str) -> dict[str, Any]:
    power = manifest.get("power")
    if not isinstance(power, dict):
        return {}
    if slot == "battery_bms":
        bms = power.get("battery_bms", power.get("bms"))
        return bms if isinstance(bms, dict) else {}
    monitors = power.get("monitors")
    if not isinstance(monitors, list):
        return {}
    index = 0
    if slot == "power_monitor_pm2":
        index = 1
    if index < len(monitors) and isinstance(monitors[index], dict):
        return monitors[index]
    return {}


def _communication_manifest(manifest: dict[str, Any], slot: str) -> dict[str, Any]:
    communications = manifest.get("communications")
    if not isinstance(communications, dict):
        return {}
    key = "telemetry" if slot == "telemetry" else "gps_primary"
    row = communications.get(key)
    return row if isinstance(row, dict) else {}


def _bus_from_manifest(entry: dict[str, Any]) -> tuple[str, str]:
    raw = str(entry.get("bus", "")).strip().upper()
    if raw == "SPI":
        return ("SPI", "SPI sensor bus")
    if raw == "I2C":
        addr = entry.get("addr")
        suffix = f" @{addr}" if isinstance(addr, str) else ""
        return ("I2C", f"I2C{suffix}")
    if raw == "UART":
        return ("UART", "external UART")
    if raw == "SERIAL":
        return ("SERIAL", "custom serial")
    if raw:
        return (raw, raw)
    return ("BOARD", "unspecified")


def _protocol_for_slot(
    board_id: str,
    slot: str,
    token: str,
    comment: str,
    pin_map_text: str,
    manifest: dict[str, Any],
) -> tuple[str, str, str]:
    upper_comment = comment.upper().replace("I²C", "I2C")
    sensor = _manifest_sensor(manifest, slot)
    manifest_bus = str(sensor.get("bus", "")).strip().upper()

    if re.fullmatch(r"(?:FDCAN|CAN)\d+", manifest_bus):
        return ("CAN", manifest_bus, "board CAN connector")
    if re.fullmatch(r"SPI\d+", manifest_bus):
        return (
            "SPI",
            manifest_bus,
            _pin_alias_for_spi(slot, token, comment, pin_map_text),
        )
    if re.fullmatch(r"I2C\d+", manifest_bus):
        return ("I2C", manifest_bus, _addr_or(comment, sensor, "I2C device"))
    if re.fullmatch(r"(?:UART|USART)\d+", manifest_bus):
        if board_id == "mpilot-h753" and slot == "seeker" and manifest_bus == "UART8":
            return (
                "UART",
                "UART8",
                "PE0 RX/PE1 TX AF8; P6 GPS2; 3.3 V TTL",
            )
        return ("UART", manifest_bus, "board UART connector")

    spi_match = re.search(r"\b(SPI\d)\b", upper_comment)
    if spi_match:
        bus = spi_match.group(1)
        pin_alias = _pin_alias_for_spi(slot, token, comment, pin_map_text)
        return ("SPI", bus, pin_alias)

    if slot == "imu_primary" and board_id == "badr3-h753":
        return (
            "SPI",
            "SPI1/SPI2/SPI3/SPI4",
            "SP1_CS1, SP2_CS1, SP3_CS1, SP3_CS2, SP4_CS1",
        )

    if "I2C4" in upper_comment:
        return ("I2C", "I2C4", "J9 external sensor connector")
    if "I2C2" in upper_comment:
        return ("I2C", "I2C2", _addr_or(comment, sensor, "sensor address"))
    if "I2C1" in upper_comment:
        if slot in {"power_monitor", "power_monitor_pm1", "power_monitor_pm2"}:
            return ("I2C", "I2C1", "external digital power connector")
        return ("I2C", "I2C1", _addr_or(comment, sensor, "sensor address"))
    if "I2C" in upper_comment:
        return ("I2C", _bus_from_manifest(sensor)[1], _addr_or(comment, sensor, "I2C device"))

    if "UART" in upper_comment or token.startswith(("drivers_gps", "drivers_uart")):
        bus = _uart_bus_name(comment, board_id)
        return ("UART", bus, "board UART connector")

    if slot == "seeker":
        return ("SERIAL", "custom seeker UART", "framed seeker serial")

    if slot == "servo":
        servos = _servo_manifest(manifest)
        raw_bus = str(servos.get("primary_bus") or servos.get("bus") or "").lower()
        if raw_bus == "serial" or "CUSTOM FRAMED SERIAL" in upper_comment:
            channels = servos.get("channels", 4)
            return ("SERIAL", "custom servo UART", f"{channels} framed feedback channels")
        channels = servos.get("pwm_channels")
        channels_text = f"{channels} outputs" if isinstance(channels, int) else "main outputs"
        if raw_bus == "px4io-pwm":
            return (
                "PWM",
                "USART6:PX4IO:P9",
                f"P9 IO_CH1..{channels}" if isinstance(channels, int) else "P9 IO_CH outputs",
            )
        return ("PWM", "FMU main/aux", channels_text)

    if slot == "servo_can":
        servos = _servo_manifest(manifest)
        bitrate = int(servos.get("canopen_bitrate_bps", 500000))
        return ("CAN", "FDCAN1", f"{bitrate // 1000} kbps external CAN connector")

    if slot == "can_bus":
        if board_id == "badr3-h753":
            return ("CAN", "FDCAN1/FDCAN2", "custom actuator-latch protocol")
        if board_id == "micoair-h743":
            return ("CAN", "FDCAN1", "500 kbps shared controller")
        return ("CAN", "FDCAN1", "1 Mbps CANopen path")

    if slot in {
        "power_monitor",
        "power_monitor_pm1",
        "power_monitor_pm2",
        "battery_bms",
    }:
        if "SMBUS" in upper_comment:
            return ("SMBUS", "battery SMBus", "external smart pack")
        monitor = _power_monitor_manifest(manifest, slot)
        monitor_bus = str(monitor.get("interface", "")).upper()
        if re.fullmatch(r"I2C\d+", monitor_bus):
            address = monitor.get("ina226_addr", monitor.get("address"))
            return (
                "I2C",
                monitor_bus,
                f"{monitor.get('part', 'power monitor')} @{address}",
            )
        if board_id == "badr3-h753":
            return ("I2C", "I2C1", "INA228 @0x40")
        return ("POWER", "POWER rail monitor", "POWER1/POWER2 sense")
    if slot == "voltage_monitor":
        return ("ADC", "ADC1", "board rail divider inputs")

    if slot == "telemetry":
        return ("UART", _uart_bus_name(comment, board_id), "telemetry downlink")
    if slot == "serial":
        return ("UART", "raw UART", "bench/debug serial")
    if slot == "pyro":
        if "CAN" in upper_comment:
            return ("CAN+GPIO", "pyro relay + continuity", "safe-and-arm feedback")
        return ("GPIO", "pyro shield harness", "external safe-and-arm shield")
    if slot == "config_fram":
        if board_id == "mpilot-h753":
            return ("SPI", "SPI5", "CS=PG7")
        return ("SPI", "SPI5", "FRAM chip-select")
    if slot == "config_eeprom":
        return ("I2C", "I2C3", "0x51")
    if slot == "flight_log_sd":
        return ("SDMMC", "SDMMC2", "4-bit flight log storage")
    if slot == "secure_element":
        return ("I2C", "I2C4", "0x48 boot-time probe only")
    if slot == "servo_command":
        return ("UART", "UART4", "AC160 command bus")
    if slot == "servo_feedback":
        # Composite bus identity is an authored-configuration token; '/' is
        # reserved for hierarchy and is rejected by the materializer.
        return ("UART", "USART3_UART7", "AC160 identifier-routed feedback")
    if slot in {"fuze", "ignition"}:
        return (
            "CAN",
            "FDCAN2",
            "PB12 RX/PB13 TX AF9; ISO-11898-2; 250 kbps",
        )
    if slot == "io_coprocessor":
        return ("UART", "USART6", "vendor-managed FMU I/O coprocessor")
    if slot == "watchdog":
        return ("IWDG", "independent watchdog", "200 ms timeout")
    if slot == "ethernet":
        if board_id == "mpilot-h753":
            return (
                "ETHERNET",
                "RMII/LAN8742",
                "PA1/PA2/PA7 PC1/PC4/PC5 PB11 PG13/PG12; PHY_EN=PG15",
            )
        return ("ETHERNET", "RMII/LAN8742", "fixed carrier RMII")
    if slot in {"spi", "i2c", "gpio", "adc", "timer"}:
        return (slot.upper(), f"{slot.upper()} peripheral", "board HAL primitive")

    protocol, bus_name = _bus_from_manifest(sensor)
    return (protocol, bus_name, _addr_or(comment, sensor, "board connector"))


def _pin_alias_for_spi(slot: str, token: str, comment: str, pin_map_text: str) -> str:
    if "bmi088" in token:
        pins = [p for p in _pin_symbols(pin_map_text, "BMI088") if p.endswith("_CS")]
        if pins:
            return ", ".join(pins)
        return "gyro+accel chip-selects"
    cs_match = re.search(r"CS\s*=\s*([A-Z]{1,2}\d+)", comment)
    if cs_match:
        return f"CS={cs_match.group(1)}"
    if "bmi270" in token:
        return "CS=PA15"
    if "fram" in token:
        return "CS=PG7"
    if slot == "baro":
        return "baro chip-select"
    return "chip-select from pin_map.hpp"


def _addr_or(comment: str, sensor: dict[str, Any], fallback: str) -> str:
    addr_match = re.search(r"0x[0-9A-Fa-f]+", comment)
    if addr_match:
        return addr_match.group(0)
    addr = sensor.get("addr")
    if isinstance(addr, str):
        return addr
    return fallback


def _uart_bus_name(comment: str, board_id: str) -> str:
    peripheral = re.search(r"\b(?:UART|USART)\d+\b", comment, re.IGNORECASE)
    if peripheral:
        return peripheral.group(0).upper()
    device = re.search(r"\bttyS\d+\b", comment)
    if device:
        return device.group(0)
    if board_id == "badr3-h753":
        return "USART/UART native bus"
    return "TELEM/GPS UART"


def _positive_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number > 0.0 else None


def _endpoint_power_envelope(
    slot: str,
    manifest: dict[str, Any],
) -> tuple[float | None, float | None, str | None, str | None]:
    """Return an explicitly sourced endpoint power envelope.

    A component's typical consumption is not a worst-case design bound.  Some
    board paths do, however, have a documented protected-connector allocation
    or dedicated-regulator capacity. Retain that distinct authority only when
    voltage, current, interpretation, and source are authored atomically;
    partial tuples must fail generation.
    """

    raw_power = manifest.get("power")
    power = raw_power if isinstance(raw_power, dict) else {}
    raw_allocations = power.get("endpoint_allocations")
    allocations = raw_allocations if isinstance(raw_allocations, dict) else {}
    raw_allocation = allocations.get(slot)
    if raw_allocation is not None:
        if not isinstance(raw_allocation, dict):
            raise ProtocolBuildError(
                f"slot {slot!r} endpoint power allocation must be a mapping"
            )
        allocation = raw_allocation
        required_fields = {
            "supply_voltage_v",
            "current_limit_a",
            "limit_basis",
            "source",
        }
        missing_fields = sorted(required_fields - allocation.keys())
        if missing_fields:
            raise ProtocolBuildError(
                f"slot {slot!r} endpoint power allocation is missing "
                + ", ".join(missing_fields)
            )
        voltage = _positive_number(allocation.get("supply_voltage_v"))
        current = _positive_number(allocation.get("current_limit_a"))
        if voltage is None or current is None:
            raise ProtocolBuildError(
                f"slot {slot!r} endpoint power allocation voltage/current "
                "must be positive numbers"
            )
        raw_basis = allocation.get("limit_basis")
        raw_source = allocation.get("source")
        context = "endpoint power allocation"
    else:
        row = _communication_manifest(manifest, slot) if slot == "gps_primary" else {}
        voltage = _positive_number(row.get("supply_voltage_v"))
        current = _positive_number(row.get("connector_current_limit_a"))
        raw_basis = row.get("connector_current_limit_basis")
        raw_source = row.get("connector_current_limit_source")
        context = "connector power envelope"
    basis = raw_basis.strip() if isinstance(raw_basis, str) and raw_basis.strip() else None
    source = raw_source.strip() if isinstance(raw_source, str) and raw_source.strip() else None
    present = (voltage is not None, current is not None, basis is not None, source is not None)
    if any(present) and not all(present):
        raise ProtocolBuildError(
            f"slot {slot!r} {context} must author voltage, current, "
            "basis, and source together"
        )
    if basis not in {
        None,
        "connector_protection",
        "reference_design_regulator_capacity",
    }:
        raise ProtocolBuildError(
            f"slot {slot!r} has unsupported endpoint current basis {basis!r}"
        )
    return voltage, current, basis, source


def _endpoint_bandwidth_hz(
    slot: str,
    manifest: dict[str, Any],
) -> float | None:
    sensor = _manifest_sensor(manifest, slot)
    for key in ("sample_rate_hz", "rate_hz", "update_rate_hz"):
        value = _positive_number(sensor.get(key))
        if value is not None:
            return value
    if slot in {"servo", "servo_can", "servo_command", "servo_feedback"}:
        servos = _servo_manifest(manifest)
        if slot == "servo_can":
            return _positive_number(servos.get("canopen_rate_hz"))
        if slot == "servo":
            return _positive_number(servos.get("pwm_rate_hz", servos.get("command_rate_hz")))
        return _positive_number(servos.get("command_rate_hz", servos.get("pwm_rate_hz")))
    if slot in {
        "power_monitor",
        "power_monitor_pm1",
        "power_monitor_pm2",
        "battery_bms",
    }:
        monitor = _power_monitor_manifest(manifest, slot)
        return _positive_number(monitor.get("rate_hz"))
    if slot in {"telemetry", "serial"}:
        row = _communication_manifest(manifest, slot)
        return _positive_number(row.get("baud"))
    return None


def _endpoint_address_or_node(
    slot: str,
    protocol: str,
    pin_alias: str,
    manifest: dict[str, Any],
) -> str | None:
    """Return a board-strapped address/node, never a component default.

    Component metadata describes the part's default. The populated PCB may
    strap a different legal address (mPilot INA228 is the motivating case),
    so authored configurations must take the endpoint value first.
    """

    normalized_protocol = protocol.casefold()
    if normalized_protocol in {"i2c", "smbus"}:
        match = re.search(r"0x[0-9A-Fa-f]+", pin_alias)
        if match is not None:
            return f"0x{int(match.group(0), 0):02x}"
        sensor = _manifest_sensor(manifest, slot)
        raw = sensor.get("addr", sensor.get("address"))
        if slot.startswith("power_monitor") or slot == "battery_bms":
            monitor = _power_monitor_manifest(manifest, slot)
            raw = monitor.get(
                "address", monitor.get("ina228_addr", monitor.get("ina226_addr", raw))
            )
        if isinstance(raw, str):
            try:
                return f"0x{int(raw, 0):02x}"
            except ValueError:
                return None
    if normalized_protocol in {"can", "fdcan"}:
        sensor = _manifest_sensor(manifest, slot)
        raw_node = sensor.get("node_id")
        if isinstance(raw_node, int) and not isinstance(raw_node, bool):
            return str(raw_node)
    return None


def _endpoint_capacity(slot: str, manifest: dict[str, Any]) -> int | None:
    """Return authored endpoint capacity, never a guessed bus fan-out.

    Each concrete component slot is one assignment in
    HardwareConfigurationV2. Aggregate buses without an authored addressing
    contract intentionally return ``None`` and therefore remain fail-closed.
    """

    # LAN8742 is one populated PHY identity on this fixed carrier path. The
    # capacity fact keeps its driver/component tuple complete for inspection;
    # binding_domain remains non-installation so it cannot be authored.
    if slot == "ethernet":
        return 1
    role = SLOT_CATEGORY.get(slot, "board-bus")
    if role in {"board-bus", "fc"} or slot == "can_bus":
        return None
    if slot in {"servo", "servo_can"}:
        servos = _servo_manifest(manifest)
        raw = servos.get("canopen_channels") if slot == "servo_can" else None
        if raw is None:
            raw = servos.get("pwm_channels") if slot == "servo" else servos.get("channels")
        if raw is None:
            raw = servos.get("channels")
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            return raw
        return None
    if slot == "pyro":
        actuators = manifest.get("actuators")
        pyro = actuators.get("pyro") if isinstance(actuators, dict) else None
        if not isinstance(pyro, dict) or pyro.get("on_board") is False:
            return None
        channels = pyro.get("channels")
        return channels if isinstance(channels, int) and channels > 0 else None
    return 1


def _data_ready_facts(
    slot: str,
    token: str,
    manifest: dict[str, Any],
    pin_map_text: str,
) -> tuple[str, list[str]]:
    role = SLOT_CATEGORY.get(slot, "board-bus")
    if role not in DATA_READY_ROLES:
        return ("not_applicable", [])

    sensor = _manifest_sensor(manifest, slot)
    authored_mode = sensor.get("data_ready_mode")
    if authored_mode == "polled":
        return ("polled", [])
    if authored_mode == "unknown":
        return ("unknown", [])
    declared = sensor.get("drdy", sensor.get("drdy_pin"))
    if declared == "polled":
        return ("polled", [])
    if isinstance(declared, str) and declared:
        return ("dedicated", [declared])

    markers = next(
        (values for prefix, values in DATA_READY_TOKEN_MARKERS.items() if token.startswith(prefix)),
        (),
    )
    aliases = sorted(
        {
            symbol
            for marker in markers
            for symbol in _pin_symbols(pin_map_text, marker)
            if "DRDY" in symbol
        }
    )
    if aliases:
        return ("dedicated", aliases)
    if slot.startswith("imu_") and "DRDY pins are not exposed" in pin_map_text:
        return ("polled", [])
    return ("unknown", [])


def _fc_slot(
    board_id: str, manifest: dict[str, Any], board_path: Path, root: Path
) -> dict[str, Any]:
    mcu = manifest.get("mcu") if isinstance(manifest.get("mcu"), dict) else {}
    return {
        "slot": "fc",
        "component_category": "fc",
        "component_ids": [board_id],
        "protocol": "MCU",
        "bus_name": str(mcu.get("part_number") or board_id),
        "pin_alias": "board manifest authority",
        "driver_token": "board.yaml",
        "compatible_driver_tokens": ["board.yaml"],
        "binding_domain": "unspecified",
        "required_peer_slots": [],
        "address_or_node": None,
        "driver_component_ids": {"board.yaml": []},
        "bandwidth_hz": None,
        "capacity": None,
        "data_ready_mode": "not_applicable",
        "data_ready_pin_aliases": [],
        "source": _rel(board_path, root),
        "source_line": 1,
    }


def build_catalog(root: Path = ROOT) -> dict[str, Any]:
    boards_root = root / "embedded" / "boards"
    boards: dict[str, Any] = {}
    for board_path in sorted(boards_root.glob("*/board.yaml")):
        board_dir = board_path.parent
        bsp_path = board_dir / "default.bsp"
        pin_path = board_dir / "pin_map.hpp"
        if not bsp_path.is_file():
            raise ProtocolBuildError(f"{_rel(bsp_path, root)} missing")
        if not pin_path.is_file():
            raise ProtocolBuildError(f"{_rel(pin_path, root)} missing")

        manifest = _load_yaml(board_path)
        compatible_driver_matrix, binding_domains = _driver_binding_contracts(bsp_path)
        required_peer_slots = _required_peer_endpoints(bsp_path)
        board_id = manifest.get("board_id")
        if not isinstance(board_id, str) or not board_id:
            raise ProtocolBuildError(f"{_rel(board_path, root)} missing board_id")
        pin_map_text = pin_path.read_text(encoding="utf-8")
        slots: dict[str, Any] = {
            "fc": _fc_slot(board_id, manifest, board_path, root),
        }
        bsp_rows = _parse_bsp(bsp_path)
        authored_slots = {str(row["slot"]) for row in bsp_rows}
        raw_power = manifest.get("power")
        power = raw_power if isinstance(raw_power, dict) else {}
        raw_allocations = power.get("endpoint_allocations")
        endpoint_allocations = (
            raw_allocations if isinstance(raw_allocations, dict) else {}
        )
        unknown_allocation_slots = sorted(set(endpoint_allocations) - authored_slots)
        if unknown_allocation_slots:
            raise ProtocolBuildError(
                f"{_rel(board_path, root)} endpoint power allocation slot(s) "
                "are absent from default.bsp: " + ", ".join(unknown_allocation_slots)
            )
        missing_peer_slots = sorted(
            peer
            for slot, peers in required_peer_slots.items()
            for peer in (slot, *peers)
            if peer not in authored_slots
        )
        if missing_peer_slots:
            raise ProtocolBuildError(
                f"{_rel(bsp_path, root)} required peer endpoint slot(s) are "
                "absent from drivers: " + ", ".join(missing_peer_slots)
            )
        for row in bsp_rows:
            slot = str(row["slot"])
            token = str(row["driver_token"])
            compatible_driver_tokens = compatible_driver_matrix.get(slot, [token])
            binding_domain = binding_domains.get(slot, "unspecified")
            if token not in compatible_driver_tokens:
                raise ProtocolBuildError(
                    f"{_rel(bsp_path, root)} compatibility matrix for {slot} "
                    "must include "
                    f"the default driver {token!r}"
                )
            comment = str(row["comment"])
            protocol, bus_name, pin_alias = _protocol_for_slot(
                board_id,
                slot,
                token,
                comment,
                pin_map_text,
                manifest,
            )
            data_ready_mode, data_ready_pin_aliases = _data_ready_facts(
                slot, token, manifest, pin_map_text
            )
            (
                power_supply_voltage_v,
                power_current_limit_a,
                power_limit_kind,
                power_limit_source,
            ) = _endpoint_power_envelope(slot, manifest)
            driver_component_ids = {
                driver_token: _component_ids(driver_token)
                for driver_token in compatible_driver_tokens
            }
            compatible_component_ids = sorted(
                {component_id for ids in driver_component_ids.values() for component_id in ids}
            )
            slots[slot] = {
                "slot": slot,
                "component_category": SLOT_CATEGORY.get(slot, "board-bus"),
                "component_ids": compatible_component_ids,
                "protocol": protocol,
                "bus_name": bus_name,
                "pin_alias": pin_alias,
                "driver_token": token,
                "compatible_driver_tokens": compatible_driver_tokens,
                "binding_domain": binding_domain,
                "required_peer_slots": required_peer_slots.get(slot, []),
                # Alternative installation parts may use different legal
                # addresses on the same connector (Pixhawk INA226 at 0x41
                # versus INA228 at 0x40). Their component/driver metadata owns
                # that choice; one endpoint value must not freeze the default
                # driver's address onto every compatible option.
                "address_or_node": (
                    None
                    if binding_domain == "installation" and len(compatible_driver_tokens) > 1
                    else _endpoint_address_or_node(slot, protocol, pin_alias, manifest)
                ),
                "driver_component_ids": driver_component_ids,
                "bandwidth_hz": _endpoint_bandwidth_hz(slot, manifest),
                "capacity": _endpoint_capacity(slot, manifest),
                "data_ready_mode": data_ready_mode,
                "data_ready_pin_aliases": data_ready_pin_aliases,
                "power_supply_voltage_v": power_supply_voltage_v,
                "power_current_limit_a": power_current_limit_a,
                "power_limit_kind": power_limit_kind,
                "power_limit_source": power_limit_source,
                "source": _rel(bsp_path, root),
                "source_line": int(row["source_line"]),
            }
        boards[board_id] = {
            "board_id": board_id,
            "display_name": str(manifest.get("display_name") or board_id),
            "source_board_yaml": _rel(board_path, root),
            "source_bsp": _rel(bsp_path, root),
            "source_pin_map": _rel(pin_path, root),
            "hardware_probe_provider": manifest.get("hardware_probe_provider"),
            "slots": dict(sorted(slots.items())),
        }

    return {
        "version": 1,
        "generated_by": "tools/extract_board_protocols.py",
        "sources": {
            "boards": len(boards),
            "default_bsp": len(boards),
            "pin_map": len(boards),
        },
        "boards": dict(sorted(boards.items())),
    }


def render_catalog(catalog: dict[str, Any]) -> str:
    return json.dumps(catalog, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="write generated protocol catalog")
    mode.add_argument("--check", action="store_true", help="fail if output is stale")
    mode.add_argument("--print", action="store_true", help="print generated protocol catalog")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args(argv)

    try:
        text = render_catalog(build_catalog(ROOT))
    except ProtocolBuildError as exc:
        print(f"[extract_board_protocols.py] FAIL: {exc}", file=sys.stderr)
        return 1

    if args.print:
        print(text, end="")
        return 0

    if args.write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"[extract_board_protocols.py] wrote {_rel(args.output, ROOT)}")
        return 0

    if args.check or not args.write:
        if not args.output.exists():
            print(
                f"[extract_board_protocols.py] FAIL: missing {_rel(args.output, ROOT)}",
                file=sys.stderr,
            )
            return 1
        current = args.output.read_text(encoding="utf-8")
        if current != text:
            print(
                "[extract_board_protocols.py] FAIL: generated protocol catalog is stale; "
                "run python3 tools/extract_board_protocols.py --write",
                file=sys.stderr,
            )
            return 1
        print("[extract_board_protocols.py] OK: generated protocol catalog is fresh.")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
