"""Rule #59 unit tests for `tools/check_authority_validation.py`.

Founded: J-PIPELINE.RULE76.GATE 2026-06-05 as part of
PIPELINE_INTEGRITY_CLOSURE_PLAN.md REV-1 §B6.

Coverage matrix (7 tests, Rule #59 minimum 5):
    1. TOOLCHAIN missing → error
    2. TOOLCHAIN positive → no errors
    3. TOOLCHAIN duplicate id → error
    4. TOOLCHAIN bad SHA shape → error
    5. TOOLCHAIN bad status enum → error
    6. DEPRECATIONS bad target shape → error
    7. Live repo TOOLCHAIN_ALLOW_LIST.yaml parses (smoke test)
"""

from __future__ import annotations

import sys
from pathlib import Path
from textwrap import dedent

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_authority_validation as gate  # noqa: E402


def _write(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return p


_GOOD_TC_BODY = dedent(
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
    deprecations: []
    """
)


# ─── 1. Missing file → error ────────────────────────────────────────────


def test_b6_toolchain_missing_file_errors(tmp_path):
    findings = gate.check_toolchain_allow_list(tmp_path / "does-not-exist.yaml")
    assert any("missing" in f.message.lower() for f in findings)
    assert any(f.severity == "error" for f in findings)


# ─── 2. Positive: well-formed allow-list passes ────────────────────────


def test_b6_toolchain_positive(tmp_path):
    path = _write(tmp_path, "TOOLCHAIN_ALLOW_LIST.yaml", _GOOD_TC_BODY)
    findings = gate.check_toolchain_allow_list(path)
    errors = [f for f in findings if f.severity == "error"]
    assert errors == [], f"unexpected errors: {[f.message for f in errors]}"


def test_exemption_valid_toolchain_allow_list_entry_passes(tmp_path):
    """A fully identified deprecated toolchain remains a legal allow-list row."""
    body = _GOOD_TC_BODY.replace("status: active", "status: deprecated")
    path = _write(tmp_path, "TOOLCHAIN_ALLOW_LIST.yaml", body)
    findings = gate.check_toolchain_allow_list(path)
    assert [f for f in findings if f.severity == "error"] == []


# ─── 3. Duplicate id → error ────────────────────────────────────────────


def test_b6_toolchain_duplicate_id_errors(tmp_path):
    body = dedent(
        """\
        schema_version: 1
        allow_list:
          - id: dup-id
            status: active
            version_string: gcc
            binary_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
          - id: dup-id
            status: active
            version_string: gcc
            binary_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
        """
    )
    path = _write(tmp_path, "TOOLCHAIN_ALLOW_LIST.yaml", body)
    findings = gate.check_toolchain_allow_list(path)
    assert any("duplicate" in f.message.lower() for f in findings)


# ─── 4. Bad SHA shape → error ───────────────────────────────────────────


def test_b6_toolchain_bad_sha_shape_errors(tmp_path):
    body = dedent(
        """\
        schema_version: 1
        allow_list:
          - id: bad-sha
            status: active
            version_string: gcc
            binary_sha256: "not-a-valid-sha"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
        """
    )
    path = _write(tmp_path, "TOOLCHAIN_ALLOW_LIST.yaml", body)
    findings = gate.check_toolchain_allow_list(path)
    assert any("binary_sha256" in f.message for f in findings)


# ─── 5. Bad status enum → error ─────────────────────────────────────────


def test_b6_toolchain_bad_status_errors(tmp_path):
    body = dedent(
        """\
        schema_version: 1
        allow_list:
          - id: bad-status
            status: yolo
            version_string: gcc
            binary_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            linker_sha256: "0000000000000000000000000000000000000000000000000000000000000000"
            flags_canonical_hash: "0000000000000000000000000000000000000000000000000000000000000000"
            host_platform: linux-x86_64
            dal: A
        """
    )
    path = _write(tmp_path, "TOOLCHAIN_ALLOW_LIST.yaml", body)
    findings = gate.check_toolchain_allow_list(path)
    assert any("status" in f.message and "yolo" in f.message for f in findings)


# ─── 6. DEPRECATIONS bad target shape → error ──────────────────────────


def test_b6_deprecations_bad_target_errors(tmp_path):
    body = dedent(
        """\
        schema_version: 1
        entries:
          - id: bad-alias
            kind: algorithm
            target: "no-colon-here"
            replacement: "valid-replacement"
        """
    )
    path = _write(tmp_path, "DEPRECATIONS.yaml", body)
    findings = gate.check_deprecations_algorithm_aliases(path)
    assert any("target" in f.message.lower() for f in findings)


# ─── 7. Live repo TOOLCHAIN_ALLOW_LIST.yaml smoke ──────────────────────


def test_b6_live_repo_toolchain_parses():
    findings = gate.check_toolchain_allow_list()
    errors = [f for f in findings if f.severity == "error"]
    # Skeleton yaml is valid (uses '0'*64 placeholders, all enums OK)
    assert errors == [], (
        f"live repo TOOLCHAIN_ALLOW_LIST.yaml has gate errors: "
        f"{[f.message for f in errors]}"
    )
