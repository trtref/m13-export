"""B5 wire-level tests for validate_toolchain_exists (Rule #76 wider sweep).

Founded J-PIPELINE.RULE76.BURN 2026-06-05 as part of
PIPELINE_INTEGRITY_CLOSURE_PLAN.md REV-1 §B5.

Coverage matrix (8 tests):
    1. Allow-list missing file → all toolchain_ids rejected (fail-loud)
    2. Known toolchain id → no exception (positive)
    3. Unknown toolchain id → ToolchainNotFoundError
    4. SHA matches pinned → no exception
    5. SHA mismatch with non-placeholder pin → ToolchainShaMismatchError
    6. Placeholder pin ('0'*64) is skipped (skeleton YAML scenario)
    7. ToolchainNotFoundError carries the rule attribute
    8. Both exceptions subclass AuthorityError (uniform error handling)
"""

from __future__ import annotations

import sys
from pathlib import Path
from textwrap import dedent

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from m13_py.server import _authority_validators as av  # noqa: E402


def _write_allow_list(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "TOOLCHAIN_ALLOW_LIST.yaml"
    p.write_text(body, encoding="utf-8")
    return p


def _patch_path(monkeypatch, path: Path) -> None:
    monkeypatch.setattr(av, "_TOOLCHAIN_ALLOW_LIST_PATH", path)


# ─── 1. Missing allow-list → fail-loud ──────────────────────────────────


def test_b5_missing_allow_list_rejects_all(monkeypatch, tmp_path):
    _patch_path(monkeypatch, tmp_path / "does-not-exist.yaml")
    with pytest.raises(av.ToolchainNotFoundError) as exc:
        av.validate_toolchain_exists("arm-none-eabi-gcc-12.2.1")
    assert "not in TOOLCHAIN_ALLOW_LIST.yaml" in str(exc.value)


# ─── 2. Known toolchain → positive ──────────────────────────────────────


def test_b5_known_toolchain_positive(monkeypatch, tmp_path):
    body = dedent(
        """\
        schema_version: 1
        allow_list:
          - id: arm-none-eabi-gcc-12.2.1-linux-x86_64
            status: active
            version_string: "gcc 12.2.1"
            binary_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
        """
    )
    _patch_path(monkeypatch, _write_allow_list(tmp_path, body))
    # Must not raise
    av.validate_toolchain_exists("arm-none-eabi-gcc-12.2.1-linux-x86_64")


# ─── 3. Unknown toolchain → ToolchainNotFoundError ─────────────────────


def test_b5_unknown_toolchain_rejected(monkeypatch, tmp_path):
    body = dedent(
        """\
        schema_version: 1
        allow_list:
          - id: arm-none-eabi-gcc-12.2.1-linux-x86_64
            status: active
            version_string: "gcc"
            binary_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
        """
    )
    _patch_path(monkeypatch, _write_allow_list(tmp_path, body))
    with pytest.raises(av.ToolchainNotFoundError) as exc:
        av.validate_toolchain_exists("arm-none-eabi-gcc-99.99.99-windows-arm64")
    # The error names the unknown id + lists valid ones
    msg = str(exc.value)
    assert "arm-none-eabi-gcc-99.99.99-windows-arm64" in msg
    assert "arm-none-eabi-gcc-12.2.1-linux-x86_64" in msg


# ─── 4. SHA matches pinned → positive ───────────────────────────────────


def test_b5_sha_match_positive(monkeypatch, tmp_path):
    body = dedent(
        """\
        schema_version: 1
        allow_list:
          - id: arm-none-eabi-gcc-12.2.1-linux-x86_64
            status: active
            version_string: "gcc"
            binary_sha256: "1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
        """
    )
    _patch_path(monkeypatch, _write_allow_list(tmp_path, body))
    # SHA matches the pin → no exception
    av.validate_toolchain_exists(
        "arm-none-eabi-gcc-12.2.1-linux-x86_64",
        expected_sha256="1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef",
    )


# ─── 5. SHA mismatch → ToolchainShaMismatchError ───────────────────────


def test_b5_sha_mismatch_rejected(monkeypatch, tmp_path):
    body = dedent(
        """\
        schema_version: 1
        allow_list:
          - id: arm-none-eabi-gcc-12.2.1-linux-x86_64
            status: active
            version_string: "gcc"
            binary_sha256: "1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
        """
    )
    _patch_path(monkeypatch, _write_allow_list(tmp_path, body))
    with pytest.raises(av.ToolchainShaMismatchError) as exc:
        av.validate_toolchain_exists(
            "arm-none-eabi-gcc-12.2.1-linux-x86_64",
            expected_sha256="deadbeef" * 8,
        )
    err = exc.value
    assert err.toolchain_id == "arm-none-eabi-gcc-12.2.1-linux-x86_64"
    assert err.expected_sha == "1234567890abcdef" * 4
    assert err.actual_sha == "deadbeef" * 8


# ─── 6. Placeholder pin '0'*64 is skipped (skeleton YAML) ──────────────


def test_b5_placeholder_pin_skipped(monkeypatch, tmp_path):
    """The skeleton TOOLCHAIN_ALLOW_LIST.yaml uses '0'*64 placeholders
    until the build pipeline populates the real SHAs. The validator
    skips the SHA check when the pin is the placeholder."""
    body = dedent(
        """\
        schema_version: 1
        allow_list:
          - id: arm-none-eabi-gcc-12.2.1-linux-x86_64
            status: active
            version_string: "gcc"
            binary_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
        """
    )
    _patch_path(monkeypatch, _write_allow_list(tmp_path, body))
    # SHA differs from placeholder but check is skipped → no exception
    av.validate_toolchain_exists(
        "arm-none-eabi-gcc-12.2.1-linux-x86_64",
        expected_sha256="aaaaaaaa" * 8,
    )


# ─── 7. ToolchainNotFoundError carries rule attribute ──────────────────


def test_b5_toolchain_not_found_carries_rule_attribute():
    err = av.ToolchainNotFoundError("test message")
    assert err.rule == "Rule #76 — Authority Chain Validation Discipline"


# ─── 8. Exception hierarchy (uniform error handling) ───────────────────


def test_b5_exception_hierarchy():
    """All toolchain errors are AuthorityError subclasses (Rule #13
    uniform error handling — endpoints can catch AuthorityError to
    handle ANY authority failure)."""
    assert issubclass(av.ToolchainNotFoundError, av.AuthorityError)
    assert issubclass(av.ToolchainShaMismatchError, av.AuthorityError)
    # And ValueError, so Pydantic field validators see them
    assert issubclass(av.ToolchainNotFoundError, ValueError)
    assert issubclass(av.ToolchainShaMismatchError, ValueError)
