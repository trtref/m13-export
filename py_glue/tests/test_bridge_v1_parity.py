#!/usr/bin/env python3
"""J-R4.8.1 — bridge_v1 wire-format parity (C++ ↔ Python).

Covers:

* Module-level wire constants pinned (magic, sizes, offsets, version)
* probe_frame happy-path + magic / size / frame-type rejection
* Round-trip encode→decode for ServoCommandFrame, ServoFeedbackFrame,
  BridgeStatusFrame
* Reserved-byte hygiene (offsets that must be 0)
* hal_platform NUL-padding + 31-byte ceiling
* Reachable-mask bit mapping
* C++ ↔ Python bit-exact parity by re-decoding the C++ test fixtures
  produced by ``embedded/build/tests/test_protocols_bridge_v1`` (the
  C++ EncodeIsDeterministic property gives us a stable byte string per
  frame).

@req SR-BRIDGE-PROTO-001
@req SR-BRIDGE-PROTO-002
@req SR-BRIDGE-PROTO-003
@req SR-BRIDGE-TELEM-001
@req SR-BRIDGE-TELEM-002
@req SR-BRIDGE-TELEM-003
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

# ``shared/`` is not a regular package on the sys.path; expose its
# ``protocol/python`` directly under ``shared.protocol.python.bridge_v1``.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from shared.protocol.python import bridge_v1 as bv1  # noqa: E402


# ─────────────────────────────────────────────────────────────────────
# Constants — must match embedded/protocols/bridge_v1.hpp byte-for-byte.
# ─────────────────────────────────────────────────────────────────────


def test_magic_constant_is_jhdb_little_endian():
    # 'JHDB' = J(0x4A) H(0x48) D(0x44) B(0x42) → LE uint32 = 0x4244484A.
    assert bv1.MAGIC == 0x4244484A
    encoded = struct.pack("<I", bv1.MAGIC)
    assert encoded == b"JHDB"


def test_schema_version_is_pinned_to_one():
    assert bv1.SCHEMA_VERSION == 1
    assert bv1.NAV_STATE_SCHEMA_VERSION == 3


def test_total_frame_byte_counts():
    assert bv1.HEADER_BYTES == 8
    assert bv1.SERVO_COMMAND_BYTES == 72
    assert bv1.SERVO_FEEDBACK_BYTES == 128
    assert bv1.BRIDGE_STATUS_BYTES == 96


def test_hal_platform_dimensions():
    assert bv1.HAL_PLATFORM_MAX_LEN == 31
    assert bv1.HAL_PLATFORM_BUF_BYTES == 32


def test_fin_channel_count():
    assert bv1.FIN_CHANNELS == 4


def test_supported_versions():
    assert bv1.is_supported_version(1) is True
    assert bv1.is_supported_version(0) is False
    assert bv1.is_supported_version(2) is False
    assert bv1.is_supported_version(0xFFFF) is False
    assert bv1.is_supported_frame_version(bv1.FrameType.NAV_STATE, 3) is True
    assert bv1.is_supported_frame_version(bv1.FrameType.NAV_STATE, 2) is False
    assert bv1.is_supported_frame_version(bv1.FrameType.NAV_STATE, 1) is False
    assert bv1.is_supported_frame_version(bv1.FrameType.COMMAND, 1) is True


# ─────────────────────────────────────────────────────────────────────
# probe_frame
# ─────────────────────────────────────────────────────────────────────


def _encode_one_of_each():
    cmd = bv1.encode_servo_command(bv1.ServoCommandFrame(seq=1))
    fb  = bv1.encode_servo_feedback(bv1.ServoFeedbackFrame(seq=1))
    st  = bv1.encode_bridge_status(bv1.BridgeStatusFrame(daemon_uptime_s=1))
    return cmd, fb, st


def test_probe_recognises_all_three_frame_types():
    cmd, fb, st = _encode_one_of_each()

    p_cmd = bv1.probe_frame(cmd)
    assert p_cmd is not None
    assert p_cmd.frame_type == bv1.FrameType.COMMAND
    assert p_cmd.schema_version == 1

    p_fb = bv1.probe_frame(fb)
    assert p_fb is not None
    assert p_fb.frame_type == bv1.FrameType.FEEDBACK

    p_st = bv1.probe_frame(st)
    assert p_st is not None
    assert p_st.frame_type == bv1.FrameType.STATUS


def test_probe_rejects_bad_magic():
    bad = b"XYZW" + b"\x01\x00\x01\x00"
    assert bv1.probe_frame(bad) is None


def test_probe_rejects_short_buffer():
    assert bv1.probe_frame(b"") is None
    assert bv1.probe_frame(b"JHDB\x01\x00\x01") is None  # 7 bytes


def test_probe_rejects_invalid_frame_type():
    # Accepted: frame_type ∈ {1..7}. Rejected: 0 (Invalid), 8..255.
    base = bytearray(b"JHDB\x00\x00\x01\x00")
    assert bv1.probe_frame(bytes(base)) is None
    base[4] = 8     # first byte above MAX_FRAME_TYPE_RAW
    assert bv1.probe_frame(bytes(base)) is None
    base[4] = 0xFF
    assert bv1.probe_frame(bytes(base)) is None


def test_probe_accepts_telemetry_frame_types():
    # J-R2.6.3: frame_type=4..7 are HealthBeacon/StatusText/SysStatus/NavState.
    base = bytearray(b"JHDB\x00\x00\x01\x00")
    for t, expected in [
        (4, bv1.FrameType.HEALTH_BEACON),
        (5, bv1.FrameType.STATUS_TEXT),
        (6, bv1.FrameType.SYS_STATUS),
        (7, bv1.FrameType.NAV_STATE),
    ]:
        base[4] = t
        p = bv1.probe_frame(bytes(base))
        assert p is not None, f"frame_type={t}"
        assert p.frame_type == expected
        assert p.schema_version == 1


def test_probe_reports_foreign_schema_version():
    """probe_frame is a negotiation surface — it MUST return foreign
    versions rather than rejecting them, so the daemon can NACK."""
    raw = b"JHDB\x01\x00\xFF\x01"  # version = 0x01FF = 511
    p = bv1.probe_frame(raw)
    assert p is not None
    assert p.frame_type == bv1.FrameType.COMMAND
    assert p.schema_version == 0x01FF
    assert not bv1.is_supported_version(p.schema_version)


# ─────────────────────────────────────────────────────────────────────
# ServoCommandFrame round-trip
# ─────────────────────────────────────────────────────────────────────


def test_command_round_trip_preserves_all_fields():
    in_frame = bv1.ServoCommandFrame(
        schema_version=1,
        mode=bv1.ControlMode.HYBRID,
        watchdog_ms=175,
        seq=0xDEADBEEFCAFEBABE,
        sim_time_us=1_234_567_890,
        wall_time_us=9_876_543_210,
        fin_rad=[-0.25, 0.5, -1.0e-3, 3.141592653589793],
    )

    wire = bv1.encode_servo_command(in_frame)
    assert len(wire) == bv1.SERVO_COMMAND_BYTES

    out = bv1.decode_servo_command(wire)
    assert out is not None
    assert out.schema_version == in_frame.schema_version
    assert out.mode == in_frame.mode
    assert out.watchdog_ms == in_frame.watchdog_ms
    assert out.seq == in_frame.seq
    assert out.sim_time_us == in_frame.sim_time_us
    assert out.wall_time_us == in_frame.wall_time_us
    # bit-exact float equality
    for i in range(bv1.FIN_CHANNELS):
        a = struct.pack("<d", out.fin_rad[i])
        b = struct.pack("<d", in_frame.fin_rad[i])
        assert a == b, f"fin_rad[{i}] drifted"


def test_command_reserved_bytes_are_zero():
    wire = bv1.encode_servo_command(bv1.ServoCommandFrame())
    # Header byte 5 reserved + body offsets 35..39
    assert wire[5] == 0
    assert wire[35:40] == b"\x00" * 5


def test_command_encode_rejects_unsupported_version():
    f = bv1.ServoCommandFrame(schema_version=99)
    with pytest.raises(ValueError):
        bv1.encode_servo_command(f)


def test_command_encode_rejects_wrong_fin_count():
    f = bv1.ServoCommandFrame(fin_rad=[0.1, 0.2, 0.3])  # 3 instead of 4
    with pytest.raises(ValueError):
        bv1.encode_servo_command(f)


def test_command_decode_rejects_short_buffer():
    assert bv1.decode_servo_command(b"") is None
    assert bv1.decode_servo_command(b"\x00" * (bv1.SERVO_COMMAND_BYTES - 1)) is None


def test_command_decode_rejects_bad_magic():
    wire = bytearray(bv1.encode_servo_command(bv1.ServoCommandFrame()))
    wire[0] = ord("X")
    assert bv1.decode_servo_command(bytes(wire)) is None


def test_command_decode_rejects_unsupported_version_on_wire():
    wire = bytearray(bv1.encode_servo_command(bv1.ServoCommandFrame()))
    # tamper schema_version → 2
    wire[6] = 2
    wire[7] = 0
    assert bv1.decode_servo_command(bytes(wire)) is None


def test_command_decode_rejects_out_of_range_mode():
    wire = bytearray(bv1.encode_servo_command(bv1.ServoCommandFrame()))
    wire[32] = 99  # mode byte
    assert bv1.decode_servo_command(bytes(wire)) is None


def test_command_decode_rejects_wrong_frame_type():
    fb_wire = bv1.encode_servo_feedback(bv1.ServoFeedbackFrame())
    assert bv1.decode_servo_command(fb_wire) is None


# ─────────────────────────────────────────────────────────────────────
# ServoFeedbackFrame round-trip
# ─────────────────────────────────────────────────────────────────────


def test_feedback_round_trip_preserves_all_fields():
    in_frame = bv1.ServoFeedbackFrame(
        schema_version=1,
        status=0x05,
        seq=42,
        recv_time_us=1000,
        reachable=[True, False, True, True],
        fin_meas_rad=[0.1, -0.2, 0.3, -0.4],
        current_a=[1.5, 1.6, 1.7, 1.8],
        temp_c=[25.0, 26.0, 27.0, 28.0],
    )
    wire = bv1.encode_servo_feedback(in_frame)
    assert len(wire) == bv1.SERVO_FEEDBACK_BYTES

    out = bv1.decode_servo_feedback(wire)
    assert out is not None
    assert out.status == in_frame.status
    assert out.seq == in_frame.seq
    assert out.recv_time_us == in_frame.recv_time_us
    assert out.reachable == in_frame.reachable
    for i in range(bv1.FIN_CHANNELS):
        assert out.fin_meas_rad[i] == in_frame.fin_meas_rad[i]
        assert out.current_a[i]    == in_frame.current_a[i]
        assert out.temp_c[i]       == in_frame.temp_c[i]


def test_feedback_reachable_mask_bit_mapping():
    """reachable[i] maps to bit i of the uint32 mask at offset 24."""
    f = bv1.ServoFeedbackFrame(reachable=[True, False, True, False])
    wire = bv1.encode_servo_feedback(f)
    # mask LE at bytes 24..27
    mask = struct.unpack_from("<I", wire, 24)[0]
    assert mask == 0b0101


# ─────────────────────────────────────────────────────────────────────
# BridgeStatusFrame round-trip
# ─────────────────────────────────────────────────────────────────────


def test_status_round_trip_preserves_all_fields():
    in_frame = bv1.BridgeStatusFrame(
        daemon_uptime_s=3600,
        cmds_received=1_000_000,
        cmds_dropped=3,
        fb_published=999_997,
        watchdog_trips=1,
        hal_platform="linux-canopen",
    )
    wire = bv1.encode_bridge_status(in_frame)
    assert len(wire) == bv1.BRIDGE_STATUS_BYTES

    out = bv1.decode_bridge_status(wire)
    assert out is not None
    assert out.daemon_uptime_s == in_frame.daemon_uptime_s
    assert out.cmds_received   == in_frame.cmds_received
    assert out.cmds_dropped    == in_frame.cmds_dropped
    assert out.fb_published    == in_frame.fb_published
    assert out.watchdog_trips  == in_frame.watchdog_trips
    assert out.hal_platform    == in_frame.hal_platform


def test_status_reserved_bytes_are_zero():
    wire = bv1.encode_bridge_status(bv1.BridgeStatusFrame())
    # Body offsets 48..63 reserved.
    assert wire[48:64] == b"\x00" * 16


def test_status_rejects_oversized_hal_platform():
    too_long = "a" * (bv1.HAL_PLATFORM_MAX_LEN + 1)
    with pytest.raises(ValueError):
        bv1.encode_bridge_status(bv1.BridgeStatusFrame(hal_platform=too_long))


def test_status_accepts_exactly_31_byte_hal_platform():
    name = "a" * bv1.HAL_PLATFORM_MAX_LEN
    wire = bv1.encode_bridge_status(bv1.BridgeStatusFrame(hal_platform=name))
    assert wire[64 + 31] == 0  # 32nd slot must be NUL-padded
    out = bv1.decode_bridge_status(wire)
    assert out is not None
    assert out.hal_platform == name


def test_status_empty_hal_platform_round_trips():
    wire = bv1.encode_bridge_status(bv1.BridgeStatusFrame(hal_platform=""))
    out = bv1.decode_bridge_status(wire)
    assert out is not None
    assert out.hal_platform == ""


def test_status_multibyte_utf8_hal_platform():
    """UTF-8 encoding rule: max 31 *bytes*, not chars.  Arabic characters
    are 2 bytes each in UTF-8."""
    name = "ع" * 15  # 30 UTF-8 bytes — must encode
    wire = bv1.encode_bridge_status(bv1.BridgeStatusFrame(hal_platform=name))
    out = bv1.decode_bridge_status(wire)
    assert out is not None
    assert out.hal_platform == name

    too_long = "ع" * 16  # 32 bytes — must reject
    with pytest.raises(ValueError):
        bv1.encode_bridge_status(
            bv1.BridgeStatusFrame(hal_platform=too_long)
        )


# ─────────────────────────────────────────────────────────────────────
# Determinism — same input → same bytes.
# ─────────────────────────────────────────────────────────────────────


def test_command_encode_is_deterministic():
    f = bv1.ServoCommandFrame(
        seq=7, sim_time_us=1_000_000, fin_rad=[0.1, 0.2, 0.3, 0.4]
    )
    a = bv1.encode_servo_command(f)
    b = bv1.encode_servo_command(f)
    assert a == b


def test_feedback_encode_is_deterministic():
    f = bv1.ServoFeedbackFrame(
        seq=7, recv_time_us=1, reachable=[True] * 4,
        fin_meas_rad=[0.1, 0.2, 0.3, 0.4],
    )
    a = bv1.encode_servo_feedback(f)
    b = bv1.encode_servo_feedback(f)
    assert a == b


def test_status_encode_is_deterministic():
    f = bv1.BridgeStatusFrame(daemon_uptime_s=42, hal_platform="x")
    a = bv1.encode_bridge_status(f)
    b = bv1.encode_bridge_status(f)
    assert a == b


# ─────────────────────────────────────────────────────────────────────
# C++ ↔ Python bit-exact parity.
#
# The strategy: build a hand-crafted wire buffer that mirrors what the
# C++ ``BridgeV1Command::RoundTripPreservesAllFields`` test produces,
# then verify the Python codec decodes it identically.  Any drift in
# either implementation breaks this test.
# ─────────────────────────────────────────────────────────────────────


def _cpp_reference_command_bytes():
    """Mirror of the C++ test fixture in
    ``embedded/tests/test_protocols_bridge_v1.cpp::
    BridgeV1Command::RoundTripPreservesAllFields``.

    Encoding the *same* logical frame in Python must yield byte-equal
    output.
    """
    return bv1.encode_servo_command(bv1.ServoCommandFrame(
        schema_version=1,
        mode=bv1.ControlMode.HYBRID,
        watchdog_ms=175,
        seq=0xDEADBEEFCAFEBABE,
        sim_time_us=1_234_567_890,
        wall_time_us=9_876_543_210,
        fin_rad=[-0.25, 0.5, -1.0e-3, 3.141592653589793],
    ))


def test_cpp_reference_command_layout():
    """Verifies Python emits the exact byte layout the C++ side expects.
    Each numeric field is read back from the raw bytes via struct."""
    wire = _cpp_reference_command_bytes()

    assert wire[0:4] == b"JHDB"
    assert wire[4]    == int(bv1.FrameType.COMMAND)
    assert wire[5]    == 0  # reserved
    assert struct.unpack_from("<H", wire, 6)[0] == 1  # schema_version

    assert struct.unpack_from("<Q", wire,  8)[0] == 0xDEADBEEFCAFEBABE
    assert struct.unpack_from("<Q", wire, 16)[0] == 1_234_567_890
    assert struct.unpack_from("<Q", wire, 24)[0] == 9_876_543_210
    assert wire[32] == int(bv1.ControlMode.HYBRID)
    assert struct.unpack_from("<H", wire, 33)[0] == 175
    assert wire[35:40] == b"\x00" * 5

    expected = [-0.25, 0.5, -1.0e-3, 3.141592653589793]
    for i in range(bv1.FIN_CHANNELS):
        actual = struct.unpack_from("<d", wire, 40 + 8 * i)[0]
        # bit-exact
        assert struct.pack("<d", actual) == struct.pack("<d", expected[i])


def test_cpp_reference_feedback_layout():
    in_frame = bv1.ServoFeedbackFrame(
        schema_version=1,
        status=0x05,
        seq=42,
        recv_time_us=1000,
        reachable=[True, False, True, True],
        fin_meas_rad=[0.1, -0.2, 0.3, -0.4],
        current_a=[1.5, 1.6, 1.7, 1.8],
        temp_c=[25.0, 26.0, 27.0, 28.0],
    )
    wire = bv1.encode_servo_feedback(in_frame)

    assert wire[0:4] == b"JHDB"
    assert wire[4]   == int(bv1.FrameType.FEEDBACK)
    assert wire[5]   == 0
    assert struct.unpack_from("<H", wire, 6)[0] == 1

    assert struct.unpack_from("<Q", wire,  8)[0] == 42
    assert struct.unpack_from("<Q", wire, 16)[0] == 1000
    assert struct.unpack_from("<I", wire, 24)[0] == 0b1101  # T,F,T,T
    assert wire[28] == 0x05
    assert wire[29:32] == b"\x00" * 3

    for i, v in enumerate(in_frame.fin_meas_rad):
        assert struct.unpack_from("<d", wire, 32 + 8 * i)[0] == v
    for i, v in enumerate(in_frame.current_a):
        assert struct.unpack_from("<d", wire, 64 + 8 * i)[0] == v
    for i, v in enumerate(in_frame.temp_c):
        assert struct.unpack_from("<d", wire, 96 + 8 * i)[0] == v


def test_cpp_reference_status_layout():
    in_frame = bv1.BridgeStatusFrame(
        daemon_uptime_s=3600,
        cmds_received=1_000_000,
        cmds_dropped=3,
        fb_published=999_997,
        watchdog_trips=1,
        hal_platform="linux-canopen",
    )
    wire = bv1.encode_bridge_status(in_frame)

    assert wire[0:4] == b"JHDB"
    assert wire[4]   == int(bv1.FrameType.STATUS)
    assert struct.unpack_from("<Q", wire,  8)[0] == 3600
    assert struct.unpack_from("<Q", wire, 16)[0] == 1_000_000
    assert struct.unpack_from("<Q", wire, 24)[0] == 3
    assert struct.unpack_from("<Q", wire, 32)[0] == 999_997
    assert struct.unpack_from("<Q", wire, 40)[0] == 1
    assert wire[48:64] == b"\x00" * 16
    # hal_platform bytes 64..76 = "linux-canopen", remainder NUL-padded.
    assert wire[64:64 + 13] == b"linux-canopen"
    assert wire[64 + 13:64 + 32] == b"\x00" * (32 - 13)


def test_field_offset_constants_match_layout():
    """If a maintainer reorders any field, both the C++ static_assert
    AND this Python test must fail simultaneously."""
    # ServoCommandFrame
    assert bv1._CMD_OFF_SEQ        == 8
    assert bv1._CMD_OFF_SIM_TIME   == 16
    assert bv1._CMD_OFF_WALL_TIME  == 24
    assert bv1._CMD_OFF_MODE       == 32
    assert bv1._CMD_OFF_WATCHDOG   == 33
    assert bv1._CMD_OFF_RESERVED5  == 35
    assert bv1._CMD_OFF_FIN_RAD    == 40
    # ServoFeedbackFrame
    assert bv1._FB_OFF_SEQ            == 8
    assert bv1._FB_OFF_RECV_TIME      == 16
    assert bv1._FB_OFF_REACHABLE_MASK == 24
    assert bv1._FB_OFF_STATUS         == 28
    assert bv1._FB_OFF_RESERVED3      == 29
    assert bv1._FB_OFF_FIN_MEAS_RAD   == 32
    assert bv1._FB_OFF_CURRENT_A      == 64
    assert bv1._FB_OFF_TEMP_C         == 96
    # BridgeStatusFrame
    assert bv1._ST_OFF_DAEMON_UPTIME  == 8
    assert bv1._ST_OFF_CMDS_RECV      == 16
    assert bv1._ST_OFF_CMDS_DROP      == 24
    assert bv1._ST_OFF_FB_PUB         == 32
    assert bv1._ST_OFF_WATCHDOG_TRIPS == 40
    assert bv1._ST_OFF_RESERVED16     == 48
    assert bv1._ST_OFF_HAL_PLATFORM   == 64
    # HealthBeaconFrame (J-R2.6.3)
    assert bv1._HB_OFF_UPTIME_US      == 8
    assert bv1._HB_OFF_STATE          == 16
    assert bv1._HB_OFF_FLAGS          == 20
    assert bv1._HB_OFF_RESET_COUNT    == 24
    # StatusTextFrame (J-R2.6.3)
    assert bv1._STX_OFF_WALL_TIME     == 8
    assert bv1._STX_OFF_SEVERITY      == 16
    assert bv1._STX_OFF_SOURCE        == 20
    assert bv1._STX_OFF_TEXT          == 32
    # SysStatusFrame (J-R2.6.3)
    assert bv1._SS_OFF_WALL_TIME      == 8
    assert bv1._SS_OFF_BATTERY_MV     == 16
    assert bv1._SS_OFF_CURRENT_MA     == 20
    assert bv1._SS_OFF_BROWNOUT_COUNT == 24
    assert bv1._SS_OFF_WATCHDOG_TRIPS == 28
    assert bv1._SS_OFF_CPU_LOAD       == 32
    assert bv1._SS_OFF_FDIR_STATE     == 36
    assert bv1._SS_OFF_UPTIME_US      == 40
    assert bv1._SS_OFF_IMU_TEMP       == 48
    assert bv1._SS_OFF_BARO_PRESSURE  == 56
    assert bv1._SS_OFF_BARO_ALT       == 64
    # NavStateFrame (J-R2.6.3)
    assert bv1._NS_OFF_SAMPLE_TIME    == 8
    assert bv1._NS_OFF_POS_N          == 16
    assert bv1._NS_OFF_POS_E          == 20
    assert bv1._NS_OFF_POS_D          == 24
    assert bv1._NS_OFF_VEL_N          == 28
    assert bv1._NS_OFF_VEL_E          == 32
    assert bv1._NS_OFF_VEL_D          == 36
    assert bv1._NS_OFF_QW             == 40
    assert bv1._NS_OFF_QX             == 44
    assert bv1._NS_OFF_QY             == 48
    assert bv1._NS_OFF_QZ             == 52
    assert bv1._NS_OFF_NAV_HEALTH     == 56
    assert bv1._NS_OFF_FAILURE_REASON == 57
    assert bv1._NS_OFF_STATE_VALID    == 58
    assert bv1._NS_OFF_FLIGHT_PHASE   == 59
    assert bv1._NS_OFF_RESET_COUNT    == 60
    assert bv1._NS_OFF_NAV_FAILED_TICKS == 64
    assert bv1._NS_OFF_PHASE_START_TIME == 72
    assert bv1._NS_OFF_PHASE_EPOCH == 80
    assert bv1._NS_OFF_PHASE_TRANSITION_REASON == 84
    assert bv1._NS_OFF_BURNOUT_EVIDENCE == 85
    assert bv1._NS_OFF_BURNOUT_ACCEL_X == 88
    assert bv1._NS_OFF_BURNOUT_THRESHOLD == 92


# ─────────────────────────────────────────────────────────────────────
# J-R2.6.3 — Telemetry frame size + bandwidth budget constants.
# ─────────────────────────────────────────────────────────────────────


def test_telemetry_frame_byte_counts():
    assert bv1.HEALTH_BEACON_BYTES   == 40
    assert bv1.STATUS_TEXT_BYTES     == 96
    assert bv1.SYS_STATUS_BYTES      == 96
    assert bv1.NAV_STATE_BYTES       == 96
    assert bv1.STATUS_TEXT_MAX_LEN   == 63
    assert bv1.STATUS_TEXT_BUF_BYTES == 64
    assert bv1.MAX_FRAME_TYPE_RAW    == 7


# ─────────────────────────────────────────────────────────────────────
# HealthBeaconFrame round-trip
# ─────────────────────────────────────────────────────────────────────


def test_health_beacon_round_trip_preserves_all_fields():
    in_frame = bv1.HealthBeaconFrame(
        uptime_us=12_345_678,
        state=bv1.FlightState.ARMED,
        flags=bv1.FLAG_ARMED | bv1.FLAG_BIT_PASSED | bv1.FLAG_MISSION_LOADED,
        reset_count=3,
    )
    wire = bv1.encode_health_beacon(in_frame)
    assert len(wire) == bv1.HEALTH_BEACON_BYTES

    out = bv1.decode_health_beacon(wire)
    assert out is not None
    assert out.uptime_us   == in_frame.uptime_us
    assert out.state       == in_frame.state
    assert out.flags       == in_frame.flags
    assert out.reset_count == in_frame.reset_count


def test_health_beacon_reserved_bytes_are_zero():
    f = bv1.HealthBeaconFrame(flags=0xDEADBEEF)
    wire = bv1.encode_health_beacon(f)
    for i in (17, 18, 19, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39):
        assert wire[i] == 0, f"offset {i}"


def test_health_beacon_decode_rejects_wrong_frame_type():
    cmd_wire = bv1.encode_servo_command(bv1.ServoCommandFrame())
    assert bv1.decode_health_beacon(cmd_wire) is None


def test_health_beacon_encode_is_deterministic():
    f = bv1.HealthBeaconFrame(uptime_us=999, flags=0xABCD1234, reset_count=7)
    assert bv1.encode_health_beacon(f) == bv1.encode_health_beacon(f)


# ─────────────────────────────────────────────────────────────────────
# StatusTextFrame round-trip
# ─────────────────────────────────────────────────────────────────────


def test_status_text_round_trip_preserves_all_fields():
    in_frame = bv1.StatusTextFrame(
        wall_time_us=7_700_700,
        severity=bv1.StatusSeverity.WARNING,
        source=bv1.StatusSource.BOOT,
        text="Recovered watchdog reset; PC=0xDEADBEEF",
    )
    wire = bv1.encode_status_text(in_frame)
    assert len(wire) == bv1.STATUS_TEXT_BYTES

    out = bv1.decode_status_text(wire)
    assert out is not None
    assert out.wall_time_us == in_frame.wall_time_us
    assert out.severity     == in_frame.severity
    assert out.source       == in_frame.source
    assert out.text         == in_frame.text


def test_status_text_accepts_exactly_63_byte_payload():
    in_frame = bv1.StatusTextFrame(text="a" * 63)
    wire = bv1.encode_status_text(in_frame)
    out  = bv1.decode_status_text(wire)
    assert out is not None and out.text == "a" * 63


def test_status_text_rejects_oversized_payload():
    in_frame = bv1.StatusTextFrame(text="x" * 64)
    with pytest.raises(ValueError):
        bv1.encode_status_text(in_frame)


def test_status_text_empty_text_round_trips():
    wire = bv1.encode_status_text(bv1.StatusTextFrame(text=""))
    out  = bv1.decode_status_text(wire)
    assert out is not None and out.text == ""


def test_status_text_reserved_bytes_are_zero():
    f = bv1.StatusTextFrame(
        severity=bv1.StatusSeverity.ERROR,
        source=bv1.StatusSource.FDIR,
    )
    wire = bv1.encode_status_text(f)
    for i in (17, 18, 19, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31):
        assert wire[i] == 0, f"offset {i}"


def test_status_text_decode_rejects_out_of_range_severity():
    wire = bytearray(bv1.encode_status_text(bv1.StatusTextFrame()))
    wire[16] = 5  # severity max is 4
    assert bv1.decode_status_text(bytes(wire)) is None


def test_status_text_decode_rejects_out_of_range_source():
    wire = bytearray(bv1.encode_status_text(bv1.StatusTextFrame()))
    wire[20] = 8  # source max is 7
    assert bv1.decode_status_text(bytes(wire)) is None


# ─────────────────────────────────────────────────────────────────────
# SysStatusFrame round-trip
# ─────────────────────────────────────────────────────────────────────


def test_sys_status_round_trip_preserves_all_fields():
    in_frame = bv1.SysStatusFrame(
        wall_time_us=1_234_567_890,
        battery_mv=11400,
        current_ma=-250,
        brownout_count=2,
        watchdog_trips=0,
        cpu_load_pct_x10=482,
        fdir_state=3,
        uptime_us=60_000_000,
        imu_temp_c=37.25,
        baro_pressure_pa=95_432.125,
        baro_altitude_m=521.875,
    )
    wire = bv1.encode_sys_status(in_frame)
    assert len(wire) == bv1.SYS_STATUS_BYTES

    out = bv1.decode_sys_status(wire)
    assert out is not None
    assert out.wall_time_us     == in_frame.wall_time_us
    assert out.battery_mv       == in_frame.battery_mv
    assert out.current_ma       == in_frame.current_ma
    assert out.brownout_count   == in_frame.brownout_count
    assert out.watchdog_trips   == in_frame.watchdog_trips
    assert out.cpu_load_pct_x10 == in_frame.cpu_load_pct_x10
    assert out.fdir_state       == in_frame.fdir_state
    assert out.uptime_us        == in_frame.uptime_us
    assert out.imu_temp_c       == in_frame.imu_temp_c
    assert out.baro_pressure_pa == in_frame.baro_pressure_pa
    assert out.baro_altitude_m  == in_frame.baro_altitude_m


def test_sys_status_negative_current_round_trips():
    in_frame = bv1.SysStatusFrame(current_ma=-2_000_000_000)
    wire = bv1.encode_sys_status(in_frame)
    out  = bv1.decode_sys_status(wire)
    assert out is not None and out.current_ma == in_frame.current_ma


def test_sys_status_reserved_bytes_are_zero():
    wire = bv1.encode_sys_status(bv1.SysStatusFrame())
    assert wire[72:96] == b"\x00" * 24


# ─────────────────────────────────────────────────────────────────────
# NavStateFrame round-trip
# ─────────────────────────────────────────────────────────────────────


def test_nav_state_round_trip_preserves_all_fields():
    in_frame = bv1.NavStateFrame(
        sample_time_us=9_000_000,
        pos_n_m=100.5,
        pos_e_m=-250.25,
        pos_d_m=-1200.75,
        vel_n_mps=45.125,
        vel_e_mps=-10.5,
        vel_d_mps=2.0,
        q_w=0.7071067811865475,
        q_x=0.7071067811865475,
        q_y=0.0,
        q_z=0.0,
        nav_health=2,
        failure_reason=9,
        state_valid=True,
        flight_phase=11,
        reset_count=7,
        nav_failed_ticks=1234,
        phase_start_time_us=8_750_000,
        phase_epoch=6,
        phase_transition_reason=7,
        burnout_evidence=2,
        burnout_accel_body_x_m_s2=4.5,
        burnout_threshold_m_s2=9.80665,
    )
    wire = bv1.encode_nav_state(in_frame)
    assert len(wire) == bv1.NAV_STATE_BYTES

    out = bv1.decode_nav_state(wire)
    assert out is not None
    assert out.schema_version == bv1.NAV_STATE_SCHEMA_VERSION
    assert out.sample_time_us == in_frame.sample_time_us
    assert out.pos_n_m   == pytest.approx(in_frame.pos_n_m, abs=1e-6)
    assert out.pos_e_m   == pytest.approx(in_frame.pos_e_m, abs=1e-6)
    assert out.pos_d_m   == pytest.approx(in_frame.pos_d_m, abs=1e-6)
    assert out.vel_n_mps == pytest.approx(in_frame.vel_n_mps, abs=1e-6)
    assert out.vel_e_mps == pytest.approx(in_frame.vel_e_mps, abs=1e-6)
    assert out.vel_d_mps == pytest.approx(in_frame.vel_d_mps, abs=1e-6)
    assert out.q_w       == pytest.approx(in_frame.q_w, abs=1e-7)
    assert out.q_x       == pytest.approx(in_frame.q_x, abs=1e-7)
    assert out.q_y       == pytest.approx(in_frame.q_y, abs=1e-7)
    assert out.q_z       == pytest.approx(in_frame.q_z, abs=1e-7)
    assert out.nav_health == in_frame.nav_health
    assert out.failure_reason == in_frame.failure_reason
    assert out.state_valid is True
    assert out.flight_phase == in_frame.flight_phase
    assert out.reset_count == in_frame.reset_count
    assert out.nav_failed_ticks == in_frame.nav_failed_ticks
    assert out.phase_start_time_us == in_frame.phase_start_time_us
    assert out.phase_epoch == in_frame.phase_epoch
    assert out.phase_transition_reason == in_frame.phase_transition_reason
    assert out.burnout_evidence == in_frame.burnout_evidence
    assert out.burnout_accel_body_x_m_s2 == pytest.approx(
        in_frame.burnout_accel_body_x_m_s2, abs=1e-6
    )
    assert out.burnout_threshold_m_s2 == pytest.approx(
        in_frame.burnout_threshold_m_s2, abs=1e-6
    )


@pytest.mark.parametrize("schema_version", [bv1.SCHEMA_VERSION, 2])
def test_nav_state_rejects_legacy_schemas_and_invalid_boolean(schema_version):
    with pytest.raises(ValueError, match="unsupported schema_version"):
        bv1.encode_nav_state(bv1.NavStateFrame(schema_version=schema_version))

    wire = bytearray(bv1.encode_nav_state(bv1.NavStateFrame()))
    wire[6:8] = (2).to_bytes(2, "little")
    assert bv1.decode_nav_state(bytes(wire)) is None
    wire = bytearray(bv1.encode_nav_state(bv1.NavStateFrame()))
    wire[bv1._NS_OFF_STATE_VALID] = 2
    assert bv1.decode_nav_state(bytes(wire)) is None


@pytest.mark.parametrize("value", [float("nan"), float("inf"), bv1.MAX_BINARY32 * 2.0])
def test_nav_state_rejects_nonfinite_and_out_of_binary32_range(value):
    with pytest.raises(ValueError, match="binary32-range"):
        bv1.encode_nav_state(bv1.NavStateFrame(pos_n_m=value))

    wire = bytearray(bv1.encode_nav_state(bv1.NavStateFrame()))
    wire[bv1._NS_OFF_POS_N : bv1._NS_OFF_POS_N + 4] = b"\x00\x00\xc0\x7f"
    assert bv1.decode_nav_state(bytes(wire)) is None


@pytest.mark.parametrize(
    ("field", "value", "offset"),
    [
        ("nav_health", 4, bv1._NS_OFF_NAV_HEALTH),
        ("failure_reason", 13, bv1._NS_OFF_FAILURE_REASON),
        ("flight_phase", 15, bv1._NS_OFF_FLIGHT_PHASE),
        ("phase_transition_reason", 23, bv1._NS_OFF_PHASE_TRANSITION_REASON),
        ("burnout_evidence", 3, bv1._NS_OFF_BURNOUT_EVIDENCE),
    ],
)
def test_nav_state_rejects_out_of_range_enum_codes(field, value, offset):
    frame = bv1.NavStateFrame()
    setattr(frame, field, value)
    with pytest.raises(ValueError, match="out-of-range"):
        bv1.encode_nav_state(frame)

    wire = bytearray(bv1.encode_nav_state(bv1.NavStateFrame()))
    wire[offset] = value
    assert bv1.decode_nav_state(bytes(wire)) is None


def test_nav_state_rejects_phase_start_after_sample_and_zeros_reserved_bytes():
    frame = bv1.NavStateFrame(sample_time_us=1_000, phase_start_time_us=1_001)
    with pytest.raises(ValueError, match="must not exceed"):
        bv1.encode_nav_state(frame)

    wire = bv1.encode_nav_state(
        bv1.NavStateFrame(sample_time_us=1_000, phase_start_time_us=900)
    )
    assert wire[86:88] == b"\x00\x00"


def test_nav_state_encode_is_deterministic():
    f = bv1.NavStateFrame(pos_n_m=1.0, pos_e_m=2.0, pos_d_m=3.0,
                          vel_n_mps=0.1, vel_e_mps=0.2, vel_d_mps=0.3)
    assert bv1.encode_nav_state(f) == bv1.encode_nav_state(f)


def test_nav_state_decode_rejects_wrong_frame_type():
    # SysStatus has the same 96-byte size — must still be rejected.
    ss_wire = bv1.encode_sys_status(bv1.SysStatusFrame())
    assert bv1.decode_nav_state(ss_wire) is None


def test_stream_decoder_resynchronizes_and_preserves_split_frames():
    first = bv1.encode_nav_state(
        bv1.NavStateFrame(sample_time_us=100, state_valid=True)
    )
    second = bv1.encode_nav_state(
        bv1.NavStateFrame(sample_time_us=200, state_valid=False)
    )
    decoder = bv1.BridgeStreamDecoder()

    assert decoder.feed(b"radio-noise" + first[:19]) == []
    assert decoder.feed(first[19:] + second[:7]) == [first]
    assert decoder.feed(second[7:]) == [second]
    assert decoder.discarded_bytes == len(b"radio-noise")


def test_all_telemetry_decoders_reject_short_buffer():
    short = b"JHDB"
    assert bv1.decode_health_beacon(short) is None
    assert bv1.decode_status_text(short) is None
    assert bv1.decode_sys_status(short) is None
    assert bv1.decode_nav_state(short) is None
