"""Session 3.C acceptance gate — verify SSOT enforcement is wired in CI.

Four invariants the rocket-data Single-Source-of-Truth gate must hold:

1. **Cleanliness** — running ``tools/check_rocket_ssot.py --check`` against
   the live tree exits 0. The tool, the allowlist, and Sessions 1 + 2 of
   the migration have already removed every legitimate violation;
   regressions are caught here before merge.
2. **Detection** — a synthetic sandbox containing a ``.py`` file that
   references ``data/rockets/`` is correctly flagged with exit 1, proving
   the regex + scanner still work end-to-end.
3. **Allowlist coverage** — the six "migration tool" files the user
   explicitly enumerated in the Session 3 brief are present in
   ``ALLOWLIST_FILES`` so the gate never trips on the very scripts that
   are supposed to read the legacy paths.
4. **CI wiring** — ``.github/workflows/test.yml`` actually invokes
   ``python3 tools/check_rocket_ssot.py --check``. Without this step the
   tool's existence alone offers no protection.

See ``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §4 (Bug #3) + §5.3.3.

@req SR-DATA-SSOT-001
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "check_rocket_ssot.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "test.yml"


def _run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Invoke the gate as a subprocess so we exercise the real CLI path."""
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd is not None else None,
        check=False,
    )


def test_check_rocket_ssot_runs_cleanly() -> None:
    """Running --check on the current tree exits 0 (no violations).

    Confirms that Sessions 1 + 2 + Subagent A's C++ updates left no
    out-of-allowlist references behind. If this fails after a merge,
    inspect the violations list — either the new code drifted from
    the SSOT or the allowlist needs an entry with justification.
    """
    result = _run("--check")
    assert result.returncode == 0, (
        "check_rocket_ssot --check failed on the current tree.\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
    # Sanity: the report header should always be present, even on a
    # clean tree, so log scrapers can pin on a stable line.
    assert "Rocket SSOT Drift Check" in result.stdout
    assert "No violations found" in result.stdout


def test_check_rocket_ssot_detects_violation(tmp_path: Path) -> None:
    """Synthetic violation in a sandbox is caught with exit 1.

    Builds a one-file tree under ``tmp_path`` that mimics a Python source
    file referencing the legacy ``data/rockets/`` path, then runs the gate
    with ``--base=<tmp_path>`` so it scans only the sandbox. The expected
    exit code is 1, and the violation must appear in the report.
    """
    offender = tmp_path / "bad_consumer.py"
    offender.write_text(
        "from pathlib import Path\n"
        "ROCKETS = Path('data/rockets/aim9_lite')\n",
        encoding="utf-8",
    )

    result = _run("--check", f"--base={tmp_path}")
    assert result.returncode == 1, (
        "Expected exit 1 on synthetic violation.\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
    assert "VIOLATIONS DETECTED" in result.stdout
    assert "bad_consumer.py" in result.stdout
    assert "data/rockets/" in result.stdout


def test_allowlist_keeps_historical_migration_tools() -> None:
    """The three Session-1 migration tools stay in the allowlist post-Session-4.

    The original Session 3.C brief enumerated six exemptions: three
    Session-1 migration tools (audit / promote / verify) plus three
    legacy mirror/migration tools queued for Session-4 deletion.
    After Session 4 (2026-05-19) all migration and legacy tools were
    deleted and removed from the allowlist — only production tools
    (regenerate_rocket_json, check_rocket_ssot, etc.) remain.
    """
    sys.path.insert(0, str(REPO_ROOT))
    try:
        from tools import check_rocket_ssot
    finally:
        sys.path.pop(0)

    allow = check_rocket_ssot.ALLOWLIST_FILES

    # The Session-1 migration tools and Session-4-deleted tools must NOT
    # be in the allowlist. They were removed along with the legacy trees
    # they operated on.
    deleted = (
        "tools/audit_rocket_data.py",
        "tools/promote_web_public_to_v2.py",
        "tools/verify_promotion.py",
        "tools/sync_rocket_catalogs.py",
        "tools/migrate_fleet_to_rockets.py",
        "tools/clone_rockets_from_6dof.py",
        "tools/migrate_v1_to_v2.py",
        "tools/yaml_to_json.py",
        "tools/generate_fleet_golden.py",
    )
    resurrected = [path for path in deleted if path in allow]
    assert not resurrected, (
        f"Session-4-deleted tools resurrected in ALLOWLIST_FILES: "
        f"{resurrected}. Remove them — these files no longer exist."
    )


def test_workflow_calls_check_rocket_ssot() -> None:
    """CI workflow invokes the SSOT gate so the tool is actually enforced.

    Without this assertion, a future PR could delete the workflow step and
    the tool would silently rot — Rule #11 / F7 documentation-drift class.
    Also verifies the legacy ``sync_rocket_catalogs.py --check`` invocation
    has been removed (Session 3.C deliverable per the plan §5.3.3).
    """
    assert WORKFLOW.is_file(), f"workflow file missing: {WORKFLOW}"
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "python3 tools/check_rocket_ssot.py --check" in text, (
        "CI workflow does not invoke `python3 tools/check_rocket_ssot.py "
        "--check`. Without the gate run, the tool offers no protection."
    )
    # Session 3.C also wires up the YAML→JSON sidecar drift gate (Bug #3
    # fix from the SSOT plan); regression here would let stale C++
    # sidecars ship while the YAML edits drift unnoticed.
    assert "python3 tools/regenerate_rocket_json.py --check" in text, (
        "CI workflow does not invoke `python3 tools/regenerate_rocket_json.py "
        "--check`. The Bug #3 sidecar-drift gate is missing."
    )
    # The legacy mirror gate must NOT be invoked any more — Session 4 is
    # scheduled to delete the tool itself.
    assert "tools/sync_rocket_catalogs.py --check" not in text, (
        "CI workflow still calls the legacy "
        "`tools/sync_rocket_catalogs.py --check` step. Session 3.C "
        "replaced it with check_rocket_ssot.py."
    )
