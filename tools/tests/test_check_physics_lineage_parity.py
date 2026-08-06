"""Rule #59 — self-tests for the J-CLONESOURCE-SEMANTIC-SPLIT parity gate.

The gate ``tools/check_physics_lineage_parity.py`` asserts that the
``kind`` enum on the JSONSchema SSOT
``shared/schemas/physics_lineage.json`` matches both
  * ``web/src/types/vehicle.ts::PHYSICS_LINEAGE_KINDS``
  * ``py_glue/m13_py/server/vehicles.py::PhysicsLineageKind`` Literal

Twelve cases lock the gate's behaviour against handcrafted fixtures so
a future regression in the gate itself is caught before it lets a real
drift through. Mirrors the count + shape of the J-CWE
calibration parity gate self-tests.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_physics_lineage_parity.py"


def _run_gate(workspace: Path, *, report: bool = False) -> subprocess.CompletedProcess[str]:
    """Copy the gate into a workspace mirror so its `_ROOT` resolves to the workspace."""
    workspace_gate = workspace / "tools" / "check_physics_lineage_parity.py"
    workspace_gate.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(GATE, workspace_gate)
    args = [sys.executable, str(workspace_gate)]
    if report:
        args.append("--report")
    return subprocess.run(args, capture_output=True, text=True, cwd=workspace)


def _seed_workspace(
    tmp_path: Path,
    schema_enum: list[str] | None,
    ts_kinds: list[str] | None,
    py_kinds: list[str] | None,
    *,
    schema_text_override: str | None = None,
    ts_text_override: str | None = None,
    py_text_override: str | None = None,
    omit_schema: bool = False,
    omit_ts: bool = False,
    omit_py: bool = False,
) -> Path:
    """Build a minimal workspace with the schema + TS + Python fixtures.

    Each *_kinds argument is the list of strings to embed; None to use
    the default ['scratch', 'library-clone', 'family-default'].
    Each *_text_override completely replaces the file content (used for
    malformed-file cases). The omit_* flags skip writing a file entirely
    (used for missing-file cases).
    """
    workspace = tmp_path / "ws"
    schema_dir = workspace / "shared" / "schemas"
    ts_dir = workspace / "web" / "src" / "types"
    py_dir = workspace / "py_glue" / "m13_py" / "server"
    for d in (schema_dir, ts_dir, py_dir):
        d.mkdir(parents=True, exist_ok=True)

    default_kinds = ["scratch", "library-clone", "family-default"]

    if not omit_schema:
        if schema_text_override is not None:
            (schema_dir / "physics_lineage.json").write_text(
                schema_text_override, encoding="utf-8",
            )
        else:
            enum = schema_enum if schema_enum is not None else default_kinds
            (schema_dir / "physics_lineage.json").write_text(
                json.dumps(
                    {
                        "$schema": "http://json-schema.org/draft-07/schema#",
                        "title": "PhysicsLineage",
                        "type": "object",
                        "required": ["kind", "representativeId", "recordedAt"],
                        "additionalProperties": False,
                        "properties": {
                            "kind": {"type": "string", "enum": enum},
                            "representativeId": {"type": ["string", "null"]},
                            "recordedAt": {"type": "string"},
                        },
                    }
                ),
                encoding="utf-8",
            )

    if not omit_ts:
        if ts_text_override is not None:
            (ts_dir / "vehicle.ts").write_text(ts_text_override, encoding="utf-8")
        else:
            kinds = ts_kinds if ts_kinds is not None else default_kinds
            literals = ",\n  ".join(f"'{k}'" for k in kinds)
            (ts_dir / "vehicle.ts").write_text(
                "export type PhysicsLineageKind = "
                + " | ".join(f"'{k}'" for k in kinds)
                + "\n\nexport const PHYSICS_LINEAGE_KINDS: readonly PhysicsLineageKind[] ="
                f" Object.freeze([\n  {literals},\n])\n",
                encoding="utf-8",
            )

    if not omit_py:
        if py_text_override is not None:
            (py_dir / "vehicles.py").write_text(py_text_override, encoding="utf-8")
        else:
            kinds = py_kinds if py_kinds is not None else default_kinds
            literals = ", ".join(f'"{k}"' for k in kinds)
            (py_dir / "vehicles.py").write_text(
                "from typing import Literal\n\n"
                f"PhysicsLineageKind = Literal[{literals}]\n",
                encoding="utf-8",
            )

    return workspace


# -----------------------------------------------------------------
# Happy path
# -----------------------------------------------------------------


def test_passes_when_all_three_match(tmp_path: Path) -> None:
    workspace = _seed_workspace(tmp_path, None, None, None)
    result = _run_gate(workspace)
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_passes_on_the_live_repo(tmp_path: Path) -> None:
    # Smoke against the live repo — the gate must always pass on a
    # green main, otherwise CI would block every commit.
    result = subprocess.run(
        [sys.executable, str(GATE)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr


def test_order_independent_match(tmp_path: Path) -> None:
    # Comparing sorted tuples means a reordering of the literals
    # is not a drift — the SSOT enum + TS const + Py Literal can list
    # the kinds in any order.
    workspace = _seed_workspace(
        tmp_path,
        ["library-clone", "family-default", "scratch"],
        ["scratch", "family-default", "library-clone"],
        ["family-default", "scratch", "library-clone"],
    )
    result = _run_gate(workspace)
    assert result.returncode == 0, result.stderr


# -----------------------------------------------------------------
# Drift detection — TS side
# -----------------------------------------------------------------


def test_fails_when_ts_misses_a_kind(tmp_path: Path) -> None:
    workspace = _seed_workspace(tmp_path, None, ["scratch", "library-clone"], None)
    result = _run_gate(workspace)
    assert result.returncode == 1
    assert "ts" in result.stderr
    assert "family-default" in result.stderr


def test_fails_when_ts_has_an_extra_kind(tmp_path: Path) -> None:
    workspace = _seed_workspace(
        tmp_path,
        None,
        ["scratch", "library-clone", "family-default", "imported-yaml"],
        None,
    )
    result = _run_gate(workspace)
    assert result.returncode == 1
    assert "ts" in result.stderr


def test_fails_when_ts_renames_a_kind(tmp_path: Path) -> None:
    workspace = _seed_workspace(
        tmp_path,
        None,
        ["scratch", "library-clone", "family-defaults"],  # plural typo
        None,
    )
    result = _run_gate(workspace)
    assert result.returncode == 1
    assert "ts" in result.stderr


# -----------------------------------------------------------------
# Drift detection — Python side
# -----------------------------------------------------------------


def test_fails_when_py_misses_a_kind(tmp_path: Path) -> None:
    workspace = _seed_workspace(tmp_path, None, None, ["scratch", "library-clone"])
    result = _run_gate(workspace)
    assert result.returncode == 1
    assert "py" in result.stderr
    assert "family-default" in result.stderr


def test_fails_when_py_has_an_extra_kind(tmp_path: Path) -> None:
    workspace = _seed_workspace(
        tmp_path,
        None,
        None,
        ["scratch", "library-clone", "family-default", "imported-yaml"],
    )
    result = _run_gate(workspace)
    assert result.returncode == 1
    assert "py" in result.stderr


def test_fails_when_both_sides_drift(tmp_path: Path) -> None:
    workspace = _seed_workspace(
        tmp_path,
        None,
        ["scratch", "library-clone"],
        ["scratch", "library-clone", "family-default", "imported-yaml"],
    )
    result = _run_gate(workspace)
    assert result.returncode == 1
    assert "ts" in result.stderr
    assert "py" in result.stderr


# -----------------------------------------------------------------
# Invocation errors (exit 2)
# -----------------------------------------------------------------


def test_exits_2_when_schema_missing(tmp_path: Path) -> None:
    workspace = _seed_workspace(tmp_path, None, None, None, omit_schema=True)
    result = _run_gate(workspace)
    assert result.returncode == 2
    assert "schema missing" in result.stderr


def test_exits_2_when_schema_has_no_kind_enum(tmp_path: Path) -> None:
    workspace = _seed_workspace(
        tmp_path,
        None,
        None,
        None,
        schema_text_override=json.dumps({"type": "object", "properties": {}}),
    )
    result = _run_gate(workspace)
    assert result.returncode == 2
    assert "properties.kind.enum" in result.stderr


def test_exits_2_when_ts_const_missing(tmp_path: Path) -> None:
    workspace = _seed_workspace(
        tmp_path,
        None,
        None,
        None,
        ts_text_override="// no constant here\nexport const SOMETHING = 1;\n",
    )
    result = _run_gate(workspace)
    assert result.returncode == 2
    assert "PHYSICS_LINEAGE_KINDS" in result.stderr


# -----------------------------------------------------------------
# Advisory mode (--report)
# -----------------------------------------------------------------


def test_report_mode_returns_zero_even_on_drift(tmp_path: Path) -> None:
    workspace = _seed_workspace(tmp_path, None, ["scratch"], None)
    result = _run_gate(workspace, report=True)
    assert result.returncode == 0
    # Drift is still reported on stderr for visibility.
    assert "ts" in result.stderr
