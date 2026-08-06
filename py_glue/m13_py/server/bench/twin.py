"""JIHAD — Hardware Digital Twin state composer (J-R5.0.10).

The twin is a pure projection of the **board manifest** (`board.yaml`) +
the **active bench's status**, into a small typed schema that the 3D
view consumes. We never invent components — every entry comes from
`embedded/boards/<board>/board.yaml`.

In R5.0 the bench status is a stub (latest run on disk per bench). R5.1+
benches will publish live status that feeds this composer.

Coordinate system (mirrors `RocketScene` already in the project):
  * Right-handed, +X forward, +Y up, +Z right.
  * Units = metres for positions, dimensionless for the placeholder mesh.

@req SR-BEN-001 (deterministic schema)
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import List, Optional, Tuple

import yaml
from pydantic import BaseModel, ConfigDict, Field

from m13_py.mdb import COMPONENTS as MDB_COMPONENTS

from . import bench_common as bc


REPO_ROOT = Path(__file__).resolve().parents[4]


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
class ComponentKind(str, Enum):
    FC = "fc"
    IMU = "imu"
    GPS = "gps"
    BARO = "baro"
    MAG = "mag"
    PITOT = "pitot"
    SEEKER = "seeker"      # terminal-guidance target tracker (badr3-h753)
    SERVO = "servo"
    PYRO = "pyro"
    POWER = "power"
    BATTERY = "battery"
    STORAGE = "storage"
    COMMS = "comms"        # R3.15.7-ext — telemetry slots from MDB
    BUS = "bus"
    UNKNOWN = "unknown"


class ComponentStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class TwinComponent(BaseModel):
    """One physical component on the bench.

    Position + size are placeholders the 3D view uses to lay out
    primitives (BoxGeometry / CylinderGeometry). Real glTF assets
    arrive in a later phase.

    R3.15.7-ext (SR-MDB-008): when ``id`` matches an MDB component the
    canonical ``dal`` / ``srs_refs`` are surfaced here so the UI can
    render badges and SR traceability without a second round-trip to
    ``/api/mdb``.
    """

    id: str = Field(..., description="Stable identifier, e.g. 'imu_primary'")
    kind: ComponentKind
    label: str = Field(..., description="Human-readable label")
    bus: Optional[str] = Field(None, description="bus / interface name (spi1, i2c4, fdcan1, gpio)")
    bus_address: Optional[str] = Field(None)
    position: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0],
                                  description="x, y, z metres (right-handed, +X fwd)")
    size: List[float] = Field(default_factory=lambda: [0.04, 0.02, 0.04],
                              description="bbox dimensions for placeholder mesh")
    status: ComponentStatus = ComponentStatus.UNKNOWN
    note: Optional[str] = None
    # R3.15.7-ext — MDB-sourced identity metadata. ``None`` indicates the
    # slot has no MDB entry (legacy fallback). The CI gate
    # ``test_bsp_components_match_mdb.py`` prevents new boards from
    # introducing slots that lack an MDB definition.
    dal: Optional[str] = Field(None, description="DAL classification from MDB (A/B/C/D)")
    rate_hz: Optional[float] = Field(None, description="Retired MDB component cadence; kept optional for schema compatibility")
    srs_refs: List[str] = Field(default_factory=list, description="SR identifiers attached in MDB")


class TwinBus(BaseModel):
    """A logical bus connecting components — used for the "active bus" glow."""

    id: str
    label: str
    members: List[str] = Field(default_factory=list)
    active: bool = False


class TwinState(BaseModel):
    """Top-level state passed to `/api/bench/twin/state`."""

    schema_version: int = 1
    board_id: str
    active_bench: Optional[str] = None
    components: List[TwinComponent] = Field(default_factory=list)
    buses: List[TwinBus] = Field(default_factory=list)
    last_update_utc: str

    model_config = ConfigDict(use_enum_values=True)


# ---------------------------------------------------------------------------
# Layout — fixed positions for the placeholder bench scene.
#
# In R5.0 every component sits at a deterministic offset from the FC
# centre. R5.1+ may swap in measured positions from the PCB CAD file.
# ---------------------------------------------------------------------------
_LAYOUT = {
    # FC PCB at the origin — flat box.
    "fc": ([0.00, 0.00, 0.00], [0.10, 0.012, 0.06]),

    # Sensors on the FC top side.
    "imu_primary":   ([-0.02, 0.012, -0.01], [0.012, 0.004, 0.012]),
    "imu_redundant_0": ([0.00, 0.012, -0.01], [0.012, 0.004, 0.012]),
    "imu_redundant_1": ([0.02, 0.012, -0.01], [0.012, 0.004, 0.012]),
    "baro":          ([-0.02, 0.012, 0.018], [0.008, 0.003, 0.008]),
    "mag":           ([0.02, 0.012, 0.018],  [0.008, 0.003, 0.008]),
    "pitot":         ([0.04, 0.012, 0.000],  [0.012, 0.005, 0.012]),

    # GPS antenna mounted forward of FC.
    "gps":           ([0.08, 0.020, 0.000],  [0.030, 0.030, 0.030]),

    # Pyro driver block on FC underside.
    "pyro":          ([-0.04, -0.012, 0.00], [0.020, 0.006, 0.020]),

    # Battery + power monitor — to the rear.
    "battery_bms":   ([-0.10, 0.000, 0.00],  [0.060, 0.030, 0.040]),
    "power_monitor": ([-0.06, 0.012, 0.00],  [0.014, 0.004, 0.014]),

    # FTS receiver placement REMOVED 2026-05-12 (HARDWARE_MASTER_PLAN.md
    # v1.15) — fire-and-forget tactical scope, no RF uplink.

    # Telemetry — top of FC.
    "telemetry":     ([0.00, 0.022, 0.00],   [0.020, 0.008, 0.020]),

    # Storage (SD).
    "flight_log_sd": ([0.04, 0.012, -0.020], [0.018, 0.004, 0.014]),
    "config_fram":   ([-0.04, 0.012, 0.020], [0.008, 0.003, 0.008]),

    # Servos arranged in an X around the airframe (reused by /direct).
    "servo_0":       ([0.20,  0.00,  0.05],  [0.030, 0.020, 0.030]),
    "servo_1":       ([0.20,  0.00, -0.05],  [0.030, 0.020, 0.030]),
    "servo_2":       ([0.20,  0.05,  0.00],  [0.030, 0.020, 0.030]),
    "servo_3":       ([0.20, -0.05,  0.00],  [0.030, 0.020, 0.030]),
}


# ---------------------------------------------------------------------------
# Composer
# ---------------------------------------------------------------------------
def _bsp_path() -> Path:
    """Use the current pixhawk-6x board manifest by default."""
    return REPO_ROOT / "embedded" / "boards" / "pixhawk-6x" / "default.bsp"


def _board_yaml_path() -> Path:
    return REPO_ROOT / "embedded" / "boards" / "pixhawk-6x" / "board.yaml"


def _load_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except yaml.YAMLError:
        return {}


def _kind_for(driver: str) -> ComponentKind:
    """Fallback: map a driver-id from default.bsp to a ComponentKind by
    string matching. Only used when the slot id is *not* in MDB; for
    every MDB-defined slot, :func:`_resolve_metadata` returns the
    canonical kind directly. Kept as a safety net for legacy slots."""
    d = (driver or "").lower()
    if "imu" in d: return ComponentKind.IMU
    if "gps" in d: return ComponentKind.GPS
    if "baro" in d: return ComponentKind.BARO
    if "mag" in d: return ComponentKind.MAG
    if "pitot" in d: return ComponentKind.PITOT
    if "seeker" in d: return ComponentKind.SEEKER
    if "servo" in d: return ComponentKind.SERVO
    if "pyro" in d: return ComponentKind.PYRO
    # "fts" driver match REMOVED 2026-05-12 — fire-and-forget tactical
    # scope, no RF uplink (HARDWARE_MASTER_PLAN.md v1.15). Any legacy
    # BSP slot containing the substring "fts" now falls through to
    # ComponentKind.UNKNOWN — the slot will fail validation in
    # `test_bsp_components_match_mdb.py`, which is the desired behavior.
    if "power" in d or "ina226" in d: return ComponentKind.POWER
    if "bq40" in d or "battery" in d: return ComponentKind.BATTERY
    if "storage" in d or "sdmmc" in d or "fram" in d: return ComponentKind.STORAGE
    if "telemetry" in d or "lora" in d or "radio" in d: return ComponentKind.COMMS
    return ComponentKind.UNKNOWN


def _resolve_metadata(
    slot_id: str, driver: str,
) -> Tuple[ComponentKind, Optional[str], List[str], str]:
    """Return ``(kind, dal, srs_refs, label)`` for a BSP slot.

    Resolution order:
      1. **MDB lookup** — if ``slot_id`` matches an entry in
         :data:`m13_py.mdb.COMPONENTS`, surface its canonical kind +
         DAL + SR refs + human label.
      2. **String fallback** — derive ``kind`` from the driver name via
         :func:`_kind_for`; ``dal`` is ``None`` and ``srs_refs`` is empty
         (legacy slots only).

    The CI gate ``test_bsp_components_match_mdb.py`` ensures path 2 is
    only ever taken for the ``PERIPHERAL_KEYS`` allowlist and pre-MDB
    legacy boards. Component cadence was retired from MDB by
    J-PIPELINE.E2E.12.2; use SCHEDULER_RATES.yaml or driver/runtime
    metadata for actual execution rates.
    """
    mdb_entry = MDB_COMPONENTS.get(slot_id)
    if mdb_entry is not None:
        try:
            kind = ComponentKind(mdb_entry.kind)
        except ValueError:
            kind = ComponentKind.UNKNOWN
        return (
            kind,
            mdb_entry.dal,
            list(mdb_entry.srs_refs),
            mdb_entry.label,
        )
    # Legacy fallback — string-match on driver name, no DAL / SRs.
    return (
        _kind_for(driver),
        None,
        [],
        slot_id.replace("_", " ").title(),
    )


def _last_verdict_for(bench: str, unit_serial: Optional[str]) -> ComponentStatus:
    """Look up the most recent bundle for a bench/unit and map verdict → status."""
    if unit_serial is None:
        return ComponentStatus.UNKNOWN
    base = bc.artifact_root() / unit_serial
    if not base.is_dir():
        return ComponentStatus.UNKNOWN
    newest_verdict: Optional[str] = None
    newest_finished: str = ""
    for run_dir in base.iterdir():
        if not run_dir.is_dir():
            continue
        try:
            bundle = bc.load_bundle(run_dir)
        except Exception:  # noqa: BLE001  # allow-silent-except: DAL-C bench — skip malformed verdict files (J-R7.7.0)
            continue
        if bundle.metadata.bench != bench:
            continue
        if bundle.metadata.finished_utc > newest_finished:
            newest_finished = bundle.metadata.finished_utc
            newest_verdict = bundle.metadata.verdict
    if newest_verdict == "PASS":
        return ComponentStatus.PASS
    if newest_verdict == "FAIL":
        return ComponentStatus.FAIL
    if newest_verdict == "ABORT":
        return ComponentStatus.UNKNOWN
    return ComponentStatus.PENDING


def _component_status_for(comp_id: str, kind: ComponentKind,
                          active_bench: Optional[str],
                          unit_serial: Optional[str]) -> ComponentStatus:
    """Decide the visual status for a component on the active bench.

    R5.0 rules:
      * If no active bench → all UNKNOWN.
      * `noop` exercises only the FC; everything else stays UNKNOWN.
      * `direct` lights up the servos.
      * `sensor` lights up the sensors (IMU/baro/mag/gps/pitot).
      * `pil` lights up the FC.
      * `lab`/`ground` light up everything connected to the matching bench.
    """
    if not active_bench:
        return ComponentStatus.UNKNOWN

    matches: dict[str, set[ComponentKind]] = {
        "noop":      {ComponentKind.FC},
        "direct":    {ComponentKind.SERVO},
        "sensor":    {ComponentKind.IMU, ComponentKind.BARO,
                      ComponentKind.MAG, ComponentKind.GPS,
                      ComponentKind.PITOT},
        "pil":       {ComponentKind.FC},
        "lab":       {ComponentKind.SERVO, ComponentKind.FC},
        "ground":    {ComponentKind.FC, ComponentKind.IMU, ComponentKind.BARO,
                      ComponentKind.MAG, ComponentKind.GPS,
                      ComponentKind.PITOT, ComponentKind.SERVO,
                      ComponentKind.POWER, ComponentKind.BATTERY},
    }

    if kind not in matches.get(active_bench, set()):
        return ComponentStatus.UNKNOWN
    return _last_verdict_for(active_bench, unit_serial)


def compose_twin_state(*, bench: Optional[str] = None,
                       unit_serial: Optional[str] = None) -> TwinState:
    """Build a TwinState from the active board manifest + bench status."""
    bsp = _load_yaml(_bsp_path())
    board = _load_yaml(_board_yaml_path())
    board_id = board.get("board_id", "pixhawk-6x")

    drivers = (bsp.get("drivers") or {}) if isinstance(bsp, dict) else {}

    components: List[TwinComponent] = []

    # The FC PCB itself is implicit (always present).
    fc_kind, fc_dal, fc_srs, fc_label = _resolve_metadata("fc", "fc")
    fc_pos, fc_size = _LAYOUT["fc"]
    components.append(TwinComponent(
        id="fc",
        kind=fc_kind,
        label=fc_label or "Flight Computer",
        position=fc_pos,
        size=fc_size,
        status=_component_status_for("fc", fc_kind, bench, unit_serial),
        note=f"board={board_id}",
        dal=fc_dal,
        srs_refs=fc_srs,
    ))

    # Sensors + actuators from default.bsp.
    for cid, driver in drivers.items():
        if driver in (None, "absent", ""):
            continue
        if cid == "spi" or cid == "gpio" or cid == "adc" or cid == "timer" or \
           cid == "watchdog" or cid == "can_bus" or cid == "serial":
            # Internal MCU peripherals — not standalone components.
            continue
        if cid == "servo":
            # Enumerated explicitly below as 4 distinct servo channels.
            continue
        kind, dal, srs_refs, label = _resolve_metadata(cid, str(driver))
        pos, size = _LAYOUT.get(cid, ([0.0, 0.030, 0.0], [0.020, 0.010, 0.020]))
        components.append(TwinComponent(
            id=cid,
            kind=kind,
            label=label,
            position=pos,
            size=size,
            status=_component_status_for(cid, kind, bench, unit_serial),
            note=str(driver),
            dal=dal,
            srs_refs=srs_refs,
        ))

    # Servos: 4 channels are present whenever any servo driver is wired.
    # Each channel inherits the single MDB "servo" entry's metadata.
    if drivers.get("servo") and drivers.get("servo") != "absent":
        sv_kind, sv_dal, sv_srs, _sv_label = _resolve_metadata(
            "servo", str(drivers.get("servo")))
        # Force kind to SERVO even on legacy fallback (defensive).
        if sv_kind != ComponentKind.SERVO:
            sv_kind = ComponentKind.SERVO
        for i in range(4):
            cid = f"servo_{i}"
            pos, size = _LAYOUT.get(cid, ([0.20, 0.0, 0.0], [0.030, 0.020, 0.030]))
            components.append(TwinComponent(
                id=cid,
                kind=sv_kind,
                label=f"Servo {i}",
                bus="fdcan1",
                bus_address=str(0x10 + i),
                position=pos,
                size=size,
                status=_component_status_for(cid, sv_kind, bench, unit_serial),
                dal=sv_dal,
                srs_refs=sv_srs,
            ))

    # Buses: light up the ones the active bench exercises.
    bus_active = {
        "noop":   {"fc_internal"},
        "direct": {"fdcan1"},
        "sensor": {"spi1", "i2c4", "uart7"},
        "pil":    {"usb_cdc"},
        "lab":    {"fdcan1"},
        "ground": {"fdcan1", "spi1", "i2c4", "uart7"},
    }.get(bench or "", set())

    buses = [
        TwinBus(id="fdcan1", label="FDCAN1 @ 1 Mbps",
                members=[c.id for c in components if c.kind == ComponentKind.SERVO],
                active="fdcan1" in bus_active),
        TwinBus(id="spi1", label="SPI1",
                members=[c.id for c in components if c.kind in
                         (ComponentKind.IMU, ComponentKind.MAG)],
                active="spi1" in bus_active),
        TwinBus(id="i2c4", label="I2C4",
                members=[c.id for c in components if c.kind in
                         (ComponentKind.BARO, ComponentKind.PITOT)],
                active="i2c4" in bus_active),
        TwinBus(id="uart7", label="UART7 (GPS UBX)",
                members=[c.id for c in components if c.kind == ComponentKind.GPS],
                active="uart7" in bus_active),
    ]

    return TwinState(
        board_id=board_id,
        active_bench=bench,
        components=components,
        buses=buses,
        last_update_utc=bc.utc_now_iso(),
    )


__all__ = [
    "ComponentKind",
    "ComponentStatus",
    "TwinComponent",
    "TwinBus",
    "TwinState",
    "compose_twin_state",
]
