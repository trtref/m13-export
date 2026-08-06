"""Canonical hashing and domain-separated Ed25519 package signatures.

Each authority domain uses a different environment variable and therefore a
different trust root.  Falling back to the audit key would collapse the
authority model back into the bug this subsystem is intended to remove.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


class PackageSigningKeyError(RuntimeError):
    """A domain signing key is absent or malformed."""


def _auth_mode() -> str:
    return os.environ.get("JIHAD_AUTH_MODE", "production").strip().lower()


def _development_seed(env_name: str) -> bytes | None:
    """Return a deterministic local-only seed outside production.

    Release-package signing still uses a domain-separated Ed25519 key.  For a
    single-node development workstation, requiring every release-domain seed to
    be exported manually creates a false operational blocker after the operator
    has already authenticated.  Production remains fail-closed: missing domain
    keys are never invented there.
    """

    if _auth_mode() == "production":
        return None
    secret = os.environ.get("JIHAD_AUTH_SECRET", "").encode("utf-8")
    if len(secret) < 32:
        return None
    return hashlib.sha256(
        b"m13-local-release-seed:" + env_name.encode("ascii") + b":" + secret
    ).digest()


def canonical_json_bytes(value: Any) -> bytes:
    """Return the one canonical JSON representation used by all packages."""

    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", by_alias=True, exclude_none=True)
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _private_key(env_name: str) -> Ed25519PrivateKey:
    encoded = os.environ.get(env_name)
    if not encoded:
        dev_seed = _development_seed(env_name)
        if dev_seed is None:
            raise PackageSigningKeyError(f"{env_name} is not configured")
        return Ed25519PrivateKey.from_private_bytes(dev_seed)
    try:
        raw = base64.b64decode(encoded, validate=True)
    except Exception as exc:  # noqa: BLE001 - normalized domain error
        raise PackageSigningKeyError(f"{env_name} is not valid base64") from exc
    if len(raw) != 32:
        raise PackageSigningKeyError(
            f"{env_name} must decode to exactly 32 Ed25519 seed bytes"
        )
    return Ed25519PrivateKey.from_private_bytes(raw)


def sign_hash(payload_sha256: str, *, env_name: str) -> tuple[str, str]:
    """Sign an ASCII SHA-256 digest and return signature/public-key base64."""

    key = _private_key(env_name)
    signature = key.sign(payload_sha256.encode("ascii"))
    public_key = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return (
        base64.b64encode(signature).decode("ascii"),
        base64.b64encode(public_key).decode("ascii"),
    )


def trusted_public_key_b64(
    *,
    trusted_env_name: str,
    signing_env_name: str | None = None,
) -> str:
    """Resolve and validate one authority's configured Ed25519 trust root.

    Production deployments configure the public-only environment variable.
    A process that also owns the corresponding signing seed may omit it; in
    that case deriving the public half is deterministic and keeps tests and
    single-node development honest without accepting a key from the record.
    """

    encoded = os.environ.get(trusted_env_name)
    if encoded:
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as exc:  # noqa: BLE001 - normalized domain error
            raise PackageSigningKeyError(
                f"{trusted_env_name} is not valid base64"
            ) from exc
        if len(raw) != 32 or not any(raw):
            raise PackageSigningKeyError(
                f"{trusted_env_name} must decode to exactly 32 non-zero bytes"
            )
        return base64.b64encode(raw).decode("ascii")
    if signing_env_name:
        key = _private_key(signing_env_name)
        raw = key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return base64.b64encode(raw).decode("ascii")
    raise PackageSigningKeyError(f"{trusted_env_name} is not configured")


def public_key_matches_trust(
    public_key_b64: str,
    *,
    trusted_env_name: str,
    signing_env_name: str | None = None,
) -> bool:
    """Constant-time comparison against configured authority, never record data."""

    trusted = trusted_public_key_b64(
        trusted_env_name=trusted_env_name,
        signing_env_name=signing_env_name,
    )
    return secrets.compare_digest(public_key_b64, trusted)


def verify_hash(
    payload_sha256: str,
    *,
    signature_b64: str,
    public_key_b64: str,
) -> bool:
    try:
        signature = base64.b64decode(signature_b64, validate=True)
        public_key = base64.b64decode(public_key_b64, validate=True)
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            signature, payload_sha256.encode("ascii")
        )
    except (ValueError, InvalidSignature):
        return False
    return True
