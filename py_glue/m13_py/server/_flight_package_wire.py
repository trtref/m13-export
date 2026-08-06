"""Deterministic board-wire envelopes for authority-separated packages.

The payload is canonical JSON so ground tooling can inspect it, while the
fixed header lets the board reject the historical ``JMSN``/``JCAT`` formats
before parsing any domain data.  The Ed25519 signature covers the ASCII
SHA-256 digest, matching :mod:`_package_crypto`.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import struct
import zlib
from typing import Literal

from pydantic import BaseModel

from ._package_crypto import canonical_json_bytes, verify_hash


WireKind = Literal["flight_gnc", "flight_execution", "board_event_binding"]

MAGIC_BY_KIND: dict[WireKind, bytes] = {
    "flight_gnc": b"JGNC",
    "flight_execution": b"JEXE",
    "board_event_binding": b"JBEB",
}

WIRE_VERSION = 1
_HEADER = struct.Struct("<4sHHI32s64s32sI")
HEADER_SIZE = _HEADER.size


class FlightPackageWireError(ValueError):
    """A signed record cannot be represented by the board-wire contract."""


def serialize_signed_package(
    *,
    kind: WireKind,
    payload: BaseModel,
    payload_sha256: str,
    signature_b64: str | None,
    public_key_b64: str | None,
) -> bytes:
    """Serialize one signed package with a fixed, fail-closed header."""

    if kind == "flight_execution":
        # ``kind=flight_execution`` necessarily emits the retired JEXE wire
        # authority.  Refuse it independently of the runtime shape of
        # ``payload`` so a dict, compatibility model, or future schema cannot
        # bypass containment by omitting/changing ``schema_version``.
        from ._flight_execution_containment import reject_flight_execution_v2_wire

        reject_flight_execution_v2_wire(operation="serialize_signed_package")

    body = canonical_json_bytes(payload)
    measured_hash = hashlib.sha256(body).hexdigest()
    if measured_hash != payload_sha256:
        raise FlightPackageWireError("payload hash does not match canonical bytes")
    if signature_b64 is None or public_key_b64 is None:
        raise FlightPackageWireError("package must be signed before serialization")
    try:
        signature = base64.b64decode(signature_b64, validate=True)
        public_key = base64.b64decode(public_key_b64, validate=True)
    except ValueError as exc:
        raise FlightPackageWireError("signature material is not valid base64") from exc
    if len(signature) != 64 or len(public_key) != 32:
        raise FlightPackageWireError("invalid Ed25519 signature or public-key length")
    header_without_crc = _HEADER.pack(
        MAGIC_BY_KIND[kind],
        WIRE_VERSION,
        HEADER_SIZE,
        len(body),
        bytes.fromhex(payload_sha256),
        signature,
        public_key,
        0,
    )
    crc = zlib.crc32(header_without_crc[:-4] + body) & 0xFFFFFFFF
    return header_without_crc[:-4] + struct.pack("<I", crc) + body


def inspect_wire_header(
    blob: bytes, *, expected_public_key_b64: str | None = None
) -> dict[str, object]:
    """Parse and validate the structural/hash/CRC portion of an envelope."""

    if len(blob) < HEADER_SIZE:
        raise FlightPackageWireError("wire package is shorter than its header")
    magic, version, header_size, payload_size, digest, signature, public_key, stored_crc = (
        _HEADER.unpack_from(blob)
    )
    if magic not in MAGIC_BY_KIND.values():
        raise FlightPackageWireError("unknown or legacy package magic")
    if version != WIRE_VERSION or header_size != HEADER_SIZE:
        raise FlightPackageWireError("unsupported package wire version")
    if len(blob) != header_size + payload_size:
        raise FlightPackageWireError("wire package size mismatch")
    body = blob[header_size:]
    if hashlib.sha256(body).digest() != digest:
        raise FlightPackageWireError("wire package SHA-256 mismatch")
    measured_crc = zlib.crc32(blob[: header_size - 4] + body) & 0xFFFFFFFF
    if measured_crc != stored_crc:
        raise FlightPackageWireError("wire package CRC mismatch")
    digest_hex = digest.hex()
    signature_b64 = base64.b64encode(signature).decode("ascii")
    public_key_b64 = base64.b64encode(public_key).decode("ascii")
    if expected_public_key_b64 is not None and not secrets.compare_digest(
        public_key_b64, expected_public_key_b64
    ):
        raise FlightPackageWireError("wire package authority key mismatch")
    if not verify_hash(
        digest_hex,
        signature_b64=signature_b64,
        public_key_b64=public_key_b64,
    ):
        raise FlightPackageWireError("wire package Ed25519 signature mismatch")
    return {
        "magic": magic.decode("ascii"),
        "version": version,
        "payload_size": payload_size,
        "payload_sha256": digest_hex,
        "public_key_b64": public_key_b64,
    }
