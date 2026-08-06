"""Unit tests for :file:`tools/check_artifact_provenance.py` (Rule #59).

The gate enforces Rule #67 (Artifact Provenance Discipline). These tests
prove the gate actually catches what it claims to catch:

  • Live-repo smoke: the real inventory + real source modules pass `--check`.
  • Live-repo detail: the 4 wired + 1 pending surfaces are reported.
  • Negative: a wired entry whose manifest_builder / verify_endpoint is
    missing in source fails the gate.
  • Positive control: a minimal but fully-valid wired entry passes.
  • Pending-without-tracker: a pending entry missing mock_debt_id /
    remove_by_session fails.
  • Completeness scan: a server module with a `def _build*manifest` that is
    NOT in the inventory fails (a new signed artifact added unregistered).
  • Schema: missing schema_version fails with exit 2.
  • Taxonomy: a bad `kind` enum value fails.
  • Advisory mode (`--report`) exits 0 even with violations.
  • JSON mode emits a parseable manifest with wired/pending/ok keys.

@req Rule #59 (Test-the-Tester) + Rule #67 (Artifact Provenance).
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_artifact_provenance.py"


def _run_gate(*args: str) -> subprocess.CompletedProcess:
    """Invoke the REAL gate against the real repo."""
    return subprocess.run(
        [sys.executable, str(GATE), *args],
        capture_output=True,
        text=True,
    )


def _make_fake_repo(tmp_path: Path) -> tuple[Path, Path]:
    """Lay out a minimal fake repo (tools/ + docs/system/ + server dir) and
    copy the gate into it. Returns (repo_root, gate_path).

    The gate derives ROOT from its own ``__file__`` (parents[1]), so copying
    it into ``<repo>/tools/`` makes ``<repo>`` the effective root — the same
    isolation pattern the durable-evidence gate's tests use."""
    repo = tmp_path / "fakerepo"
    (repo / "tools").mkdir(parents=True)
    (repo / "docs" / "system").mkdir(parents=True)
    (repo / "py_glue" / "m13_py" / "server").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    gate_dst = repo / "tools" / "check_artifact_provenance.py"
    gate_dst.write_text(GATE.read_text())
    return repo, gate_dst


def _run_fake(gate: Path, repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(gate), *args],
        capture_output=True,
        text=True,
        cwd=str(repo),
    )


def _write_inventory(repo: Path, body: str) -> None:
    (repo / "docs" / "system" / "PROVENANCE_INVENTORY.yaml").write_text(
        textwrap.dedent(body).strip() + "\n"
    )


# A fully-valid wired module: defines the record class, the signed-hash field,
# the manifest builder (also matches the `_build*manifest` completeness scan),
# the manifest-hash fn, the verify endpoint, and references the snapshot helper.
_VALID_MODULE = textwrap.dedent("""
    class FooRecord:
        signed_hash: str = ""

    def _build_foo_manifest(rec):
        return build_catalog_snapshot(rec)

    def _foo_manifest_hash(m):
        return "deadbeef"

    def verify_foo_provenance(foo_id):
        return {}

    def build_catalog_snapshot(rec):
        return rec
""").strip()


_VALID_ENTRY = """
    schema_version: 1
    taxonomy:
      kind: [sign, lock, release]
      status: [wired, pending]
    entries:
      - id: foo-sign
        module: py_glue/m13_py/server/foo.py
        kind: sign
        record_class: FooRecord
        signed_hash_field: signed_hash
        external_resources:
          - "the foo catalog folder"
        snapshot_helper: _provenance.build_catalog_snapshot
        manifest_builder: _build_foo_manifest
        manifest_hash_fn: _foo_manifest_hash
        verify_endpoint: verify_foo_provenance
        drift_test: tests/test_foo_provenance.py
        status: wired
"""


# ---------------------------------------------------------------------------
# Live-repo smoke (positive)
# ---------------------------------------------------------------------------
def test_live_repo_passes():
    """The real inventory + real source files must satisfy the contract.

    This is the smoke test that prevents the most catastrophic regression:
    someone deleting vehicles.py::_build_sign_manifest or
    missions.py::verify_simulation_scenario_lock_provenance would fail this test."""
    result = _run_gate("--check")
    assert result.returncode == 0, (
        f"live repo failed Rule #67 gate:\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
    assert "All Rule #67 provenance contracts intact." in result.stdout


def test_live_repo_lists_four_wired_and_one_pending():
    """The live authority inventory names the four current signing surfaces.

    FlightExecution v2 and the former mission-lock aggregate are not active
    signing authorities.  FlightRelease stays explicit and pending until the
    replacement board-event contract and evidence authorities exist.
    """
    result = _run_gate("--check")
    assert "Wired signed artifacts: 4" in result.stdout
    assert "vehicle-sign" in result.stdout
    assert "mission-sign" in result.stdout
    assert "flight-gnc-package-sign" in result.stdout
    assert "burn-sign" in result.stdout
    assert "Pending signed artifacts (tracked, not enforced): 1" in result.stdout
    assert "flight-release" in result.stdout
    assert "flight-release-evidence-authority-not-wired" in result.stdout


# ---------------------------------------------------------------------------
# Negative — a wired entry whose source wiring is missing
# ---------------------------------------------------------------------------
def test_wired_entry_missing_manifest_builder_fails(tmp_path):
    """A wired entry that names a manifest_builder which does NOT exist in the
    module must fail. This is the core Rule #67 check — a signed artifact that
    claims to build a manifest but doesn't."""
    repo, gate = _make_fake_repo(tmp_path)
    # Module HAS the verify + hash + class + field + snapshot, but the named
    # manifest builder is absent (no `def _build_foo_manifest`).
    (repo / "py_glue" / "m13_py" / "server" / "foo.py").write_text(textwrap.dedent("""
        class FooRecord:
            signed_hash: str = ""
        def _foo_manifest_hash(m):
            return "x"
        def verify_foo_provenance(fid):
            return {}
        def build_catalog_snapshot(rec):
            return rec
    """).strip())
    (repo / "tests" / "test_foo_provenance.py").write_text("def test_x(): pass")
    _write_inventory(repo, _VALID_ENTRY)

    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 1, (
        f"gate failed to catch missing manifest_builder:\n{result.stdout}\n{result.stderr}"
    )
    assert "manifest_builder" in result.stderr
    assert "_build_foo_manifest" in result.stderr


def test_wired_entry_missing_verify_endpoint_fails(tmp_path):
    """A wired entry whose verify_endpoint is absent must fail — there is no
    way to detect drift, which is the whole point of Rule #67."""
    repo, gate = _make_fake_repo(tmp_path)
    (repo / "py_glue" / "m13_py" / "server" / "foo.py").write_text(textwrap.dedent("""
        class FooRecord:
            signed_hash: str = ""
        def _build_foo_manifest(rec):
            return build_catalog_snapshot(rec)
        def _foo_manifest_hash(m):
            return "x"
        def build_catalog_snapshot(rec):
            return rec
    """).strip())
    (repo / "tests" / "test_foo_provenance.py").write_text("def test_x(): pass")
    _write_inventory(repo, _VALID_ENTRY)

    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 1
    assert "verify_endpoint" in result.stderr
    assert "verify_foo_provenance" in result.stderr


# ---------------------------------------------------------------------------
# Positive control — a minimal but fully-valid wired entry passes
# ---------------------------------------------------------------------------
def test_valid_minimal_wired_registry_passes(tmp_path):
    """A fake repo whose module defines every named symbol + has the drift
    test file passes cleanly. Proves the negative tests fail for the RIGHT
    reason (the wiring), not because the gate rejects everything."""
    repo, gate = _make_fake_repo(tmp_path)
    (repo / "py_glue" / "m13_py" / "server" / "foo.py").write_text(_VALID_MODULE)
    (repo / "tests" / "test_foo_provenance.py").write_text("def test_x(): pass")
    _write_inventory(repo, _VALID_ENTRY)

    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 0, (
        f"valid registry rejected:\n{result.stdout}\n{result.stderr}"
    )
    assert "All Rule #67 provenance contracts intact." in result.stdout


# ---------------------------------------------------------------------------
# Pending entry must carry a tracker
# ---------------------------------------------------------------------------
def test_pending_without_tracker_fails(tmp_path):
    """A pending entry with no mock_debt_id / remove_by_session is a silently
    forgotten gap — Rule #11 requires every gap to carry a remove_by_session."""
    repo, gate = _make_fake_repo(tmp_path)
    _write_inventory(repo, """
        schema_version: 1
        taxonomy:
          kind: [sign, lock, release]
          status: [wired, pending]
        entries:
          - id: orphan-pending
            module: py_glue/m13_py/server/orphan.py
            kind: release
            external_resources:
              - "some upstream"
            status: pending
    """)

    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 1
    assert "mock_debt_id" in result.stderr
    assert "remove_by_session" in result.stderr


def test_pending_with_tracker_passes(tmp_path):
    """A pending entry WITH both tracker fields passes — that's how cert_pack
    is allowed to remain unenforced while the gap stays tracked."""
    repo, gate = _make_fake_repo(tmp_path)
    _write_inventory(repo, """
        schema_version: 1
        taxonomy:
          kind: [sign, lock, release]
          status: [wired, pending]
        entries:
          - id: tracked-pending
            module: py_glue/m13_py/server/tracked.py
            kind: release
            external_resources:
              - "some upstream"
            status: pending
            mock_debt_id: tracked-pending-debt
            remove_by_session: J-FUTURE.1
    """)

    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 0, result.stderr
    assert "All Rule #67 provenance contracts intact." in result.stdout


# ---------------------------------------------------------------------------
# Completeness scan — unregistered manifest builder
# ---------------------------------------------------------------------------
def test_unregistered_manifest_builder_is_caught(tmp_path):
    """A server module with a `def _build*manifest` that is NOT in the
    inventory must be flagged — a new signed artifact added without
    registering it is exactly the Rule #67 gap the scan prevents."""
    repo, gate = _make_fake_repo(tmp_path)
    (repo / "py_glue" / "m13_py" / "server" / "rogue.py").write_text(textwrap.dedent("""
        def _build_rogue_manifest(rec):
            return rec
    """).strip())
    # Empty inventory — the rogue module is not registered.
    _write_inventory(repo, """
        schema_version: 1
        taxonomy:
          kind: [sign, lock, release]
          status: [wired, pending]
        entries: []
    """)

    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 1, (
        f"completeness scan missed an unregistered builder:\n{result.stdout}\n{result.stderr}"
    )
    assert "rogue.py" in result.stderr
    assert "PROVENANCE_INVENTORY.yaml" in result.stderr


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------
def test_missing_schema_version_fails(tmp_path):
    repo, gate = _make_fake_repo(tmp_path)
    (repo / "docs" / "system" / "PROVENANCE_INVENTORY.yaml").write_text("entries: []\n")
    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 2, "missing schema_version must fail with code 2"
    assert "schema_version" in result.stderr


def test_missing_inventory_fails(tmp_path):
    repo, gate = _make_fake_repo(tmp_path)
    # No PROVENANCE_INVENTORY.yaml at all.
    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 2
    assert "inventory not found" in result.stderr


# ---------------------------------------------------------------------------
# Taxonomy enforcement (Rule #62)
# ---------------------------------------------------------------------------
def test_bad_taxonomy_enum_fails(tmp_path):
    """An entry with a `kind` value outside the declared enum fails (Rule #62)."""
    repo, gate = _make_fake_repo(tmp_path)
    (repo / "py_glue" / "m13_py" / "server" / "foo.py").write_text(_VALID_MODULE)
    (repo / "tests" / "test_foo_provenance.py").write_text("def test_x(): pass")
    _write_inventory(repo, """
        schema_version: 1
        taxonomy:
          kind: [sign, lock, release]
          status: [wired, pending]
        entries:
          - id: bad-kind
            module: py_glue/m13_py/server/foo.py
            kind: smuggle
            record_class: FooRecord
            signed_hash_field: signed_hash
            external_resources:
              - "x"
            snapshot_helper: _provenance.build_catalog_snapshot
            manifest_builder: _build_foo_manifest
            manifest_hash_fn: _foo_manifest_hash
            verify_endpoint: verify_foo_provenance
            drift_test: tests/test_foo_provenance.py
            status: wired
    """)

    result = _run_fake(gate, repo, "--check")
    assert result.returncode == 1
    assert "not in declared enum" in result.stderr
    assert "smuggle" in result.stderr


# ---------------------------------------------------------------------------
# Advisory mode never fails
# ---------------------------------------------------------------------------
def test_report_mode_never_fails(tmp_path):
    """`--report` exits 0 even with violations, so a founding gate can run
    advisory until its pending surfaces close (Rule #60 grace)."""
    repo, gate = _make_fake_repo(tmp_path)
    # A wired entry whose module doesn't even exist → a violation.
    _write_inventory(repo, """
        schema_version: 1
        taxonomy:
          kind: [sign, lock, release]
          status: [wired, pending]
        entries:
          - id: broken
            module: py_glue/m13_py/server/nowhere.py
            kind: sign
            record_class: Nope
            signed_hash_field: signed_hash
            external_resources:
              - "x"
            snapshot_helper: _provenance.build_catalog_snapshot
            manifest_builder: _build_nope_manifest
            manifest_hash_fn: _nope_hash
            verify_endpoint: verify_nope
            drift_test: tests/test_nope.py
            status: wired
    """)

    blocking = _run_fake(gate, repo, "--check")
    assert blocking.returncode == 1

    advisory = _run_fake(gate, repo, "--report")
    assert advisory.returncode == 0
    assert "advisory mode" in advisory.stdout


# ---------------------------------------------------------------------------
# JSON mode (machine-readable)
# ---------------------------------------------------------------------------
def test_json_mode_emits_parseable_manifest():
    """`--json` emits a parseable manifest with wired/pending/ok keys against
    the real repo, exit 0."""
    result = _run_gate("--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert "vehicle-sign" in payload["wired"]
    assert "burn-sign" in payload["wired"]
    pending_ids = {p["id"] for p in payload["pending"]}
    assert "flight-release" in pending_ids
    # The pending entry carries its tracker in the JSON.
    release = next(p for p in payload["pending"] if p["id"] == "flight-release")
    assert (
        release["mock_debt_id"]
        == "flight-release-evidence-authority-not-wired"
    )
    assert (
        release["remove_by_session"]
        == "J-FLIGHT-RELEASE-EVIDENCE-AUTHORITY"
    )
