"""Hardware Compatibility Validator (Sprint 3 Part B).

Implements `POST /api/hw/validate` — the structured compatibility gate
the Hardware Configurator UI calls before enabling the "Build firmware"
button.

Per User Rule #1 (Backend-First): the UI does NOT pre-filter sensors or
boards. The user assembles a candidate config, posts it here, and the
backend returns a structured violation list. The UI renders the list as
remediation tooltips next to each offending field.

Five rule families (per SR-HW-VAL-002 a-d + SR-HW-VAL-001):

  1. **pin / address uniqueness**
     Each I2C address on a given I2C bus is used by at most one sensor.
     (Full pin uniqueness — incl. SPI CS lines and DRDY GPIOs — requires
     L1 board.yaml pin_map data; this validator works at the L2 catalog
     layer and flags the L1 check as "deferred" in the violation note.)

  2. **DRDY collision**
     Sensor DRDY GPIOs must not overlap with bus signal pins. At the L2
     layer we can only check that a sensor declared `drdy_required=true`
     is on a bus the board supports; the strict pin overlap is L1.

  3. **power budget**
     Σ sensor `power.current_max_ma` (or `current_typ_ma` if max not set)
     × board `voltage_v` ≤ `board.power.psu_budget_w` × (1 − margin).
     Margin from `compatibility.yaml::constraints.power_budget.margin_pct`.

  4. **DAL mixing**
     Sensors with `dal_target == 'A'` (pyro) must not share a bus
     with sensors of `dal_target == 'D'`. Rules from
     `compatibility.yaml::constraints.dal_mixing.rules`.

  5. **redundancy** (mission-class driven)
     Tactical → ≥ 3 IMU + ≥ 2 baro + signed bootloader.
     Sounding → ≥ 2 IMU + ≥ 2 baro.
     Hobby   → ≥ 1 IMU + ≥ 1 baro.
     SITL    → no minima.

     FTS receiver requirement REMOVED 2026-05-12 (v1.15): JIHAD is
     fire-and-forget (downlink only, no RF uplink). Autonomous flight
     termination via FDIR is mission-class-agnostic.

Every violation carries a structured `code` token the UI can match
against `i18n` strings without parsing free text.

@req SR-HW-VAL-001, SR-HW-VAL-002
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import hw_catalog


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

# Generated enum imports — single source of truth at
# shared/schemas/enums/hw_catalog.yaml. To add a new code, edit the
# YAML and run `python3 tools/enum_codegen.py`.
from .enums.hw_catalog_generated import (  # noqa: F401 — re-exported
    MissionClass,
    Severity,
    ViolationCode,
)


class SensorAssignment(BaseModel):
    """One sensor + the bus it is assigned to.

    The user picks `bus_kind` (e.g. "spi" / "i2c") AND optionally a bus
    instance ("SPI1", "I2C2") so the validator can check per-bus
    address collisions. If `bus_instance` is omitted the validator
    treats the sensor as occupying an unspecified-but-distinct slot.
    """

    sensor_id: str = Field(..., description="catalog_id from sensors.yaml")
    bus_kind: str = Field(
        ..., description="One of: spi, i2c, uart, can, fdcan, ethernet, ..."
    )
    bus_instance: Optional[str] = Field(
        None,
        description=(
            "Specific bus instance on the board (e.g. 'SPI1', 'I2C2'). "
            "Required for I2C address-collision checking."
        ),
    )
    i2c_address: Optional[str] = Field(
        None,
        description=(
            "I2C address override. If absent, the catalog's default "
            "addr_or_cs is used."
        ),
    )


class ValidateRequest(BaseModel):
    board_id: str = Field(..., description="catalog_id from boards.yaml")
    sensors: List[SensorAssignment] = Field(default_factory=list)
    protocols: List[str] = Field(
        default_factory=list,
        description="protocol catalog_ids enabled in this configuration.",
    )
    mission_class: MissionClass = Field(
        ...,
        description=(
            "Mission profile. Drives redundancy minima (signed "
            "bootloader, IMU/baro/GPS counts)."
        ),
    )


class Violation(BaseModel):
    severity: Severity
    code: ViolationCode
    message: str
    offending_field: Optional[str] = None
    offending_pair: Optional[List[str]] = None


class ValidateResponse(BaseModel):
    ok: bool = Field(
        ..., description="True iff zero error-severity violations."
    )
    violations: List[Violation]
    warnings: List[Violation]
    summary: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Aggregate metrics surfaced to the UI: power draw, IMU count, "
            "etc. — useful for the live status panel."
        ),
    )


# ---------------------------------------------------------------------------
# Helpers — index loaders
# ---------------------------------------------------------------------------

def _index_sensors() -> Dict[str, Dict[str, Any]]:
    return {s["catalog_id"]: s for s in hw_catalog.load_sensors()}


def _index_protocols() -> Dict[str, Dict[str, Any]]:
    return {p["catalog_id"]: p for p in hw_catalog.load_protocols()}


def _matrix_pair_set(
    matrix_kind: str, key_a: str, key_b: str
) -> set:
    """Read compatibility.yaml::compatibility_matrix[kind] into a set
    of allowed pairs. Wildcards ('*') match anything on that side.
    """
    compat = hw_catalog.load_compatibility() or {}
    rules = (compat.get("compatibility_matrix") or {}).get(
        matrix_kind, []
    )
    pairs: set = set()
    for rule in rules:
        if rule.get("mode") != "allow":
            continue
        pairs.add((rule.get(key_a), rule.get(key_b)))
    return pairs


def _matrix_allows(
    pairs: set, value_a: str, value_b: str
) -> bool:
    """Match (value_a, value_b) against an allow-set with wildcards."""
    candidates = [
        (value_a, value_b),
        ("*", value_b),
        (value_a, "*"),
        ("*", "*"),
    ]
    return any(c in pairs for c in candidates)


# ---------------------------------------------------------------------------
# Reference resolution (catches "unknown-*" early)
# ---------------------------------------------------------------------------

def _resolve_refs(
    req: ValidateRequest,
) -> tuple[
    Optional[Dict[str, Any]],          # board
    List[Optional[Dict[str, Any]]],    # sensors[]   (None for unknown)
    List[Optional[Dict[str, Any]]],    # protocols[] (None for unknown)
    List[Violation],                   # unknown-* violations
]:
    board = next(
        (b for b in hw_catalog.load_boards()
         if b.get("catalog_id") == req.board_id),
        None,
    )
    sensors_idx = _index_sensors()
    protocols_idx = _index_protocols()

    sensor_entries: List[Optional[Dict[str, Any]]] = []
    protocol_entries: List[Optional[Dict[str, Any]]] = []
    refs: List[Violation] = []

    if board is None:
        refs.append(Violation(
            severity="error",
            code="unknown-board",
            message=f"Board '{req.board_id}' not in catalog.",
            offending_field="board_id",
        ))

    for i, sa in enumerate(req.sensors):
        s = sensors_idx.get(sa.sensor_id)
        sensor_entries.append(s)
        if s is None:
            refs.append(Violation(
                severity="error",
                code="unknown-sensor",
                message=f"Sensor '{sa.sensor_id}' not in catalog.",
                offending_field=f"sensors[{i}].sensor_id",
            ))

    for i, pid in enumerate(req.protocols):
        p = protocols_idx.get(pid)
        protocol_entries.append(p)
        if p is None:
            refs.append(Violation(
                severity="error",
                code="unknown-protocol",
                message=f"Protocol '{pid}' not in catalog.",
                offending_field=f"protocols[{i}]",
            ))

    return board, sensor_entries, protocol_entries, refs


# ---------------------------------------------------------------------------
# Rule 0 — board↔sensor and board↔protocol matrix
# ---------------------------------------------------------------------------

def _rule_matrix(
    req: ValidateRequest,
    board: Dict[str, Any],
    sensor_entries: List[Optional[Dict[str, Any]]],
    protocol_entries: List[Optional[Dict[str, Any]]],
) -> List[Violation]:
    out: List[Violation] = []
    bs_pairs = _matrix_pair_set("board_sensor", "board_id", "sensor_id")
    bp_pairs = _matrix_pair_set("board_protocol", "board_id", "protocol_id")

    for i, (sa, s) in enumerate(zip(req.sensors, sensor_entries)):
        if s is None:
            continue
        if not _matrix_allows(bs_pairs, board["catalog_id"], sa.sensor_id):
            out.append(Violation(
                severity="error",
                code="incompatible-board-sensor",
                message=(
                    f"Board '{board['catalog_id']}' is not declared "
                    f"compatible with sensor '{sa.sensor_id}' in the "
                    f"compatibility matrix."
                ),
                offending_pair=[board["catalog_id"], sa.sensor_id],
                offending_field=f"sensors[{i}].sensor_id",
            ))

    for i, (pid, p) in enumerate(zip(req.protocols, protocol_entries)):
        if p is None:
            continue
        if not _matrix_allows(bp_pairs, board["catalog_id"], pid):
            out.append(Violation(
                severity="error",
                code="incompatible-board-protocol",
                message=(
                    f"Board '{board['catalog_id']}' is not declared "
                    f"compatible with protocol '{pid}'."
                ),
                offending_pair=[board["catalog_id"], pid],
                offending_field=f"protocols[{i}]",
            ))
    return out


# ---------------------------------------------------------------------------
# Rule 1 — bus is on the board AND sensor supports it
# ---------------------------------------------------------------------------

def _rule_bus_compatibility(
    req: ValidateRequest,
    board: Dict[str, Any],
    sensor_entries: List[Optional[Dict[str, Any]]],
) -> List[Violation]:
    out: List[Violation] = []
    board_buses = {bus.get("kind") for bus in (board.get("buses_available") or [])}

    for i, (sa, s) in enumerate(zip(req.sensors, sensor_entries)):
        if s is None:
            continue
        if sa.bus_kind not in board_buses:
            out.append(Violation(
                severity="error",
                code="bus-not-on-board",
                message=(
                    f"Sensor '{sa.sensor_id}' assigned to bus "
                    f"'{sa.bus_kind}' but board '{board['catalog_id']}' "
                    f"has no such bus. Available: {sorted(board_buses)}."
                ),
                offending_field=f"sensors[{i}].bus_kind",
            ))
            continue

        sensor_buses = {opt.get("bus") for opt in (s.get("bus_options") or [])}
        if sa.bus_kind not in sensor_buses:
            out.append(Violation(
                severity="error",
                code="bus-not-supported-by-sensor",
                message=(
                    f"Sensor '{sa.sensor_id}' does not declare support "
                    f"for bus '{sa.bus_kind}' (supported: "
                    f"{sorted(sensor_buses)})."
                ),
                offending_field=f"sensors[{i}].bus_kind",
            ))
    return out


# ---------------------------------------------------------------------------
# Rule 2 — I2C address uniqueness per bus_instance
# ---------------------------------------------------------------------------

def _normalize_addr(value: Optional[str]) -> Optional[str]:
    """Lowercase + strip whitespace so 0x68 == 0X68."""
    if value is None:
        return None
    s = str(value).strip().lower()
    return s or None


def _rule_i2c_address_collision(
    req: ValidateRequest,
    sensor_entries: List[Optional[Dict[str, Any]]],
) -> List[Violation]:
    out: List[Violation] = []
    # bus_instance → {addr → first sensor index}
    occupied: Dict[str, Dict[str, int]] = {}

    for i, (sa, s) in enumerate(zip(req.sensors, sensor_entries)):
        if s is None or sa.bus_kind != "i2c":
            continue
        # Default address from catalog if user didn't override
        addr = _normalize_addr(sa.i2c_address)
        if addr is None:
            for opt in (s.get("bus_options") or []):
                if opt.get("bus") == "i2c":
                    addr = _normalize_addr(opt.get("addr_or_cs"))
                    break
        if addr is None:
            continue  # cannot decide collision without an address

        bus_key = sa.bus_instance or f"<unspecified-i2c-{i}>"
        slot = occupied.setdefault(bus_key, {})
        if addr in slot:
            other_idx = slot[addr]
            out.append(Violation(
                severity="error",
                code="i2c-address-collision",
                message=(
                    f"I2C address {addr} on bus '{bus_key}' is used by "
                    f"both '{req.sensors[other_idx].sensor_id}' and "
                    f"'{sa.sensor_id}'."
                ),
                offending_pair=[
                    req.sensors[other_idx].sensor_id, sa.sensor_id,
                ],
                offending_field=f"sensors[{i}].i2c_address",
            ))
        else:
            slot[addr] = i
    return out


# ---------------------------------------------------------------------------
# Rule 3 — DRDY support (L2 best-effort; full L1 check deferred)
# ---------------------------------------------------------------------------

def _rule_drdy_support(
    req: ValidateRequest,
    sensor_entries: List[Optional[Dict[str, Any]]],
) -> List[Violation]:
    out: List[Violation] = []
    for i, (sa, s) in enumerate(zip(req.sensors, sensor_entries)):
        if s is None:
            continue
        # Find the bus_options entry matching the chosen bus
        chosen = next(
            (opt for opt in (s.get("bus_options") or [])
             if opt.get("bus") == sa.bus_kind),
            None,
        )
        if chosen is None:
            continue
        # If the catalog says DRDY is required on this bus and the user's
        # chosen bus is shared (e.g. I2C), the L2 layer can't actually
        # verify a free GPIO — but we surface a warning so the L1 check
        # in Sprint 5 can promote it to an error.
        if chosen.get("drdy_required") and sa.bus_kind == "i2c":
            out.append(Violation(
                severity="warning",
                code="drdy-required-no-bus-support",
                message=(
                    f"Sensor '{sa.sensor_id}' requires a DRDY GPIO when "
                    f"used on i2c. L2 catalog cannot verify pin "
                    f"availability — confirm in board.yaml pin_map."
                ),
                offending_field=f"sensors[{i}].bus_kind",
            ))
    return out


# ---------------------------------------------------------------------------
# Rule 4 — power budget
# ---------------------------------------------------------------------------

def _rule_power_budget(
    board: Dict[str, Any],
    sensor_entries: List[Optional[Dict[str, Any]]],
    summary: Dict[str, Any],
) -> List[Violation]:
    out: List[Violation] = []
    psu_w = ((board.get("power") or {}).get("psu_budget_w"))
    if psu_w is None:
        return out  # board has no declared budget — skip

    compat = hw_catalog.load_compatibility() or {}
    margin_pct = (
        ((compat.get("constraints") or {}).get("power_budget") or {})
        .get("margin_pct", 20.0)
    )
    usable_w = psu_w * (1.0 - margin_pct / 100.0)

    total_w = 0.0
    for s in sensor_entries:
        if s is None:
            continue
        p = s.get("power") or {}
        v = p.get("voltage_v")
        # Prefer current_max_ma; fall back to current_typ_ma; default 0
        i_ma = p.get("current_max_ma")
        if i_ma is None:
            i_ma = p.get("current_typ_ma", 0.0)
        if v is None:
            continue
        total_w += float(v) * float(i_ma) / 1000.0

    summary["power_draw_w"] = round(total_w, 4)
    summary["power_budget_w"] = float(psu_w)
    summary["power_usable_w"] = round(usable_w, 4)
    summary["power_margin_pct"] = float(margin_pct)

    if total_w > usable_w:
        out.append(Violation(
            severity="error",
            code="power-budget-exceeded",
            message=(
                f"Sensor power draw {total_w:.3f} W exceeds usable "
                f"budget {usable_w:.3f} W "
                f"(PSU {psu_w:.2f} W − {margin_pct:.1f}% margin)."
            ),
            offending_field="sensors",
        ))
    return out


# ---------------------------------------------------------------------------
# Rule 5 — DAL mixing on the same bus
# ---------------------------------------------------------------------------

_DAL_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3}


def _dal_at_least(actual: str, minimum: str) -> bool:
    """Return True if `actual` is at least as strict as `minimum`.
    A is strictest. So `_dal_at_least('B', 'C')` is True (B is stricter
    than C); `_dal_at_least('D', 'C')` is False.
    """
    return _DAL_ORDER.get(actual, 99) <= _DAL_ORDER.get(minimum, 99)


def _rule_dal_mixing(
    req: ValidateRequest,
    sensor_entries: List[Optional[Dict[str, Any]]],
) -> List[Violation]:
    out: List[Violation] = []
    compat = hw_catalog.load_compatibility() or {}
    rules = (
        ((compat.get("constraints") or {}).get("dal_mixing") or {})
        .get("rules", [])
    )
    if not rules:
        return out

    # Group by (bus_kind, bus_instance)
    by_bus: Dict[tuple, List[tuple]] = {}
    for i, (sa, s) in enumerate(zip(req.sensors, sensor_entries)):
        if s is None:
            continue
        key = (sa.bus_kind, sa.bus_instance)
        by_bus.setdefault(key, []).append((i, sa, s))

    for key, group in by_bus.items():
        if len(group) < 2:
            continue
        for i_a, sa_a, s_a in group:
            dal_a = s_a.get("dal_target")
            for rule in rules:
                if rule.get("if_sensor_dal") != dal_a:
                    continue
                min_dal = rule.get("then_bus_dal_min")
                # Every other sensor on this bus must satisfy `min_dal`
                for i_b, sa_b, s_b in group:
                    if i_b <= i_a:
                        continue
                    dal_b = s_b.get("dal_target")
                    if not _dal_at_least(dal_b, min_dal):
                        out.append(Violation(
                            severity="error",
                            code="dal-mixing-violation",
                            message=(
                                f"DAL-{dal_a} sensor '{sa_a.sensor_id}' "
                                f"shares bus {sa_a.bus_kind}/"
                                f"{sa_a.bus_instance or 'unspec'} "
                                f"with DAL-{dal_b} sensor "
                                f"'{sa_b.sensor_id}' "
                                f"(rule requires ≥ DAL-{min_dal})."
                            ),
                            offending_pair=[
                                sa_a.sensor_id, sa_b.sensor_id,
                            ],
                        ))
    return out


# ---------------------------------------------------------------------------
# Rule 6 — redundancy (mission-class minima)
# ---------------------------------------------------------------------------

_GPS_KINDS = {"gps", "gps_rtk"}


def _count_kind(
    sensor_entries: List[Optional[Dict[str, Any]]], kinds: set
) -> int:
    return sum(
        1 for s in sensor_entries
        if s is not None and s.get("kind") in kinds
    )


def _rule_redundancy(
    req: ValidateRequest,
    sensor_entries: List[Optional[Dict[str, Any]]],
    protocol_entries: List[Optional[Dict[str, Any]]],
    summary: Dict[str, Any],
) -> List[Violation]:
    out: List[Violation] = []
    compat = hw_catalog.load_compatibility() or {}
    rules = compat.get("redundancy_rules") or []
    rule = next(
        (r for r in rules if r.get("mission_class") == req.mission_class),
        None,
    )
    if rule is None:
        return out
    requires = rule.get("requires") or {}

    imu_n = _count_kind(sensor_entries, {"imu"})
    baro_n = _count_kind(sensor_entries, {"baro"})
    gps_n = _count_kind(sensor_entries, _GPS_KINDS)
    summary["imu_count"] = imu_n
    summary["baro_count"] = baro_n
    summary["gps_count"] = gps_n

    if imu_n < requires.get("min_imu_count", 0):
        out.append(Violation(
            severity="error",
            code="redundancy-min-imu",
            message=(
                f"Mission class '{req.mission_class}' requires ≥ "
                f"{requires['min_imu_count']} IMU(s); only {imu_n} "
                f"declared."
            ),
            offending_field="sensors",
        ))
    if baro_n < requires.get("min_baro_count", 0):
        out.append(Violation(
            severity="error",
            code="redundancy-min-baro",
            message=(
                f"Mission class '{req.mission_class}' requires ≥ "
                f"{requires['min_baro_count']} barometer(s); only "
                f"{baro_n} declared."
            ),
            offending_field="sensors",
        ))
    if gps_n < requires.get("min_gps_count", 0):
        out.append(Violation(
            severity="error",
            code="redundancy-min-gps",
            message=(
                f"Mission class '{req.mission_class}' requires ≥ "
                f"{requires['min_gps_count']} GPS unit(s); only "
                f"{gps_n} declared."
            ),
            offending_field="sensors",
        ))

    # Brownout failsafe warning is emitted from the mission-class
    # requirements when the operator's board configuration cannot
    # demonstrate brown-out protection.
    #
    # FTS receiver warning REMOVED 2026-05-12 (v1.15): fire-and-forget
    # tactical, no RF uplink.
    # Signed-bootloader warning REMOVED 2026-05-17 (v6): secure boot
    # overlay rescoped out, USB-only flashing model.
    if requires.get("requires_brownout_failsafe"):
        out.append(Violation(
            severity="warning",
            code="redundancy-brownout-failsafe-required",
            message=(
                f"Mission class '{req.mission_class}' requires brownout "
                f"failsafe. Confirm dual-power and INA226 monitoring "
                f"are wired."
            ),
            offending_field="board_id",
        ))
    return out


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

def validate_hardware_config(req: ValidateRequest) -> ValidateResponse:
    summary: Dict[str, Any] = {
        "board_id": req.board_id,
        "sensor_count": len(req.sensors),
        "protocol_count": len(req.protocols),
        "mission_class": req.mission_class,
    }

    board, sensor_entries, protocol_entries, ref_violations = _resolve_refs(req)

    all_violations: List[Violation] = list(ref_violations)

    # Subsequent rules require a valid board reference.
    if board is not None:
        all_violations.extend(_rule_matrix(
            req, board, sensor_entries, protocol_entries
        ))
        all_violations.extend(_rule_bus_compatibility(
            req, board, sensor_entries
        ))
        all_violations.extend(_rule_i2c_address_collision(
            req, sensor_entries
        ))
        all_violations.extend(_rule_drdy_support(req, sensor_entries))
        all_violations.extend(_rule_power_budget(
            board, sensor_entries, summary
        ))
        all_violations.extend(_rule_dal_mixing(req, sensor_entries))
        all_violations.extend(_rule_redundancy(
            req, sensor_entries, protocol_entries, summary
        ))

    errors = [v for v in all_violations if v.severity == "error"]
    warnings = [v for v in all_violations if v.severity == "warning"]
    return ValidateResponse(
        ok=(len(errors) == 0),
        violations=errors,
        warnings=warnings,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/hw", tags=["hardware-compatibility"])


@router.post("/validate", response_model=ValidateResponse)
def validate_endpoint(req: ValidateRequest) -> ValidateResponse:
    """Validate a {board, sensors, protocols, mission_class} configuration.

    Returns a structured violation list (errors block the build button;
    warnings surface as advisory tooltips).

    The endpoint NEVER raises 4xx for compatibility errors — those are
    reported in the response body so the UI can render them. Only
    malformed JSON / missing fields trip Pydantic's 422 path.

    The endpoint does raise 400 in one case: if the catalog is corrupt
    (compatibility.yaml missing). That's an operator misconfiguration,
    not a user-input error.
    """
    if hw_catalog.load_compatibility() is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "Hardware catalog is missing compatibility.yaml. "
                "Cannot validate without the constraint ruleset."
            ),
        )
    return validate_hardware_config(req)
