"""Tests for ``tools/pack_gain_table.py`` — R7.3.2.

Four layers of coverage:

  1. JSON → binary → Python unpack round-trip — every matrix entry
     survives the conversion bit-for-bit. This is the contract that
     lets ``jihad::control::load_gain_table`` (the C++ flight-binary
     loader, exercised by GTests in ``core_cpp/tests/test_gain_table.cpp``)
     trust whatever the packer writes.
  2. Format constants stay in sync with the C++ header — the packer's
     `HEADER_SIZE`, `ANCHOR_SIZE`, magic, and version MUST match
     ``core_cpp/include/jihad/control/gain_table.hpp`` exactly.
  3. CRC32 matches `zlib.crc32` (which is the same IEEE 802.3 polynomial
     the C++ side uses).
  4. `--check` drift gate fires when the JSON moves but the binary
     doesn't.

@req SR-CTL-GAIN-TABLE-002 — R7.3.2
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import tools.pack_gain_table as packer  # noqa: E402


REFERENCE_JSON = ROOT / "data" / "gain_tables" / "lqr_attitude_default.json"
REFERENCE_BIN = ROOT / "data" / "gain_tables" / "lqr_attitude_default.bin"


# ---------------------------------------------------------------------------
# 1. Round-trip: JSON → bytes → unpacked dict
# ---------------------------------------------------------------------------
def _load_reference_json() -> dict:
    return json.loads(REFERENCE_JSON.read_text(encoding="utf-8"))


def test_round_trip_preserves_every_matrix_entry() -> None:
    """K and P matrices must come out bit-identical to the source JSON.

    This is the contract that justifies skipping the JSON in production
    — the binary blob is information-lossless modulo the volatile
    metadata (label, solver_iterations, residual_norm, converged) that
    the binary format deliberately drops.
    """
    src = _load_reference_json()
    blob = packer.pack_json_to_bytes(src)
    unpacked = packer.unpack_bytes_to_dict(blob)

    assert len(unpacked["anchors"]) == len(src["anchors"])
    for src_a, out_a in zip(src["anchors"], unpacked["anchors"]):
        assert out_a["mach"] == pytest.approx(src_a["mach"])
        assert out_a["altitude_m"] == pytest.approx(src_a["altitude_m"])
        for r in range(packer.INPUT_DIM):
            for c in range(packer.STATE_DIM):
                assert (
                    out_a["K_matrix"][r][c] == src_a["K_matrix"][r][c]
                ), f"K[{r}][{c}] drift at anchor M={src_a['mach']}"
        for r in range(packer.STATE_DIM):
            for c in range(packer.STATE_DIM):
                assert (
                    out_a["P_matrix"][r][c] == src_a["P_matrix"][r][c]
                ), f"P[{r}][{c}] drift at anchor M={src_a['mach']}"
                assert out_a["A_matrix"][r][c] == src_a["A_matrix"][r][c]
        for r in range(packer.STATE_DIM):
            for c in range(packer.INPUT_DIM):
                assert out_a["B_matrix"][r][c] == src_a["B_matrix"][r][c]
        assert out_a["moment_max_nm"] == src_a["moment_max_nm"]


def test_unpacked_header_matches_source() -> None:
    src = _load_reference_json()
    blob = packer.pack_json_to_bytes(src)
    unpacked = packer.unpack_bytes_to_dict(blob)

    assert unpacked["magic"] == packer.GAIN_TABLE_MAGIC
    assert unpacked["version_major"] == 2
    assert unpacked["version_minor"] == 0
    assert unpacked["state_dim"] == 6
    assert unpacked["input_dim"] == 3
    assert unpacked["mach_count"] == len(src["mach_grid"])
    assert unpacked["altitude_count"] == len(src["altitude_grid_m"])
    assert unpacked["anchor_count"] == len(src["anchors"])
    assert unpacked["anchor_size_bytes"] == 904
    assert unpacked["vehicle_id"] == src["vehicle_id"]
    assert unpacked["design_source_sha256"] == src["design_source_sha256"]
    assert unpacked["design_delta_max_rad"] == src["design_delta_max_rad"]
    assert unpacked["include_aero_stiffness"] is False


# ---------------------------------------------------------------------------
# 2. Format constants — locked against the C++ header.
# ---------------------------------------------------------------------------
def test_header_size_matches_cpp_struct() -> None:
    """The packer's HEADER_SIZE must match sizeof(GainTableHeader) on
    the C++ side. If anyone bumps the header layout, this test screams
    BEFORE the C++ static_assert fires at build time."""
    assert packer.HEADER_SIZE == 160, (
        "HEADER_SIZE drift — check sizeof(GainTableHeader) in "
        "core_cpp/include/jihad/control/gain_table.hpp"
    )


def test_anchor_size_matches_cpp_struct() -> None:
    assert packer.ANCHOR_SIZE == 904, (
        "ANCHOR_SIZE drift — check sizeof(GainTableAnchor) in "
        "core_cpp/include/jihad/control/gain_table.hpp"
    )


def test_magic_is_jgtb_little_endian() -> None:
    """'JGTB' on disk = little-endian uint32 0x4254474A."""
    assert packer.GAIN_TABLE_MAGIC == 0x4254474A
    raw = struct.pack("<I", packer.GAIN_TABLE_MAGIC)
    assert raw == b"JGTB"


def test_version_matches_cpp_header() -> None:
    assert packer.GAIN_TABLE_VERSION_MAJOR == 2
    assert packer.GAIN_TABLE_VERSION_MINOR == 0


# ---------------------------------------------------------------------------
# 3. CRC32 — IEEE 802.3, same as the C++ side's crc32_ieee.
# ---------------------------------------------------------------------------
def test_packer_crc_is_zlib_compatible() -> None:
    """Construct a minimal valid table and recompute the CRC by hand
    to lock the contract — anyone swapping the polynomial would break
    this immediately."""
    src = {
        "schema_id": "jihad.gnc.lqr_attitude_gain_table",
        "state_dim": 6,
        "input_dim": 3,
        "dt_s": 0.01,
        "vehicle_id": "test-vehicle",
        "design_source_sha256": "01" * 32,
        "design_delta_max_rad": 0.3490658503988659,
        "mach_grid": [1.0],
        "altitude_grid_m": [0.0],
        "anchors": [
            {
                "mach": 1.0,
                "altitude_m": 0.0,
                "K_matrix": [[float(v) for v in range(6)] for _ in range(3)],
                "P_matrix": [[float(v) for v in range(6)] for _ in range(6)],
                "A_matrix": [[float(r == c) for c in range(6)] for r in range(6)],
                "B_matrix": [[0.0 for _ in range(3)] for _ in range(6)],
                "moment_max_nm": [0.5, 5.0, 5.0],
            },
        ],
    }
    blob = packer.pack_json_to_bytes(src)

    crc_region = blob[: -packer.FOOTER_SIZE]
    (stored_crc,) = struct.unpack("<I", blob[-packer.FOOTER_SIZE:])
    expected_crc = zlib.crc32(crc_region) & 0xFFFFFFFF
    assert stored_crc == expected_crc


def test_unpack_rejects_corrupted_crc() -> None:
    src = _load_reference_json()
    blob = bytearray(packer.pack_json_to_bytes(src))
    # Flip a bit in the middle of an anchor — CRC must catch it.
    blob[packer.HEADER_SIZE + 100] ^= 0x01
    with pytest.raises(ValueError, match="CRC mismatch"):
        packer.unpack_bytes_to_dict(bytes(blob))


def test_unpack_rejects_bad_magic() -> None:
    src = _load_reference_json()
    blob = bytearray(packer.pack_json_to_bytes(src))
    blob[0:4] = b"\x00\x00\x00\x00"
    with pytest.raises(ValueError, match="bad magic"):
        packer.unpack_bytes_to_dict(bytes(blob))


def test_unpack_rejects_truncated_blob() -> None:
    src = _load_reference_json()
    blob = packer.pack_json_to_bytes(src)
    with pytest.raises(ValueError, match="length mismatch"):
        packer.unpack_bytes_to_dict(blob[:-1])


# ---------------------------------------------------------------------------
# 4. Reference binary on disk — must match what the packer regenerates.
# ---------------------------------------------------------------------------
@pytest.mark.skipif(
    not REFERENCE_BIN.is_file(),
    reason="reference binary not yet generated (first run at R7.3.2 closure)",
)
def test_reference_binary_matches_regenerated_bytes() -> None:
    """If anyone edits the JSON without regenerating the bin, this
    test catches the drift BEFORE the --check CI gate does."""
    src = _load_reference_json()
    fresh = packer.pack_json_to_bytes(src)
    on_disk = REFERENCE_BIN.read_bytes()
    assert fresh == on_disk, (
        "lqr_attitude_default.bin is stale. "
        "Re-run: python tools/pack_gain_table.py "
        "--input data/gain_tables/lqr_attitude_default.json "
        "--output data/gain_tables/lqr_attitude_default.bin"
    )


@pytest.mark.skipif(
    not REFERENCE_BIN.is_file(),
    reason="reference binary not yet generated",
)
def test_reference_binary_size_under_48kb() -> None:
    """Locks the binary footprint promise to the flight-binary owner.
    Pairs with C++ GTest GainTableSizes.FiftyAnchorTableUnder24Kb."""
    size = REFERENCE_BIN.stat().st_size
    assert size < 48 * 1024, f"reference binary too large: {size} bytes"
    # 160 + 50*904 + 4 = 45 364 bytes exactly.
    assert size == 45364, f"unexpected size {size}, expected 45364"


# ---------------------------------------------------------------------------
# 5. CLI subprocess — full round-trip on the real reference file.
# ---------------------------------------------------------------------------
@pytest.mark.skipif(
    not REFERENCE_BIN.is_file(),
    reason="reference binary not yet generated",
)
def test_check_mode_passes_on_committed_files() -> None:
    rc = subprocess.call(
        [
            sys.executable,
            str(ROOT / "tools" / "pack_gain_table.py"),
            "--input", str(REFERENCE_JSON),
            "--output", str(REFERENCE_BIN),
            "--check",
            "--quiet",
        ],
        env={**os.environ, "PYTHONPATH": str(ROOT / "py_glue")},
    )
    assert rc == 0, (
        "Reference JSON/BIN drift — re-pack via --write (this is the CI "
        "drift gate firing locally)"
    )


def test_check_mode_fires_on_drift(tmp_path: Path) -> None:
    """Pack into one location, edit the JSON to force drift, expect 1."""
    src = _load_reference_json()
    json_path = tmp_path / "table.json"
    bin_path = tmp_path / "table.bin"
    json_path.write_text(json.dumps(src), encoding="utf-8")

    # Write the binary for the original JSON.
    assert packer.main([
        "--input", str(json_path),
        "--output", str(bin_path),
        "--quiet",
    ]) == 0

    # Mutate the JSON — flip one K[0][0] — but leave the binary stale.
    src["anchors"][0]["K_matrix"][0][0] += 0.001
    json_path.write_text(json.dumps(src), encoding="utf-8")

    rc = packer.main([
        "--input", str(json_path),
        "--output", str(bin_path),
        "--check",
        "--quiet",
    ])
    assert rc == 1, "--check should have fired on the K[0][0] mutation"
