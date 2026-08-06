"""Rule #59 — unit tests for `tools/check_catalog_integrity.py`
(Rule #68 source-of-truth integrity / J-R7.RULE68.1).

The gate verifies every catalog file's SHA-256 fingerprint against
``web/public/data/rocket_models/catalog_manifest.json``. A drift —
file modified, added, or removed since the manifest was last sealed —
fails the build with per-file diff. The actual hashing logic lives in
``py_glue/m13_py/server/catalog_integrity.py`` (Rule #23 — same
algorithm as the runtime verifier + the manifest builder).

The 5 mandatory test cases per Rule #59:
 1. negative — a tampered catalog file (rehash != manifest entry) is
    detected as ``modified`` drift; the CLI exits 1 in ``--check``
    mode with the per-file diff on stderr.
 2. positive — a synthetic catalog with a matching manifest produces
    no drift; the CLI exits 0 with the "OK — catalog matches manifest"
    line.
 3. allow-list / waiver — the gate has no waiver concept (Rule #68 is
    intentionally strict — tampering MUST always be loud); the
    "valid configuration accepted" substitute is the positive case
    above, plus the ``--report`` mode which prints drift without
    failing (advisory).
 4. edge — missing manifest exits 2 (distinct from drift); calling
    without ``--check`` / ``--report`` is an argparse usage error
    (exit 2); ``_format_drift_line`` produces a deterministic string
    even when a SHA is None (added / removed entries).
 5. smoke — the gate's CLI runs against the live SSOT and exits 0
    (the catalog should be in sync — the J-R7.RULE68 founding session
    sealed the manifest).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_catalog_integrity.py"

# Add py_glue to the path so we can import catalog_integrity directly
# (the gate itself imports it via the same shim).
sys.path.insert(0, str(REPO_ROOT / "py_glue"))


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_catalog_integrity", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


@pytest.fixture()
def catalog_integrity():
    """Import the shared module used by the gate, the runtime verifier,
    and the manifest builder (Rule #23 single source of truth)."""
    from m13_py.server import catalog_integrity as ci
    return ci


def _seed_catalog(tmp_path: Path) -> tuple[Path, Path]:
    """Create a minimal valid catalog tree + sealed manifest pointing
    at it via env vars. Returns ``(catalog_root, manifest_path)``."""
    catalog = tmp_path / "rocket_models"
    rocket_dir = catalog / "test_rocket"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        "meta:\n  id: test_rocket\n  display_name: Test\n",
        encoding="utf-8",
    )
    (rocket_dir / "aero_coeffs.csv").write_text(
        "Mach,CA\n0.0,0.30\n1.0,0.40\n",
        encoding="utf-8",
    )
    manifest_path = tmp_path / "catalog_manifest.json"
    return catalog, manifest_path


def _seal_manifest(catalog_integrity, catalog: Path, manifest_path: Path) -> None:
    """Compute + write the manifest covering ``catalog`` to
    ``manifest_path`` (same algorithm the production builder uses)."""
    manifest = catalog_integrity.compute_catalog_manifest(catalog)
    catalog_integrity.write_manifest(manifest, manifest_path)


def _run_gate(catalog: Path, manifest_path: Path, *args: str) -> subprocess.CompletedProcess:
    """Run the gate with ``JIHAD_CATALOG_PATH`` + ``JIHAD_CATALOG_MANIFEST_PATH``
    pointed at the sandbox."""
    env = {
        **os.environ,
        "JIHAD_CATALOG_PATH": str(catalog),
        "JIHAD_CATALOG_MANIFEST_PATH": str(manifest_path),
    }
    return subprocess.run(
        [sys.executable, str(GATE_PATH), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
        timeout=60,
    )


# ---------------------------------------------------------------------------
# 1. Negative — tampered file → drift detected → exit 1
# ---------------------------------------------------------------------------


def test_negative_modified_file_detected(tmp_path: Path, catalog_integrity) -> None:
    """A YAML file edited after the manifest was sealed produces a
    ``modified`` drift entry, the CLI exits 1, and the per-file diff
    surfaces the rocket id + file path on stderr."""
    catalog, manifest_path = _seed_catalog(tmp_path)
    _seal_manifest(catalog_integrity, catalog, manifest_path)
    # Tamper with the YAML AFTER sealing — the canonical Rule #68
    # founding scenario (attacker edits a file between CI and runtime).
    (catalog / "test_rocket" / "rocket_properties.yaml").write_text(
        "meta:\n  id: test_rocket\n  display_name: TAMPERED\n",
        encoding="utf-8",
    )
    result = _run_gate(catalog, manifest_path, "--check")
    assert result.returncode == 1, (
        f"expected exit 1 on tampered file, got {result.returncode}:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "drifted" in result.stderr
    assert "rocket_properties.yaml" in result.stderr


def test_negative_added_file_detected(tmp_path: Path, catalog_integrity) -> None:
    """A new file added after sealing produces an ``added`` drift entry
    (the rocket bypassed manifest regeneration — equally dangerous as
    a modification per Rule #68)."""
    catalog, manifest_path = _seed_catalog(tmp_path)
    _seal_manifest(catalog_integrity, catalog, manifest_path)
    (catalog / "test_rocket" / "extra.csv").write_text("new,data\n", encoding="utf-8")
    result = _run_gate(catalog, manifest_path, "--check")
    assert result.returncode == 1
    assert "added" in result.stderr
    assert "extra.csv" in result.stderr


# ---------------------------------------------------------------------------
# 2. Positive — matching manifest passes silently
# ---------------------------------------------------------------------------


def test_positive_matching_catalog_passes(tmp_path: Path, catalog_integrity) -> None:
    """A catalog whose contents exactly match the sealed manifest yields
    exit 0 with the documented OK line."""
    catalog, manifest_path = _seed_catalog(tmp_path)
    _seal_manifest(catalog_integrity, catalog, manifest_path)
    result = _run_gate(catalog, manifest_path, "--check")
    assert result.returncode == 0, (
        f"expected exit 0 on clean catalog, got {result.returncode}:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "OK" in result.stdout
    assert "catalog matches manifest" in result.stdout


# ---------------------------------------------------------------------------
# 3. Allow-list substitute — `--report` advisory mode + format helper
# ---------------------------------------------------------------------------


def test_advisory_report_mode_does_not_fail_on_drift(tmp_path: Path, catalog_integrity) -> None:
    """``--report`` mode prints drift detail but always exits 0
    (Rule #68 has no waiver; ``--report`` is the documented advisory
    surface, distinct from ``--check`` which exits 1)."""
    catalog, manifest_path = _seed_catalog(tmp_path)
    _seal_manifest(catalog_integrity, catalog, manifest_path)
    # Tamper, then run in --report mode.
    (catalog / "test_rocket" / "rocket_properties.yaml").write_text(
        "meta:\n  id: test_rocket\n  display_name: DRIFTED\n",
        encoding="utf-8",
    )
    result = _run_gate(catalog, manifest_path, "--report")
    assert result.returncode == 0, (
        f"--report must exit 0 even on drift; got {result.returncode}:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    # Drift details print to stdout in --report mode.
    assert "drifted" in result.stdout


# ---------------------------------------------------------------------------
# 4. Edge — missing manifest, missing flags, format helper, empty case
# ---------------------------------------------------------------------------


def test_edge_missing_manifest_exits_2(tmp_path: Path) -> None:
    """A missing manifest exits 2 (distinct from drift's exit 1) with
    the build-manifest resolve hint on stderr — Rule #13 actionable
    error, NOT silent acceptance."""
    catalog = tmp_path / "rocket_models"
    rocket_dir = catalog / "test_rocket"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "rocket_properties.yaml").write_text(
        "meta:\n  id: test_rocket\n",
        encoding="utf-8",
    )
    # Point at a manifest path that doesn't exist.
    manifest_path = tmp_path / "does_not_exist.json"
    result = _run_gate(catalog, manifest_path, "--check")
    assert result.returncode == 2, (
        f"expected exit 2 on missing manifest, got {result.returncode}:\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "build_catalog_manifest.py" in result.stderr


def test_edge_missing_mode_flag_is_argparse_usage_error() -> None:
    """The gate's ``--check`` / ``--report`` are in a
    ``mutually_exclusive_group(required=True)``. Calling without either
    is a documented argparse usage error (exit 2)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=15,
    )
    assert result.returncode == 2, (
        f"expected argparse exit 2 with no mode flag, got {result.returncode}"
    )
    # argparse prints usage to stderr.
    assert "required" in result.stderr.lower() or "usage" in result.stderr.lower()


def test_edge_format_drift_line_handles_none_sha(gate, catalog_integrity) -> None:
    """``_format_drift_line`` must handle ``DriftEntry`` rows where one
    of the SHAs is ``None`` (added / removed entries) — the dash is
    the documented placeholder."""
    added = catalog_integrity.DriftEntry(
        rocket_id="rocket_a",
        path="new_file.csv",
        change_kind="added",
        expected_sha256=None,
        actual_sha256="deadbeefcafef00d" * 4,  # 64 hex chars
    )
    line_added = gate._format_drift_line(added)
    assert "added" in line_added
    assert "rocket_a" in line_added
    assert "new_file.csv" in line_added
    # The dash placeholder appears where the expected SHA is None.
    assert "—" in line_added or "-" in line_added

    removed = catalog_integrity.DriftEntry(
        rocket_id="rocket_b",
        path="dropped.csv",
        change_kind="removed",
        expected_sha256="0123456789abcdef" * 4,
        actual_sha256=None,
    )
    line_removed = gate._format_drift_line(removed)
    assert "removed" in line_removed
    assert "rocket_b" in line_removed


# ---------------------------------------------------------------------------
# 5. Smoke — live repo run
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_exits_zero() -> None:
    """The blocking CLI exits 0 on the production catalog — the
    J-R7.RULE68 founding session sealed a manifest that matches the
    on-disk catalog. Any future drift in CI would catch this regression."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )
    assert result.returncode == 0, (
        f"live repo catalog drifted from sealed manifest:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "OK" in result.stdout
