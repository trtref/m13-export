"""partition_builder — host-side Ed25519 firmware signing tool.

@req SR-BRD-003 SR-BRD-004

Produces a JIHAD-signed firmware blob from a raw `.bin` payload + an
Ed25519 private key. The output is the on-flash format that
`embedded/bootloader/signature_verify/verify_firmware()` validates:

    [ FirmwareHeader (176 B) ] [ payload (N bytes) ]

The header layout is **bit-for-bit identical** to the packed C++
struct in `embedded/bootloader/signature_verify/firmware_header.hpp`:

    struct FirmwareHeader {
        uint32_t magic;                                    // 0   'JFW1'
        uint16_t header_version;                           // 4
        uint16_t reserved0;                                // 6
        uint32_t payload_size_bytes;                       // 8
        uint32_t payload_load_address;                     // 12
        uint8_t  build_sha[8];                             // 16
        uint64_t build_timestamp_unix;                     // 24
        uint16_t version_major;                            // 32
        uint16_t version_minor;                            // 34
        uint16_t version_patch;                            // 36
        uint16_t reserved1;                                // 38
        uint8_t  payload_sha256[32];                       // 40
        uint8_t  signature[64];                            // 72
        uint8_t  signer_public_key[32];                    // 136
        uint8_t  reserved2[8];                             // 168
    };  // sizeof == 176

Signed-message slice = bytes [0..72) — i.e. everything in the header
EXCEPT the signature itself, the trailing signer_public_key, and
reserved2. The bootloader recomputes SHA-256 over the payload, then
asks an Ed25519 verifier to validate the signature over the
signed-message slice using the bootloader's PINNED authorized public
key (NOT the on-flash signer_public_key — that's pinned-checked
separately).

Usage (CLI):
    python -m m13_py.server.partition_builder \\
        --payload firmware.bin \\
        --key signing.key \\
        --version 1.2.3 \\
        --output firmware_signed.bin

Usage (library):
    from m13_py.server.partition_builder import build_signed_firmware
    signed = build_signed_firmware(
        payload=raw_bin_bytes,
        signing_key=ed25519_private_key,
        descriptor=FirmwareDescriptor(
            payload_load_address=0x08020000,
            version_major=1, version_minor=2, version_patch=3,
            build_sha=b"\\x00" * 8,
        ),
    )
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import logging
import struct
import sys
import time
from pathlib import Path
from typing import Optional

# J-R7.33.2 (2026-06-29) — Migrated from stdlib `logging.getLogger` to the
# StructuredLogger built in `shared/observability/` (Rule #33 — closes the
# upstream blocker the J-R7.33.3 comment below promised).
#
# Migration history:
#   * Pre-J-R7.33.3: two `print()` calls (F27 violation — Rule #33 + Rule #42).
#   * J-R7.33.3 (2026-06-02): migrated to stdlib `logging.getLogger(__name__)`
#     as a stepping-stone — the structured-logger infra did not yet exist.
#   * J-R7.33.2 (2026-06-29): the infra landed (`shared/observability/
#     {log_schema,structured_logger}.py` + `docs/system/LOG_EVENT_TAXONOMY.md`
#     + 15/15 unit tests in `test_structured_logger.py`). Closing
#     MOCK_DEBT::partition-builder-structured-logger-pending here.
#
# The CLI tool gets a wall-clock timestamp + a `cli_<component>_<pid>`
# correlation id automatically (Rule #33 CLI-fallback contract — see
# `shared/observability/structured_logger.py` module docstring) and the
# wrapper stamps `payload["_source"] = "wall_clock"` for honest disclosure
# (Rule #36).  The `logging.getLogger(__name__)` instance remains the
# underlying handler so the `logging.basicConfig` setup at the bottom of
# the file still routes JSON-Lines records to stderr.

# Make `shared.observability` importable — the package lives at the repo
# root, not under py_glue, so we add the repo root to sys.path the same
# way test_bridge_v1_parity.py does.
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from shared.observability import EventType, StructuredLogger  # noqa: E402

logger = StructuredLogger(
    component="cli.partition_builder",
    logger=logging.getLogger(__name__),
)

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )

    _HAVE_ED25519 = True
except ImportError:  # pragma: no cover — `cryptography` is in requirements.txt
    _HAVE_ED25519 = False


# ---------------------------------------------------------------------------
# On-flash format constants — MUST match firmware_header.hpp byte-for-byte.
# ---------------------------------------------------------------------------
HEADER_MAGIC: int = 0x3157464A           # 'JFW1' little-endian
HEADER_VERSION: int = 1
HEADER_SIZE: int = 176
SIGNED_MESSAGE_BYTES: int = 72            # header bytes [0..72)
SHA256_BYTES: int = 32
ED25519_SIGNATURE_BYTES: int = 64
ED25519_PUBKEY_BYTES: int = 32

# struct format string (little-endian, packed) for the first 72 bytes —
# the signed message slice. Layout:
#   < — little-endian
#   I  — uint32_t magic
#   H  — uint16_t header_version
#   H  — uint16_t reserved0 (always 0)
#   I  — uint32_t payload_size_bytes
#   I  — uint32_t payload_load_address
#   8s — uint8_t[8] build_sha
#   Q  — uint64_t build_timestamp_unix
#   H  — uint16_t version_major
#   H  — uint16_t version_minor
#   H  — uint16_t version_patch
#   H  — uint16_t reserved1 (always 0)
#   32s — uint8_t[32] payload_sha256
_SIGNED_SLICE_FMT = "<IHHII8sQHHHH32s"
assert struct.calcsize(_SIGNED_SLICE_FMT) == SIGNED_MESSAGE_BYTES, (
    "signed-message slice must be exactly 72 bytes"
)

# Trailing fields (signature + signer_public_key + reserved2).
_TRAILER_FMT = "<64s32s8s"
assert (
    struct.calcsize(_SIGNED_SLICE_FMT) + struct.calcsize(_TRAILER_FMT)
    == HEADER_SIZE
), "header total must be exactly 176 bytes"


# ---------------------------------------------------------------------------
# Descriptor
# ---------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class FirmwareDescriptor:
    """Public metadata embedded in the signed firmware header.

    `build_sha` is the first 8 bytes of the git SHA-256 of the source
    tree at build time. `payload_load_address` is the address the
    image expects to be located at in flash (e.g. 0x08020000 on
    Pixhawk 6X / MicoAir H743 — after the PX4 bootloader region).

    `build_timestamp_unix` defaults to the current wall-clock time;
    pass an explicit value for reproducible builds.
    """

    payload_load_address: int
    version_major: int = 1
    version_minor: int = 0
    version_patch: int = 0
    build_sha: bytes = b"\x00" * 8
    build_timestamp_unix: Optional[int] = None  # None → time.time()

    def __post_init__(self) -> None:
        if len(self.build_sha) != 8:
            raise ValueError(
                f"build_sha must be exactly 8 bytes (got {len(self.build_sha)})"
            )
        for name, val in (
            ("version_major", self.version_major),
            ("version_minor", self.version_minor),
            ("version_patch", self.version_patch),
        ):
            if not (0 <= val <= 0xFFFF):
                raise ValueError(f"{name} = {val} outside uint16 range")
        if not (0x08000000 <= self.payload_load_address <= 0xFFFFFFFF):
            raise ValueError(
                f"payload_load_address 0x{self.payload_load_address:08X} "
                "outside flash window [0x08000000, 0xFFFFFFFF]"
            )


# ---------------------------------------------------------------------------
# Core builder
# ---------------------------------------------------------------------------
def _signed_message_slice(payload_size: int,
                          payload_sha256: bytes,
                          descriptor: FirmwareDescriptor) -> bytes:
    """Return the 72-byte signed-message slice. This is what gets fed
    to Ed25519.sign() AND what the on-chip verifier feeds to its
    Ed25519.verify(). Bit-for-bit identical to bytes [0..72) of the
    on-flash FirmwareHeader."""
    if len(payload_sha256) != SHA256_BYTES:
        raise ValueError(
            f"payload_sha256 must be {SHA256_BYTES} bytes (got "
            f"{len(payload_sha256)})"
        )
    ts = (
        descriptor.build_timestamp_unix
        if descriptor.build_timestamp_unix is not None
        else int(time.time())
    )
    return struct.pack(
        _SIGNED_SLICE_FMT,
        HEADER_MAGIC,
        HEADER_VERSION,
        0,  # reserved0
        payload_size,
        descriptor.payload_load_address,
        descriptor.build_sha,
        ts,
        descriptor.version_major,
        descriptor.version_minor,
        descriptor.version_patch,
        0,  # reserved1
        payload_sha256,
    )


def build_signed_firmware(payload: bytes,
                          signing_key: "Ed25519PrivateKey",
                          descriptor: FirmwareDescriptor) -> bytes:
    """Produce the on-flash signed firmware blob.

    The output layout is exactly:

        [ FirmwareHeader (176 B) ] [ payload (len(payload)) ]

    The header carries the SHA-256 of the payload, an Ed25519
    signature over the signed-message slice, and the public half of
    the signing key (informational — the bootloader pin-checks against
    its own hardcoded copy).
    """
    if not _HAVE_ED25519:
        raise RuntimeError(
            "cryptography library not available — install "
            "`cryptography` to use partition_builder."
        )
    if not isinstance(payload, (bytes, bytearray)):
        raise TypeError(
            f"payload must be bytes-like (got {type(payload).__name__})"
        )
    payload_bytes = bytes(payload)

    # Step 1: hash the payload with SHA-256.
    payload_sha256 = hashlib.sha256(payload_bytes).digest()

    # Step 2: build the signed-message slice (header bytes [0..72)).
    signed_slice = _signed_message_slice(
        payload_size=len(payload_bytes),
        payload_sha256=payload_sha256,
        descriptor=descriptor,
    )

    # Step 3: sign the slice with Ed25519. The bootloader recomputes
    # this slice on its end and verifies the signature using the
    # PINNED authorized key.
    signature = signing_key.sign(signed_slice)
    if len(signature) != ED25519_SIGNATURE_BYTES:
        raise RuntimeError(
            f"Ed25519 sign() returned {len(signature)} bytes, "
            f"expected {ED25519_SIGNATURE_BYTES}"
        )

    # Step 4: extract the raw 32-byte public key for the on-flash
    # signer_public_key field. Informational — the bootloader does NOT
    # trust it for verification (it pin-compares against its hardcoded
    # authorised-key constant), but it's still recorded in the header
    # for tooling that wants to audit which key signed which build.
    public_key = signing_key.public_key()
    public_raw = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    if len(public_raw) != ED25519_PUBKEY_BYTES:
        raise RuntimeError(
            f"Ed25519 public_bytes(Raw) returned {len(public_raw)} "
            f"bytes, expected {ED25519_PUBKEY_BYTES}"
        )

    # Step 5: emit the trailer (signature + signer_public_key + reserved2).
    trailer = struct.pack(
        _TRAILER_FMT,
        signature,
        public_raw,
        b"\x00" * 8,
    )

    # Step 6: concatenate header + payload.
    header = signed_slice + trailer
    if len(header) != HEADER_SIZE:
        raise RuntimeError(
            f"header length {len(header)} != expected {HEADER_SIZE}"
        )
    return header + payload_bytes


# ---------------------------------------------------------------------------
# Key load helpers — accept the same `JIHAD_AUDIT_SIGNING_KEY` env-var
# format used elsewhere in py_glue (32-byte raw seed, base64-encoded).
# ---------------------------------------------------------------------------
def load_signing_key_from_seed(seed_bytes: bytes) -> "Ed25519PrivateKey":
    """Load an Ed25519 private key from a 32-byte raw seed."""
    if not _HAVE_ED25519:
        raise RuntimeError("cryptography library not available")
    if len(seed_bytes) != 32:
        raise ValueError(
            f"seed must be exactly 32 bytes (got {len(seed_bytes)})"
        )
    return Ed25519PrivateKey.from_private_bytes(seed_bytes)


def load_signing_key_from_file(path: Path) -> "Ed25519PrivateKey":
    """Load an Ed25519 private key from a 32-byte raw seed file.

    Other formats (PEM, PKCS#8) are NOT supported here on purpose —
    the audit chain (`audit.py`) and `hw_build.py` already standardize
    on the raw-seed format via `JIHAD_AUDIT_SIGNING_KEY`. Keeping a
    single format means one tool can rotate the key for the whole
    project surface.
    """
    seed = Path(path).read_bytes()
    return load_signing_key_from_seed(seed)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_version(s: str) -> tuple[int, int, int]:
    parts = s.split(".")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(
            f"--version must be MAJOR.MINOR.PATCH (got {s!r})"
        )
    try:
        return tuple(int(p) for p in parts)  # type: ignore[return-value]
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--version components must be integers (got {s!r})"
        )


def _hex_or_path(s: str) -> bytes:
    """Accept either a hex literal (16 chars = 8 bytes) or a file path."""
    s = s.strip()
    if len(s) == 16 and all(c in "0123456789abcdefABCDEF" for c in s):
        return bytes.fromhex(s)
    p = Path(s)
    if p.is_file():
        data = p.read_bytes()[:8]
        return data + b"\x00" * (8 - len(data))
    raise argparse.ArgumentTypeError(
        f"--build-sha must be 16-char hex or a path to an 8-byte file "
        f"(got {s!r})"
    )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="partition_builder",
        description=(
            "Produce a JIHAD signed firmware blob from a raw .bin "
            "payload + an Ed25519 signing key. Output format is "
            "verifiable by embedded/bootloader/signature_verify/."
        ),
    )
    parser.add_argument(
        "--payload",
        type=Path,
        required=True,
        help="Path to the raw firmware payload (.bin)",
    )
    parser.add_argument(
        "--key",
        type=Path,
        required=True,
        help="Path to the 32-byte Ed25519 raw-seed signing key",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Path to write the signed firmware blob to",
    )
    parser.add_argument(
        "--version",
        type=_parse_version,
        default=(1, 0, 0),
        help="MAJOR.MINOR.PATCH (default: 1.0.0)",
    )
    parser.add_argument(
        "--load-address",
        type=lambda s: int(s, 0),
        default=0x08020000,
        help="payload_load_address in flash (default: 0x08020000 — "
        "PX4-family app slot after bootloader region)",
    )
    parser.add_argument(
        "--build-sha",
        type=_hex_or_path,
        default=b"\x00" * 8,
        help="8-byte build SHA (16-char hex literal or path to file)",
    )
    parser.add_argument(
        "--build-timestamp",
        type=int,
        default=None,
        help="Build timestamp (unix seconds). Default: current time.",
    )
    args = parser.parse_args(argv)

    payload = args.payload.read_bytes()
    if not payload:
        # Rule #13 fail-loud — empty payload is a precondition violation.
        # The StructuredLogger emits one JSON-Lines record at ERROR level;
        # the basicConfig at the bottom of the file routes it to stderr.
        logger.error(
            event_type=EventType.PARTITION_EMPTY_PAYLOAD_REJECTED,
            payload={"payload_path": str(args.payload)},
        )
        return 2

    signing_key = load_signing_key_from_file(args.key)
    major, minor, patch = args.version
    descriptor = FirmwareDescriptor(
        payload_load_address=args.load_address,
        version_major=major,
        version_minor=minor,
        version_patch=patch,
        build_sha=args.build_sha,
        build_timestamp_unix=args.build_timestamp,
    )
    signed = build_signed_firmware(
        payload=payload,
        signing_key=signing_key,
        descriptor=descriptor,
    )
    args.output.write_bytes(signed)

    logger.info(
        event_type=EventType.PARTITION_SIGNED,
        payload={
            "payload_bytes": len(payload),
            "output_path": str(args.output),
            "signed_total_bytes": len(signed),
            "header_bytes": HEADER_SIZE,
        },
    )
    return 0


if __name__ == "__main__":
    # CLI-only handler config. Library callers (`from m13_py.server.
    # partition_builder import build_signed_firmware`) DO NOT trigger this
    # branch, so they keep whatever logging config the importing server
    # already established. Stream stays sys.stderr so a future pipeline
    # piping the signed binary on stdout doesn't get log noise mixed in
    # (the success message went to stdout via print() before; routing it
    # to stderr now is a controlled, documented behaviour change covered
    # by the test_cli_*_emits_success_or_error_message_on_stderr regression
    # tests in test_partition_builder.py).
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        stream=sys.stderr,
    )
    sys.exit(main())
