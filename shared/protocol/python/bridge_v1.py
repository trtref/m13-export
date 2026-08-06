# SPDX-License-Identifier: Apache-2.0
# shared/protocol/python/bridge_v1.py — JIHAD bridge wire codec, Python side.
#
# @req SR-BRIDGE-PROTO-001
# @req SR-BRIDGE-PROTO-002
# @req SR-BRIDGE-PROTO-003
# @req SR-BRIDGE-TELEM-001
# @req SR-BRIDGE-TELEM-002
# @req SR-BRIDGE-TELEM-003
# @req SR-BRIDGE-TELEM-004
#
# This module is the Python mirror of ``embedded/protocols/bridge_v1.hpp``.
# Bit-exact parity is enforced by ``py_glue/tests/test_bridge_v1_parity.py``.
#
# Design rules:
#   * Pure stdlib (``struct`` only). No flatbuffers / numpy in the codec
#     path so it can be imported by the bridge daemon, the bench probes,
#     and the test suite without pulling extra deps.
#   * Encode + decode are deterministic — same input → same bytes.
#   * Endian-locked little-endian (matches the C++ side).
#   * No fancy validation: encoders accept the SimpleNamespace-style
#     dataclasses below; decoders return them. Higher layers add policy.
#
# The on-the-wire layout is documented in ``shared/protocol/bridge_v1.fbs``;
# the field offsets in this module are pinned to the *_OFFSET constants
# below so any field reorder breaks both the C++ ``static_assert``s AND
# the Python parity tests.

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from enum import IntEnum
from typing import List, Optional

# ─────────────────────────────────────────────────────────────────────
# Wire constants — must match ``embedded/protocols/bridge_v1.hpp``.
# ─────────────────────────────────────────────────────────────────────

MAGIC: int = 0x4244484A          # 'JHDB' as little-endian uint32
SCHEMA_VERSION: int = 1
NAV_STATE_SCHEMA_VERSION: int = 3

HEADER_BYTES: int = 8
SERVO_COMMAND_BYTES: int = 72
SERVO_FEEDBACK_BYTES: int = 128
BRIDGE_STATUS_BYTES: int = 96
# J-R2.6.3 telemetry frames.
HEALTH_BEACON_BYTES: int = 40
STATUS_TEXT_BYTES: int = 96
SYS_STATUS_BYTES: int = 96
NAV_STATE_BYTES: int = 96
MAX_NAVIGATION_HEALTH_RAW: int = 3
MAX_NAVIGATION_FAILURE_RAW: int = 12
MAX_NOMINAL_FLIGHT_PHASE_RAW: int = 14
SAFE_MODE_FLIGHT_PHASE_RAW: int = 255
MAX_FLIGHT_PHASE_TRANSITION_REASON_RAW: int = 22
MAX_BURNOUT_EVIDENCE_RAW: int = 2
MAX_BINARY32: float = 3.4028234663852886e38

HAL_PLATFORM_MAX_LEN: int = 31
HAL_PLATFORM_BUF_BYTES: int = 32

# StatusTextFrame.text is 64 bytes UTF-8 NUL-padded.
STATUS_TEXT_MAX_LEN: int = 63
STATUS_TEXT_BUF_BYTES: int = 64

FIN_CHANNELS: int = 4

# Highest accepted frame_type byte. Mirror of
# `jihad::protocols::bridge::v1::kMaxFrameTypeRaw`.
MAX_FRAME_TYPE_RAW: int = 7

# Pinned field offsets (mirror of bridge_v1.fbs comments).
# ServoCommandFrame:
_CMD_OFF_SEQ: int           = 8
_CMD_OFF_SIM_TIME: int      = 16
_CMD_OFF_WALL_TIME: int     = 24
_CMD_OFF_MODE: int          = 32
_CMD_OFF_WATCHDOG: int      = 33
_CMD_OFF_RESERVED5: int     = 35
_CMD_OFF_FIN_RAD: int       = 40

# ServoFeedbackFrame:
_FB_OFF_SEQ: int            = 8
_FB_OFF_RECV_TIME: int      = 16
_FB_OFF_REACHABLE_MASK: int = 24
_FB_OFF_STATUS: int         = 28
_FB_OFF_RESERVED3: int      = 29
_FB_OFF_FIN_MEAS_RAD: int   = 32
_FB_OFF_CURRENT_A: int      = 64
_FB_OFF_TEMP_C: int         = 96

# BridgeStatusFrame:
_ST_OFF_DAEMON_UPTIME: int  = 8
_ST_OFF_CMDS_RECV: int      = 16
_ST_OFF_CMDS_DROP: int      = 24
_ST_OFF_FB_PUB: int         = 32
_ST_OFF_WATCHDOG_TRIPS: int = 40
_ST_OFF_RESERVED16: int     = 48
_ST_OFF_HAL_PLATFORM: int   = 64

# HealthBeaconFrame:
_HB_OFF_UPTIME_US: int      = 8
_HB_OFF_STATE: int          = 16
_HB_OFF_FLAGS: int          = 20
_HB_OFF_RESET_COUNT: int    = 24

# StatusTextFrame:
_STX_OFF_WALL_TIME: int     = 8
_STX_OFF_SEVERITY: int      = 16
_STX_OFF_SOURCE: int        = 20
_STX_OFF_TEXT: int          = 32

# SysStatusFrame:
_SS_OFF_WALL_TIME: int      = 8
_SS_OFF_BATTERY_MV: int     = 16
_SS_OFF_CURRENT_MA: int     = 20
_SS_OFF_BROWNOUT_COUNT: int = 24
_SS_OFF_WATCHDOG_TRIPS: int = 28
_SS_OFF_CPU_LOAD: int       = 32
_SS_OFF_FDIR_STATE: int     = 36
_SS_OFF_UPTIME_US: int      = 40
_SS_OFF_IMU_TEMP: int       = 48
_SS_OFF_BARO_PRESSURE: int  = 56
_SS_OFF_BARO_ALT: int       = 64

# NavStateFrame v3:
_NS_OFF_SAMPLE_TIME: int    = 8
_NS_OFF_POS_N: int          = 16
_NS_OFF_POS_E: int          = 20
_NS_OFF_POS_D: int          = 24
_NS_OFF_VEL_N: int          = 28
_NS_OFF_VEL_E: int          = 32
_NS_OFF_VEL_D: int          = 36
_NS_OFF_QW: int             = 40
_NS_OFF_QX: int             = 44
_NS_OFF_QY: int             = 48
_NS_OFF_QZ: int             = 52
_NS_OFF_NAV_HEALTH: int     = 56
_NS_OFF_FAILURE_REASON: int = 57
_NS_OFF_STATE_VALID: int    = 58
_NS_OFF_FLIGHT_PHASE: int   = 59
_NS_OFF_RESET_COUNT: int    = 60
_NS_OFF_NAV_FAILED_TICKS: int = 64
_NS_OFF_PHASE_START_TIME: int = 72
_NS_OFF_PHASE_EPOCH: int = 80
_NS_OFF_PHASE_TRANSITION_REASON: int = 84
_NS_OFF_BURNOUT_EVIDENCE: int = 85
_NS_OFF_BURNOUT_ACCEL_X: int = 88
_NS_OFF_BURNOUT_THRESHOLD: int = 92


class FrameType(IntEnum):
    INVALID = 0
    COMMAND = 1
    FEEDBACK = 2
    STATUS = 3
    HEALTH_BEACON = 4
    STATUS_TEXT = 5
    SYS_STATUS = 6
    NAV_STATE = 7


class ControlMode(IntEnum):
    AUTO = 0
    MANUAL = 1
    HYBRID = 2


class StatusSeverity(IntEnum):
    DEBUG = 0
    INFO = 1
    WARNING = 2
    ERROR = 3
    CRITICAL = 4


class StatusSource(IntEnum):
    UNKNOWN = 0
    BOOT = 1
    FDIR = 2
    GNC = 3
    POWER = 4
    SENSORS = 5
    MISSION = 6
    WATCHDOG = 7


class FlightState(IntEnum):
    BOOT = 0
    STANDBY = 1
    ARMED = 2
    ACTIVE = 3
    FDIR = 4
    RESERVED5 = 5
    POSTFLIGHT = 6


# HealthBeaconFrame.flags bit layout (mirror of
# `jihad::protocols::bridge::v1::beacon_flags`).
FLAG_ARMED: int                       = 1 << 0
FLAG_BROWNOUT_ACTIVE: int             = 1 << 1
FLAG_WATCHDOG_RECOVERED_ON_BOOT: int  = 1 << 2
FLAG_MISSION_LOADED: int              = 1 << 3
FLAG_BIT_PASSED: int                  = 1 << 4


def is_supported_version(v: int) -> bool:
    """Mirror of ``jihad::protocols::bridge::v1::is_supported_version``."""
    return v == SCHEMA_VERSION


def is_supported_frame_version(frame_type: FrameType, version: int) -> bool:
    """Return whether ``version`` is valid for this specific frame type."""
    expected = (
        NAV_STATE_SCHEMA_VERSION
        if frame_type == FrameType.NAV_STATE
        else SCHEMA_VERSION
    )
    return version == expected


# ─────────────────────────────────────────────────────────────────────
# Frame value types (mirror of the C++ structs).
# ─────────────────────────────────────────────────────────────────────


@dataclass
class ServoCommandFrame:
    schema_version: int = SCHEMA_VERSION
    mode: ControlMode = ControlMode.AUTO
    watchdog_ms: int = 100
    seq: int = 0
    sim_time_us: int = 0
    wall_time_us: int = 0
    fin_rad: List[float] = field(
        default_factory=lambda: [0.0] * FIN_CHANNELS
    )


@dataclass
class ServoFeedbackFrame:
    schema_version: int = SCHEMA_VERSION
    status: int = 0
    seq: int = 0
    recv_time_us: int = 0
    reachable: List[bool] = field(
        default_factory=lambda: [False] * FIN_CHANNELS
    )
    fin_meas_rad: List[float] = field(
        default_factory=lambda: [0.0] * FIN_CHANNELS
    )
    current_a: List[float] = field(
        default_factory=lambda: [0.0] * FIN_CHANNELS
    )
    temp_c: List[float] = field(
        default_factory=lambda: [0.0] * FIN_CHANNELS
    )


@dataclass
class BridgeStatusFrame:
    schema_version: int = SCHEMA_VERSION
    daemon_uptime_s: int = 0
    cmds_received: int = 0
    cmds_dropped: int = 0
    fb_published: int = 0
    watchdog_trips: int = 0
    hal_platform: str = ""


@dataclass
class HealthBeaconFrame:
    """J-R2.6.3 — 1 Hz heartbeat. 40 bytes wire."""
    schema_version: int = SCHEMA_VERSION
    uptime_us: int = 0
    state: FlightState = FlightState.BOOT
    flags: int = 0
    reset_count: int = 0


@dataclass
class StatusTextFrame:
    """J-R2.6.3 — event-driven UTF-8 status. 96 bytes wire."""
    schema_version: int = SCHEMA_VERSION
    wall_time_us: int = 0
    severity: StatusSeverity = StatusSeverity.INFO
    source: StatusSource = StatusSource.UNKNOWN
    text: str = ""


@dataclass
class SysStatusFrame:
    """J-R2.6.3 — 5 Hz subsystem health. 96 bytes wire."""
    schema_version: int = SCHEMA_VERSION
    wall_time_us: int = 0
    battery_mv: int = 0
    current_ma: int = 0
    brownout_count: int = 0
    watchdog_trips: int = 0
    cpu_load_pct_x10: int = 0
    fdir_state: int = 0  # FDIR subsystem state (FlightState code)
    uptime_us: int = 0
    imu_temp_c: float = 0.0
    baro_pressure_pa: float = 0.0
    baro_altitude_m: float = 0.0


@dataclass
class NavStateFrame:
    """50 Hz navigation, estimator health, and phase evidence. v3 wire."""
    schema_version: int = NAV_STATE_SCHEMA_VERSION
    sample_time_us: int = 0
    pos_n_m: float = 0.0
    pos_e_m: float = 0.0
    pos_d_m: float = 0.0
    vel_n_mps: float = 0.0
    vel_e_mps: float = 0.0
    vel_d_mps: float = 0.0
    q_w: float = 1.0
    q_x: float = 0.0
    q_y: float = 0.0
    q_z: float = 0.0
    nav_health: int = 0
    failure_reason: int = 0
    state_valid: bool = False
    flight_phase: int = 0
    reset_count: int = 0
    nav_failed_ticks: int = 0
    phase_start_time_us: int = 0
    phase_epoch: int = 0
    phase_transition_reason: int = 0
    burnout_evidence: int = 0
    burnout_accel_body_x_m_s2: float = 0.0
    burnout_threshold_m_s2: float = 0.0


@dataclass
class FrameProbe:
    frame_type: FrameType
    schema_version: int


# ─────────────────────────────────────────────────────────────────────
# Header probe — mirror of ``probe_frame``.
# ─────────────────────────────────────────────────────────────────────


def probe_frame(data: bytes) -> Optional[FrameProbe]:
    """Read the 8-byte header and return ``(frame_type, schema_version)``.

    Returns ``None`` if magic mismatch, short buffer, or invalid frame_type.
    Schema-version checks are deliberately NOT done here — the caller can
    inspect ``probe.schema_version`` and decide negotiation policy.
    """
    if data is None or len(data) < HEADER_BYTES:
        return None
    magic = struct.unpack_from("<I", data, 0)[0]
    if magic != MAGIC:
        return None
    raw_type = data[4]
    if raw_type == 0 or raw_type > MAX_FRAME_TYPE_RAW:
        return None
    # data[5] is reserved → tolerate any value
    schema_version = struct.unpack_from("<H", data, 6)[0]
    return FrameProbe(frame_type=FrameType(raw_type),
                       schema_version=schema_version)


def _write_header(buf: bytearray, frame_type: FrameType,
                   schema_version: int) -> None:
    struct.pack_into("<I", buf, 0, MAGIC)
    buf[4] = int(frame_type)
    buf[5] = 0  # reserved
    struct.pack_into("<H", buf, 6, schema_version)


# ─────────────────────────────────────────────────────────────────────
# ServoCommandFrame  (72 bytes total)
# ─────────────────────────────────────────────────────────────────────


def encode_servo_command(frame: ServoCommandFrame) -> bytes:
    """Encode a ServoCommandFrame to its 72-byte wire representation."""
    if not is_supported_version(frame.schema_version):
        raise ValueError(
            f"unsupported schema_version {frame.schema_version}"
        )
    if len(frame.fin_rad) != FIN_CHANNELS:
        raise ValueError(
            f"fin_rad must have exactly {FIN_CHANNELS} entries"
        )

    buf = bytearray(SERVO_COMMAND_BYTES)
    _write_header(buf, FrameType.COMMAND, frame.schema_version)

    struct.pack_into("<Q", buf, _CMD_OFF_SEQ,        frame.seq)
    struct.pack_into("<Q", buf, _CMD_OFF_SIM_TIME,   frame.sim_time_us)
    struct.pack_into("<Q", buf, _CMD_OFF_WALL_TIME,  frame.wall_time_us)
    buf[_CMD_OFF_MODE] = int(frame.mode)
    struct.pack_into("<H", buf, _CMD_OFF_WATCHDOG,   frame.watchdog_ms)
    # _CMD_OFF_RESERVED5 .. +5 already zero (bytearray default).
    for i in range(FIN_CHANNELS):
        struct.pack_into("<d", buf, _CMD_OFF_FIN_RAD + 8 * i,
                         float(frame.fin_rad[i]))

    return bytes(buf)


def decode_servo_command(data: bytes) -> Optional[ServoCommandFrame]:
    """Decode a 72-byte wire buffer.  Returns None on bad header / mode."""
    if data is None or len(data) < SERVO_COMMAND_BYTES:
        return None
    probe = probe_frame(data)
    if probe is None or probe.frame_type != FrameType.COMMAND:
        return None
    if not is_supported_version(probe.schema_version):
        return None

    raw_mode = data[_CMD_OFF_MODE]
    if raw_mode > 2:
        return None

    return ServoCommandFrame(
        schema_version=probe.schema_version,
        mode=ControlMode(raw_mode),
        watchdog_ms=struct.unpack_from("<H", data, _CMD_OFF_WATCHDOG)[0],
        seq=struct.unpack_from("<Q",         data, _CMD_OFF_SEQ)[0],
        sim_time_us=struct.unpack_from("<Q", data, _CMD_OFF_SIM_TIME)[0],
        wall_time_us=struct.unpack_from("<Q", data, _CMD_OFF_WALL_TIME)[0],
        fin_rad=[
            struct.unpack_from("<d", data, _CMD_OFF_FIN_RAD + 8 * i)[0]
            for i in range(FIN_CHANNELS)
        ],
    )


# ─────────────────────────────────────────────────────────────────────
# ServoFeedbackFrame  (128 bytes total)
# ─────────────────────────────────────────────────────────────────────


def encode_servo_feedback(frame: ServoFeedbackFrame) -> bytes:
    if not is_supported_version(frame.schema_version):
        raise ValueError(
            f"unsupported schema_version {frame.schema_version}"
        )
    for name in ("reachable", "fin_meas_rad", "current_a", "temp_c"):
        v = getattr(frame, name)
        if len(v) != FIN_CHANNELS:
            raise ValueError(
                f"{name} must have exactly {FIN_CHANNELS} entries"
            )

    buf = bytearray(SERVO_FEEDBACK_BYTES)
    _write_header(buf, FrameType.FEEDBACK, frame.schema_version)

    struct.pack_into("<Q", buf, _FB_OFF_SEQ,       frame.seq)
    struct.pack_into("<Q", buf, _FB_OFF_RECV_TIME, frame.recv_time_us)

    mask = 0
    for i in range(FIN_CHANNELS):
        if frame.reachable[i]:
            mask |= (1 << i)
    struct.pack_into("<I", buf, _FB_OFF_REACHABLE_MASK, mask)
    buf[_FB_OFF_STATUS] = frame.status & 0xFF
    # _FB_OFF_RESERVED3 .. +3 already zero.

    for i in range(FIN_CHANNELS):
        struct.pack_into("<d", buf, _FB_OFF_FIN_MEAS_RAD + 8 * i,
                         float(frame.fin_meas_rad[i]))
        struct.pack_into("<d", buf, _FB_OFF_CURRENT_A    + 8 * i,
                         float(frame.current_a[i]))
        struct.pack_into("<d", buf, _FB_OFF_TEMP_C       + 8 * i,
                         float(frame.temp_c[i]))

    return bytes(buf)


def decode_servo_feedback(data: bytes) -> Optional[ServoFeedbackFrame]:
    if data is None or len(data) < SERVO_FEEDBACK_BYTES:
        return None
    probe = probe_frame(data)
    if probe is None or probe.frame_type != FrameType.FEEDBACK:
        return None
    if not is_supported_version(probe.schema_version):
        return None

    mask = struct.unpack_from("<I", data, _FB_OFF_REACHABLE_MASK)[0]
    return ServoFeedbackFrame(
        schema_version=probe.schema_version,
        status=data[_FB_OFF_STATUS],
        seq=struct.unpack_from("<Q",          data, _FB_OFF_SEQ)[0],
        recv_time_us=struct.unpack_from("<Q", data, _FB_OFF_RECV_TIME)[0],
        reachable=[bool((mask >> i) & 0x1) for i in range(FIN_CHANNELS)],
        fin_meas_rad=[
            struct.unpack_from("<d", data, _FB_OFF_FIN_MEAS_RAD + 8 * i)[0]
            for i in range(FIN_CHANNELS)
        ],
        current_a=[
            struct.unpack_from("<d", data, _FB_OFF_CURRENT_A + 8 * i)[0]
            for i in range(FIN_CHANNELS)
        ],
        temp_c=[
            struct.unpack_from("<d", data, _FB_OFF_TEMP_C + 8 * i)[0]
            for i in range(FIN_CHANNELS)
        ],
    )


# ─────────────────────────────────────────────────────────────────────
# BridgeStatusFrame  (96 bytes total)
# ─────────────────────────────────────────────────────────────────────


def encode_bridge_status(frame: BridgeStatusFrame) -> bytes:
    if not is_supported_version(frame.schema_version):
        raise ValueError(
            f"unsupported schema_version {frame.schema_version}"
        )
    encoded_name = frame.hal_platform.encode("utf-8")
    if len(encoded_name) > HAL_PLATFORM_MAX_LEN:
        raise ValueError(
            f"hal_platform encodes to {len(encoded_name)} bytes, "
            f"max {HAL_PLATFORM_MAX_LEN}"
        )

    buf = bytearray(BRIDGE_STATUS_BYTES)
    _write_header(buf, FrameType.STATUS, frame.schema_version)

    struct.pack_into("<Q", buf, _ST_OFF_DAEMON_UPTIME,  frame.daemon_uptime_s)
    struct.pack_into("<Q", buf, _ST_OFF_CMDS_RECV,      frame.cmds_received)
    struct.pack_into("<Q", buf, _ST_OFF_CMDS_DROP,      frame.cmds_dropped)
    struct.pack_into("<Q", buf, _ST_OFF_FB_PUB,         frame.fb_published)
    struct.pack_into("<Q", buf, _ST_OFF_WATCHDOG_TRIPS, frame.watchdog_trips)
    # _ST_OFF_RESERVED16 .. +16 already zero.
    # hal_platform: write the bytes then leave the rest as 0x00.
    buf[_ST_OFF_HAL_PLATFORM:_ST_OFF_HAL_PLATFORM + len(encoded_name)] = (
        encoded_name
    )

    return bytes(buf)


def decode_bridge_status(data: bytes) -> Optional[BridgeStatusFrame]:
    if data is None or len(data) < BRIDGE_STATUS_BYTES:
        return None
    probe = probe_frame(data)
    if probe is None or probe.frame_type != FrameType.STATUS:
        return None
    if not is_supported_version(probe.schema_version):
        return None

    name_slice = data[
        _ST_OFF_HAL_PLATFORM:_ST_OFF_HAL_PLATFORM + HAL_PLATFORM_BUF_BYTES
    ]
    nul = name_slice.find(b"\x00")
    if nul == -1:
        nul = HAL_PLATFORM_BUF_BYTES
    hal_platform = name_slice[:nul].decode("utf-8", errors="strict")

    return BridgeStatusFrame(
        schema_version=probe.schema_version,
        daemon_uptime_s=struct.unpack_from(
            "<Q", data, _ST_OFF_DAEMON_UPTIME
        )[0],
        cmds_received=struct.unpack_from("<Q", data, _ST_OFF_CMDS_RECV)[0],
        cmds_dropped=struct.unpack_from("<Q",  data, _ST_OFF_CMDS_DROP)[0],
        fb_published=struct.unpack_from("<Q",  data, _ST_OFF_FB_PUB)[0],
        watchdog_trips=struct.unpack_from(
            "<Q", data, _ST_OFF_WATCHDOG_TRIPS
        )[0],
        hal_platform=hal_platform,
    )


# ─────────────────────────────────────────────────────────────────────
# HealthBeaconFrame  (40 bytes total)
# ─────────────────────────────────────────────────────────────────────


def encode_health_beacon(frame: HealthBeaconFrame) -> bytes:
    """Encode a HealthBeaconFrame to its 40-byte wire representation."""
    if not is_supported_version(frame.schema_version):
        raise ValueError(
            f"unsupported schema_version {frame.schema_version}"
        )
    if int(frame.state) > 6:
        raise ValueError(f"invalid FlightState {int(frame.state)}")
    if not (0 <= int(frame.flags) <= 0xFFFFFFFF):
        raise ValueError(f"flags out of u32 range: {frame.flags}")
    if not (0 <= int(frame.reset_count) <= 0xFFFFFFFF):
        raise ValueError(f"reset_count out of u32 range: {frame.reset_count}")

    buf = bytearray(HEALTH_BEACON_BYTES)
    _write_header(buf, FrameType.HEALTH_BEACON, frame.schema_version)

    struct.pack_into("<Q", buf, _HB_OFF_UPTIME_US,   frame.uptime_us)
    buf[_HB_OFF_STATE] = int(frame.state)
    # 3 bytes of state pad already 0.
    struct.pack_into("<I", buf, _HB_OFF_FLAGS,       int(frame.flags))
    struct.pack_into("<I", buf, _HB_OFF_RESET_COUNT, int(frame.reset_count))
    # remainder of buf already 0.

    return bytes(buf)


def decode_health_beacon(data: bytes) -> Optional[HealthBeaconFrame]:
    """Decode a 40-byte wire buffer.  Returns None on bad header / state."""
    if data is None or len(data) < HEALTH_BEACON_BYTES:
        return None
    probe = probe_frame(data)
    if probe is None or probe.frame_type != FrameType.HEALTH_BEACON:
        return None
    if not is_supported_version(probe.schema_version):
        return None

    raw_state = data[_HB_OFF_STATE]
    if raw_state > 6:
        return None

    return HealthBeaconFrame(
        schema_version=probe.schema_version,
        uptime_us=struct.unpack_from("<Q", data, _HB_OFF_UPTIME_US)[0],
        state=FlightState(raw_state),
        flags=struct.unpack_from("<I", data, _HB_OFF_FLAGS)[0],
        reset_count=struct.unpack_from("<I", data, _HB_OFF_RESET_COUNT)[0],
    )


# ─────────────────────────────────────────────────────────────────────
# StatusTextFrame  (96 bytes total)
# ─────────────────────────────────────────────────────────────────────


def encode_status_text(frame: StatusTextFrame) -> bytes:
    """Encode a StatusTextFrame to its 96-byte wire representation."""
    if not is_supported_version(frame.schema_version):
        raise ValueError(
            f"unsupported schema_version {frame.schema_version}"
        )
    if int(frame.severity) > 4:
        raise ValueError(f"invalid severity {int(frame.severity)}")
    if int(frame.source) > 7:
        raise ValueError(f"invalid source {int(frame.source)}")
    encoded_text = frame.text.encode("utf-8")
    if len(encoded_text) > STATUS_TEXT_MAX_LEN:
        raise ValueError(
            f"text encodes to {len(encoded_text)} bytes, "
            f"max {STATUS_TEXT_MAX_LEN}"
        )

    buf = bytearray(STATUS_TEXT_BYTES)
    _write_header(buf, FrameType.STATUS_TEXT, frame.schema_version)

    struct.pack_into("<Q", buf, _STX_OFF_WALL_TIME, frame.wall_time_us)
    buf[_STX_OFF_SEVERITY] = int(frame.severity)
    buf[_STX_OFF_SOURCE]   = int(frame.source)
    # text: write the bytes then leave the rest as 0x00.
    buf[_STX_OFF_TEXT:_STX_OFF_TEXT + len(encoded_text)] = encoded_text

    return bytes(buf)


def decode_status_text(data: bytes) -> Optional[StatusTextFrame]:
    """Decode a 96-byte wire buffer.  Returns None on bad header."""
    if data is None or len(data) < STATUS_TEXT_BYTES:
        return None
    probe = probe_frame(data)
    if probe is None or probe.frame_type != FrameType.STATUS_TEXT:
        return None
    if not is_supported_version(probe.schema_version):
        return None

    raw_sev = data[_STX_OFF_SEVERITY]
    if raw_sev > 4:
        return None
    raw_src = data[_STX_OFF_SOURCE]
    if raw_src > 7:
        return None

    text_slice = data[_STX_OFF_TEXT:_STX_OFF_TEXT + STATUS_TEXT_BUF_BYTES]
    nul = text_slice.find(b"\x00")
    if nul == -1:
        nul = STATUS_TEXT_BUF_BYTES
    text = text_slice[:nul].decode("utf-8", errors="strict")

    return StatusTextFrame(
        schema_version=probe.schema_version,
        wall_time_us=struct.unpack_from("<Q", data, _STX_OFF_WALL_TIME)[0],
        severity=StatusSeverity(raw_sev),
        source=StatusSource(raw_src),
        text=text,
    )


# ─────────────────────────────────────────────────────────────────────
# SysStatusFrame  (96 bytes total)
# ─────────────────────────────────────────────────────────────────────


def encode_sys_status(frame: SysStatusFrame) -> bytes:
    """Encode a SysStatusFrame to its 96-byte wire representation."""
    if not is_supported_version(frame.schema_version):
        raise ValueError(
            f"unsupported schema_version {frame.schema_version}"
        )

    buf = bytearray(SYS_STATUS_BYTES)
    _write_header(buf, FrameType.SYS_STATUS, frame.schema_version)

    struct.pack_into("<Q", buf, _SS_OFF_WALL_TIME,      frame.wall_time_us)
    struct.pack_into("<I", buf, _SS_OFF_BATTERY_MV,     int(frame.battery_mv))
    struct.pack_into("<i", buf, _SS_OFF_CURRENT_MA,     int(frame.current_ma))
    struct.pack_into("<I", buf, _SS_OFF_BROWNOUT_COUNT, int(frame.brownout_count))
    struct.pack_into("<I", buf, _SS_OFF_WATCHDOG_TRIPS, int(frame.watchdog_trips))
    struct.pack_into("<I", buf, _SS_OFF_CPU_LOAD,       int(frame.cpu_load_pct_x10))
    struct.pack_into("<I", buf, _SS_OFF_FDIR_STATE,     int(frame.fdir_state))
    struct.pack_into("<Q", buf, _SS_OFF_UPTIME_US,      frame.uptime_us)
    struct.pack_into("<d", buf, _SS_OFF_IMU_TEMP,       float(frame.imu_temp_c))
    struct.pack_into("<d", buf, _SS_OFF_BARO_PRESSURE,  float(frame.baro_pressure_pa))
    struct.pack_into("<d", buf, _SS_OFF_BARO_ALT,       float(frame.baro_altitude_m))
    # remainder reserved (zero by default).

    return bytes(buf)


def decode_sys_status(data: bytes) -> Optional[SysStatusFrame]:
    """Decode a 96-byte wire buffer.  Returns None on bad header."""
    if data is None or len(data) < SYS_STATUS_BYTES:
        return None
    probe = probe_frame(data)
    if probe is None or probe.frame_type != FrameType.SYS_STATUS:
        return None
    if not is_supported_version(probe.schema_version):
        return None

    return SysStatusFrame(
        schema_version=probe.schema_version,
        wall_time_us=struct.unpack_from("<Q", data, _SS_OFF_WALL_TIME)[0],
        battery_mv=struct.unpack_from("<I", data, _SS_OFF_BATTERY_MV)[0],
        current_ma=struct.unpack_from("<i", data, _SS_OFF_CURRENT_MA)[0],
        brownout_count=struct.unpack_from("<I", data, _SS_OFF_BROWNOUT_COUNT)[0],
        watchdog_trips=struct.unpack_from("<I", data, _SS_OFF_WATCHDOG_TRIPS)[0],
        cpu_load_pct_x10=struct.unpack_from("<I", data, _SS_OFF_CPU_LOAD)[0],
        fdir_state=struct.unpack_from("<I", data, _SS_OFF_FDIR_STATE)[0],
        uptime_us=struct.unpack_from("<Q", data, _SS_OFF_UPTIME_US)[0],
        imu_temp_c=struct.unpack_from("<d", data, _SS_OFF_IMU_TEMP)[0],
        baro_pressure_pa=struct.unpack_from("<d", data, _SS_OFF_BARO_PRESSURE)[0],
        baro_altitude_m=struct.unpack_from("<d", data, _SS_OFF_BARO_ALT)[0],
    )


# ─────────────────────────────────────────────────────────────────────
# NavStateFrame  (96 bytes total)
# ─────────────────────────────────────────────────────────────────────


def _valid_nav_state_codes(
    nav_health: int,
    failure_reason: int,
    flight_phase: int,
    phase_transition_reason: int,
    burnout_evidence: int,
) -> bool:
    return (
        0 <= nav_health <= MAX_NAVIGATION_HEALTH_RAW
        and 0 <= failure_reason <= MAX_NAVIGATION_FAILURE_RAW
        and (
            0 <= flight_phase <= MAX_NOMINAL_FLIGHT_PHASE_RAW
            or flight_phase == SAFE_MODE_FLIGHT_PHASE_RAW
        )
        and 0 <= phase_transition_reason <= MAX_FLIGHT_PHASE_TRANSITION_REASON_RAW
        and 0 <= burnout_evidence <= MAX_BURNOUT_EVIDENCE_RAW
    )


def _valid_nav_state_floats(frame: NavStateFrame) -> bool:
    values = (
        frame.pos_n_m,
        frame.pos_e_m,
        frame.pos_d_m,
        frame.vel_n_mps,
        frame.vel_e_mps,
        frame.vel_d_mps,
        frame.q_w,
        frame.q_x,
        frame.q_y,
        frame.q_z,
        frame.burnout_accel_body_x_m_s2,
        frame.burnout_threshold_m_s2,
    )
    return all(math.isfinite(value) and abs(value) <= MAX_BINARY32 for value in values)


def encode_nav_state(frame: NavStateFrame) -> bytes:
    """Encode a NavStateFrame to its 96-byte wire representation."""
    if frame.schema_version != NAV_STATE_SCHEMA_VERSION:
        raise ValueError(
            f"unsupported schema_version {frame.schema_version}"
        )
    if not _valid_nav_state_codes(
        int(frame.nav_health),
        int(frame.failure_reason),
        int(frame.flight_phase),
        int(frame.phase_transition_reason),
        int(frame.burnout_evidence),
    ):
        raise ValueError("NavState contains an out-of-range enum code")
    if frame.phase_start_time_us > frame.sample_time_us:
        raise ValueError("phase_start_time_us must not exceed sample_time_us")
    if not _valid_nav_state_floats(frame):
        raise ValueError("NavState contains a non-finite or out-of-binary32-range value")

    buf = bytearray(NAV_STATE_BYTES)
    _write_header(buf, FrameType.NAV_STATE, frame.schema_version)

    struct.pack_into("<Q", buf, _NS_OFF_SAMPLE_TIME, frame.sample_time_us)
    struct.pack_into("<f", buf, _NS_OFF_POS_N,     float(frame.pos_n_m))
    struct.pack_into("<f", buf, _NS_OFF_POS_E,     float(frame.pos_e_m))
    struct.pack_into("<f", buf, _NS_OFF_POS_D,     float(frame.pos_d_m))
    struct.pack_into("<f", buf, _NS_OFF_VEL_N,     float(frame.vel_n_mps))
    struct.pack_into("<f", buf, _NS_OFF_VEL_E,     float(frame.vel_e_mps))
    struct.pack_into("<f", buf, _NS_OFF_VEL_D,     float(frame.vel_d_mps))
    struct.pack_into("<f", buf, _NS_OFF_QW,        float(frame.q_w))
    struct.pack_into("<f", buf, _NS_OFF_QX,        float(frame.q_x))
    struct.pack_into("<f", buf, _NS_OFF_QY,        float(frame.q_y))
    struct.pack_into("<f", buf, _NS_OFF_QZ,        float(frame.q_z))
    struct.pack_into("<B", buf, _NS_OFF_NAV_HEALTH, int(frame.nav_health))
    struct.pack_into("<B", buf, _NS_OFF_FAILURE_REASON, int(frame.failure_reason))
    struct.pack_into("<B", buf, _NS_OFF_STATE_VALID, int(bool(frame.state_valid)))
    struct.pack_into("<B", buf, _NS_OFF_FLIGHT_PHASE, int(frame.flight_phase))
    struct.pack_into("<I", buf, _NS_OFF_RESET_COUNT, int(frame.reset_count))
    struct.pack_into("<Q", buf, _NS_OFF_NAV_FAILED_TICKS, int(frame.nav_failed_ticks))
    struct.pack_into("<Q", buf, _NS_OFF_PHASE_START_TIME, int(frame.phase_start_time_us))
    struct.pack_into("<I", buf, _NS_OFF_PHASE_EPOCH, int(frame.phase_epoch))
    struct.pack_into(
        "<B", buf, _NS_OFF_PHASE_TRANSITION_REASON,
        int(frame.phase_transition_reason),
    )
    struct.pack_into("<B", buf, _NS_OFF_BURNOUT_EVIDENCE, int(frame.burnout_evidence))
    struct.pack_into("<f", buf, _NS_OFF_BURNOUT_ACCEL_X,
                     float(frame.burnout_accel_body_x_m_s2))
    struct.pack_into("<f", buf, _NS_OFF_BURNOUT_THRESHOLD,
                     float(frame.burnout_threshold_m_s2))

    return bytes(buf)


def decode_nav_state(data: bytes) -> Optional[NavStateFrame]:
    """Decode a 96-byte wire buffer.  Returns None on bad header."""
    if data is None or len(data) < NAV_STATE_BYTES:
        return None
    probe = probe_frame(data)
    if probe is None or probe.frame_type != FrameType.NAV_STATE:
        return None
    if probe.schema_version != NAV_STATE_SCHEMA_VERSION:
        return None

    state_valid_raw = struct.unpack_from("<B", data, _NS_OFF_STATE_VALID)[0]
    if state_valid_raw > 1:
        return None
    nav_health = struct.unpack_from("<B", data, _NS_OFF_NAV_HEALTH)[0]
    failure_reason = struct.unpack_from("<B", data, _NS_OFF_FAILURE_REASON)[0]
    flight_phase = struct.unpack_from("<B", data, _NS_OFF_FLIGHT_PHASE)[0]
    phase_transition_reason = struct.unpack_from(
        "<B", data, _NS_OFF_PHASE_TRANSITION_REASON
    )[0]
    burnout_evidence = struct.unpack_from(
        "<B", data, _NS_OFF_BURNOUT_EVIDENCE
    )[0]
    if not _valid_nav_state_codes(
        nav_health,
        failure_reason,
        flight_phase,
        phase_transition_reason,
        burnout_evidence,
    ):
        return None
    phase_start_time_us = struct.unpack_from(
        "<Q", data, _NS_OFF_PHASE_START_TIME
    )[0]
    sample_time_us = struct.unpack_from("<Q", data, _NS_OFF_SAMPLE_TIME)[0]
    if phase_start_time_us > sample_time_us:
        return None

    frame = NavStateFrame(
        schema_version=probe.schema_version,
        sample_time_us=sample_time_us,
        pos_n_m=struct.unpack_from("<f", data, _NS_OFF_POS_N)[0],
        pos_e_m=struct.unpack_from("<f", data, _NS_OFF_POS_E)[0],
        pos_d_m=struct.unpack_from("<f", data, _NS_OFF_POS_D)[0],
        vel_n_mps=struct.unpack_from("<f", data, _NS_OFF_VEL_N)[0],
        vel_e_mps=struct.unpack_from("<f", data, _NS_OFF_VEL_E)[0],
        vel_d_mps=struct.unpack_from("<f", data, _NS_OFF_VEL_D)[0],
        q_w=struct.unpack_from("<f", data, _NS_OFF_QW)[0],
        q_x=struct.unpack_from("<f", data, _NS_OFF_QX)[0],
        q_y=struct.unpack_from("<f", data, _NS_OFF_QY)[0],
        q_z=struct.unpack_from("<f", data, _NS_OFF_QZ)[0],
        nav_health=nav_health,
        failure_reason=failure_reason,
        state_valid=state_valid_raw == 1,
        flight_phase=flight_phase,
        reset_count=struct.unpack_from("<I", data, _NS_OFF_RESET_COUNT)[0],
        nav_failed_ticks=struct.unpack_from("<Q", data, _NS_OFF_NAV_FAILED_TICKS)[0],
        phase_start_time_us=phase_start_time_us,
        phase_epoch=struct.unpack_from("<I", data, _NS_OFF_PHASE_EPOCH)[0],
        phase_transition_reason=phase_transition_reason,
        burnout_evidence=burnout_evidence,
        burnout_accel_body_x_m_s2=struct.unpack_from(
            "<f", data, _NS_OFF_BURNOUT_ACCEL_X
        )[0],
        burnout_threshold_m_s2=struct.unpack_from(
            "<f", data, _NS_OFF_BURNOUT_THRESHOLD
        )[0],
    )
    return frame if _valid_nav_state_floats(frame) else None


FRAME_BYTES_BY_TYPE = {
    FrameType.COMMAND: SERVO_COMMAND_BYTES,
    FrameType.FEEDBACK: SERVO_FEEDBACK_BYTES,
    FrameType.STATUS: BRIDGE_STATUS_BYTES,
    FrameType.HEALTH_BEACON: HEALTH_BEACON_BYTES,
    FrameType.STATUS_TEXT: STATUS_TEXT_BYTES,
    FrameType.SYS_STATUS: SYS_STATUS_BYTES,
    FrameType.NAV_STATE: NAV_STATE_BYTES,
}


class BridgeStreamDecoder:
    """Bounded magic-resynchronising decoder for transparent UART streams."""

    def __init__(self, max_buffer_bytes: int = 4096) -> None:
        if max_buffer_bytes < max(FRAME_BYTES_BY_TYPE.values()):
            raise ValueError("max_buffer_bytes is smaller than one bridge frame")
        self._buffer = bytearray()
        self._max_buffer_bytes = max_buffer_bytes
        self._magic = struct.pack("<I", MAGIC)
        self.discarded_bytes = 0

    def feed(self, chunk: bytes) -> List[bytes]:
        if chunk:
            self._buffer.extend(chunk)
        frames: List[bytes] = []
        while len(self._buffer) >= HEADER_BYTES:
            magic_index = self._buffer.find(self._magic)
            if magic_index < 0:
                keep = min(len(self._magic) - 1, len(self._buffer))
                self.discarded_bytes += len(self._buffer) - keep
                del self._buffer[:-keep]
                break
            if magic_index > 0:
                self.discarded_bytes += magic_index
                del self._buffer[:magic_index]
            if len(self._buffer) < HEADER_BYTES:
                break
            try:
                frame_type = FrameType(self._buffer[4])
            except ValueError:
                self.discarded_bytes += 1
                del self._buffer[0]
                continue
            frame_bytes = FRAME_BYTES_BY_TYPE.get(frame_type)
            if frame_bytes is None:
                self.discarded_bytes += 1
                del self._buffer[0]
                continue
            version = struct.unpack_from("<H", self._buffer, 6)[0]
            if not is_supported_frame_version(frame_type, version):
                self.discarded_bytes += 1
                del self._buffer[0]
                continue
            if len(self._buffer) < frame_bytes:
                break
            frames.append(bytes(self._buffer[:frame_bytes]))
            del self._buffer[:frame_bytes]

        if len(self._buffer) > self._max_buffer_bytes:
            drop = len(self._buffer) - self._max_buffer_bytes
            self.discarded_bytes += drop
            del self._buffer[:drop]
        return frames


# ─────────────────────────────────────────────────────────────────────
# Public surface
# ─────────────────────────────────────────────────────────────────────

__all__ = [
    "MAGIC",
    "SCHEMA_VERSION",
    "NAV_STATE_SCHEMA_VERSION",
    "HEADER_BYTES",
    "SERVO_COMMAND_BYTES",
    "SERVO_FEEDBACK_BYTES",
    "BRIDGE_STATUS_BYTES",
    "HEALTH_BEACON_BYTES",
    "STATUS_TEXT_BYTES",
    "SYS_STATUS_BYTES",
    "NAV_STATE_BYTES",
    "MAX_NAVIGATION_HEALTH_RAW",
    "MAX_NAVIGATION_FAILURE_RAW",
    "MAX_NOMINAL_FLIGHT_PHASE_RAW",
    "SAFE_MODE_FLIGHT_PHASE_RAW",
    "MAX_FLIGHT_PHASE_TRANSITION_REASON_RAW",
    "MAX_BURNOUT_EVIDENCE_RAW",
    "FRAME_BYTES_BY_TYPE",
    "HAL_PLATFORM_MAX_LEN",
    "HAL_PLATFORM_BUF_BYTES",
    "STATUS_TEXT_MAX_LEN",
    "STATUS_TEXT_BUF_BYTES",
    "FIN_CHANNELS",
    "MAX_FRAME_TYPE_RAW",
    "FLAG_ARMED",
    "FLAG_BROWNOUT_ACTIVE",
    "FLAG_WATCHDOG_RECOVERED_ON_BOOT",
    "FLAG_MISSION_LOADED",
    "FLAG_BIT_PASSED",
    "FrameType",
    "ControlMode",
    "StatusSeverity",
    "StatusSource",
    "FlightState",
    "FrameProbe",
    "ServoCommandFrame",
    "ServoFeedbackFrame",
    "BridgeStatusFrame",
    "HealthBeaconFrame",
    "StatusTextFrame",
    "SysStatusFrame",
    "NavStateFrame",
    "BridgeStreamDecoder",
    "is_supported_version",
    "is_supported_frame_version",
    "probe_frame",
    "encode_servo_command",
    "decode_servo_command",
    "encode_servo_feedback",
    "decode_servo_feedback",
    "encode_bridge_status",
    "decode_bridge_status",
    "encode_health_beacon",
    "decode_health_beacon",
    "encode_status_text",
    "decode_status_text",
    "encode_sys_status",
    "decode_sys_status",
    "encode_nav_state",
    "decode_nav_state",
]
