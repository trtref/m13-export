"""Focused regression tests for signed build-environment provenance.

The signing manifest must identify the actual native and browser binaries.
Historically ``build_environment()`` accepted an unset deployment environment
and sealed ``serverVersion=unknown`` plus two null hashes.  These tests keep
the byte sources isolated under ``tmp_path`` and derive every expected digest
from those bytes; no repository-specific SHA is baked into the fixture.

@req Rule #13 — Fail-Loud Discipline
@req Rule #36 — Output Provenance
@req Rule #67 — Artifact Provenance Discipline
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from m13_py.server import _provenance


_IDENTITY_ENV_NAMES = (
    "JIHAD_SERVER_VERSION",
    "JIHAD_CPP_BINARY_SHA",
    "JIHAD_WASM_BLOB_SHA",
    "JIHAD_WASM_BLOB_PATH",
)


def _sha256(path: Path) -> str:
    """Return the expected digest from the fixture's actual bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def build_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path]:
    """Create isolated native/WASM artifacts and route the resolver to them."""
    for name in _IDENTITY_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)

    cpp_binary = tmp_path / "jihad_py.test.so"
    wasm_blob = tmp_path / "jihad_core.test.wasm"
    cpp_binary.write_bytes(b"native-test-binary\x00\x01")
    wasm_blob.write_bytes(b"\x00asm\x01\x00\x00\x00test-payload")

    monkeypatch.setattr(
        _provenance,
        "_loaded_cpp_binary_identity",
        lambda: (cpp_binary, _sha256(cpp_binary)),
    )
    monkeypatch.setenv("JIHAD_WASM_BLOB_PATH", str(wasm_blob))
    return cpp_binary, wasm_blob


def test_build_environment_derives_complete_identity_without_value_envs(
    build_artifacts: tuple[Path, Path],
) -> None:
    """No version/SHA env is required when authoritative bytes are present."""
    cpp_binary, wasm_blob = build_artifacts

    captured = _provenance.build_environment()

    assert captured.server_version.strip()
    assert captured.server_version.strip().lower() != "unknown"
    assert captured.cpp_binary_sha == _sha256(cpp_binary)
    assert captured.wasm_blob_sha == _sha256(wasm_blob)
    assert _provenance.build_environment_incomplete_fields(captured) == []
    _provenance.require_complete_build_environment(captured)


@pytest.mark.parametrize(
    ("env_name", "malformed_pin"),
    (
        ("JIHAD_CPP_BINARY_SHA", "not-a-sha256"),
        ("JIHAD_CPP_BINARY_SHA", "a" * 63),
        ("JIHAD_WASM_BLOB_SHA", "contains-g" + "0" * 55),
        ("JIHAD_WASM_BLOB_SHA", "B" * 65),
    ),
)
def test_build_environment_rejects_malformed_expected_sha_pin(
    build_artifacts: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    malformed_pin: str,
) -> None:
    """A configured pin is an assertion, not unchecked manifest text."""
    del build_artifacts  # fixture establishes isolated authoritative paths
    monkeypatch.setenv(env_name, malformed_pin)

    with pytest.raises(
        _provenance.InvalidBuildArtifactIdentityError,
        match=env_name,
    ):
        _provenance.build_environment()


@pytest.mark.parametrize(
    ("env_name", "artifact_index"),
    (
        ("JIHAD_CPP_BINARY_SHA", 0),
        ("JIHAD_WASM_BLOB_SHA", 1),
    ),
)
def test_build_environment_rejects_expected_pin_mismatch(
    build_artifacts: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    artifact_index: int,
) -> None:
    """A valid-looking pin for different bytes must fail loudly."""
    artifact = build_artifacts[artifact_index]
    mismatched_pin = hashlib.sha256(
        artifact.read_bytes() + b"definitely-different"
    ).hexdigest()
    assert mismatched_pin != _sha256(artifact)
    monkeypatch.setenv(env_name, mismatched_pin)

    with pytest.raises(
        _provenance.BuildArtifactHashMismatchError,
        match=env_name,
    ):
        _provenance.build_environment()


def test_build_environment_accepts_matching_expected_pins(
    build_artifacts: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Matching deployment attestations preserve the measured identities."""
    cpp_binary, wasm_blob = build_artifacts
    cpp_sha = _sha256(cpp_binary)
    wasm_sha = _sha256(wasm_blob)
    monkeypatch.setenv("JIHAD_SERVER_VERSION", "test-server-version")
    monkeypatch.setenv("JIHAD_CPP_BINARY_SHA", cpp_sha)
    monkeypatch.setenv("JIHAD_WASM_BLOB_SHA", wasm_sha)

    captured = _provenance.build_environment()

    assert captured.server_version.startswith(
        "test-server-version+server.sha256."
    )
    assert captured.cpp_binary_sha == cpp_sha
    assert captured.wasm_blob_sha == wasm_sha
    assert _provenance.build_environment_incomplete_fields(captured) == []


def test_legacy_unknown_null_build_environment_is_incomplete() -> None:
    """Old manifests remain readable, but can no longer verify as complete."""
    legacy = _provenance.BuildEnvironment(
        server_version="unknown",
        cpp_binary_sha=None,
        wasm_blob_sha=None,
        python_version="3.10.12",
    )

    assert set(_provenance.build_environment_incomplete_fields(legacy)) == {
        "server_version",
        "cpp_binary_sha",
        "wasm_blob_sha",
    }
    with pytest.raises(_provenance.BuildEnvironmentError):
        _provenance.require_complete_build_environment(legacy)


def test_cpp_path_env_cannot_redirect_identity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An env path must not replace the actually loaded native module."""
    decoy = tmp_path / "decoy.so"
    decoy.write_bytes(b"not-the-loaded-extension")
    monkeypatch.setenv("JIHAD_CPP_BINARY_PATH", str(decoy))

    path, sha256 = _provenance._loaded_cpp_binary_identity()

    assert path != decoy
    assert sha256 != _sha256(decoy)
