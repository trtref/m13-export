from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tools" / "recover_frg_legacy_snapshot.py"
LIVE_MANIFEST = ROOT / "data" / "reference_oracles" / "raj_v4_bl5t1" / "RAW_BUNDLE_MANIFEST.yaml"
TARGET3 = LIVE_MANIFEST.parent / "raw" / "target3.dat"

spec = importlib.util.spec_from_file_location("recover_frg_legacy_snapshot", MODULE_PATH)
assert spec is not None and spec.loader is not None
recovery = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = recovery
spec.loader.exec_module(recovery)


def test_positive_recovery_reconstructs_all_recorded_hashes() -> None:
    files, expected = recovery.recover_bytes(ROOT, TARGET3)
    assert set(files) == set(recovery.REQUIRED_FILES)
    assert all(recovery._sha256_bytes(files[name]) == expected[name]["sha256"] for name in files)


def test_laun_decimal_recovery_matches_unique_recorded_hash() -> None:
    reference = recovery._load_json(ROOT / recovery.REFERENCE)
    laun = recovery._render_laun(reference, recovery._discover_legacy_root(ROOT))
    assert recovery._sha256_bytes(laun) == reference["source"]["source_files"]["laun.dat"]["sha256"]
    assert b"2.12743199e-01" in laun
    assert b"6.67895584e+01" in laun
    assert b"6.45506622e+01" in laun


def test_missing_exact_target3_fails_loud(tmp_path: Path) -> None:
    with pytest.raises(recovery.RecoveryError, match="target3 source is missing"):
        recovery.recover_bytes(ROOT, tmp_path / "missing.dat")


def test_write_then_verify_in_temporary_bundle(tmp_path: Path) -> None:
    output = tmp_path.relative_to(ROOT) if ROOT in tmp_path.parents else Path("tmp-test-output")
    if output == Path("tmp-test-output"):
        # ``write_bundle`` accepts an absolute output through pathlib joining semantics.
        output = tmp_path
    manifest = recovery.write_bundle(ROOT, output, TARGET3)
    assert recovery.verify_bundle(ROOT, manifest) == []


def test_tampered_recovered_file_is_detected(tmp_path: Path) -> None:
    manifest = recovery.write_bundle(ROOT, tmp_path, TARGET3)
    target = manifest.parent / "raw" / "tetac.dat"
    target.chmod(0o644)
    target.write_bytes(target.read_bytes() + b"tamper")
    findings = recovery.verify_bundle(ROOT, manifest)
    assert any("bundle:tetac.dat: SHA-256 drift" in finding for finding in findings)


def test_malformed_manifest_fails_closed(tmp_path: Path) -> None:
    manifest = tmp_path / recovery.MANIFEST_NAME
    manifest.write_text("files: [unterminated", encoding="utf-8")
    findings = recovery.verify_bundle(ROOT, manifest)
    assert findings and "cannot load recovery evidence" in findings[0]


def test_cli_live_repository_smoke() -> None:
    result = subprocess.run(
        [sys.executable, str(MODULE_PATH), "--check"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "FRG snapshot recovery: PASS" in result.stdout
