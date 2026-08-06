"""Unit tests for ``tools/check_sandbox_schema_parity.py`` — the
J-R7.34.10 Sandbox Mode schema parity gate.

Locked invariants
-----------------
  * ``to_camel`` mirrors the Pydantic ``CamelAliasModel`` alias
    generator (already audited by
    ``test_check_ts_python_schema_parity.py``; re-verified here as a
    self-contained sanity check since the gate duplicates the helper).
  * The TS interface walker handles the four shapes that R7.34 actually
    ships: bare interface, ``extends`` chain, fields with trailing
    ``// comment``, optional ``?:`` fields.
  * Drift classification produces both ``missing_ts`` and ``missing_py``
    on a synthetic divergent pair.
  * The live gate (no fixtures) reports zero drift on HEAD — this fails
    immediately if anyone introduces a regression on the Scenario or
    RunWarning surface without updating the matching TS file.

Test style follows ``test_check_ts_python_schema_parity.py``: load the
script by path (it is a script, not a package).

@req SR-DSN-SCENARIO-PERSIST-006 SR-DSN-SANDBOX-WARN-004 Rule #14
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_sandbox_schema_parity.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "check_sandbox_schema_parity", _TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Must register in sys.modules BEFORE exec_module so that
    # dataclass decoration can resolve __module__.
    sys.modules["check_sandbox_schema_parity"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


# ---------------------------------------------------------------------------
# 1. to_camel mirrors CamelAliasModel
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("snake,camel", [
    ("created_at", "createdAt"),
    ("updated_at", "updatedAt"),
    ("last_run_id", "lastRunId"),
    ("vehicle_draft", "vehicleDraft"),
    ("mission_draft", "missionDraft"),
    ("gnc_draft", "gncDraft"),
    ("vehicle_name", "vehicleName"),
    ("mission_class", "missionClass"),
    ("scenario_id", "scenarioId"),
    ("deferred_to", "deferredTo"),
    ("run_id", "runId"),
    # Single-word stays verbatim.
    ("rule", "rule"),
    ("severity", "severity"),
    ("message", "message"),
    ("details", "details"),
    ("id", "id"),
    ("name", "name"),
    ("notes", "notes"),
    ("family", "family"),
    ("status", "status"),
])
def test_to_camel_alias_generator(tool, snake, camel):
    assert tool.to_camel(snake) == camel


# ---------------------------------------------------------------------------
# 2. TS interface walker harvests trailing-comment fields
# ---------------------------------------------------------------------------

def test_ts_walker_trailing_line_comment(tool, tmp_path):
    """Reproduces the bug found during gate authoring: fields on lines
    with a trailing ``//`` comment were being dropped because the
    line-comment handler consumed the ``\\n`` without emitting the
    field. The fix harvests at the comment-start so the regression
    cannot return."""
    src = (
        "export interface Foo {\n"
        "  id: string\n"
        "  createdAt: string // ISO 8601 UTC\n"
        "  updatedAt: string // ISO 8601 UTC\n"
        "  lastRunId: string | null\n"
        "}\n"
    )
    p = tmp_path / "x.ts"
    p.write_text(src)
    parsed = tool.parse_ts_file(p)
    assert "Foo" in parsed
    iface = parsed["Foo"]
    assert iface.own_fields == {"id", "createdAt", "updatedAt", "lastRunId"}


def test_ts_walker_extends_chain(tool, tmp_path):
    src = (
        "export interface Base {\n"
        "  id: string\n"
        "  name: string\n"
        "}\n"
        "export interface Child extends Base {\n"
        "  extra: number\n"
        "}\n"
    )
    p = tmp_path / "x.ts"
    p.write_text(src)
    parsed = tool.parse_ts_file(p)
    assert parsed["Child"].parents == ["Base"]
    folded = tool.collect_ts_fields("Child", parsed)
    assert folded == {"id", "name", "extra"}


def test_ts_walker_optional_field(tool, tmp_path):
    src = (
        "export interface Foo {\n"
        "  required: number\n"
        "  optional?: string\n"
        "  withComment?: boolean // trailing\n"
        "}\n"
    )
    p = tmp_path / "x.ts"
    p.write_text(src)
    iface = tool.parse_ts_file(p)["Foo"]
    assert iface.own_fields == {"required", "optional", "withComment"}


def test_ts_walker_inline_object_field(tool, tmp_path):
    """The outer field is harvested even when the value is an inline object."""
    src = (
        "export interface Wrap {\n"
        "  outer: {\n"
        "    inner: string\n"
        "  }\n"
        "  scalar: number\n"
        "}\n"
    )
    p = tmp_path / "x.ts"
    p.write_text(src)
    iface = tool.parse_ts_file(p)["Wrap"]
    # `outer` is captured; `inner` is at depth 2 and intentionally skipped.
    assert "outer" in iface.own_fields
    assert "scalar" in iface.own_fields
    assert "inner" not in iface.own_fields


# ---------------------------------------------------------------------------
# 3. Drift classifier produces both kinds
# ---------------------------------------------------------------------------

def test_drift_missing_ts(tool, tmp_path):
    """Python has a field the TS interface forgot."""
    py = tmp_path / "m.py"
    py.write_text(
        "from pydantic import BaseModel\n"
        "class CamelAliasModel(BaseModel): pass\n"
        "class Foo(CamelAliasModel):\n"
        "    id: str\n"
        "    notes: str\n"
        "    created_at: str\n"
    )
    ts = tmp_path / "m.ts"
    ts.write_text(
        "export interface Foo {\n"
        "  id: string\n"
        "  notes: string\n"
        "}\n"
    )
    py_classes = tool.parse_python_module(py)
    ts_interfaces = tool.parse_ts_file(ts)
    py_fields = tool.collect_python_fields(
        py_classes["Foo"], py_classes, {"Foo"},
    )
    ts_fields = tool.collect_ts_fields("Foo", ts_interfaces)
    pair = tool.SandboxPair(
        py_module=py, py_class="Foo",
        ts_file=ts, ts_interface="Foo",
    )
    drifts = tool._compare_pair(pair, py_fields, ts_fields)
    kinds = {d.kind for d in drifts}
    assert "missing_ts" in kinds
    assert any("createdAt" in d.detail for d in drifts)


def test_drift_missing_py(tool, tmp_path):
    """TS declares a field Python doesn't know about → 422 storm risk."""
    py = tmp_path / "m.py"
    py.write_text(
        "from pydantic import BaseModel\n"
        "class CamelAliasModel(BaseModel): pass\n"
        "class Foo(CamelAliasModel):\n"
        "    id: str\n"
    )
    ts = tmp_path / "m.ts"
    ts.write_text(
        "export interface Foo {\n"
        "  id: string\n"
        "  experimentalField: number\n"
        "}\n"
    )
    py_classes = tool.parse_python_module(py)
    ts_interfaces = tool.parse_ts_file(ts)
    py_fields = tool.collect_python_fields(
        py_classes["Foo"], py_classes, {"Foo"},
    )
    ts_fields = tool.collect_ts_fields("Foo", ts_interfaces)
    pair = tool.SandboxPair(
        py_module=py, py_class="Foo",
        ts_file=ts, ts_interface="Foo",
    )
    drifts = tool._compare_pair(pair, py_fields, ts_fields)
    kinds = {d.kind for d in drifts}
    assert "missing_py" in kinds
    assert any("experimentalField" in d.detail for d in drifts)


def test_drift_clean_pair_has_no_issues(tool, tmp_path):
    py = tmp_path / "m.py"
    py.write_text(
        "from pydantic import BaseModel\n"
        "class CamelAliasModel(BaseModel): pass\n"
        "class Foo(CamelAliasModel):\n"
        "    id: str\n"
        "    last_run_id: str\n"
    )
    ts = tmp_path / "m.ts"
    ts.write_text(
        "export interface Foo {\n"
        "  id: string\n"
        "  lastRunId: string\n"
        "}\n"
    )
    py_classes = tool.parse_python_module(py)
    ts_interfaces = tool.parse_ts_file(ts)
    py_fields = tool.collect_python_fields(
        py_classes["Foo"], py_classes, {"Foo"},
    )
    ts_fields = tool.collect_ts_fields("Foo", ts_interfaces)
    pair = tool.SandboxPair(
        py_module=py, py_class="Foo",
        ts_file=ts, ts_interface="Foo",
    )
    assert tool._compare_pair(pair, py_fields, ts_fields) == []


# ---------------------------------------------------------------------------
# 4. Inheritance folding mirrors Pydantic MRO + TS structural typing
# ---------------------------------------------------------------------------

def test_python_inheritance_folds_parent_fields(tool, tmp_path):
    py = tmp_path / "m.py"
    py.write_text(
        "from pydantic import BaseModel\n"
        "class CamelAliasModel(BaseModel): pass\n"
        "class Parent(CamelAliasModel):\n"
        "    a: int\n"
        "    b: int\n"
        "class Child(Parent):\n"
        "    c: int\n"
    )
    py_classes = tool.parse_python_module(py)
    folded = tool.collect_python_fields(
        py_classes["Child"], py_classes, {"Parent", "Child"},
    )
    names = {f.name for f in folded}
    assert names == {"a", "b", "c"}


def test_python_inheritance_skips_unknown_parent(tool, tmp_path):
    """Parents not in the known-classes set are NOT folded — they are
    governed by their own pairs in the broader gate (e.g. VehicleDraft)."""
    py = tmp_path / "m.py"
    py.write_text(
        "from pydantic import BaseModel\n"
        "class CamelAliasModel(BaseModel): pass\n"
        "class VehicleDraft(CamelAliasModel):\n"
        "    frame: str\n"
        "class Foo(VehicleDraft):\n"
        "    extra: int\n"
    )
    py_classes = tool.parse_python_module(py)
    folded = tool.collect_python_fields(
        py_classes["Foo"], py_classes, {"Foo"},
    )
    # VehicleDraft.frame is NOT folded because VehicleDraft is not in
    # the known-classes set.
    names = {f.name for f in folded}
    assert names == {"extra"}


# ---------------------------------------------------------------------------
# 5. Live tree zero-drift assertion
# ---------------------------------------------------------------------------

def test_live_tree_zero_drift():
    """The whole reason the gate exists — HEAD must be clean."""
    r = subprocess.run(
        [sys.executable, str(_TOOL_PATH)],
        capture_output=True, text=True, cwd=_REPO_ROOT,
    )
    assert r.returncode == 0, (
        f"Sandbox schema parity gate failed on HEAD.\n"
        f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
    )


def test_live_tree_json_smoke():
    """JSON output is valid + reports zero drift."""
    import json
    r = subprocess.run(
        [sys.executable, str(_TOOL_PATH), "--json"],
        capture_output=True, text=True, cwd=_REPO_ROOT,
    )
    assert r.returncode == 0
    payload = json.loads(r.stdout)
    assert payload["drift_count"] == 0
    assert payload["ok_count"] >= 7  # the 7 PAIRS entries


# ---------------------------------------------------------------------------
# 6. CLI smoke — exit codes on synthetic drift
# ---------------------------------------------------------------------------

def test_cli_smoke_returns_zero_on_clean():
    r = subprocess.run(
        [sys.executable, str(_TOOL_PATH)],
        capture_output=True, text=True, cwd=_REPO_ROOT,
    )
    assert r.returncode == 0
    assert "Sandbox schema parity" in r.stdout
    assert "no drift" in r.stdout
