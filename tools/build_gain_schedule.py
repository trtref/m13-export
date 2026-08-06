#!/usr/bin/env python3
"""build_gain_schedule.py — per-rocket Mach × altitude gain-schedule builder.

GAIN_SCHEDULING_PLAN.md §3 J-GS.1.5. Wraps the J-GS.1.4 batch designers
(``design_lqr_schedule`` / ``design_three_loop_schedule`` / ``design_hinf_schedule``
in ``py_glue/m13_py/server/controls_design.py``) with a CLI that:

  1. Re-derives each (mach, altitude) anchor's gain set from the rocket's
     OWN aero CSVs at that flight condition (Rule #18 derive-don't-declare).
  2. Writes a JSON sidecar (``gain_table.json``) carrying the full schedule
     + provenance metadata (``derived: true`` + ``derived_at`` + ``derived_from``).
  3. For LQR — packs a ``gain_table.bin`` matching the on-disk ``JGTB`` format
     in ``core_cpp/include/jihad/control/gain_table.hpp`` (the embedded loader
     reads this; the same format ``tools/pack_gain_table.py`` writes).
     For the **q-normalised three-loop** path (``--q-normalised``) — packs a
     ``gain_table.bin`` matching the ``JTLQ`` format in
     ``core_cpp/include/jihad/control/q_normalised_three_loop_gain_table.hpp``
     (J-GS.QNORM.C). For the **classical Garnell three-loop** — packs the
     ``JTLS`` format in ``core_cpp/include/jihad/control/three_loop_gain_table.hpp``
     (writer landed J-FIX-AUDIT-2026-06-29 Finding #7 / Rule #96 multi-variant clause). For
     **pid-cascade** — packs ``JPID``. Only H∞ writes JSON only today (the
     embedded JHIF loader lands in J-GS.1.3).

The tool is the developer-facing entry point for the campaign-driven schedule
generation: ``gnc_design_campaign.py --gain-schedule-mode`` (J-GS.4.1) shells
out to this CLI per rocket, then re-runs the wire-level acceptance.

Usage::

    PYTHONPATH=py_glue python3 tools/build_gain_schedule.py \\
        --rocket Qabthah1 \\
        --controller lqr \\
        --mach-grid 0.5,1.0,1.5,2.0,3.0 \\
        --alt-grid 0,5000,10000,20000

    # dry-run (don't write anything):
    PYTHONPATH=py_glue python3 tools/build_gain_schedule.py \\
        --rocket Qabthah1 --controller lqr \\
        --mach-grid 0.5,1.0 --alt-grid 0,5000 --dry-run

Exit codes::

    0  success (or partial failure with ≥ 1 anchor passing — exit 0 + warnings)
    2  invalid CLI args (argparse error)
    3  total design failure (every anchor errored — no schedule emitted)
    4  partial failure (≥ 1 anchor errored AND ≥ 1 succeeded — exit 0, but the
       JSON sidecar carries ``failure_count > 0`` for downstream filtering)

@req SR-CTL-LQR-SCHED-DESIGN-001 (planned — J-GS.2.1 schema bump)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import zlib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

# Make m13_py importable when the tool is run from repo root without setting
# PYTHONPATH explicitly (mirrors gnc_design_campaign.py + write_recommended_gnc.py).
sys.path.insert(0, str(ROOT / "py_glue"))


SUPPORTED_CONTROLLERS = ("lqr", "three-loop", "h-infinity", "pid-cascade")

# Binary format constants — mirror core_cpp/include/jihad/control/gain_table.hpp
# (same values pack_gain_table.py uses; kept local so this tool doesn't import
# from tools/pack_gain_table.py — disjoint scope per the plan).
GAIN_TABLE_MAGIC = 0x4254474A  # 'JGTB' little-endian
GAIN_TABLE_VERSION_MAJOR = 2
GAIN_TABLE_VERSION_MINOR = 0
GAIN_TABLE_STATE_DIM = 6
GAIN_TABLE_INPUT_DIM = 3
GAIN_TABLE_HEADER_FMT = "<I HH HH I I I I I d 32s 64s 8H d"
GAIN_TABLE_ANCHOR_FMT = "<dd" + "18d" + "36d" + "36d" + "18d" + "3d"
GAIN_TABLE_FOOTER_FMT = "<I"

# JTLQ binary format — mirrors
# core_cpp/include/jihad/control/q_normalised_three_loop_gain_table.hpp.
# Header layout matches JTLS / JGTB byte-for-byte (32 bytes); per-anchor
# record is 72 bytes (9 doubles: mach + altitude_m + 4 q-invariant gains
# `k_*_star` + 3-axis `moment_max_star`). Magic distinguishes the format
# so a misrouted buffer fails the embedded loader's magic check (Rule #13).
Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC = 0x514C544A  # 'JTLQ' little-endian
Q_NORMALISED_THREE_LOOP_VERSION_MAJOR = 1
Q_NORMALISED_THREE_LOOP_VERSION_MINOR = 0
# Header struct (matches QNormalisedThreeLoopGainTableHeader): u32 magic,
# u16 major, u16 minor, u16 reserved0, u16 reserved1, u32 mach_count,
# u32 altitude_count, u32 anchor_count, u32 anchor_size_bytes, u32 reserved2.
# `<I HH HH I I I I I` = 4 + 2+2 + 2+2 + 4+4+4+4+4 = 32 bytes (struct layout
# verified bit-exact against the C++ static_assert via the JTLQ round-trip
# test in core_cpp/tests/test_q_normalised_three_loop_gain_table.cpp).
Q_NORMALISED_THREE_LOOP_HEADER_FMT = "<I HH HH I I I I I"
# Anchor struct (matches QNormalisedThreeLoopGainAnchor): 9 little-endian
# doubles (mach, altitude_m, k_a_star, k_q_star, k_d_star, k_roll_star,
# moment_max_star[0..2]) = 72 bytes.
Q_NORMALISED_THREE_LOOP_ANCHOR_FMT = "<9d"
Q_NORMALISED_THREE_LOOP_FOOTER_FMT = "<I"

# JTLS binary format — mirrors
# core_cpp/include/jihad/control/three_loop_gain_table.hpp (J-GS.1.2 format,
# writer landed J-FIX-AUDIT-2026-06-29 Finding #7 / Rule #96 multi-variant clause). The CLASSICAL
# Garnell three-loop sibling of JTLQ: each anchor stores the PHYSICAL gains
# (k_a, k_q, k_d, k_roll) + 3-axis moment_max rather than the q-invariant
# `k_*_star`. Header is byte-identical to JGTB / JTLQ / JPID (32 bytes);
# per-anchor record is 72 bytes (9 doubles = mach + altitude_m + 4 gains +
# 3-axis moment_max — same SIZE as JTLQ, different SEMANTICS). Magic
# distinguishes the format so a misrouted buffer fails the embedded loader's
# magic check (Rule #13). 'JTLS' little-endian = 0x534C544A. Without this
# writer the classical three-loop scheduled gain table could be loaded by the
# board (gain_table_loader.cpp::parse_three_loop_gain_table) + accepted by the
# burn pipeline (_GAIN_TABLE_ACCEPTED_MAGICS) but could NEVER be PRODUCED —
# the Rule #96 multi-variant gap: the variant was claimed "wired" while its
# producer leg was missing.
THREE_LOOP_GAIN_TABLE_MAGIC = 0x534C544A  # 'JTLS' little-endian
THREE_LOOP_GAIN_TABLE_VERSION_MAJOR = 1
THREE_LOOP_GAIN_TABLE_VERSION_MINOR = 0
# Header struct (matches ThreeLoopGainTableHeader): u32 magic, u16 major,
# u16 minor, u16 reserved0, u16 reserved1, u32 mach_count, u32 altitude_count,
# u32 anchor_count, u32 anchor_size_bytes, u32 reserved2 = 32 bytes.
THREE_LOOP_HEADER_FMT = "<I HH HH I I I I I"
# Anchor struct (matches ThreeLoopGainAnchor): 9 little-endian doubles
# (mach, altitude_m, k_a, k_q, k_d, k_roll, moment_max[roll/pitch/yaw]) = 72 B.
THREE_LOOP_ANCHOR_FMT = "<9d"
THREE_LOOP_FOOTER_FMT = "<I"

# JPID binary format — mirrors
# core_cpp/include/jihad/control/pid_cascade_gain_table.hpp.
# Header layout matches JGTB / JTLS / JTLQ byte-for-byte (32 bytes); per-anchor
# record is 112 bytes (14 doubles: mach + altitude_m + the 12 PID-cascade
# scalar gains in PidCascadeGainSet column order). Magic distinguishes the
# format so a misrouted buffer fails the embedded loader's magic check (Rule
# #13). 'JPID' little-endian = 0x4449504A.
PID_CASCADE_GAIN_TABLE_MAGIC = 0x4449504A  # 'JPID' little-endian
PID_CASCADE_GAIN_TABLE_VERSION_MAJOR = 1
PID_CASCADE_GAIN_TABLE_VERSION_MINOR = 0
PID_CASCADE_HEADER_FMT = "<I HH HH I I I I I"
# Anchor struct (matches PidCascadeGainAnchor): 14 little-endian doubles
# (mach, altitude_m, then the 12 gains kp/ki/kd × {pitch,yaw,roll} +
# k_att × {pitch,yaw,roll}) = 112 bytes.
PID_CASCADE_ANCHOR_FMT = "<14d"
PID_CASCADE_FOOTER_FMT = "<I"


# ── grid parsing ────────────────────────────────────────────────────────────
def parse_float_grid(raw: str, *, label: str) -> list[float]:
    """Parse a comma-separated grid of floats into a sorted list.

    Sorting + de-dup happen in the batch designer's ``_validate_grid``;
    here we only convert + reject empty/invalid tokens (clean argparse error).
    """
    tokens = [t.strip() for t in raw.split(",") if t.strip()]
    if not tokens:
        raise argparse.ArgumentTypeError(
            f"{label}: expected ≥ 1 comma-separated number, got {raw!r}")
    try:
        return [float(t) for t in tokens]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"{label}: non-numeric token in {raw!r}: {exc}") from exc


# ── LQR-only binary writer (matches gain_table.hpp on-disk layout) ──────────
def pack_lqr_schedule_to_bytes(schedule: Any) -> bytes:
    """Pack an LQR ``GainScheduleData`` into the ``JGTB`` binary format.

    Mirrors ``tools/pack_gain_table.py::pack_json_to_bytes`` for the LQR
    payload shape produced by ``schedule_to_json_dict``. Skips anchors with
    ``design_error`` set (the binary format has no failure slot — the
    embedded loader expects every anchor populated). If ANY anchor failed,
    the binary is NOT emitted; the caller falls back to JSON-only.
    """
    if schedule.controller_kind != "lqr":
        raise ValueError(
            f"binary emission supported for LQR only, got {schedule.controller_kind!r}"
        )
    if schedule.failure_count > 0:
        raise ValueError(
            f"binary emission requires every anchor to succeed; "
            f"{schedule.failure_count}/{len(schedule.anchors)} failed — "
            "write JSON sidecar only")

    anchors = schedule.anchors
    expected = schedule.mach_count * schedule.altitude_count
    if len(anchors) != expected:
        raise ValueError(
            f"anchor count drift: header {schedule.mach_count}×{schedule.altitude_count}"
            f" = {expected}, got {len(anchors)}")
    vehicle_id_bytes = str(schedule.preset_id).encode("utf-8")
    if not vehicle_id_bytes or len(vehicle_id_bytes) > 63:
        raise ValueError("preset_id must encode to 1..63 UTF-8 bytes for JGTB v2")
    try:
        source_digest = bytes.fromhex(schedule.design_source_sha256)
    except (TypeError, ValueError) as exc:
        raise ValueError("design_source_sha256 must be 64 lowercase hex characters") from exc
    if len(source_digest) != 32 or not any(source_digest):
        raise ValueError("design_source_sha256 must be a non-zero SHA-256 digest")

    header_bytes = struct.pack(
        GAIN_TABLE_HEADER_FMT,
        GAIN_TABLE_MAGIC,
        GAIN_TABLE_VERSION_MAJOR,
        GAIN_TABLE_VERSION_MINOR,
        GAIN_TABLE_STATE_DIM,
        GAIN_TABLE_INPUT_DIM,
        schedule.mach_count,
        schedule.altitude_count,
        len(anchors),
        struct.calcsize(GAIN_TABLE_ANCHOR_FMT),
        int(bool(schedule.design_params.get("include_aero_stiffness", False))),
        float(schedule.design_params["dt"]),
        source_digest,
        vehicle_id_bytes + b"\0",
        1,  # attitude unit: rad
        2,  # rate unit: rad/s
        3,  # input unit: N*m
        1,  # state frame: body FRD
        1,  # input frame: body FRD
        1,  # discretization: forward Euler
        1,  # state order: attitude error then body rate
        1,  # schedule axes: Mach then altitude_m
        math.radians(float(schedule.design_params["delta_max_deg"])),
    )

    body = bytearray()
    for idx, a in enumerate(anchors):
        if a.K is None or a.P is None or a.A is None or a.B is None:
            raise ValueError(f"anchor[{idx}] missing K/P/A/B (preset bug)")
        if len(a.K) != GAIN_TABLE_INPUT_DIM or any(
                len(row) != GAIN_TABLE_STATE_DIM for row in a.K):
            raise ValueError(
                f"anchor[{idx}].K shape != ({GAIN_TABLE_INPUT_DIM}, "
                f"{GAIN_TABLE_STATE_DIM})")
        if len(a.P) != GAIN_TABLE_STATE_DIM or any(
                len(row) != GAIN_TABLE_STATE_DIM for row in a.P):
            raise ValueError(
                f"anchor[{idx}].P shape != ({GAIN_TABLE_STATE_DIM}, "
                f"{GAIN_TABLE_STATE_DIM})")
        if len(a.A) != GAIN_TABLE_STATE_DIM or any(
                len(row) != GAIN_TABLE_STATE_DIM for row in a.A):
            raise ValueError(f"anchor[{idx}].A shape != (6, 6)")
        if len(a.B) != GAIN_TABLE_STATE_DIM or any(
                len(row) != GAIN_TABLE_INPUT_DIM for row in a.B):
            raise ValueError(f"anchor[{idx}].B shape != (6, 3)")
        if a.moment_max is None or len(a.moment_max) != 3 or any(
                not (float(v) > 0.0) for v in a.moment_max):
            raise ValueError(f"anchor[{idx}].moment_max must be 3 positive N*m values")
        K_flat = [float(v) for row in a.K for v in row]
        P_flat = [float(v) for row in a.P for v in row]
        A_flat = [float(v) for row in a.A for v in row]
        B_flat = [float(v) for row in a.B for v in row]
        body.extend(struct.pack(
            GAIN_TABLE_ANCHOR_FMT,
            float(a.mach), float(a.altitude_m),
            *K_flat, *P_flat, *A_flat, *B_flat,
            *[float(v) for v in a.moment_max],
        ))

    crc = zlib.crc32(header_bytes + bytes(body)) & 0xFFFFFFFF
    footer_bytes = struct.pack(GAIN_TABLE_FOOTER_FMT, crc)
    return bytes(header_bytes) + bytes(body) + bytes(footer_bytes)


# ── JTLS binary writer (matches three_loop_gain_table.hpp) ──────────────────
def pack_three_loop_schedule_to_bytes(schedule: Any) -> bytes:
    """Pack a CLASSICAL Garnell three-loop ``GainScheduleData`` into the
    ``JTLS`` binary format (J-FIX-AUDIT-2026-06-29 Finding #7 / Rule #96).

    The JTLS format stores the PHYSICAL three-loop gains per anchor
    (``k_a`` / ``k_q`` / ``k_d`` / ``k_roll`` + 3-axis ``moment_max``) — the
    embedded loader (``load_three_loop_gain_table`` +
    ``ThreeLoopScheduler::params_at``) consumes them directly (no q-divide,
    unlike the JTLQ q-invariant sibling). This is the missing producer leg of
    the Rule #96 multi-variant gain-table network: the board loader
    (gain_table_loader.cpp::parse_three_loop_gain_table) + the burn pipeline
    (_GAIN_TABLE_ACCEPTED_MAGICS) already accept JTLS, but until this writer
    landed a classical three-loop schedule could be designed (JSON sidecar)
    yet never PRODUCED as a binary → never reach the board.

    Format: 32-byte header (magic = 0x534C544A) + N × 72-byte anchors
    + 4-byte CRC32 footer (IEEE 802.3 polynomial, zlib-compatible).
    Byte-twin of ``pack_q_normalised_three_loop_to_bytes`` — only the magic,
    the per-anchor semantics (physical ``k_*`` vs q-invariant ``k_*_star``),
    and the ``controller_kind`` gate differ.

    Rejects (Rule #38 fail-loud) when:
      * ``controller_kind`` != "three-loop" (wrong format — q-normalised goes
        through the JTLQ writer)
      * any anchor has ``design_error`` set (embedded loader expects every
        anchor populated — partial failure → JSON-only)
      * any physical field (``k_a`` / ``k_q`` / ``k_d`` / ``k_roll``) is
        ``None`` (designer population bug — don't silently emit garbage zeros)
      * the anchor row-major length mismatches ``mach_count × altitude_count``
    """
    if schedule.controller_kind != "three-loop":
        raise ValueError(
            f"JTLS binary emission requires controller_kind "
            f"'three-loop', got {schedule.controller_kind!r}"
        )
    if schedule.failure_count > 0:
        raise ValueError(
            f"JTLS binary emission requires every anchor to succeed; "
            f"{schedule.failure_count}/{len(schedule.anchors)} failed — "
            "write JSON sidecar only")

    anchors = schedule.anchors
    expected = schedule.mach_count * schedule.altitude_count
    if len(anchors) != expected:
        raise ValueError(
            f"anchor count drift: header {schedule.mach_count}×"
            f"{schedule.altitude_count} = {expected}, got {len(anchors)}")

    header_bytes = struct.pack(
        THREE_LOOP_HEADER_FMT,
        THREE_LOOP_GAIN_TABLE_MAGIC,
        THREE_LOOP_GAIN_TABLE_VERSION_MAJOR,
        THREE_LOOP_GAIN_TABLE_VERSION_MINOR,
        0,  # reserved0 — was JGTB state_dim (N/A for scalar 3-loop)
        0,  # reserved1 — was JGTB input_dim
        schedule.mach_count,
        schedule.altitude_count,
        len(anchors),
        struct.calcsize(THREE_LOOP_ANCHOR_FMT),
        0,  # reserved2 — padding to 32 bytes
    )

    body = bytearray()
    for idx, a in enumerate(anchors):
        ka = getattr(a, "k_a", None)
        kq = getattr(a, "k_q", None)
        kd = getattr(a, "k_d", None)
        kroll = getattr(a, "k_roll", None)
        if None in (ka, kq, kd, kroll):
            missing = [
                name for name, val in (
                    ("k_a", ka), ("k_q", kq), ("k_d", kd), ("k_roll", kroll),
                ) if val is None
            ]
            raise ValueError(
                f"anchor[{idx}] missing physical three-loop field(s): "
                f"{missing} — design_three_loop_schedule is expected to "
                "populate k_a/k_q/k_d/k_roll on every successful anchor")
        mm = getattr(a, "moment_max", None)
        if mm is None or len(mm) != 3:
            raise ValueError(
                f"anchor[{idx}] missing 3-axis moment_max (got {mm!r})")
        body.extend(struct.pack(
            THREE_LOOP_ANCHOR_FMT,
            float(a.mach), float(a.altitude_m),
            float(ka), float(kq), float(kd), float(kroll),
            float(mm[0]), float(mm[1]), float(mm[2]),
        ))

    crc = zlib.crc32(header_bytes + bytes(body)) & 0xFFFFFFFF
    footer_bytes = struct.pack(THREE_LOOP_FOOTER_FMT, crc)
    return bytes(header_bytes) + bytes(body) + bytes(footer_bytes)


# ── JTLQ binary writer (matches q_normalised_three_loop_gain_table.hpp) ─────
def pack_q_normalised_three_loop_to_bytes(schedule: Any) -> bytes:
    """Pack a q-normalised three-loop ``GainScheduleData`` into the ``JTLQ``
    binary format (J-GS.QNORM.C).

    The JTLQ format is the q-INVARIANT sibling of JTLS: each anchor stores
    ``k_*_star = K_* * q_design`` rather than the physical ``K_*``, so the
    embedded loader (``load_q_normalised_three_loop_gain_table`` +
    ``QNormalisedThreeLoopScheduler::params_at``) recovers the physical
    gain at runtime by a single divide by the current measured
    ``q_dynamic_pa``. This flattens the schedule by ~50× across cruise /
    SAM / SRBM / HGV envelopes — the original motivation for the
    q-normalised refactor (see ``docs/Q_NORMALISED_SCHEDULER_DESIGN.md``).

    Format: 32-byte header (magic = 0x514C544A) + N × 72-byte anchors
    + 4-byte CRC32 footer (IEEE 802.3 polynomial, zlib-compatible).
    Mirrors ``pack_lqr_schedule_to_bytes`` line-for-line — only the magic,
    the anchor field count (9 doubles vs JGTB's 56), and the per-anchor
    semantics (q-invariant ``k_*_star`` vs physical ``K``/``P``) differ.

    Rejects (Rule #38 fail-loud) when:
      * ``controller_kind`` != "three-loop-q-normalised" (wrong format)
      * any anchor has ``design_error`` set (embedded loader expects every
        anchor populated — partial failure → JSON-only)
      * any q-invariant field (``k_a_star`` / ``k_q_star`` / ``k_d_star``
        / ``k_roll_star``) is ``None`` (Phase B wrapper population bug —
        don't silently emit garbage zeros)
      * the anchor row-major length mismatches ``mach_count × altitude_count``
    """
    if schedule.controller_kind != "three-loop-q-normalised":
        raise ValueError(
            f"JTLQ binary emission requires controller_kind "
            f"'three-loop-q-normalised', got {schedule.controller_kind!r}"
        )
    if schedule.failure_count > 0:
        raise ValueError(
            f"JTLQ binary emission requires every anchor to succeed; "
            f"{schedule.failure_count}/{len(schedule.anchors)} failed — "
            "write JSON sidecar only")

    anchors = schedule.anchors
    expected = schedule.mach_count * schedule.altitude_count
    if len(anchors) != expected:
        raise ValueError(
            f"anchor count drift: header {schedule.mach_count}×"
            f"{schedule.altitude_count} = {expected}, got {len(anchors)}")

    header_bytes = struct.pack(
        Q_NORMALISED_THREE_LOOP_HEADER_FMT,
        Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC,
        Q_NORMALISED_THREE_LOOP_VERSION_MAJOR,
        Q_NORMALISED_THREE_LOOP_VERSION_MINOR,
        0,  # reserved0 — was JGTB state_dim (N/A for scalar 3-loop)
        0,  # reserved1 — was JGTB input_dim
        schedule.mach_count,
        schedule.altitude_count,
        len(anchors),
        struct.calcsize(Q_NORMALISED_THREE_LOOP_ANCHOR_FMT),
        0,  # reserved2 — padding to 32 bytes
    )

    body = bytearray()
    for idx, a in enumerate(anchors):
        # Defensive read via getattr — Phase B is responsible for adding
        # ``k_*_star`` fields to ``GainScheduleAnchor`` and populating
        # them in ``design_three_loop_schedule_q_normalised``. If Phase B
        # has NOT landed yet (parallel-agent race), the fields are absent
        # and we fail loud rather than silently emitting zeros that the
        # embedded loader would happily accept (Rule #38 + Rule #36).
        ka_star = getattr(a, "k_a_star", None)
        kq_star = getattr(a, "k_q_star", None)
        kd_star = getattr(a, "k_d_star", None)
        kroll_star = getattr(a, "k_roll_star", None)
        if None in (ka_star, kq_star, kd_star, kroll_star):
            missing = [
                name for name, val in (
                    ("k_a_star", ka_star), ("k_q_star", kq_star),
                    ("k_d_star", kd_star), ("k_roll_star", kroll_star),
                ) if val is None
            ]
            raise ValueError(
                f"anchor[{idx}] missing q-invariant field(s): {missing} "
                "— Phase B `design_three_loop_schedule_q_normalised` is "
                "expected to populate k_a_star/k_q_star/k_d_star/k_roll_star "
                "on every successful anchor (see "
                "docs/Q_NORMALISED_SCHEDULER_DESIGN.md §B)"
            )
        # ``moment_max_star`` mirrors ``moment_max`` byte-for-byte —
        # Phase B may attach it as a new field or repurpose the existing
        # ``moment_max`` slot for the star-domain values when
        # ``controller_kind == "three-loop-q-normalised"``. Honour both.
        mm_star = getattr(a, "moment_max_star", None) or a.moment_max
        if mm_star is None or len(mm_star) != 3:
            raise ValueError(
                f"anchor[{idx}] missing 3-axis moment_max_star "
                f"(got {mm_star!r}) — Phase B wrapper bug")
        body.extend(struct.pack(
            Q_NORMALISED_THREE_LOOP_ANCHOR_FMT,
            float(a.mach), float(a.altitude_m),
            float(ka_star), float(kq_star),
            float(kd_star), float(kroll_star),
            float(mm_star[0]), float(mm_star[1]), float(mm_star[2]),
        ))

    crc = zlib.crc32(header_bytes + bytes(body)) & 0xFFFFFFFF
    footer_bytes = struct.pack(Q_NORMALISED_THREE_LOOP_FOOTER_FMT, crc)
    return bytes(header_bytes) + bytes(body) + bytes(footer_bytes)


# ── JPID binary writer (matches pid_cascade_gain_table.hpp) ─────────────────
def pack_pid_cascade_schedule_to_bytes(schedule: Any) -> bytes:
    """Pack a PID-cascade ``GainScheduleData`` into the ``JPID`` binary format
    (J-R-CTRL-1-WIRE-pid-cascade).

    The JPID format is the PID-cascade sibling of JTLS: each anchor stores the
    12 PID-cascade scalar gains (9 inner rate-loop PID + 3 outer attitude-loop
    P) so the embedded loader (``load_pid_cascade_gain_table`` +
    ``PidCascadeScheduler2D::gain_at``) recovers them by a straight memcpy at
    boot, no JSON parser required on the flight binary.

    Format: 32-byte header (magic = 0x4449504A) + N × 112-byte anchors +
    4-byte CRC32 footer (IEEE 802.3 polynomial, zlib-compatible). Mirrors
    ``pack_lqr_schedule_to_bytes`` line-for-line — only the magic, the anchor
    field count (14 doubles vs JGTB's 56), and the per-anchor semantics (the
    12 PID-cascade gains vs LQR's K/P) differ. The 12 gains are written in the
    ``PidCascadeGainSet`` column order the C++ struct expects.

    Rejects (Rule #38 fail-loud) when:
      * ``controller_kind`` != "pid-cascade" (wrong format)
      * any anchor has ``design_error`` set (embedded loader expects every
        anchor populated — partial failure → JSON-only)
      * any of the 12 gain fields is ``None`` (designer population bug — don't
        silently emit garbage zeros)
      * the anchor row-major length mismatches ``mach_count × altitude_count``
    """
    if schedule.controller_kind != "pid-cascade":
        raise ValueError(
            f"JPID binary emission requires controller_kind 'pid-cascade', "
            f"got {schedule.controller_kind!r}")
    if schedule.failure_count > 0:
        raise ValueError(
            f"JPID binary emission requires every anchor to succeed; "
            f"{schedule.failure_count}/{len(schedule.anchors)} failed — "
            "write JSON sidecar only")

    anchors = schedule.anchors
    expected = schedule.mach_count * schedule.altitude_count
    if len(anchors) != expected:
        raise ValueError(
            f"anchor count drift: header {schedule.mach_count}×"
            f"{schedule.altitude_count} = {expected}, got {len(anchors)}")

    header_bytes = struct.pack(
        PID_CASCADE_HEADER_FMT,
        PID_CASCADE_GAIN_TABLE_MAGIC,
        PID_CASCADE_GAIN_TABLE_VERSION_MAJOR,
        PID_CASCADE_GAIN_TABLE_VERSION_MINOR,
        0,  # reserved0 — was JGTB state_dim (N/A for scalar PID gains)
        0,  # reserved1 — was JGTB input_dim
        schedule.mach_count,
        schedule.altitude_count,
        len(anchors),
        struct.calcsize(PID_CASCADE_ANCHOR_FMT),
        0,  # reserved2 — padding to 32 bytes
    )

    # The 12 gains in PidCascadeGainSet column order (matches the C++
    # PidCascadeGainAnchor field order — Rule #14 cross-language parity).
    gain_fields = (
        "pid_kp_rate_pitch", "pid_ki_rate_pitch", "pid_kd_rate_pitch",
        "pid_kp_rate_yaw", "pid_ki_rate_yaw", "pid_kd_rate_yaw",
        "pid_kp_rate_roll", "pid_ki_rate_roll", "pid_kd_rate_roll",
        "pid_k_att_pitch", "pid_k_att_yaw", "pid_k_att_roll",
    )

    body = bytearray()
    for idx, a in enumerate(anchors):
        gains = [getattr(a, name, None) for name in gain_fields]
        missing = [name for name, val in zip(gain_fields, gains) if val is None]
        if missing:
            raise ValueError(
                f"anchor[{idx}] missing PID gain field(s): {missing} — "
                "design_pid_schedule is expected to populate all 12 gains on "
                "every successful anchor")
        body.extend(struct.pack(
            PID_CASCADE_ANCHOR_FMT,
            float(a.mach), float(a.altitude_m),
            *[float(v) for v in gains],
        ))

    crc = zlib.crc32(header_bytes + bytes(body)) & 0xFFFFFFFF
    footer_bytes = struct.pack(PID_CASCADE_FOOTER_FMT, crc)
    return bytes(header_bytes) + bytes(body) + bytes(footer_bytes)


# ── design dispatch ─────────────────────────────────────────────────────────
def build_schedule(args: argparse.Namespace):
    """Call the appropriate ``design_*_schedule`` based on ``args.controller``."""
    # Imported here to avoid forcing m13_py at module load (so --help works
    # even when the pybind module is unavailable — Rule #13 narrow import).
    from m13_py.server import controls_design as cd  # noqa: PLC0415

    common: dict[str, Any] = {
        "preset_id": args.rocket,
        "mach_grid": args.mach_grid,
        "altitude_grid_m": args.alt_grid,
    }
    # ``--q-normalised`` is an orthogonal modifier that swaps the classical
    # three-loop designer for its q-invariant sibling. The
    # --q-normalised/--controller compatibility check happens in main()
    # right after argparse (exits 2 cleanly via parser.error); here we
    # only handle the design dispatch path (Phase B wrapper presence is
    # a design-time failure → exit 3 via main()'s RuntimeError catch).
    if args.q_normalised:
        # Phase B (parallel) is expected to add
        # ``design_three_loop_schedule_q_normalised`` to controls_design.py.
        # If it hasn't landed yet we raise RuntimeError → caught by
        # main() → exit 3 (total design failure) with a clear message.
        designer = getattr(cd, "design_three_loop_schedule_q_normalised", None)
        if designer is None:
            raise RuntimeError(
                "design_three_loop_schedule_q_normalised not found in "
                "py_glue/m13_py/server/controls_design.py — Phase B of the "
                "q-normalised rollout has not landed yet (J-GS.QNORM.B). "
                "See docs/Q_NORMALISED_SCHEDULER_DESIGN.md §Phase B.")
        return designer(**common)
    if args.controller == "lqr":
        return cd.design_lqr_schedule(
            **common,
            dt=args.dt,
            q_attitude=args.q_attitude,
            q_rate=args.q_rate,
            r_scale=args.r_scale,
        )
    if args.controller == "three-loop":
        return cd.design_three_loop_schedule(**common)
    if args.controller == "pid-cascade":
        return cd.design_pid_schedule(**common)
    if args.controller == "h-infinity":
        return cd.design_hinf_schedule(
            **common,
            dt=args.dt,
            q_attitude=args.q_attitude,
            q_rate=args.q_rate,
            r_scale=args.r_scale,
        )
    raise argparse.ArgumentTypeError(
        f"unknown controller {args.controller!r} (expected one of "
        f"{', '.join(SUPPORTED_CONTROLLERS)})")


# ── output paths ────────────────────────────────────────────────────────────
def resolve_output_dir(args: argparse.Namespace) -> Path:
    """Resolve where ``gain_table.{json,bin}`` go.

    Defaults to ``web/public/data/rocket_models/<rocket>/`` so the schedule
    sits beside the rocket's other catalog artefacts.
    """
    if args.output_dir:
        return Path(args.output_dir).resolve()
    return ROOT / "web" / "public" / "data" / "rocket_models" / args.rocket


def print_summary(schedule: Any, *, dry_run: bool, out_dir: Path) -> None:
    """Human-readable + machine-parseable summary on stdout."""
    json_doc = {
        "preset_id": schedule.preset_id,
        "controller_kind": schedule.controller_kind,
        "mach_axis": schedule.mach_axis,
        "altitude_axis_m": schedule.altitude_axis_m,
        "anchor_count": len(schedule.anchors),
        "success_count": schedule.success_count,
        "failure_count": schedule.failure_count,
        "derived_at": schedule.derived_at_iso,
        "derived_from": schedule.derived_from,
        "design_params": schedule.design_params,
        "output_dir": str(out_dir) if not dry_run else None,
        "dry_run": dry_run,
    }
    print(json.dumps(json_doc, indent=2))


# ── CLI entry point ─────────────────────────────────────────────────────────
def build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="build_gain_schedule.py",
        description=(
            "Build a per-rocket Mach × altitude gain schedule by re-deriving "
            "each anchor from the rocket's OWN aero CSVs (Rule #18). Emits a "
            "JSON sidecar (always) + a packed binary (LQR only)."),
        epilog=(
            "Example:\n"
            "  PYTHONPATH=py_glue python3 tools/build_gain_schedule.py \\\n"
            "    --rocket Qabthah1 --controller lqr \\\n"
            "    --mach-grid 0.5,1.0,1.5,2.0,3.0 --alt-grid 0,5000,10000,20000"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--rocket", required=True,
                   help="preset id (must exist in the rocket_models catalog)")
    p.add_argument("--controller", required=True, choices=SUPPORTED_CONTROLLERS,
                   help="which controller family to design a schedule for")
    p.add_argument("--mach-grid", required=True, type=str,
                   help="comma-separated ascending Mach grid, e.g. 0.5,1.0,1.5")
    p.add_argument("--alt-grid", required=True, type=str,
                   help="comma-separated ascending altitude grid in METERS, "
                        "e.g. 0,5000,10000,20000")
    p.add_argument("--output-dir", type=str, default=None,
                   help="output directory; defaults to "
                        "web/public/data/rocket_models/<rocket>/")
    # Design knobs (mirror the batch wrappers' kwargs).
    p.add_argument("--dt", type=float, default=0.01,
                   help="LQR / H∞ discretisation step (s)")
    p.add_argument("--q-attitude", type=float, default=2.0,
                   help="LQR / H∞ Q diagonal entry for the 3 attitude states")
    p.add_argument("--q-rate", type=float, default=0.1,
                   help="LQR / H∞ Q diagonal entry for the 3 body-rate states")
    p.add_argument("--r-scale", type=float, default=None,
                   help="LQR / H∞ R diagonal scale. Defaults: LQR 0.1, H∞ 0.05.")
    p.add_argument(
        "--q-normalised", dest="q_normalised", action="store_true",
        help=(
            "(three-loop only) Use the q-NORMALISED scheduler design "
            "instead of the classical Garnell three-loop. Stores "
            "q-invariant factors (k_a*, k_q*, k_d*, k_roll*) so the runtime "
            "can divide by current q for ~50× smoother schedules in cruise / "
            "SAM / SRBM / HGV envelopes. Sets controller_kind to "
            "'three-loop-q-normalised' in the JSON sidecar and emits a "
            "'JTLQ' binary alongside (sibling of the 'JTLS' format). "
            "Incompatible with --controller {lqr,h-infinity} → exit 2."
        ),
    )
    p.add_argument("--dry-run", action="store_true",
                   help="don't write any files; print the summary JSON only")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_argparser()
    args = parser.parse_args(argv)

    # Convert the grid strings → list[float] (raises argparse error on bad input)
    try:
        args.mach_grid = parse_float_grid(args.mach_grid, label="--mach-grid")
        args.alt_grid = parse_float_grid(args.alt_grid, label="--alt-grid")
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
        return 2  # unreachable (parser.error calls sys.exit(2))

    # Pick the controller-specific default r_scale if the user didn't set one.
    if args.r_scale is None:
        args.r_scale = 0.05 if args.controller == "h-infinity" else 0.1

    # ``--q-normalised`` + non-three-loop combo → argparse error → exit 2.
    # Catching it HERE (right after parsing, before any design work) keeps
    # the rejection path well-defined: parser.error() prints to stderr +
    # calls sys.exit(2), which the test harness matches against the
    # canonical "invalid CLI args" exit code (Rule #13 fail-loud).
    if args.q_normalised and args.controller != "three-loop":
        parser.error(
            f"--q-normalised requires --controller three-loop, got "
            f"--controller {args.controller!r}. The q-normalised "
            "scheduler is a sibling of the Garnell three-loop autopilot "
            "(docs/Q_NORMALISED_SCHEDULER_DESIGN.md) and has no LQR / "
            "H∞ equivalent."
        )
        return 2  # unreachable

    # Design the schedule (per-anchor exceptions stay INSIDE the batch wrapper —
    # the wrapper returns them in design_error; only argparse/value errors at
    # this layer surface as Python exceptions).
    try:
        schedule = build_schedule(args)
    except ValueError as exc:
        # Invalid grid/knob — that's a CLI argument issue, exit 2.
        parser.error(str(exc))
        return 2  # unreachable
    except RuntimeError as exc:
        # Missing Phase B wrapper (or similar backend gap) — design pipeline
        # cannot run, so treat as total design failure (exit 3 per the
        # documented exit-code table at the top of this file).
        print(f"[build_gain_schedule] ERROR: {exc}", file=sys.stderr)
        return 3

    out_dir = resolve_output_dir(args)
    print_summary(schedule, dry_run=args.dry_run, out_dir=out_dir)

    # Determine the exit class up-front (Rule #38 — honest counts).
    if schedule.success_count == 0:
        print(f"[build_gain_schedule] ERROR: every anchor failed "
              f"({schedule.failure_count}/{len(schedule.anchors)})",
              file=sys.stderr)
        return 3

    if not args.dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        # JSON sidecar — always written when ≥ 1 anchor succeeded.
        from m13_py.server.controls_design import (  # noqa: PLC0415
            schedule_to_json_dict,
        )
        json_path = out_dir / "gain_table.json"
        json_doc = schedule_to_json_dict(schedule)
        json_path.write_text(json.dumps(json_doc, indent=2) + "\n",
                             encoding="utf-8")
        print(f"[build_gain_schedule] wrote {json_path} "
              f"({len(schedule.anchors)} anchors)", file=sys.stderr)

        # Binary emission — dispatch on the schedule's own controller_kind
        # rather than the CLI controller arg, because the q-normalised path
        # produces a "three-loop-q-normalised" schedule from a
        # --controller three-loop invocation (the --q-normalised modifier
        # swaps the designer). The JSON sidecar's controller_kind is the
        # single source of truth for which on-disk format applies.
        kind = schedule.controller_kind
        emitted_bin_path: Path | None = None
        if kind == "lqr" and schedule.failure_count == 0:
            bin_path = out_dir / "gain_table.bin"
            blob = pack_lqr_schedule_to_bytes(schedule)
            bin_path.write_bytes(blob)
            emitted_bin_path = bin_path
            print(f"[build_gain_schedule] wrote {bin_path} "
                  f"({len(blob)} bytes, JGTB)", file=sys.stderr)
        elif kind == "three-loop-q-normalised" and schedule.failure_count == 0:
            bin_path = out_dir / "gain_table.bin"
            blob = pack_q_normalised_three_loop_to_bytes(schedule)
            bin_path.write_bytes(blob)
            emitted_bin_path = bin_path
            print(f"[build_gain_schedule] wrote {bin_path} "
                  f"({len(blob)} bytes, JTLQ)", file=sys.stderr)
        elif kind == "three-loop" and schedule.failure_count == 0:
            # J-FIX-AUDIT-2026-06-29 (Finding #7 / Rule #96): the classical
            # Garnell three-loop now packs to JTLS — closes the multi-variant
            # producer gap (loader + burn pipeline already accepted JTLS).
            bin_path = out_dir / "gain_table.bin"
            blob = pack_three_loop_schedule_to_bytes(schedule)
            bin_path.write_bytes(blob)
            emitted_bin_path = bin_path
            print(f"[build_gain_schedule] wrote {bin_path} "
                  f"({len(blob)} bytes, JTLS)", file=sys.stderr)
        elif kind == "pid-cascade" and schedule.failure_count == 0:
            bin_path = out_dir / "gain_table.bin"
            blob = pack_pid_cascade_schedule_to_bytes(schedule)
            bin_path.write_bytes(blob)
            emitted_bin_path = bin_path
            print(f"[build_gain_schedule] wrote {bin_path} "
                  f"({len(blob)} bytes, JPID)", file=sys.stderr)
        elif kind in ("lqr", "three-loop", "three-loop-q-normalised", "pid-cascade"):
            print(f"[build_gain_schedule] skipping binary: "
                  f"{schedule.failure_count} anchors failed", file=sys.stderr)
        else:
            print(f"[build_gain_schedule] skipping binary: no packed format "
                  f"yet for controller_kind={kind!r} (JHIF lands in "
                  "J-GS.1.3)", file=sys.stderr)

        # Bind the human-readable design evidence to the exact executable
        # artifact.  The binary is deliberately emitted after the JSON so
        # partial/failed designs can still retain diagnostics; once a binary
        # exists, rewrite the sidecar atomically at the logical transaction
        # boundary with its SHA-256.  Without this step a freshly generated
        # table immediately fails the Rule #14/#67 parity gate.
        if emitted_bin_path is not None:
            json_doc["sha256"] = hashlib.sha256(
                emitted_bin_path.read_bytes()).hexdigest()
            json_path.write_text(json.dumps(json_doc, indent=2) + "\n",
                                 encoding="utf-8")

    if schedule.failure_count > 0:
        print(f"[build_gain_schedule] WARNING: partial failure "
              f"({schedule.failure_count}/{len(schedule.anchors)} anchors "
              "failed — see design_error field per anchor in JSON sidecar)",
              file=sys.stderr)
        return 4

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
