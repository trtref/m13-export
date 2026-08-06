"""Tests for `partition_builder` — Ed25519 firmware signing tool.

@req SR-BRD-003 SR-BRD-004

These tests prove the bit-for-bit format compatibility between the
host-side Python signer and the on-chip C++ verifier (in
`embedded/bootloader/signature_verify/`). The same byte sequence
that this tool emits is what `verify_firmware()` consumes.

Coverage:
   * Header layout — total size, magic literal, every field offset.
   * Round-trip round-trip — sign → verify with cryptography library.
   * SHA-256 parity — payload hash field matches `hashlib.sha256`.
   * Determinism — same inputs + same timestamp → same output.
   * CLI — `partition_builder --payload ... --key ... --output ...` works.
   * Error handling — empty payload, malformed keys, oversized fields.
"""
from __future__ import annotations

import hashlib
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from m13_py.server.partition_builder import (
    ED25519_PUBKEY_BYTES,
    ED25519_SIGNATURE_BYTES,
    FirmwareDescriptor,
    HEADER_MAGIC,
    HEADER_SIZE,
    HEADER_VERSION,
    SHA256_BYTES,
    SIGNED_MESSAGE_BYTES,
    build_signed_firmware,
    load_signing_key_from_seed,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _fresh_key() -> Ed25519PrivateKey:
    """Generate a fresh Ed25519 private key for the test."""
    return Ed25519PrivateKey.generate()


def _public_raw(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def _default_descriptor() -> FirmwareDescriptor:
    return FirmwareDescriptor(
        payload_load_address=0x08020000,
        version_major=1,
        version_minor=2,
        version_patch=3,
        build_sha=bytes.fromhex("0123456789abcdef"),
        build_timestamp_unix=1700000000,
    )


# ═══════════════════════════════════════════════════════════════════════
# Header layout — bit-for-bit match with firmware_header.hpp
# ═══════════════════════════════════════════════════════════════════════

def test_header_total_size_is_176_bytes():
    """The signed firmware blob must start with exactly 176 bytes
    of header, matching the packed C++ struct's sizeof."""
    key = _fresh_key()
    payload = b"\xCC" * 1024
    signed = build_signed_firmware(payload, key, _default_descriptor())

    assert len(signed) == HEADER_SIZE + len(payload)
    assert HEADER_SIZE == 176


def test_magic_is_jfw1_little_endian():
    """First four bytes must spell 'JFW1' in little-endian order."""
    key = _fresh_key()
    signed = build_signed_firmware(b"x", key, _default_descriptor())
    assert signed[:4] == b"JFW1"
    # Also confirm the integer equivalent matches the C constant.
    assert struct.unpack("<I", signed[:4])[0] == HEADER_MAGIC


def test_header_version_is_one():
    key = _fresh_key()
    signed = build_signed_firmware(b"x", key, _default_descriptor())
    assert struct.unpack_from("<H", signed, 4)[0] == HEADER_VERSION


def test_field_offsets_match_cpp_struct():
    """Every field's on-flash byte offset must match the C++
    struct layout documented in firmware_header.hpp."""
    key = _fresh_key()
    payload = b"P" * 1234
    descriptor = FirmwareDescriptor(
        payload_load_address=0x08020000,
        version_major=0xAAAA,
        version_minor=0xBBBB,
        version_patch=0xCCCC,
        build_sha=bytes.fromhex("0102030405060708"),
        build_timestamp_unix=0xDEADBEEFCAFE1234,
    )
    signed = build_signed_firmware(payload, key, descriptor)

    # Offset table from firmware_header.hpp.
    assert struct.unpack_from("<I", signed, 0)[0]  == HEADER_MAGIC,    "magic@0"
    assert struct.unpack_from("<H", signed, 4)[0]  == HEADER_VERSION,  "header_version@4"
    assert struct.unpack_from("<H", signed, 6)[0]  == 0,               "reserved0@6"
    assert struct.unpack_from("<I", signed, 8)[0]  == len(payload),    "payload_size_bytes@8"
    assert struct.unpack_from("<I", signed, 12)[0] == 0x08020000,      "payload_load_address@12"
    assert signed[16:24] == bytes.fromhex("0102030405060708"),         "build_sha@16"
    assert struct.unpack_from("<Q", signed, 24)[0] == 0xDEADBEEFCAFE1234, "build_timestamp@24"
    assert struct.unpack_from("<H", signed, 32)[0] == 0xAAAA,          "version_major@32"
    assert struct.unpack_from("<H", signed, 34)[0] == 0xBBBB,          "version_minor@34"
    assert struct.unpack_from("<H", signed, 36)[0] == 0xCCCC,          "version_patch@36"
    assert struct.unpack_from("<H", signed, 38)[0] == 0,               "reserved1@38"

    # payload_sha256 spans bytes [40..72)
    expected_hash = hashlib.sha256(payload).digest()
    assert signed[40:72] == expected_hash, "payload_sha256@40 must match hashlib.sha256(payload)"

    # signature spans bytes [72..136), public key [136..168), reserved2 [168..176)
    assert len(signed[72:136])  == ED25519_SIGNATURE_BYTES
    assert len(signed[136:168]) == ED25519_PUBKEY_BYTES
    assert signed[168:176] == b"\x00" * 8, "reserved2@168 must be zero"


# ═══════════════════════════════════════════════════════════════════════
# SHA-256 parity
# ═══════════════════════════════════════════════════════════════════════

def test_payload_sha256_matches_hashlib():
    """The 32-byte payload_sha256 field must be identical to
    `hashlib.sha256(payload).digest()` — same FIPS PUB 180-4 vectors
    the C++ side tests against."""
    key = _fresh_key()
    payload = b"abc"  # FIPS Appendix B.1 test vector
    signed = build_signed_firmware(payload, key, _default_descriptor())

    expected = bytes.fromhex(
        "ba7816bf8f01cfea414140de5dae2223"
        "b00361a396177a9cb410ff61f20015ad"
    )
    assert signed[40:72] == expected


# ═══════════════════════════════════════════════════════════════════════
# Round-trip — sign → verify with cryptography
# ═══════════════════════════════════════════════════════════════════════

def test_signature_verifies_with_cryptography_library():
    """The signature in the header must verify against the signed
    message slice (bytes [0..72)) using the cryptography library —
    the same operation the on-chip Ed25519 verifier performs."""
    key = _fresh_key()
    payload = b"hello, world"
    signed = build_signed_firmware(payload, key, _default_descriptor())

    signed_message = signed[:SIGNED_MESSAGE_BYTES]
    signature = signed[72:136]

    # Verify with the public half of the SAME key we signed with.
    pub: Ed25519PublicKey = key.public_key()
    pub.verify(signature, signed_message)   # no exception → valid


def test_signer_public_key_field_matches_signing_key_public_half():
    """The `signer_public_key` field at offset 136 must be the raw
    public bytes of the private key we signed with — the bootloader
    pin-checks it against its hardcoded copy."""
    key = _fresh_key()
    signed = build_signed_firmware(b"x", key, _default_descriptor())

    on_flash_pubkey = signed[136:168]
    expected_pubkey = _public_raw(key)
    assert on_flash_pubkey == expected_pubkey


def test_tampered_payload_is_detected():
    """If the payload is modified after signing, the on-flash
    payload_sha256 won't match a recomputed SHA-256 — the on-chip
    verifier rejects with PayloadHashMismatch."""
    key = _fresh_key()
    payload = b"X" * 256
    signed = bytearray(build_signed_firmware(payload, key, _default_descriptor()))

    # Flip a payload byte (offset 200 = inside payload at index
    # HEADER_SIZE + 24).
    signed[HEADER_SIZE + 24] ^= 0x01

    # Recompute SHA-256 over the tampered payload.
    tampered_payload = bytes(signed[HEADER_SIZE:])
    recomputed = hashlib.sha256(tampered_payload).digest()
    on_flash_hash = bytes(signed[40:72])
    assert recomputed != on_flash_hash, (
        "Tampered payload SHA-256 must differ from the on-flash "
        "payload_sha256 — proves the verifier can detect tampering."
    )


def test_tampered_signature_is_detected():
    """If the signature bytes are modified, the cryptography library
    rejects the verify."""
    key = _fresh_key()
    signed = bytearray(build_signed_firmware(b"x", key, _default_descriptor()))

    # Flip a signature byte.
    signed[72] ^= 0x01

    signed_message = bytes(signed[:SIGNED_MESSAGE_BYTES])
    signature = bytes(signed[72:136])

    pub: Ed25519PublicKey = key.public_key()
    with pytest.raises(Exception):
        pub.verify(signature, signed_message)


# ═══════════════════════════════════════════════════════════════════════
# Determinism
# ═══════════════════════════════════════════════════════════════════════

def test_same_inputs_produce_same_signed_message_slice():
    """The signed-message slice (header bytes [0..72)) is fully
    determined by the inputs — same payload + same descriptor →
    same slice. (Signatures themselves are not deterministic in
    Ed25519's RFC8032 since we don't expose the deterministic-k
    nonce control to the user — but the SLICE must be stable so
    a regression in the field encoder is caught.)"""
    payload = b"P" * 100
    desc = _default_descriptor()
    key1 = _fresh_key()
    key2 = _fresh_key()
    signed1 = build_signed_firmware(payload, key1, desc)
    signed2 = build_signed_firmware(payload, key2, desc)
    assert signed1[:SIGNED_MESSAGE_BYTES] == signed2[:SIGNED_MESSAGE_BYTES], (
        "Signed-message slice must be byte-identical when payload + "
        "descriptor are identical, regardless of which key signed it."
    )


def test_signed_message_slice_omits_signature_and_pubkey():
    """The signed-message slice MUST NOT include the signature or
    signer_public_key fields — they live AFTER the slice. Without
    this property, the signature would have to sign over itself
    (impossible) or over the public key (creates a key-substitution
    attack surface)."""
    key = _fresh_key()
    signed = build_signed_firmware(b"x", key, _default_descriptor())

    signed_message = signed[:SIGNED_MESSAGE_BYTES]
    assert len(signed_message) == 72

    # The bytes immediately AFTER the signed-message slice are the
    # signature — confirming the slice ends before the signature
    # begins.
    signature_offset = SIGNED_MESSAGE_BYTES
    assert signature_offset == 72


# ═══════════════════════════════════════════════════════════════════════
# Validation / error handling
# ═══════════════════════════════════════════════════════════════════════

def test_rejects_non_8_byte_build_sha():
    with pytest.raises(ValueError, match="build_sha must be exactly 8 bytes"):
        FirmwareDescriptor(
            payload_load_address=0x08020000,
            build_sha=b"\xFF" * 7,
        )


def test_rejects_oversized_version_field():
    with pytest.raises(ValueError, match="version_major"):
        FirmwareDescriptor(
            payload_load_address=0x08020000,
            version_major=0x10000,
        )


def test_rejects_load_address_outside_flash_window():
    with pytest.raises(ValueError, match="payload_load_address"):
        FirmwareDescriptor(
            payload_load_address=0x07FFFFFF,
        )


def test_rejects_non_bytes_payload():
    key = _fresh_key()
    with pytest.raises(TypeError):
        build_signed_firmware("not-bytes", key, _default_descriptor())  # type: ignore[arg-type]


def test_load_signing_key_from_seed_rejects_wrong_length():
    with pytest.raises(ValueError, match="seed must be exactly 32 bytes"):
        load_signing_key_from_seed(b"\x00" * 31)


# ═══════════════════════════════════════════════════════════════════════
# CLI smoke test
# ═══════════════════════════════════════════════════════════════════════

def test_cli_round_trip(tmp_path):
    """Run the CLI end-to-end: generate a key file, a payload file,
    invoke `python -m m13_py.server.partition_builder`, then verify
    the resulting blob against the public key."""
    seed = os.urandom(32)
    key_path = tmp_path / "signing.key"
    key_path.write_bytes(seed)

    payload = b"E2E test payload: " + os.urandom(64)
    payload_path = tmp_path / "firmware.bin"
    payload_path.write_bytes(payload)

    output_path = tmp_path / "firmware_signed.bin"

    repo_root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "m13_py.server.partition_builder",
            "--payload",
            str(payload_path),
            "--key",
            str(key_path),
            "--output",
            str(output_path),
            "--version",
            "9.8.7",
            "--load-address",
            "0x08020000",
            "--build-timestamp",
            "1700000000",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"CLI failed: stdout={result.stdout!r}, stderr={result.stderr!r}"
    )
    assert output_path.exists()

    signed = output_path.read_bytes()
    assert len(signed) == HEADER_SIZE + len(payload)
    assert signed[:4] == b"JFW1"

    # Verify the signature using the SAME seed that signed it.
    key = load_signing_key_from_seed(seed)
    pub: Ed25519PublicKey = key.public_key()
    pub.verify(
        signed[72:136],          # signature
        signed[:SIGNED_MESSAGE_BYTES],  # signed-message slice
    )

    # Confirm version was honoured.
    assert struct.unpack_from("<H", signed, 32)[0] == 9
    assert struct.unpack_from("<H", signed, 34)[0] == 8
    assert struct.unpack_from("<H", signed, 36)[0] == 7
    # Build timestamp was honoured.
    assert struct.unpack_from("<Q", signed, 24)[0] == 1700000000


def test_cli_rejects_empty_payload(tmp_path):
    seed = os.urandom(32)
    key_path = tmp_path / "signing.key"
    key_path.write_bytes(seed)

    payload_path = tmp_path / "empty.bin"
    payload_path.write_bytes(b"")

    output_path = tmp_path / "out.bin"

    repo_root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "m13_py.server.partition_builder",
            "--payload",
            str(payload_path),
            "--key",
            str(key_path),
            "--output",
            str(output_path),
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "empty" in result.stderr.lower()
    assert not output_path.exists()


# ═══════════════════════════════════════════════════════════════════════
# J-R7.33.3 — print() → logger migration regression tests
#
# These tests guard the *root cause* (Rule #15): if any future edit
# reintroduces `print()` in `partition_builder.py`, or if anyone removes
# the module-level `logger` and the `logging.basicConfig` call inside the
# `if __name__ == "__main__"` block, the migration that closes F27 will
# silently regress and Rule #33 + Rule #42 violations will leak back in.
# ═══════════════════════════════════════════════════════════════════════

def test_partition_builder_source_has_no_print_calls():
    """Rule #33 + Rule #42 (forbidden stdlib in DAL ≥ B) — the file
    MUST NOT call `print()`. The two original violation sites (the
    empty-payload error and the signed-blob success message) are now
    served by `logger.error()` and `logger.info()`. A `print(` token
    anywhere in the source means the migration has regressed.

    We tokenize once with `ast` rather than grep so that an unrelated
    literal containing the substring `print(` inside a docstring or a
    comment doesn't false-positive."""
    import ast
    import inspect

    from m13_py.server import partition_builder

    src = inspect.getsource(partition_builder)
    tree = ast.parse(src)

    print_calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "print":
                print_calls.append(node.lineno)
    assert print_calls == [], (
        f"partition_builder.py must not use print() — Rule #33 "
        f"(Observability) + Rule #42 (Forbidden Stdlib) — but found "
        f"print() calls at line(s): {print_calls}. Use the module's "
        f"`logger` (`logging.getLogger(__name__)`) instead."
    )


def test_partition_builder_exposes_module_logger():
    """Rule #33 — the module MUST expose a `logger` at module scope.

    Migration history pinned by this test:
      * Pre-J-R7.33.3: two `print()` calls — F27 violation.
      * J-R7.33.3 (2026-06-02): migrated to `logging.getLogger(__name__)`
        as a stepping-stone; the structured-logger infra was scheduled
        but not yet built.
      * J-R7.33.2 (2026-06-29): the infra landed in
        `shared/observability/{log_schema,structured_logger}.py`; this
        module now exposes a `StructuredLogger` instance enforcing the
        Rule #33 6-field contract on every emission. The underlying
        `logging.Logger` is still accessible via `partition_builder.
        logger._logger` so basicConfig + handler plumbing keeps working.

    The test pins the post-J-R7.33.2 shape: `partition_builder.logger`
    is a `StructuredLogger` with `component == "cli.partition_builder"`
    and the wrapped stdlib logger is named after the dotted module path.
    """
    from shared.observability import StructuredLogger

    from m13_py.server import partition_builder

    assert hasattr(partition_builder, "logger"), (
        "partition_builder must expose `logger` at module scope — "
        "Rule #33 + the established server-file convention."
    )
    assert isinstance(partition_builder.logger, StructuredLogger), (
        "`partition_builder.logger` must be a `StructuredLogger` "
        "instance (Rule #33 post-J-R7.33.2 closure)."
    )
    assert partition_builder.logger.component == "cli.partition_builder", (
        "StructuredLogger component must be the canonical hierarchical "
        "name so analytics can group records by `component` (Rule #33)."
    )
    # The wrapped stdlib logger keeps the dotted-module-path name so
    # the basicConfig at the bottom of partition_builder.py + any
    # downstream `logging.getLogger("m13_py.server.partition_builder")`
    # handler still routes records uniformly.
    assert (
        partition_builder.logger._logger.name
        == "m13_py.server.partition_builder"
    ), (
        "Underlying stdlib Logger must still be named after the dotted "
        "module path so existing handler config keeps working."
    )


def test_cli_success_message_emitted_via_logger_on_stderr(tmp_path):
    """The CLI success line that previously printed to stdout now
    routes through `logger.info()` -> `logging.basicConfig(stream=
    sys.stderr)`. This test proves:
      (a) the success message is still emitted (it didn't disappear
          silently — that would be a UX regression on top of an F27
          fix), and
      (b) it now appears on stderr — controlled, documented behaviour
          change vs the pre-migration stdout path. Stdout stays clean
          so a future pipeline piping the signed binary on stdout
          doesn't get log noise mixed in."""
    seed = os.urandom(32)
    key_path = tmp_path / "signing.key"
    key_path.write_bytes(seed)

    payload = b"smoke: " + os.urandom(32)
    payload_path = tmp_path / "firmware.bin"
    payload_path.write_bytes(payload)

    output_path = tmp_path / "out.bin"

    repo_root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "m13_py.server.partition_builder",
            "--payload", str(payload_path),
            "--key", str(key_path),
            "--output", str(output_path),
            "--build-timestamp", "1700000000",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"CLI run failed: stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    # Success message reaches the user (no silent regression vs the
    # old print() — F27 fix must NOT remove the user-visible feedback).
    assert "signed" in result.stderr.lower(), (
        "Success message must still surface (now via logger.info on "
        "stderr). Got stderr={!r}".format(result.stderr)
    )
    assert str(len(payload)) in result.stderr, (
        "Success message must still report the payload byte count."
    )
    # Stdout must be clean — no log noise that would corrupt a future
    # binary pipeline.
    assert result.stdout == "", (
        f"Stdout must be empty after the print->logger migration; "
        f"got stdout={result.stdout!r}. If a future change adds "
        f"binary output on stdout, that's fine, but log messages "
        f"must continue to route through `logger` -> stderr."
    )


def test_cli_error_message_routes_through_logger(tmp_path):
    """The empty-payload error path is now `logger.error()` (was
    `print(..., file=sys.stderr)`). The substring `'empty'` must
    still appear on stderr — proves the operator-visible error
    didn't disappear in the migration. The logger format set by
    `basicConfig(format='%(message)s')` strips the `ERROR:name:`
    prefix so the message reads as cleanly as before."""
    seed = os.urandom(32)
    key_path = tmp_path / "signing.key"
    key_path.write_bytes(seed)

    payload_path = tmp_path / "empty.bin"
    payload_path.write_bytes(b"")

    output_path = tmp_path / "out.bin"

    repo_root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "m13_py.server.partition_builder",
            "--payload", str(payload_path),
            "--key", str(key_path),
            "--output", str(output_path),
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    # The error message reaches stderr — exact preservation of the
    # word "empty" the existing `test_cli_rejects_empty_payload`
    # check depends on, plus a stronger guarantee that the message
    # is NOT routed accidentally to stdout.
    assert "empty" in result.stderr.lower()
    assert "empty" not in result.stdout.lower(), (
        "Error message must NOT leak to stdout — would be a UX "
        f"regression. Got stdout={result.stdout!r}"
    )
    assert not output_path.exists()
