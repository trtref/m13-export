#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
JIHAD — Board Manifest Validator (R2.1.5/R2.1.6)
=================================================

Validates ``embedded/boards/<id>/board.yaml`` against the JSON Schema
in ``embedded/boards/_schema/board_v1.yaml``.

Usage::

    # Validate a single board
    python3 tools/board_manifest_validator.py embedded/boards/pixhawk-6x

    # Validate every board in the tree
    python3 tools/board_manifest_validator.py --all

    # Used by CI / CMake to fail builds if any manifest is malformed.

Implementation notes
--------------------
- Pure-Python; uses ``jsonschema`` if installed, falls back to a hand-
  written validator that covers the v1 schema's requirements.
- Hand-written fallback exists because the embedded toolchain image
  may not have ``jsonschema`` available.  Both paths must produce
  identical pass/fail outcomes for the v1 manifest set.
- Part of R2.1 — accepting gate is "every board.yaml passes + at least
  one DAL-A subsystem (pyro, watchdog) is declared on flight
  boards (dal_target == 'A' or 'B')". FTS receiver requirement REMOVED
  2026-05-12 (HARDWARE_MASTER_PLAN.md v1.15): JIHAD is fire-and-forget
  (downlink telemetry only, no RF uplink).

@req SR-BRD-001, SR-BRD-002, SR-DRV-007
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-not-found]
except ImportError:
    print(
        "ERROR: PyYAML is required. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)


REPO_ROOT = Path(__file__).resolve().parent.parent
BOARDS_DIR = REPO_ROOT / "embedded" / "boards"
SCHEMA_PATH = BOARDS_DIR / "_schema" / "board_v1.yaml"


# ---------------------------------------------------------------------------
# Hand-written validator (fallback when jsonschema is unavailable)
# ---------------------------------------------------------------------------

class ValidationError(Exception):
    """Raised when a manifest field does not satisfy the schema."""


def _require(d: dict, key: str, ctx: str) -> Any:
    if key not in d:
        raise ValidationError(f"{ctx}: missing required field '{key}'")
    return d[key]


def _check_type(value: Any, expected: type, ctx: str) -> None:
    if not isinstance(value, expected):
        raise ValidationError(
            f"{ctx}: expected {expected.__name__}, got {type(value).__name__}"
        )


def _check_enum(value: Any, allowed: set, ctx: str) -> None:
    if value not in allowed:
        raise ValidationError(
            f"{ctx}: value '{value}' not in {sorted(allowed)}"
        )


def _validate_mcu(mcu: dict) -> None:
    ctx = "mcu"
    _check_type(mcu, dict, ctx)
    for k in ("family", "part_number", "core", "flash_kb", "sram_kb",
             "sysclk_hz"):
        _require(mcu, k, ctx)
    _check_enum(mcu["family"], {
        "stm32h7", "stm32f7", "stm32l4", "stm32f4",
        "nxp-mimxrt", "ti-tms570",
    }, f"{ctx}.family")
    _check_enum(mcu["core"], {"cortex-m4", "cortex-m7", "cortex-r5"},
                f"{ctx}.core")
    if "fpu" in mcu:
        _check_enum(mcu["fpu"], {"none", "single-precision", "double-precision"},
                    f"{ctx}.fpu")
    _check_type(mcu["flash_kb"], int, f"{ctx}.flash_kb")
    _check_type(mcu["sram_kb"], int, f"{ctx}.sram_kb")
    _check_type(mcu["sysclk_hz"], int, f"{ctx}.sysclk_hz")
    if mcu["flash_kb"] < 128:
        raise ValidationError(f"{ctx}.flash_kb must be >= 128")
    if mcu["sysclk_hz"] < 24_000_000 or mcu["sysclk_hz"] > 1_000_000_000:
        raise ValidationError(
            f"{ctx}.sysclk_hz {mcu['sysclk_hz']} outside [24MHz, 1GHz]"
        )


def _validate_clock_tree(ct: dict) -> None:
    ctx = "clock_tree"
    _check_type(ct, dict, ctx)
    _require(ct, "source", ctx)
    _require(ct, "source_hz", ctx)
    _require(ct, "pll", ctx)
    _check_enum(ct["source"], {"HSE", "HSI", "CSI", "LSE"}, f"{ctx}.source")
    _check_type(ct["source_hz"], int, f"{ctx}.source_hz")
    pll = ct["pll"]
    for k in ("m", "n", "p"):
        _require(pll, k, f"{ctx}.pll")
        _check_type(pll[k], int, f"{ctx}.pll.{k}")


def _validate_memory_map(mm: dict) -> None:
    ctx = "memory_map"
    _check_type(mm, dict, ctx)
    for k in ("flash", "ram"):
        _require(mm, k, ctx)
    for region_name in mm:
        region = mm[region_name]
        _check_type(region, dict, f"{ctx}.{region_name}")
        _require(region, "origin", f"{ctx}.{region_name}")
        _require(region, "length_kb", f"{ctx}.{region_name}")
        origin = region["origin"]
        if isinstance(origin, str):
            if not origin.startswith("0x") and not origin.startswith("0X"):
                raise ValidationError(
                    f"{ctx}.{region_name}.origin string must start with 0x"
                )
            try:
                int(origin, 16)
            except ValueError as exc:
                raise ValidationError(
                    f"{ctx}.{region_name}.origin '{origin}' is not hex"
                ) from exc
        elif not isinstance(origin, int):
            raise ValidationError(
                f"{ctx}.{region_name}.origin must be int or hex string"
            )


def _validate_capabilities(caps: list) -> None:
    ctx = "capabilities"
    _check_type(caps, list, ctx)
    # Mirror of the closed enum in
    # ``embedded/boards/_schema/board_v1.yaml::capabilities.items.enum``.
    # Spans both in-house custom boards and the PX4-based Pixhawk 6X
    # migration target — adding a new token here also requires updating
    # the schema (single source of truth → SR-BRD-001).
    allowed = {
        # Actuation
        "fins", "tvc", "rcs",
        "canopen_servos", "pwm_servos", "pwm_dshot",
        # Sensing
        "seeker", "single_imu", "dual_imu", "triple_imu",
        "onboard_imu", "onboard_mag",
        "onboard_baro", "dual_baro",
        "onboard_pitot",
        "gps_rtk", "gps_standard", "gps_external",
        # Safety / pre-launch pyro arming. There is no in-flight termination
        # capability in the board contract.
        "pyro",
        # Buses + power
        "fdcan", "ethernet", "dual_power_input",
        # Dev / test
        "dev_board_breakouts",
        # Bootloader / calibration
        "cal_section",
    }
    seen: set[str] = set()
    for i, cap in enumerate(caps):
        _check_enum(cap, allowed, f"{ctx}[{i}]")
        if cap in seen:
            raise ValidationError(f"{ctx}: duplicate '{cap}'")
        seen.add(cap)


def _validate_pyro(pyro: dict) -> None:
    """DAL-A pyro entry — extra mandatory fields per SR-DRV-007/009.

    Two shapes are accepted:

      1. **On-board driver** (``on_board: true`` *or* the legacy form where
         the field is absent): the board carries the pyro driver itself,
         so ``channels`` / ``driver`` / ``arm_switch_pin`` /
         ``double_vote_pin`` are mandatory. Pin uniqueness is enforced.

      2. **Shield-required** (``on_board: false``): the board has no
         pyro driver and ships through an external shield — the entry is
         a planning declaration only. ``requires_shield: true`` plus an
         ``arm_strategy`` description are mandatory so the operator can
         see at a glance how the safety chain will close once the shield
         is integrated.

    The shield-required path is what Pixhawk-6X uses (PX4 migration
    target — no on-board pyro), see ``embedded/boards/pixhawk-6x/board.yaml``.
    """
    ctx = "actuators.pyro"

    # Shield-required path — no on-board driver pins to validate.
    if pyro.get("on_board") is False:
        _require(pyro, "requires_shield", ctx)
        if pyro.get("requires_shield") is not True:
            raise ValidationError(
                f"{ctx}: with on_board=false, requires_shield must be true"
            )
        # Operator-readable description of how the safety chain closes.
        _require(pyro, "arm_strategy", ctx)
        return

    # On-board driver path — full DAL-A field set.
    for k in ("channels", "driver", "arm_switch_pin", "double_vote_pin"):
        _require(pyro, k, ctx)
    if not (0 <= pyro["channels"] <= 8):
        raise ValidationError(f"{ctx}.channels must be in [0, 8]")
    if pyro["arm_switch_pin"] == pyro["double_vote_pin"]:
        raise ValidationError(
            f"{ctx}: arm_switch_pin and double_vote_pin MUST differ "
            f"(SR-DRV-009: independent GPIO double-vote)"
        )


def _validate_positive_number(value: Any, ctx: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{ctx}: expected a positive number")
    if value <= 0:
        raise ValidationError(f"{ctx}: must be greater than zero")


def _validate_power(power: dict) -> None:
    """Validate calibration facts consumed by board-specific power drivers."""
    ctx = "power"
    _check_type(power, dict, ctx)
    if "bms" in power and "battery_bms" in power:
        raise ValidationError(
            f"{ctx}: declare only one of bms or battery_bms"
        )
    endpoint_allocations = power.get("endpoint_allocations")
    if endpoint_allocations is not None:
        _check_type(endpoint_allocations, dict, f"{ctx}.endpoint_allocations")
        required_fields = (
            "rail_id",
            "supply_voltage_v",
            "current_limit_a",
            "limit_basis",
            "source",
        )
        for slot, allocation in endpoint_allocations.items():
            allocation_ctx = f"{ctx}.endpoint_allocations.{slot}"
            if not isinstance(slot, str) or not slot:
                raise ValidationError(
                    f"{ctx}.endpoint_allocations keys must be non-empty strings"
                )
            _check_type(allocation, dict, allocation_ctx)
            for field in required_fields:
                _require(allocation, field, allocation_ctx)
            _validate_positive_number(
                allocation["supply_voltage_v"],
                f"{allocation_ctx}.supply_voltage_v",
            )
            _validate_positive_number(
                allocation["current_limit_a"],
                f"{allocation_ctx}.current_limit_a",
            )
            _check_enum(
                allocation["limit_basis"],
                {"reference_design_regulator_capacity"},
                f"{allocation_ctx}.limit_basis",
            )
            for field in ("rail_id", "source"):
                value = allocation[field]
                if not isinstance(value, str) or not value.strip():
                    raise ValidationError(
                        f"{allocation_ctx}.{field} must be a non-empty string"
                    )

    monitors = power.get("monitors")
    if monitors is not None:
        _check_type(monitors, list, f"{ctx}.monitors")
        for index, monitor in enumerate(monitors):
            monitor_ctx = f"{ctx}.monitors[{index}]"
            _check_type(monitor, dict, monitor_ctx)
            for field in ("shunt_ohms", "measurement_full_scale_a"):
                if field in monitor:
                    _validate_positive_number(monitor[field], f"{monitor_ctx}.{field}")


def _validate_communications(communications: dict) -> None:
    """Keep connector-power authority atomic across both manifest gates."""
    ctx = "communications"
    _check_type(communications, dict, ctx)
    envelope_fields = (
        "supply_voltage_v",
        "connector_current_limit_a",
        "connector_current_limit_basis",
        "connector_current_limit_source",
    )
    for slot, row in communications.items():
        row_ctx = f"{ctx}.{slot}"
        _check_type(row, dict, row_ctx)
        present = tuple(field in row for field in envelope_fields)
        if any(present) and not all(present):
            missing = next(
                field for field, is_present in zip(envelope_fields, present)
                if not is_present
            )
            raise ValidationError(
                f"{row_ctx}.{missing} is required when any connector-power "
                "envelope field is declared"
            )
        if not all(present):
            continue
        _validate_positive_number(
            row["supply_voltage_v"], f"{row_ctx}.supply_voltage_v"
        )
        _validate_positive_number(
            row["connector_current_limit_a"],
            f"{row_ctx}.connector_current_limit_a",
        )
        _check_enum(
            row["connector_current_limit_basis"],
            {"connector_protection"},
            f"{row_ctx}.connector_current_limit_basis",
        )
        source = row["connector_current_limit_source"]
        if not isinstance(source, str) or not source.strip():
            raise ValidationError(
                f"{row_ctx}.connector_current_limit_source must be a non-empty string"
            )


# _validate_fts() REMOVED 2026-05-12 (HARDWARE_MASTER_PLAN.md v1.15):
# JIHAD is fire-and-forget (downlink telemetry only, no RF uplink). The
# ``fts:`` block on board manifests is no longer a valid section. Boards
# that still declare it will surface as schema unknown-key errors via
# JSON Schema additionalProperties:false enforcement (board_v1.yaml).

# Sentinel pin tokens that are NOT real MCU GPIO assignments and
# therefore must NOT participate in the SR-BRD-002 uniqueness check.
#
# ``vendor`` — used by COTS boards (e.g. Pixhawk 6X) to mark CS / DRDY
# pins that are wired by the board manufacturer and never touched by
# JIHAD code. Multiple sensors legitimately share this token.
#
# ``absent`` / ``external`` — used when a sensor slot exists in the
# manifest schema but no on-board silicon is wired (e.g. Pixhawk's
# ``gps`` field set to ``external``).
_PIN_SENTINEL_VALUES = frozenset({"vendor", "absent", "external", "none"})


def _collect_pin_assignments(manifest: dict) -> list[tuple[str, str]]:
    """Walk the manifest and gather every (pin, role) assignment.

    Roles are emitted as dotted breadcrumbs (e.g. ``sensors.imu_primary.cs_pin``)
    so a pin collision message identifies *both* offending owners.
    Multi-element arrays (``imu_redundant``) are indexed.
    Sentinel tokens (see ``_PIN_SENTINEL_VALUES``) are skipped because
    they are not real GPIO assignments.
    """
    out: list[tuple[str, str]] = []

    sensors = manifest.get("sensors") or {}
    for name, body in sensors.items():
        if isinstance(body, list):
            for i, item in enumerate(body):
                _collect_sensor_pins(item, f"sensors.{name}[{i}]", out)
        elif isinstance(body, dict):
            _collect_sensor_pins(body, f"sensors.{name}", out)

    actuators = manifest.get("actuators") or {}
    pyro = actuators.get("pyro") or {}
    for k in ("arm_switch_pin", "double_vote_pin"):
        v = pyro.get(k)
        if isinstance(v, str) and v and v not in _PIN_SENTINEL_VALUES:
            out.append((v, f"actuators.pyro.{k}"))

    # FTS abort_pin extraction REMOVED 2026-05-12 (v1.15): no fts block.

    storage = manifest.get("storage") or {}
    for slot, body in storage.items():
        if not isinstance(body, dict):
            continue
        cs = body.get("cs_pin")
        if isinstance(cs, str) and cs and cs not in _PIN_SENTINEL_VALUES:
            out.append((cs, f"storage.{slot}.cs_pin"))

    return out


def _collect_sensor_pins(item: dict, breadcrumb: str,
                          out: list[tuple[str, str]]) -> None:
    """Helper: append `cs_pin` and `drdy_pin` from a sensor entry.
    Skips sentinel tokens (``vendor``, ``absent``, ``external``, ``none``).
    """
    for k in ("cs_pin", "drdy_pin"):
        v = item.get(k)
        if isinstance(v, str) and v and v not in _PIN_SENTINEL_VALUES:
            out.append((v, f"{breadcrumb}.{k}"))


def _validate_pin_uniqueness(manifest: dict) -> None:
    """SR-BRD-002: no MCU pin shall be assigned two functions.

    The check is global across the entire manifest — sensor CS lines,
    sensor DRDY lines, pyro arm/double-vote, and storage CS pins all
    live in the same MCU GPIO namespace.  Two distinct field paths
    claiming the same pin is a hardware bug regardless of how well
    each individual subsystem validates on its own.
    """
    assignments = _collect_pin_assignments(manifest)
    by_pin: dict[str, list[str]] = {}
    for pin, role in assignments:
        by_pin.setdefault(pin, []).append(role)

    collisions = sorted(
        (pin, sorted(roles)) for pin, roles in by_pin.items() if len(roles) > 1
    )
    if collisions:
        rendered = "; ".join(
            f"{pin} -> [{', '.join(roles)}]" for pin, roles in collisions
        )
        raise ValidationError(
            f"pin assignment collision (SR-BRD-002): {rendered}"
        )


def _validate_dal_a_completeness(manifest: dict) -> None:
    """Flight boards (dal_target A/B) MUST declare pyro + watchdog.

    There is no in-flight termination receiver or command requirement. Pyro
    remains a pre-launch arming/mission-actuation concern.
    """
    dal = manifest.get("dal_target", "D")
    if dal not in ("A", "B"):
        return  # dev boards not subject to this rule

    actuators = manifest.get("actuators") or {}
    if "pyro" not in actuators:
        raise ValidationError(
            f"dal_target='{dal}' but no actuators.pyro declared. "
            f"Flight boards MUST declare pyro driver."
        )
    wdgs = manifest.get("watchdogs") or {}
    if not wdgs.get("iwdg_timeout_ms"):
        raise ValidationError(
            f"dal_target='{dal}' but watchdogs.iwdg_timeout_ms is missing."
        )


_ALLOWED_TOP_LEVEL_KEYS: frozenset[str] = frozenset({
    # Mirror of `embedded/boards/_schema/board_v1.yaml::properties` keys.
    # `additionalProperties: false` is enforced here so the hand-written
    # fallback validator produces identical pass/fail outcomes to the
    # JSON-schema path (per module docstring).
    #
    # NOTE: `fts` REMOVED 2026-05-12 (HARDWARE_MASTER_PLAN.md v1.15) —
    # JIHAD is fire-and-forget tactical (downlink telemetry only, no RF
    # uplink). Manifests carrying an `fts:` block will fail this check,
    # which is the intended behaviour during transitional cleanup.
    "schema_version", "board_id", "profile", "display_name", "revision",
    "dal_target", "status", "physical_validation_level",
    "physical_validation_evidence", "mcu", "clock_tree", "memory_map",
    "driver_coverage_percent", "bootloader", "watchdogs", "sensors", "actuators", "power",
    "communications", "storage", "capabilities", "supply_chain_ref",
    "variant_catalog", "variant_detection", "hardware_probe_provider",
    # COTS-specific keys (Pixhawk 6X etc.):
    #   - `upstream_reference`: provenance pointer to the vendor source tree.
    #   - `io_coprocessor`:     PX4IO failsafe / RC-input block.
    "upstream_reference", "io_coprocessor",
})


def _validate_variant_contract(manifest: dict, *, source: str) -> None:
    """Validate the manifest half of a runtime-only board-variant contract."""
    catalog = manifest.get("variant_catalog")
    detection = manifest.get("variant_detection")
    if (catalog is None) != (detection is None):
        missing = "variant_detection" if detection is None else "variant_catalog"
        raise ValidationError(f"{source}.{missing} is required for board variants")
    if catalog is None:
        return
    if not isinstance(catalog, str) or not catalog.strip():
        raise ValidationError(f"{source}.variant_catalog must be a non-empty string")
    catalog_path = Path(catalog)
    if catalog_path.is_absolute() or ".." in catalog_path.parts:
        raise ValidationError(f"{source}.variant_catalog must be board-relative")
    _check_type(detection, dict, f"{source}.variant_detection")
    required = (
        "method",
        "authority",
        "version_adc",
        "revision_adc",
        "common_drive_pin",
        "extended_id_source",
        "extended_id_eeprom",
    )
    for field in required:
        _require(detection, field, f"{source}.variant_detection")
    _check_enum(
        detection["method"],
        {"split_adc_resistor_ladder"},
        f"{source}.variant_detection.method",
    )
    _check_enum(
        detection["authority"],
        {"runtime_only"},
        f"{source}.variant_detection.authority",
    )
    for field in ("version_adc", "revision_adc"):
        adc = detection[field]
        adc_ctx = f"{source}.variant_detection.{field}"
        _check_type(adc, dict, adc_ctx)
        for member in ("peripheral", "channel", "pin"):
            _require(adc, member, adc_ctx)
        channel = adc["channel"]
        if isinstance(channel, bool) or not isinstance(channel, int) or channel < 0:
            raise ValidationError(f"{adc_ctx}.channel must be a non-negative integer")
    eeprom = detection["extended_id_eeprom"]
    eeprom_ctx = f"{source}.variant_detection.extended_id_eeprom"
    _check_type(eeprom, dict, eeprom_ctx)
    for member in ("peripheral", "address"):
        _require(eeprom, member, eeprom_ctx)


def validate_manifest(manifest: dict, *, source: str = "<dict>") -> None:
    """Validate a parsed manifest dict; raise ``ValidationError`` on failure."""
    ctx_root = source
    _check_type(manifest, dict, ctx_root)

    # Reject unknown top-level keys (mirrors JSON Schema
    # `additionalProperties: false`).
    unknown = set(manifest.keys()) - _ALLOWED_TOP_LEVEL_KEYS
    if unknown:
        # Single-key path is the common case; report it cleanly.
        keys_list = ", ".join(repr(k) for k in sorted(unknown))
        raise ValidationError(
            f"{ctx_root}: unknown top-level key(s) {keys_list} — "
            f"allowed keys: {sorted(_ALLOWED_TOP_LEVEL_KEYS)}"
        )

    # Top-level required fields
    if manifest.get("schema_version") != 1:
        raise ValidationError(f"{ctx_root}: schema_version must be 1")

    for k in ("board_id", "profile", "display_name", "mcu", "clock_tree",
              "memory_map", "capabilities", "status"):
        _require(manifest, k, ctx_root)

    _check_enum(manifest["profile"], {"mcu", "linux", "accelerated"},
                f"{ctx_root}.profile")

    bid = manifest["board_id"]
    _check_type(bid, str, f"{ctx_root}.board_id")
    if not bid:
        raise ValidationError("board_id must not be empty")
    # Lowercase-only [a-z0-9-], must start with alphanumeric, length 2-32.
    if not (2 <= len(bid) <= 32):
        raise ValidationError(
            f"board_id '{bid}' length {len(bid)} not in [2, 32]"
        )
    if not (bid[0].islower() and bid[0].isalpha()) and not bid[0].isdigit():
        raise ValidationError(
            f"board_id '{bid}' must start with [a-z0-9]"
        )
    for c in bid:
        if not ((c.islower() and c.isalpha()) or c.isdigit() or c == "-"):
            raise ValidationError(
                f"board_id '{bid}' may contain only [a-z0-9-]"
            )

    _check_enum(manifest["status"], {
        "draft", "prototyped", "validated", "production",
        "flight-certified", "retired",
    }, f"{ctx_root}.status")

    validation_level = manifest.get("physical_validation_level", "catalog_only")
    _check_enum(validation_level, {
        "catalog_only",
        "cfd_validated",
        "wind_tunnel_validated",
        "pcb_fabricated",
        "hil_bench_tested",
        "sub_scale_flown",
        "full_scale_flown",
    }, f"{ctx_root}.physical_validation_level")
    evidence = manifest.get("physical_validation_evidence")
    if validation_level != "catalog_only":
        if not isinstance(evidence, str) or not evidence:
            raise ValidationError(
                f"{ctx_root}.physical_validation_evidence is required when "
                "physical_validation_level is above catalog_only"
            )
    if evidence is not None:
        if not isinstance(evidence, str):
            raise ValidationError(
                f"{ctx_root}.physical_validation_evidence must be a string"
            )
        allowed_suffixes = (".md", ".json", ".yaml", ".yml", ".pdf")
        if (
            not evidence.startswith("docs/validation/")
            or ".." in Path(evidence).parts
            or not evidence.endswith(allowed_suffixes)
        ):
            raise ValidationError(
                f"{ctx_root}.physical_validation_evidence must be a durable "
                "file below docs/validation/"
            )
        evidence_path = REPO_ROOT / evidence
        if source != "<dict>" and not evidence_path.is_file():
            raise ValidationError(
                f"{ctx_root}.physical_validation_evidence does not exist: "
                f"{evidence}"
            )

    if "dal_target" in manifest:
        _check_enum(manifest["dal_target"], {"A", "B", "C", "D"},
                    f"{ctx_root}.dal_target")

    if "driver_coverage_percent" in manifest:
        pct = manifest["driver_coverage_percent"]
        if isinstance(pct, bool) or not isinstance(pct, (int, float)):
            raise ValidationError(
                f"{ctx_root}.driver_coverage_percent must be numeric"
            )
        if pct < 0.0 or pct > 100.0:
            raise ValidationError(
                f"{ctx_root}.driver_coverage_percent {pct} outside [0, 100]"
            )

    _validate_mcu(manifest["mcu"])
    _validate_clock_tree(manifest["clock_tree"])
    _validate_memory_map(manifest["memory_map"])
    _validate_capabilities(manifest["capabilities"])
    _validate_variant_contract(manifest, source=ctx_root)

    if "actuators" in manifest:
        actuators = manifest["actuators"]
        _check_type(actuators, dict, "actuators")
        if "pyro" in actuators:
            _validate_pyro(actuators["pyro"])

    if "power" in manifest:
        _validate_power(manifest["power"])

    if "communications" in manifest:
        _validate_communications(manifest["communications"])

    # fts block validation REMOVED 2026-05-12 (v1.15) — no RF uplink.

    _validate_pin_uniqueness(manifest)
    _validate_dal_a_completeness(manifest)


# ---------------------------------------------------------------------------
# Secondary gate — JSON Schema (board_v1.yaml) via jsonschema, when present
# ---------------------------------------------------------------------------

def _load_schema() -> dict | None:
    """Load the JSON Schema (YAML-serialized). None if missing/unparseable."""
    try:
        with SCHEMA_PATH.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    except (OSError, yaml.YAMLError):
        return None


def jsonschema_errors(manifest: dict) -> list[str]:
    """Validate ``manifest`` against ``board_v1.yaml`` using ``jsonschema``.

    Returns a list of human-readable error strings (empty on pass). This is
    a *secondary* gate: when ``jsonschema`` or the schema file is absent it
    is a no-op (empty list) and the hand-written validator remains the sole
    gate — honouring the module docstring's "falls back" contract. When both
    are present the two paths must agree for the committed manifest set.
    """
    try:
        import jsonschema  # type: ignore[import-not-found]
    except ImportError:
        return []
    schema = _load_schema()
    if schema is None:
        return []
    validator = jsonschema.Draft202012Validator(schema)
    out: list[str] = []
    for err in sorted(validator.iter_errors(manifest),
                      key=lambda e: list(e.absolute_path)):
        path = ".".join(str(p) for p in err.absolute_path) or "<root>"
        out.append(f"[{path}] {err.message}")
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def find_all_boards() -> list[Path]:
    """Return every board directory containing a board.yaml manifest."""
    if not BOARDS_DIR.is_dir():
        return []
    return sorted(
        d for d in BOARDS_DIR.iterdir()
        if d.is_dir()
        and not d.name.startswith("_")
        and (d / "board.yaml").is_file()
    )


def validate_path(board_path: Path, *, verbose: bool = False) -> bool:
    """Validate one board directory; return True on pass."""
    manifest_path = board_path / "board.yaml"
    if not manifest_path.is_file():
        print(f"FAIL  {board_path.name}: no board.yaml", file=sys.stderr)
        return False

    try:
        with manifest_path.open("r", encoding="utf-8") as f:
            manifest = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        print(f"FAIL  {board_path.name}: YAML parse error: {exc}",
              file=sys.stderr)
        return False

    if manifest is None:
        print(f"FAIL  {board_path.name}: empty manifest", file=sys.stderr)
        return False

    declared_id = manifest.get("board_id")
    if declared_id != board_path.name:
        print(
            f"FAIL  {board_path.name}: board_id='{declared_id}' "
            f"differs from directory name",
            file=sys.stderr,
        )
        return False

    try:
        validate_manifest(manifest, source=f"boards/{board_path.name}")
    except ValidationError as exc:
        print(f"FAIL  {board_path.name}: {exc}", file=sys.stderr)
        return False

    variant_catalog = manifest.get("variant_catalog")
    if isinstance(variant_catalog, str):
        catalog_path = (board_path / variant_catalog).resolve()
        board_root = board_path.resolve()
        if not catalog_path.is_relative_to(board_root) or not catalog_path.is_file():
            print(
                f"FAIL  {board_path.name}: variant catalog does not exist below board directory: "
                f"{variant_catalog}",
                file=sys.stderr,
            )
            return False
        try:
            variant_doc = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            print(
                f"FAIL  {board_path.name}: variant catalog parse error: {exc}",
                file=sys.stderr,
            )
            return False
        if not isinstance(variant_doc, dict) or variant_doc.get("board_family") != declared_id:
            print(
                f"FAIL  {board_path.name}: variant catalog board_family must equal {declared_id!r}",
                file=sys.stderr,
            )
            return False
        detection = manifest["variant_detection"]
        catalog_detection = variant_doc.get("revision_detection")
        if (
            not isinstance(catalog_detection, dict)
            or catalog_detection.get("method") != detection["method"]
        ):
            print(
                f"FAIL  {board_path.name}: variant detection method disagrees with catalog",
                file=sys.stderr,
            )
            return False

    # Secondary gate: JSON Schema via jsonschema (no-op if not installed).
    schema_errs = jsonschema_errors(manifest)
    if schema_errs:
        print(f"FAIL  {board_path.name}: JSON Schema (board_v1.yaml) mismatch:",
              file=sys.stderr)
        for msg in schema_errs:
            print(f"        {msg}", file=sys.stderr)
        return False

    if verbose:
        print(f"PASS  {board_path.name}: {manifest.get('display_name')}")
    else:
        print(f"PASS  {board_path.name}")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate JIHAD board manifests against schema v1."
    )
    parser.add_argument(
        "board_paths",
        nargs="*",
        type=Path,
        help="Specific board directories to validate (default: --all).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Validate every board in embedded/boards/.",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
    )
    args = parser.parse_args(argv)

    if args.all or not args.board_paths:
        targets = find_all_boards()
    else:
        targets = [p.resolve() for p in args.board_paths]

    if not targets:
        print("No boards found to validate.", file=sys.stderr)
        return 1

    failed = 0
    for path in targets:
        if not validate_path(path, verbose=args.verbose):
            failed += 1

    if failed:
        print(f"\n{failed} board(s) failed validation.", file=sys.stderr)
        return 1
    print(f"\nAll {len(targets)} board(s) validated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
