"""J-R7.RULE79.1 — Rule #59 compliance tests for `tools/check_opaque_fields.py`.

Every CI gate in JIHAD must carry its own unit tests (Rule #59 — the
gate's contract is part of the system's surface, so it must be
exercised, not just trusted). This module pins:

  1. negative — a missing/malformed registry rejects loud (exit 1).
  2. negative — an opaque field without a typed companion AND
     without an allow-list entry rejects loud.
  3. positive — the canonical registry shipped in J-R7.RULE79.1
     passes against the live repository state.
  4. allow-list — a registered exception suppresses the inventory
     complaint (so legitimate discriminated-union shapes pass).
  5. negative — a typed companion entry whose `inner_type_class`
     does not inherit `_InnerType` rejects loud (Rule #79 strict
     gate: every inner type must carry `extra="forbid"`).
  6. negative — a typed companion whose `@field_validator` is NOT
     wired on the owner Pydantic class rejects loud.
  7. negative — a migration entry missing a required field rejects
     loud (registry schema completeness).
  8. live-repo smoke — `python tools/check_opaque_fields.py` exits 0
     on the current tree (no false positives drift in over time).

These tests use the actual gate (no monkey-patched stubs) so the
behaviour pinned here is bit-identical to what CI sees.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_opaque_fields.py"
REGISTRY = ROOT / "docs" / "system" / "OPAQUE_FIELD_MIGRATIONS.yaml"
SERVER_DIR = ROOT / "py_glue" / "m13_py" / "server"


def _run_gate(workdir: Path) -> subprocess.CompletedProcess:
    """Run the gate from the given working directory + capture output."""
    return subprocess.run(
        [sys.executable, str(GATE)],
        cwd=workdir,
        capture_output=True,
        text=True,
        check=False,
    )


def _mirror_tree(src_root: Path, dst_root: Path) -> None:
    """Copy the registry + server modules + gate into a writable tmp
    tree so individual tests can mutate them without leaking."""
    (dst_root / "docs" / "system").mkdir(parents=True, exist_ok=True)
    (dst_root / "tools").mkdir(parents=True, exist_ok=True)
    (dst_root / "py_glue" / "m13_py" / "server").mkdir(
        parents=True, exist_ok=True
    )

    # Registry
    shutil.copy(REGISTRY, dst_root / "docs" / "system" / REGISTRY.name)
    # Gate (so the path inside the script resolves correctly)
    shutil.copy(GATE, dst_root / "tools" / GATE.name)

    # Server modules — copy only the ones the gate reads so the tmp
    # tree stays small. AST parsing is structural, so any unrelated
    # imports the modules pull in are not executed.
    for fname in ("missions.py", "missions_inner_types.py"):
        src = src_root / "py_glue" / "m13_py" / "server" / fname
        dst = dst_root / "py_glue" / "m13_py" / "server" / fname
        shutil.copy(src, dst)


# ---------------------------------------------------------------------------
# 1. negative — missing registry
# ---------------------------------------------------------------------------


def test_missing_registry_exits_2(tmp_path: Path) -> None:
    """The gate reports infra failure when the registry is absent."""
    workdir = tmp_path / "tree"
    workdir.mkdir()
    # No docs/ tree at all.
    result = _run_gate(workdir)
    assert result.returncode == 2
    assert "OPAQUE_FIELD_MIGRATIONS.yaml" in result.stderr
    assert "not found" in result.stderr


# ---------------------------------------------------------------------------
# 2. negative — opaque field without a typed companion + no allow-list entry
# ---------------------------------------------------------------------------


def test_opaque_field_without_companion_rejects(tmp_path: Path) -> None:
    """An `Optional[Dict[str, Any]]` field without a registry entry
    is exactly the D-MIS-9 silent-drift pattern Rule #79 was founded
    to prevent."""
    workdir = tmp_path / "tree"
    workdir.mkdir()
    _mirror_tree(ROOT, workdir)

    # Strip the trajectory companion from the registry so the inventory
    # check finds it as orphan.
    reg_path = workdir / "docs" / "system" / REGISTRY.name
    reg_text = reg_path.read_text(encoding="utf-8")
    # Delete the trajectory typed_companion block (5 lines).
    lines = reg_text.splitlines(keepends=True)
    keep: list[str] = []
    skip = 0
    i = 0
    while i < len(lines):
        # The trajectory companion is the first - module: missions block.
        if (
            lines[i].lstrip().startswith("- module: missions")
            and i + 2 < len(lines)
            and "field: trajectory" in lines[i + 2]
        ):
            # Skip until the next entry header or blank-line section break.
            i += 1
            while i < len(lines):
                if lines[i].startswith("  - module: missions"):
                    break
                if lines[i].startswith("# "):
                    break
                if lines[i].startswith("migrations:"):
                    break
                i += 1
            continue
        keep.append(lines[i])
        i += 1
    reg_path.write_text("".join(keep), encoding="utf-8")

    result = _run_gate(workdir)
    assert result.returncode == 1
    assert "missions.SimulationScenarioDraft.trajectory" in result.stderr
    assert "Optional[Dict[str, Any]]" in result.stderr
    assert "Rule #79" in result.stderr


# ---------------------------------------------------------------------------
# 3. positive — canonical registry passes on the live repo
# ---------------------------------------------------------------------------


def test_canonical_registry_passes_live(tmp_path: Path) -> None:
    """The canonical state shipped in J-R7.RULE79.1 passes."""
    result = _run_gate(ROOT)
    assert result.returncode == 0, (
        f"gate failed unexpectedly: stdout={result.stdout!r} "
        f"stderr={result.stderr!r}"
    )
    assert "OK" in result.stdout
    assert "typed companion(s)" in result.stdout


# ---------------------------------------------------------------------------
# 4. allow-list — registered exception suppresses the inventory complaint
# ---------------------------------------------------------------------------


def test_allow_list_suppresses_inventory(tmp_path: Path) -> None:
    """The OPAQUE_FIELD_ALLOW_LIST in the gate suppresses the
    inventory check for legitimately opaque shapes (e.g.
    discriminated unions). The canonical registry uses 2 such
    entries (target + launcher_config) — the gate passes anyway."""
    # This is verified by test #3 (the live registry has 2 allow-listed
    # opaque dicts on SimulationScenarioDraft beyond the 4 typed companions — if
    # the allow-list did not work, the gate would fail with at least
    # 2 inventory violations).
    result = _run_gate(ROOT)
    assert result.returncode == 0
    assert "SimulationScenarioDraft.target" not in result.stderr
    assert "SimulationScenarioLaunchModeSpec.launcher_config" not in result.stderr


# ---------------------------------------------------------------------------
# 5. negative — inner type class that does NOT inherit _InnerType
# ---------------------------------------------------------------------------


def test_inner_type_without_strict_base_rejects(tmp_path: Path) -> None:
    """A typed companion whose declared inner-type class skips the
    `_InnerType` base loses `extra="forbid"` — the EXACT loophole
    Rule #79 closes. The gate must reject."""
    workdir = tmp_path / "tree"
    workdir.mkdir()
    _mirror_tree(ROOT, workdir)

    # Swap TrajectoryDict's base class from _InnerType to plain BaseModel.
    inner_path = (
        workdir / "py_glue" / "m13_py" / "server" / "missions_inner_types.py"
    )
    txt = inner_path.read_text(encoding="utf-8")
    # Replace ONLY the TrajectoryDict declaration to keep the rest
    # of the registry intact.
    txt = txt.replace(
        "class TrajectoryDict(_InnerType):",
        "class TrajectoryDict(BaseModel):",
        1,
    )
    inner_path.write_text(txt, encoding="utf-8")

    result = _run_gate(workdir)
    assert result.returncode == 1
    assert "TrajectoryDict" in result.stderr
    assert "_InnerType" in result.stderr


# ---------------------------------------------------------------------------
# 6. negative — companion declared but @field_validator not wired
# ---------------------------------------------------------------------------


def test_validator_not_wired_rejects(tmp_path: Path) -> None:
    """A typed companion that names a validator function must have
    the function ALSO wired as a `@field_validator` on the owning
    Pydantic model. Drift here = silent regression where the typed
    schema exists but nothing calls it."""
    workdir = tmp_path / "tree"
    workdir.mkdir()
    _mirror_tree(ROOT, workdir)

    # Remove the _validate_trajectory_inner method from SimulationScenarioDraft
    # so the validator is no longer wired.
    missions_path = workdir / "py_glue" / "m13_py" / "server" / "missions.py"
    txt = missions_path.read_text(encoding="utf-8")
    # Strip the entire @field_validator("trajectory") block (a few lines).
    needle = '@field_validator("trajectory")'
    idx = txt.find(needle)
    assert idx != -1, "expected to find the trajectory validator"
    # Find the next decorator OR class member after the method body.
    # Conservative: cut from the decorator to the next blank line + 4-space
    # indented line that starts a new decorator or method.
    end = txt.find("@field_validator(\"environment\")", idx)
    assert end != -1
    txt = txt[:idx] + txt[end:]
    missions_path.write_text(txt, encoding="utf-8")

    result = _run_gate(workdir)
    assert result.returncode == 1
    assert "@field_validator" in result.stderr or "field_validator" in result.stderr
    assert "validate_trajectory" in result.stderr


# ---------------------------------------------------------------------------
# 7. negative — migration entry missing required field
# ---------------------------------------------------------------------------


def test_migration_missing_required_field_rejects(tmp_path: Path) -> None:
    """A migrations[] entry without a `rationale` (or any other
    required key) rejects loud. This pins the registry schema."""
    workdir = tmp_path / "tree"
    workdir.mkdir()
    _mirror_tree(ROOT, workdir)

    # Append a malformed migration entry to the registry.
    reg_path = workdir / "docs" / "system" / REGISTRY.name
    txt = reg_path.read_text(encoding="utf-8")
    txt += (
        "\n"
        "  - id: broken-migration-no-rationale\n"
        "    status: legacy\n"
        "    module: missions\n"
        "    model: SimulationScenarioDraft\n"
        "    field: some.field\n"
        "    from_key: old\n"
        "    to_key: new\n"
        "    migration_function: someFn\n"
        "    from_session: J-X.Y.Z\n"
        # rationale: deliberately omitted
    )
    reg_path.write_text(txt, encoding="utf-8")

    result = _run_gate(workdir)
    assert result.returncode == 1
    assert "rationale" in result.stderr


# ---------------------------------------------------------------------------
# 8. live-repo smoke — the gate runs cleanly + reports its inventory
# ---------------------------------------------------------------------------


def test_live_repo_smoke_reports_counts() -> None:
    """End-to-end: the gate runs from the live repository and the
    success message reports the current registry counts.

    History:
      * J-R7.RULE79.1 founding (2026-06-04): 4 typed companions,
        8 migrations, 1 module inventoried.
      * J-G3.RULE79.LAUNCHER closure (2026-06-05): +20 typed companions
        (10 archetypes × 2 host specs for launcher_config) + 1 migration
        landing event + 1 module (schemas.py joins the inventory)
        → 24 typed companion(s), 9 migration(s), 2 module(s).
      * Replacement closure (2026-08-05): four expired local-cache
        migration implementations were removed; their five remaining
        registry rows are historical/enforced receipts.

    Updating these counts is intentional: when a future wider sweep
    adds another opaque field, this assertion changes alongside the
    registry so the gate's own contract stays explicit.
    """
    result = _run_gate(ROOT)
    assert result.returncode == 0
    assert "24 typed companion(s)" in result.stdout
    assert "5 migration(s)" in result.stdout
    assert "2 module(s) inventoried" in result.stdout
