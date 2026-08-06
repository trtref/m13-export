"""JIHAD — R5 bench artifact signing + storage (J-R5.0.5).

This module is the Python side of the R5 bench infrastructure. The
embedded benches (`embedded/bench/<name>/`) emit `data.csv` +
`metrics.json`; this module:

1. Owns the on-disk layout of bench artifacts (`bench_artifacts/<unit>/<run_id>/`).
2. Computes the SHA-256 + Ed25519 signature over the artifact bundle
   so verifiers can prove every byte is authentic.
3. Writes `metadata.json` with the canonical fields (unit serial,
   firmware hash, toolchain version, timestamps).
4. Exposes `BenchBundle` / `BenchVerdict` Pydantic models for the
   FastAPI endpoints that consume bench results.

Reuses `audit.signing_available` / `audit.sign_bytes` so all signed
artifacts share the same Ed25519 trust root as the audit chain.

@req SR-BEN-001, SR-BEN-002, SR-BEN-003, SR-BEN-004, SR-BEN-005
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional

try:
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover — pydantic is in requirements.txt
    raise

from .. import audit  # noqa: TID252  (sibling module access is intended)


# ---------------------------------------------------------------------------
# Constants — bumping these is a schema change (SR-BEN-005).
# ---------------------------------------------------------------------------
BENCH_BUNDLE_SCHEMA_VERSION = 1
ARTIFACT_ROOT_ENV = "JIHAD_BENCH_ARTIFACT_ROOT"
DEFAULT_ARTIFACT_ROOT = "bench_artifacts"

# Names of files inside a bundle. A change here is a schema bump.
DATA_CSV_NAME = "data.csv"
METRICS_JSON_NAME = "metrics.json"
METADATA_JSON_NAME = "metadata.json"
VERDICT_NAME = "verdict"
SIGNATURE_NAME = "signature.ed25519"


# ---------------------------------------------------------------------------
# Enums + Pydantic models
# ---------------------------------------------------------------------------
class BenchVerdict(str, Enum):
    """Final outcome the dispatcher receives from a bench run."""

    PASS = "PASS"
    FAIL = "FAIL"
    ABORT = "ABORT"


class BenchMetadata(BaseModel):
    """Canonical per-run metadata. Every field is mandatory."""

    schema_version: int = Field(default=BENCH_BUNDLE_SCHEMA_VERSION)
    bench: str = Field(..., description="bench name, e.g. 'noop' / 'direct'")
    run_id: str
    unit_serial: str
    firmware_hash: str
    toolchain_version: str
    profile: str = Field(default="default")
    started_utc: str
    finished_utc: str
    verdict: BenchVerdict
    artifact_sha256: str = Field(
        ..., description="SHA-256 (hex) over data.csv + metrics.json + verdict in canonical order."
    )
    signature: Optional[str] = Field(
        default=None,
        description="Base64 Ed25519 signature over `artifact_sha256` if signing is enabled.",
    )
    public_key: Optional[str] = Field(
        default=None,
        description="Base64 of the Ed25519 verification key, if signing is enabled.",
    )

    model_config = ConfigDict(use_enum_values=True)


class BenchBundle(BaseModel):
    """In-memory representation of a complete on-disk bundle."""

    metadata: BenchMetadata
    data_csv_path: str
    metrics_json_path: str
    metadata_json_path: str
    verdict_path: str
    signature_path: Optional[str] = None
    bundle_dir: str

    model_config = ConfigDict(use_enum_values=True)


# ---------------------------------------------------------------------------
# Filesystem helpers
# ---------------------------------------------------------------------------
def artifact_root() -> Path:
    """Return the writable root for bench artifacts.

    Honour `$JIHAD_BENCH_ARTIFACT_ROOT` for test isolation; otherwise
    fall back to a `bench_artifacts/` directory under CWD.
    """
    return Path(os.environ.get(ARTIFACT_ROOT_ENV, DEFAULT_ARTIFACT_ROOT))


def make_run_id() -> str:
    """Run ids are RFC4122 UUIDv4 — collision-free across hosts."""
    return uuid.uuid4().hex


def utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def ensure_bundle_dir(unit_serial: str, run_id: str, *, root: Optional[Path] = None) -> Path:
    """Create `<root>/<unit>/<run_id>/` and return it."""
    base = (root or artifact_root()).resolve()
    out = base / unit_serial / run_id
    out.mkdir(parents=True, exist_ok=True)
    return out


# ---------------------------------------------------------------------------
# Hashing — deterministic (sorted file list, fixed order).
# ---------------------------------------------------------------------------
def _hash_files(paths: list[Path]) -> str:
    """SHA-256 over the concatenation of files in the supplied order.

    The dispatcher hands us a fixed list so the hash is reproducible.
    """
    h = hashlib.sha256()
    for p in paths:
        # Each file's content is appended preceded by a length-prefixed
        # name marker so a rename can never mask itself as a bit flip.
        name = p.name.encode("utf-8")
        h.update(len(name).to_bytes(4, "big"))
        h.update(name)
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Bundle finaliser — call this AFTER the bench has written CSV + metrics.
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class FinalizeInputs:
    bench: str
    unit_serial: str
    firmware_hash: str
    toolchain_version: str
    profile: str
    started_utc: str
    verdict: BenchVerdict
    bundle_dir: Path
    run_id: str

    def __post_init__(self) -> None:
        if self.bundle_dir is None:
            raise ValueError("bundle_dir must be set")
        if not isinstance(self.bundle_dir, Path):
            self.bundle_dir = Path(self.bundle_dir)


def finalize_bundle(inp: FinalizeInputs) -> BenchBundle:
    """Hash + sign + persist metadata.json + signature.ed25519.

    Pre-conditions: `bundle_dir` already contains `data.csv` and
    `metrics.json` written by the embedded bench. This function
    appends the metadata + signature artefacts.

    Returns the loaded `BenchBundle`.
    """
    data_path = inp.bundle_dir / DATA_CSV_NAME
    metrics_path = inp.bundle_dir / METRICS_JSON_NAME
    if not data_path.is_file():
        raise FileNotFoundError(data_path)
    if not metrics_path.is_file():
        raise FileNotFoundError(metrics_path)

    verdict_path = inp.bundle_dir / VERDICT_NAME
    verdict_path.write_text(inp.verdict.value + "\n", encoding="utf-8")

    artifact_hash = _hash_files([data_path, metrics_path, verdict_path])

    finished_utc = utc_now_iso()
    # `audit` reads JIHAD_AUDIT_SIGNING_KEY at import time. Tests can
    # call `audit._load_signing_key(force=True)` from a fixture after
    # mutating the env. We do not reload here — production callers
    # configure the key once at server boot.
    signature_b64: Optional[str] = None
    public_key_b64: Optional[str] = None
    if audit.signing_available():
        signature_b64 = audit.sign_bytes(artifact_hash.encode("utf-8"))
        public_key_b64 = audit.public_key_b64()

    metadata = BenchMetadata(
        schema_version=BENCH_BUNDLE_SCHEMA_VERSION,
        bench=inp.bench,
        run_id=inp.run_id,
        unit_serial=inp.unit_serial,
        firmware_hash=inp.firmware_hash,
        toolchain_version=inp.toolchain_version,
        profile=inp.profile,
        started_utc=inp.started_utc,
        finished_utc=finished_utc,
        verdict=inp.verdict,
        artifact_sha256=artifact_hash,
        signature=signature_b64,
        public_key=public_key_b64,
    )

    metadata_path = inp.bundle_dir / METADATA_JSON_NAME
    metadata_path.write_text(
        json.dumps(metadata.model_dump(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    signature_path: Optional[Path] = None
    if signature_b64 is not None:
        signature_path = inp.bundle_dir / SIGNATURE_NAME
        signature_path.write_text(signature_b64 + "\n", encoding="utf-8")

    return BenchBundle(
        metadata=metadata,
        data_csv_path=str(data_path),
        metrics_json_path=str(metrics_path),
        metadata_json_path=str(metadata_path),
        verdict_path=str(verdict_path),
        signature_path=str(signature_path) if signature_path else None,
        bundle_dir=str(inp.bundle_dir),
    )


# ---------------------------------------------------------------------------
# Bundle loader — for the FastAPI endpoints + dispatcher CLI.
# ---------------------------------------------------------------------------
def load_bundle(bundle_dir: Path | str) -> BenchBundle:
    """Read an existing on-disk bundle into a `BenchBundle` object."""
    base = Path(bundle_dir)
    metadata_path = base / METADATA_JSON_NAME
    if not metadata_path.is_file():
        raise FileNotFoundError(metadata_path)
    metadata = BenchMetadata.model_validate_json(metadata_path.read_text())
    sig = base / SIGNATURE_NAME
    return BenchBundle(
        metadata=metadata,
        data_csv_path=str(base / DATA_CSV_NAME),
        metrics_json_path=str(base / METRICS_JSON_NAME),
        metadata_json_path=str(metadata_path),
        verdict_path=str(base / VERDICT_NAME),
        signature_path=str(sig) if sig.is_file() else None,
        bundle_dir=str(base),
    )


# ---------------------------------------------------------------------------
# Verifier — used by the preflight aggregator + CLI.
# ---------------------------------------------------------------------------
def verify_bundle(bundle: BenchBundle) -> tuple[bool, str]:
    """Recompute the bundle hash and verify the signature.

    Returns (ok, reason). `reason` is empty on success.
    """
    base = Path(bundle.bundle_dir)
    data = base / DATA_CSV_NAME
    metrics = base / METRICS_JSON_NAME
    verdict = base / VERDICT_NAME
    for p in (data, metrics, verdict):
        if not p.is_file():
            return False, f"missing artifact: {p.name}"

    expected = _hash_files([data, metrics, verdict])
    if expected != bundle.metadata.artifact_sha256:
        return False, "artifact_sha256 mismatch (tampered or schema drift)"

    sig = bundle.metadata.signature
    if sig is None:
        # No signature configured at finalize time; integrity is hash-only.
        return True, ""
    if not audit.signing_available():
        # Server has no key loaded right now → cannot verify; treat as ok=False.
        return False, "signature present but server has no Ed25519 key loaded"
    if not audit.verify_bytes(expected.encode("utf-8"), sig):
        return False, "Ed25519 signature does not verify against artifact_sha256"
    return True, ""


# ---------------------------------------------------------------------------
# Convenience: tiny utility used by the CLI
# ---------------------------------------------------------------------------
def short_run_id() -> str:
    """Compact UUID-style id used in log lines."""
    return uuid.uuid4().hex[:8]


__all__ = [
    "BENCH_BUNDLE_SCHEMA_VERSION",
    "ARTIFACT_ROOT_ENV",
    "DEFAULT_ARTIFACT_ROOT",
    "DATA_CSV_NAME",
    "METRICS_JSON_NAME",
    "METADATA_JSON_NAME",
    "VERDICT_NAME",
    "SIGNATURE_NAME",
    "BenchVerdict",
    "BenchMetadata",
    "BenchBundle",
    "FinalizeInputs",
    "artifact_root",
    "make_run_id",
    "utc_now_iso",
    "ensure_bundle_dir",
    "finalize_bundle",
    "load_bundle",
    "verify_bundle",
    "short_run_id",
]
