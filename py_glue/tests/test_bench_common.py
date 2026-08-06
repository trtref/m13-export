"""Unit tests for `m13_py.server.bench.bench_common`.

Covers:
  * Bundle directory layout (filename schema invariant SR-BEN-005).
  * Hash determinism (same input → same SHA-256).
  * Sign + verify round-trip when the audit signing key is loaded.
  * Tampering detection (modify CSV → verify_bundle returns FAIL).

Marked `bench_common` so CI can target only R5.0 infra in isolation.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from m13_py.server import audit
from m13_py.server.bench import bench_common as bc


pytestmark = pytest.mark.bench_common


def _reset_audit_signing() -> None:
    """Force the audit module back to "no key" state.

    `audit._load_signing_key(force=True)` only resets *to* a new key
    if the env var is set; without one it keeps the previously loaded
    key. We patch the globals directly to enforce a clean unsigned state.
    """
    audit._SIGNING_KEY = None  # noqa: SLF001
    audit._PUBLIC_KEY_B64 = None  # noqa: SLF001


@pytest.fixture
def signing_key(monkeypatch: pytest.MonkeyPatch):
    """Inject a deterministic Ed25519 seed into the audit module."""
    raw = bytes(range(32))
    seed_b64 = base64.b64encode(raw).decode("ascii")
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", seed_b64)
    audit._load_signing_key(force=True)  # noqa: SLF001
    yield seed_b64
    monkeypatch.delenv("JIHAD_AUDIT_SIGNING_KEY", raising=False)
    _reset_audit_signing()


@pytest.fixture
def artifact_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(bc.ARTIFACT_ROOT_ENV, str(tmp_path))
    return tmp_path


def _seed_bundle(unit: str, run_id: str, *, root: Path, rows: int = 10) -> Path:
    bundle_dir = bc.ensure_bundle_dir(unit, run_id, root=root)
    csv = bundle_dir / bc.DATA_CSV_NAME
    metrics = bundle_dir / bc.METRICS_JSON_NAME
    csv.write_text("tick\n" + "\n".join(str(i) for i in range(rows)) + "\n",
                   encoding="utf-8")
    metrics.write_text(
        json.dumps({"bench": "noop", "verdict": "PASS", "row_count": rows,
                    "thresholds": []}) + "\n",
        encoding="utf-8",
    )
    return bundle_dir


def _finalize(bench: str, unit: str, run_id: str, bundle_dir: Path) -> bc.BenchBundle:
    return bc.finalize_bundle(
        bc.FinalizeInputs(
            bench=bench,
            unit_serial=unit,
            firmware_hash="deadbeef",
            toolchain_version="test",
            profile="default",
            started_utc=bc.utc_now_iso(),
            verdict=bc.BenchVerdict.PASS,
            bundle_dir=bundle_dir,
            run_id=run_id,
        )
    )


def test_bundle_directory_layout(artifact_root: Path) -> None:
    run_id = bc.make_run_id()
    d = _seed_bundle("UNIT-A", run_id, root=artifact_root)
    bundle = _finalize("noop", "UNIT-A", run_id, d)

    base = artifact_root / "UNIT-A" / run_id
    assert (base / bc.DATA_CSV_NAME).is_file()
    assert (base / bc.METRICS_JSON_NAME).is_file()
    assert (base / bc.METADATA_JSON_NAME).is_file()
    assert (base / bc.VERDICT_NAME).is_file()
    # signature only present when key is loaded — see other test


def test_hash_is_deterministic(artifact_root: Path) -> None:
    bundle_a = _finalize("noop", "U", "ra",
                         _seed_bundle("U", "ra", root=artifact_root, rows=20))
    bundle_b = _finalize("noop", "U", "rb",
                         _seed_bundle("U", "rb", root=artifact_root, rows=20))
    # Different run ids occupy different directories but the *content* of
    # data.csv + metrics.json + verdict is identical, hence the same hash.
    assert bundle_a.metadata.artifact_sha256 == bundle_b.metadata.artifact_sha256


def test_signed_bundle_round_trip(artifact_root: Path, signing_key: str) -> None:
    run_id = bc.make_run_id()
    d = _seed_bundle("UNIT-X", run_id, root=artifact_root)
    bundle = _finalize("noop", "UNIT-X", run_id, d)

    assert bundle.metadata.signature is not None, "signature must be set when key loaded"
    assert bundle.metadata.public_key is not None
    assert bundle.signature_path is not None and Path(bundle.signature_path).is_file()

    ok, reason = bc.verify_bundle(bundle)
    assert ok, reason


def test_tampered_csv_fails_verify(artifact_root: Path, signing_key: str) -> None:
    run_id = bc.make_run_id()
    d = _seed_bundle("UNIT-T", run_id, root=artifact_root)
    bundle = _finalize("noop", "UNIT-T", run_id, d)

    # Mutate one byte of data.csv.
    csv_path = Path(bundle.data_csv_path)
    text = csv_path.read_text(encoding="utf-8")
    csv_path.write_text(text + "TAMPER\n", encoding="utf-8")

    ok, reason = bc.verify_bundle(bundle)
    assert not ok
    assert "artifact_sha256 mismatch" in reason


def test_load_bundle_round_trip(artifact_root: Path) -> None:
    run_id = bc.make_run_id()
    d = _seed_bundle("UNIT-L", run_id, root=artifact_root)
    bundle = _finalize("noop", "UNIT-L", run_id, d)

    reloaded = bc.load_bundle(bundle.bundle_dir)
    assert reloaded.metadata.bench == "noop"
    assert reloaded.metadata.run_id == run_id
    assert reloaded.metadata.artifact_sha256 == bundle.metadata.artifact_sha256


def test_unsigned_bundle_still_passes_verify(
    artifact_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When no key is configured, hash-only verify is acceptable."""
    monkeypatch.delenv("JIHAD_AUDIT_SIGNING_KEY", raising=False)
    _reset_audit_signing()
    assert not audit.signing_available()

    run_id = bc.make_run_id()
    d = _seed_bundle("UNIT-N", run_id, root=artifact_root)
    bundle = _finalize("noop", "UNIT-N", run_id, d)
    assert bundle.metadata.signature is None

    ok, reason = bc.verify_bundle(bundle)
    assert ok, reason


def test_dispatcher_run_noop(artifact_root: Path,
                             signing_key: str,
                             monkeypatch: pytest.MonkeyPatch) -> None:
    """End-to-end: invoking the CLI driver yields a signed PASS bundle.

    Uses the in-process entry point to avoid spawning a subprocess.
    """
    import sys
    from importlib import import_module
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    dispatcher = import_module("bench_dispatcher")

    rc = dispatcher.main([
        "run",
        "--test", "noop",
        "--unit", "TEST-CLI",
        "--out", str(artifact_root),
        "--rows", "12",
    ])
    assert rc == 0

    # Locate the freshly-created bundle.
    unit_dir = artifact_root / "TEST-CLI"
    runs = list(unit_dir.iterdir())
    assert len(runs) == 1
    bundle = bc.load_bundle(runs[0])
    assert bundle.metadata.verdict == "PASS"
    assert bundle.metadata.bench == "noop"
    ok, reason = bc.verify_bundle(bundle)
    assert ok, reason
