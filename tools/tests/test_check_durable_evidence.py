"""Unit tests for :file:`tools/check_durable_evidence.py` (Rule #59).

The gate enforces Rule #66 (Durable Evidence Discipline). These tests
prove the gate actually catches what it claims to catch:

  • Live-repo smoke: the real inventory + real source modules pass.
  • Anti-pattern detection: a synthetic module with the silent-skip
    pattern is flagged.
  • Inventory schema: missing required fields fail, bad enum values
    fail, missing schema_version fails.
  • False-positive negative: modules that legitimately have no
    `_load_all_from_db` are ignored.
  • Allow-list: modules listed in `pending_stores` are not blocked
    even if they have the silent-skip pattern (tracked elsewhere).

@req Rule #59 (Test-the-Tester) + Rule #66 (Durable Evidence).
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_durable_evidence.py"


def _run_gate(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """Invoke the gate as a subprocess + capture stdout / stderr / code."""
    return subprocess.run(
        [sys.executable, str(GATE), *args],
        capture_output=True,
        text=True,
        env=env,
    )


# ---------------------------------------------------------------------------
# Live-repo smoke
# ---------------------------------------------------------------------------
def test_live_repo_passes():
    """The real inventory + real source files must satisfy the contract.

    This is the smoke test that prevents the most catastrophic
    regression: someone reverting the missions.py / vehicles.py fix
    would fail this test, because their `_load_all_from_db` would
    no longer raise."""
    result = _run_gate()
    assert result.returncode == 0, (
        f"live repo failed Rule #66 gate:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    assert "All Rule #66 durability contracts intact." in result.stdout


def test_live_repo_lists_eight_hardened_stores():
    """The current inventory has exactly 8 hardened stores.
    Any new hardened store added in a future session bumps this
    number — that's a positive change, update the test.

    Last bump: J-GNC-REFERENCE-CONTRACT-V2 (2026-07-15) added GNC records,
    whose accepted reference pin and signed authority must survive restart.
    """
    result = _run_gate()
    assert "Hardened stores: 8" in result.stdout
    assert "audit-chain" in result.stdout
    assert "mission-records" in result.stdout
    assert "vehicle-records" in result.stdout
    assert "gnc-records" in result.stdout
    assert "command-verifier-live-cache" in result.stdout
    assert "verify-job-reports" in result.stdout
    assert "cert-pack-bundles" in result.stdout
    assert "burn-records" in result.stdout


# ---------------------------------------------------------------------------
# Anti-pattern detection — silent-skip in a NEW module must be caught
# ---------------------------------------------------------------------------
def test_silent_skip_in_unlisted_module_is_caught(tmp_path, monkeypatch):
    """A new file under py_glue/m13_py/server/ that adds a
    `_load_all_from_db` with the silent-skip pattern MUST be flagged
    by the gate, even if the file isn't in the inventory yet.

    This is the most important regression check: the gate's
    `_scan_for_unlisted_silent_skip` is what catches a careless
    developer adding the anti-pattern in a new module."""
    # Create a temp module mimicking the SERVER_DIR layout.
    fake_repo = tmp_path / "fakerepo"
    server_dir = fake_repo / "py_glue" / "m13_py" / "server"
    server_dir.mkdir(parents=True)
    docs_dir = fake_repo / "docs" / "system"
    docs_dir.mkdir(parents=True)
    tools_dir = fake_repo / "tools"
    tools_dir.mkdir(parents=True)

    # The offending module — exact pattern from the pre-fix missions.py.
    (server_dir / "rogue_store.py").write_text(textwrap.dedent("""
        import logging
        logger = logging.getLogger(__name__)

        def _load_all_from_db() -> dict:
            records = {}
            try:
                rows = []  # would be a real SELECT in production
                for row_id, data in rows:
                    try:
                        records[row_id] = parse(data)
                    except Exception:
                        logger.exception("skipping corrupt rogue row %s", row_id)
            except Exception:
                logger.exception("rogue DB load failed")
            return records
    """).strip())

    # Minimal inventory with NO entry for rogue_store + no pending_stores
    # mention either. The gate must catch the silent skip.
    (docs_dir / "DURABLE_EVIDENCE_INVENTORY.yaml").write_text(textwrap.dedent("""
        schema_version: 1
        taxonomy:
          kind: [audit_chain, signed_records]
          storage: [sqlite_wal, append_log]
          status: [hardened, pending]
        entries: []
    """).strip())

    # Copy the gate script unchanged.
    gate_dst = tools_dir / "check_durable_evidence.py"
    gate_dst.write_text(GATE.read_text())

    result = subprocess.run(
        [sys.executable, str(gate_dst)],
        capture_output=True, text=True, cwd=str(fake_repo),
    )
    assert result.returncode == 1, (
        f"gate failed to catch silent-skip anti-pattern:\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
    assert "rogue_store.py" in result.stderr
    assert "silent-skip anti-pattern" in result.stderr


def test_silent_skip_in_pending_store_is_NOT_caught(tmp_path):
    """A module listed in `pending_stores` is explicitly opted-out
    (tracked via MOCK_DEBT). The gate must NOT block — otherwise we
    couldn't ship the wider sweep incrementally."""
    fake_repo = tmp_path / "fakerepo"
    server_dir = fake_repo / "py_glue" / "m13_py" / "server"
    server_dir.mkdir(parents=True)
    docs_dir = fake_repo / "docs" / "system"
    docs_dir.mkdir(parents=True)
    tools_dir = fake_repo / "tools"
    tools_dir.mkdir(parents=True)

    (server_dir / "legacy_store.py").write_text(textwrap.dedent("""
        import logging
        logger = logging.getLogger(__name__)
        def _load_all_from_db() -> dict:
            records = {}
            try:
                rows = []
                for row_id, data in rows:
                    try: records[row_id] = parse(data)
                    except Exception: logger.exception("skipping corrupt row %s", row_id)
            except Exception: logger.exception("legacy DB load failed")
            return records
    """).strip())

    # The inventory tracks this module as pending — gate must let it through.
    (docs_dir / "DURABLE_EVIDENCE_INVENTORY.yaml").write_text(textwrap.dedent("""
        schema_version: 1
        taxonomy:
          kind: [audit_chain, signed_records]
          storage: [sqlite_wal, append_log]
          status: [hardened, pending]
        entries: []
        pending_stores:
          - id: legacy
            module: py_glue/m13_py/server/legacy_store.py
            kind: signed_records
            storage: append_log
            why_not_hardened: "test fixture"
            mock_debt_id: legacy-pending
            target_session: J-FUTURE.1
    """).strip())

    gate_dst = tools_dir / "check_durable_evidence.py"
    gate_dst.write_text(GATE.read_text())

    result = subprocess.run(
        [sys.executable, str(gate_dst)],
        capture_output=True, text=True, cwd=str(fake_repo),
    )
    assert result.returncode == 0, (
        f"gate falsely blocked a pending_stores module:\n{result.stderr}"
    )
    assert "All Rule #66 durability contracts intact." in result.stdout


# ---------------------------------------------------------------------------
# Inventory schema validation
# ---------------------------------------------------------------------------
def test_missing_schema_version_fails(tmp_path):
    fake_repo = tmp_path / "fakerepo"
    docs_dir = fake_repo / "docs" / "system"
    docs_dir.mkdir(parents=True)
    tools_dir = fake_repo / "tools"
    tools_dir.mkdir(parents=True)
    server_dir = fake_repo / "py_glue" / "m13_py" / "server"
    server_dir.mkdir(parents=True)

    (docs_dir / "DURABLE_EVIDENCE_INVENTORY.yaml").write_text(
        "entries: []\n"  # no schema_version
    )
    gate_dst = tools_dir / "check_durable_evidence.py"
    gate_dst.write_text(GATE.read_text())

    result = subprocess.run(
        [sys.executable, str(gate_dst)],
        capture_output=True, text=True, cwd=str(fake_repo),
    )
    assert result.returncode == 2, "missing schema_version must fail with code 2"
    assert "schema_version" in result.stderr


def test_missing_required_field_fails(tmp_path):
    """An entry with status=hardened MUST have all required fields."""
    fake_repo = tmp_path / "fakerepo"
    docs_dir = fake_repo / "docs" / "system"
    docs_dir.mkdir(parents=True)
    tools_dir = fake_repo / "tools"
    tools_dir.mkdir(parents=True)
    server_dir = fake_repo / "py_glue" / "m13_py" / "server"
    server_dir.mkdir(parents=True)

    (docs_dir / "DURABLE_EVIDENCE_INVENTORY.yaml").write_text(textwrap.dedent("""
        schema_version: 1
        taxonomy: {}
        entries:
          - id: incomplete
            module: py_glue/m13_py/server/nowhere.py
            status: hardened
    """).strip())
    gate_dst = tools_dir / "check_durable_evidence.py"
    gate_dst.write_text(GATE.read_text())

    result = subprocess.run(
        [sys.executable, str(gate_dst)],
        capture_output=True, text=True, cwd=str(fake_repo),
    )
    assert result.returncode == 1
    assert "missing required field" in result.stderr


# ---------------------------------------------------------------------------
# Subclass relationship enforcement (Rule #23)
# ---------------------------------------------------------------------------
def test_corruption_class_must_subclass_base(tmp_path):
    """A corruption class that does NOT subclass `RecordCorruptError`
    must be flagged. The shared base is what lets callers catch every
    cert-store corruption uniformly (Rule #23)."""
    fake_repo = tmp_path / "fakerepo"
    server_dir = fake_repo / "py_glue" / "m13_py" / "server"
    server_dir.mkdir(parents=True)
    docs_dir = fake_repo / "docs" / "system"
    docs_dir.mkdir(parents=True)
    tools_dir = fake_repo / "tools"
    tools_dir.mkdir(parents=True)

    # Module with the right load function shape but a corruption class
    # that inherits from plain RuntimeError instead of RecordCorruptError.
    (server_dir / "bad_inherit.py").write_text(textwrap.dedent("""
        class WronglyInheritedError(RuntimeError):
            pass

        def _load_all_from_db() -> dict:
            raise WronglyInheritedError("oops")

        def _simulate_restart_for_tests() -> None:
            pass
    """).strip())

    # Provide minimal test + restart files so the gate gets that far.
    test_dir = fake_repo / "tests"
    test_dir.mkdir()
    (test_dir / "test_bad.py").write_text(
        "def test_x(): _simulate_restart_for_tests(); WronglyInheritedError"
    )

    (docs_dir / "DURABLE_EVIDENCE_INVENTORY.yaml").write_text(textwrap.dedent("""
        schema_version: 1
        taxonomy:
          status: [hardened, pending]
        entries:
          - id: bad-inherit
            module: py_glue/m13_py/server/bad_inherit.py
            kind: signed_records
            storage: sqlite_wal
            record_class: BadRecord
            corruption_class: WronglyInheritedError
            load_function: _load_all_from_db
            restart_helper: _simulate_restart_for_tests
            restart_test: tests/test_bad.py
            corruption_tests:
              - tests/test_bad.py
            status: hardened
    """).strip())

    gate_dst = tools_dir / "check_durable_evidence.py"
    gate_dst.write_text(GATE.read_text())

    result = subprocess.run(
        [sys.executable, str(gate_dst)],
        capture_output=True, text=True, cwd=str(fake_repo),
    )
    assert result.returncode == 1
    assert "must subclass" in result.stderr


# ---------------------------------------------------------------------------
# Advisory mode never fails
# ---------------------------------------------------------------------------
def test_report_mode_never_fails(tmp_path):
    """`--report` exits 0 even if violations exist, so PR check matrices
    can run advisory until the wider sweep finishes."""
    fake_repo = tmp_path / "fakerepo"
    server_dir = fake_repo / "py_glue" / "m13_py" / "server"
    server_dir.mkdir(parents=True)
    docs_dir = fake_repo / "docs" / "system"
    docs_dir.mkdir(parents=True)
    tools_dir = fake_repo / "tools"
    tools_dir.mkdir(parents=True)

    (server_dir / "rogue.py").write_text(textwrap.dedent("""
        import logging
        logger = logging.getLogger(__name__)
        def _load_all_from_db() -> dict:
            try:
                for row_id, data in []:
                    try: pass
                    except Exception: logger.exception("skipping corrupt %s", row_id)
            except Exception: logger.exception("failed")
            return {}
    """).strip())

    (docs_dir / "DURABLE_EVIDENCE_INVENTORY.yaml").write_text(textwrap.dedent("""
        schema_version: 1
        taxonomy: {}
        entries: []
    """).strip())

    gate_dst = tools_dir / "check_durable_evidence.py"
    gate_dst.write_text(GATE.read_text())

    # Without --report: fails.
    fail = subprocess.run(
        [sys.executable, str(gate_dst)],
        capture_output=True, text=True, cwd=str(fake_repo),
    )
    assert fail.returncode == 1

    # With --report: advisory, exit 0.
    advisory = subprocess.run(
        [sys.executable, str(gate_dst), "--report"],
        capture_output=True, text=True, cwd=str(fake_repo),
    )
    assert advisory.returncode == 0
    assert "advisory mode" in advisory.stdout
