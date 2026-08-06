#!/usr/bin/env python3
"""R7.3.2 — Gain Table Binary Packer.

Translates the R7.3.1 JSON gain table into the on-disk binary format
consumed by ``jihad::control::load_gain_table`` (C++) and embedded
into the flight binary.

The binary layout is the single source of truth for the on-disk
format and is described in:

  * ``core_cpp/include/jihad/control/gain_table.hpp`` — the C++ POD
    structs and static_asserts that lock the size.
  * ``docs/system/GAIN_TABLE_SCHEMA.md`` §3 — human-readable spec.

This packer's job is to be a tiny, deterministic Python writer that
matches that layout byte-for-byte. The output is verified by:

  1. ``test_gain_table_packer.py::test_packed_binary_loads_in_cpp``
     — pack here, load via pybind11 C++ loader, expect Ok.
  2. ``test_gain_table_packer.py::test_packed_matrices_match_json``
     — pack here, unpack here, expect bit-identical K/P matrices vs
     the source JSON.

Workflow
========

Typical use is `--write` mode in a build script or developer shell::

    python tools/pack_gain_table.py \\
        --input  data/gain_tables/lqr_attitude_default.json \\
        --output data/gain_tables/lqr_attitude_default.bin

CI gate uses `--check` to verify the on-disk binary stays in sync
with its source JSON (anyone editing the JSON without regenerating
the binary trips this gate before merge)::

    python tools/pack_gain_table.py \\
        --input  data/gain_tables/lqr_attitude_default.json \\
        --output data/gain_tables/lqr_attitude_default.bin \\
        --check

Exit codes::

    0  binary written / matches on-disk file
    1  invalid input JSON / drift detected in --check mode

@req SR-CTL-GAIN-TABLE-002 — R7.3.2 / P1c.2
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import zlib
from pathlib import Path
from typing import List

# Format constants — must mirror core_cpp/include/jihad/control/gain_table.hpp
GAIN_TABLE_MAGIC = 0x4254474A  # 'JGTB' little-endian
GAIN_TABLE_VERSION_MAJOR = 2
GAIN_TABLE_VERSION_MINOR = 0
STATE_DIM = 6
INPUT_DIM = 3

# struct.pack format strings (all little-endian via '<' prefix).
# JGTB v2 header: fixed 160-byte little-endian execution contract.
HEADER_FMT = "<I HH HH I I I I I d 32s 64s 8H d"
HEADER_SIZE = struct.calcsize(HEADER_FMT)
assert HEADER_SIZE == 160, f"HEADER_SIZE drift: {HEADER_SIZE}"

# Anchor layout: axes + K/P + exact discrete A/B + moment authority.
ANCHOR_FMT = "<dd" + "18d" + "36d" + "36d" + "18d" + "3d"
ANCHOR_SIZE = struct.calcsize(ANCHOR_FMT)
assert ANCHOR_SIZE == 904, f"ANCHOR_SIZE drift: {ANCHOR_SIZE}"

# Footer layout (4 bytes): I (CRC32)
FOOTER_FMT = "<I"
FOOTER_SIZE = struct.calcsize(FOOTER_FMT)


# ---------------------------------------------------------------------------
# JSON → binary
# ---------------------------------------------------------------------------
def pack_json_to_bytes(json_payload: dict) -> bytes:
    """Render a R7.3.1 JSON document as the R7.3.2 binary blob.

    The payload is validated only loosely here — the schema gate at
    ``tools/dare_offline_runner.py`` is the authoritative checker.
    This function trusts that ``json_payload`` carries the expected
    shape and raises ``KeyError`` / ``ValueError`` on obviously
    malformed input.
    """
    # Schema sanity
    if json_payload.get("schema_id") != "jihad.gnc.lqr_attitude_gain_table":
        raise ValueError(
            f"Unexpected schema_id: {json_payload.get('schema_id')!r}"
        )
    if json_payload.get("state_dim") != STATE_DIM:
        raise ValueError(
            f"state_dim must be {STATE_DIM}, got {json_payload.get('state_dim')}"
        )
    if json_payload.get("input_dim") != INPUT_DIM:
        raise ValueError(
            f"input_dim must be {INPUT_DIM}, got {json_payload.get('input_dim')}"
        )

    mach_count = len(json_payload["mach_grid"])
    altitude_count = len(json_payload["altitude_grid_m"])
    anchors = json_payload["anchors"]
    if len(anchors) != mach_count * altitude_count:
        raise ValueError(
            f"anchor count mismatch: header {mach_count} × {altitude_count} "
            f"= {mach_count * altitude_count}, anchors={len(anchors)}"
        )
    vehicle_id = str(json_payload["vehicle_id"]).encode("utf-8")
    if not vehicle_id or len(vehicle_id) > 63:
        raise ValueError("vehicle_id must encode to 1..63 UTF-8 bytes")
    source_digest = bytes.fromhex(str(json_payload["design_source_sha256"]))
    if len(source_digest) != 32 or not any(source_digest):
        raise ValueError("design_source_sha256 must be a non-zero SHA-256")
    design_flags = int(bool(json_payload.get("include_aero_stiffness", False)))
    design_delta_max_rad = float(json_payload["design_delta_max_rad"])
    if not math.isfinite(design_delta_max_rad) or not (
            0.0 < design_delta_max_rad <= math.pi / 2.0):
        raise ValueError("design_delta_max_rad must be finite in (0, pi/2]")

    # Header
    header_bytes = struct.pack(
        HEADER_FMT,
        GAIN_TABLE_MAGIC,
        GAIN_TABLE_VERSION_MAJOR,
        GAIN_TABLE_VERSION_MINOR,
        STATE_DIM,
        INPUT_DIM,
        mach_count,
        altitude_count,
        len(anchors),
        ANCHOR_SIZE,
        design_flags,
        float(json_payload["dt_s"]),
        source_digest,
        vehicle_id + b"\0",
        1, 2, 3,  # rad, rad/s, N*m
        1, 1,     # body FRD state/input frames
        1,        # forward Euler
        1,        # attitude error then body rate
        1,        # Mach then altitude_m axes
        float(json_payload["design_delta_max_rad"]),
    )

    # Anchors (row-major: outer mach, inner altitude — same as JSON)
    body = bytearray()
    for idx, a in enumerate(anchors):
        K = a["K_matrix"]
        P = a["P_matrix"]
        A = a["A_matrix"]
        B = a["B_matrix"]
        moment_max = a["moment_max_nm"]
        if len(K) != INPUT_DIM or any(len(row) != STATE_DIM for row in K):
            raise ValueError(
                f"anchor[{idx}].K_matrix shape != ({INPUT_DIM}, {STATE_DIM})"
            )
        if len(P) != STATE_DIM or any(len(row) != STATE_DIM for row in P):
            raise ValueError(
                f"anchor[{idx}].P_matrix shape != ({STATE_DIM}, {STATE_DIM})"
            )
        if len(A) != STATE_DIM or any(len(row) != STATE_DIM for row in A):
            raise ValueError(f"anchor[{idx}].A_matrix shape != (6, 6)")
        if len(B) != STATE_DIM or any(len(row) != INPUT_DIM for row in B):
            raise ValueError(f"anchor[{idx}].B_matrix shape != (6, 3)")
        if len(moment_max) != INPUT_DIM or any(float(v) <= 0.0 for v in moment_max):
            raise ValueError(f"anchor[{idx}].moment_max_nm must be 3 positive values")

        # Flatten matrices row-major to match C++ array layout.
        K_flat = [float(v) for row in K for v in row]
        P_flat = [float(v) for row in P for v in row]
        A_flat = [float(v) for row in A for v in row]
        B_flat = [float(v) for row in B for v in row]

        body.extend(
            struct.pack(
                ANCHOR_FMT,
                float(a["mach"]),
                float(a["altitude_m"]),
                *K_flat,
                *P_flat,
                *A_flat,
                *B_flat,
                *[float(v) for v in moment_max],
            )
        )

    # CRC32 over header + body. zlib.crc32 is the same IEEE 802.3
    # polynomial (0xEDB88320, init/final 0xFFFFFFFF) implemented by
    # the C++ crc32_ieee in gain_table.cpp.
    crc = zlib.crc32(header_bytes + bytes(body)) & 0xFFFFFFFF
    footer_bytes = struct.pack(FOOTER_FMT, crc)

    return bytes(header_bytes) + bytes(body) + bytes(footer_bytes)


# ---------------------------------------------------------------------------
# Binary → Python (used by parity tests and `--report` mode)
# ---------------------------------------------------------------------------
def unpack_bytes_to_dict(blob: bytes) -> dict:
    """Inverse of `pack_json_to_bytes` — minimal, no validation.

    Returns a dict shaped like the R7.3.1 JSON anchors so tests can
    diff against the source document trivially. The CRC is verified
    here too — a bad CRC raises ``ValueError``.
    """
    if len(blob) < HEADER_SIZE + FOOTER_SIZE:
        raise ValueError(f"blob too small ({len(blob)} bytes)")

    (magic, ver_major, ver_minor, state_dim, input_dim,
     mach_count, altitude_count, anchor_count, anchor_size, design_flags,
     design_dt_s, source_digest, vehicle_raw, attitude_unit, rate_unit,
     input_unit, state_frame, input_frame, discretization, state_order,
     schedule_axes, design_delta_max_rad) = struct.unpack_from(HEADER_FMT, blob, 0)

    if magic != GAIN_TABLE_MAGIC:
        raise ValueError(f"bad magic: 0x{magic:08x}")
    if ver_major != GAIN_TABLE_VERSION_MAJOR:
        raise ValueError(f"unsupported version: {ver_major}.{ver_minor}")
    if state_dim != STATE_DIM or input_dim != INPUT_DIM:
        raise ValueError(
            f"unsupported dims: state={state_dim}, input={input_dim}"
        )
    if anchor_count != mach_count * altitude_count:
        raise ValueError(
            f"anchor_count mismatch: {anchor_count} != "
            f"{mach_count} × {altitude_count}"
        )

    expected_len = HEADER_SIZE + anchor_count * anchor_size + FOOTER_SIZE
    if len(blob) != expected_len:
        raise ValueError(
            f"length mismatch: expected {expected_len}, got {len(blob)}"
        )

    # Verify CRC before reading any anchor — corrupt files are caught early.
    crc_region = blob[: HEADER_SIZE + anchor_count * anchor_size]
    (stored_crc,) = struct.unpack_from(FOOTER_FMT, blob, len(crc_region))
    computed = zlib.crc32(crc_region) & 0xFFFFFFFF
    if computed != stored_crc:
        raise ValueError(
            f"CRC mismatch: stored=0x{stored_crc:08x}, computed=0x{computed:08x}"
        )

    anchors: List[dict] = []
    for i in range(anchor_count):
        offset = HEADER_SIZE + i * anchor_size
        unpacked = struct.unpack_from(ANCHOR_FMT, blob, offset)
        mach, altitude_m = unpacked[0], unpacked[1]
        K_flat = unpacked[2 : 2 + INPUT_DIM * STATE_DIM]
        P_start = 2 + INPUT_DIM * STATE_DIM
        A_start = P_start + STATE_DIM * STATE_DIM
        B_start = A_start + STATE_DIM * STATE_DIM
        M_start = B_start + STATE_DIM * INPUT_DIM
        P_flat = unpacked[P_start:A_start]
        A_flat = unpacked[A_start:B_start]
        B_flat = unpacked[B_start:M_start]
        moment_max = unpacked[M_start:M_start + INPUT_DIM]
        K = [list(K_flat[r * STATE_DIM:(r + 1) * STATE_DIM])
             for r in range(INPUT_DIM)]
        P = [list(P_flat[r * STATE_DIM:(r + 1) * STATE_DIM])
             for r in range(STATE_DIM)]
        A = [list(A_flat[r * STATE_DIM:(r + 1) * STATE_DIM])
             for r in range(STATE_DIM)]
        B = [list(B_flat[r * INPUT_DIM:(r + 1) * INPUT_DIM])
             for r in range(STATE_DIM)]
        anchors.append({
            "mach": mach,
            "altitude_m": altitude_m,
            "K_matrix": K,
            "P_matrix": P,
            "A_matrix": A,
            "B_matrix": B,
            "moment_max_nm": list(moment_max),
        })

    return {
        "magic": magic,
        "version_major": ver_major,
        "version_minor": ver_minor,
        "state_dim": state_dim,
        "input_dim": input_dim,
        "mach_count": mach_count,
        "altitude_count": altitude_count,
        "anchor_count": anchor_count,
        "anchor_size_bytes": anchor_size,
        "design_dt_s": design_dt_s,
        "design_source_sha256": source_digest.hex(),
        "vehicle_id": vehicle_raw.split(b"\0", 1)[0].decode("utf-8"),
        "attitude_unit": attitude_unit,
        "rate_unit": rate_unit,
        "input_unit": input_unit,
        "state_frame": state_frame,
        "input_frame": input_frame,
        "discretization": discretization,
        "state_order": state_order,
        "schedule_axes": schedule_axes,
        "design_flags": design_flags,
        "include_aero_stiffness": bool(design_flags & 1),
        "design_delta_max_rad": design_delta_max_rad,
        "stored_crc": stored_crc,
        "anchors": anchors,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="R7.3.2 — Gain Table Binary Packer.",
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Path to the R7.3.1 JSON gain table.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Path to write the binary blob.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Pack the input in memory and compare against the on-disk "
            "output file. Exits 1 if the regenerated bytes differ."
        ),
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress output.",
    )
    args = parser.parse_args(argv)

    if not args.input.is_file():
        print(f"ERROR: input not found: {args.input}", file=sys.stderr)
        return 1

    try:
        json_payload = json.loads(args.input.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"ERROR: malformed JSON {args.input}: {exc}", file=sys.stderr)
        return 1

    try:
        fresh = pack_json_to_bytes(json_payload)
    except (KeyError, ValueError) as exc:
        print(f"ERROR: pack failed: {exc}", file=sys.stderr)
        return 1

    if args.check:
        if not args.output.is_file():
            print(
                f"ERROR: --check requires existing {args.output}",
                file=sys.stderr,
            )
            return 1
        on_disk = args.output.read_bytes()
        if fresh != on_disk:
            print(
                f"DRIFT: regenerated bytes differ from {args.output}. "
                f"Re-run without --check to update.",
                file=sys.stderr,
            )
            print(
                f"  expected (regenerated): {len(fresh)} bytes",
                file=sys.stderr,
            )
            print(
                f"  found    (on-disk):     {len(on_disk)} bytes",
                file=sys.stderr,
            )
            return 1
        if not args.quiet:
            print(f"OK: {args.output} matches the regenerated binary.")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(fresh)
    if not args.quiet:
        n = json_payload.get("anchor_count") or len(json_payload["anchors"])
        json_size = args.input.stat().st_size
        bin_size = len(fresh)
        print(
            f"==> Wrote {n} anchor(s) → {args.output} "
            f"({bin_size} bytes, {json_size / bin_size:.1f}× smaller than JSON)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
