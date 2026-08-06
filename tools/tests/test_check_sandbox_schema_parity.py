"""Rule #59 — unit tests for `tools/check_sandbox_schema_parity.py`
(Rule #14 / R7.34 — Sandbox wire-format parity gate).

The gate locks the cross-language schema contract for the R7.34 Sandbox
Mode surface: every field on the Python side (``Scenario`` / ``ScenarioCreate``
/ ``ScenarioUpdate`` / ``ScenarioMeta`` / ``ScenarioListEntry`` /
``ScenarioRunResponse`` in ``py_glue/m13_py/server/scenarios.py`` + ``RunWarning``
in ``_warnings.py``) MUST have a matching TS interface field (and vice versa).
Drift here is catastrophic — ``CamelAliasModel`` uses ``extra='forbid'`` so a
TS-only field will reject every wizard payload with HTTP 422, and a Python-only
field will silently disappear in the wizard (the founding F10 pattern from
the J-R7.7.5.6 cross-language drift incident).

The 5 mandatory test cases per Rule #59:
 1. negative — a Python class with a field the TS interface lacks
    fires a ``missing_ts`` drift (the «server emits, wizard drops»
    direction); the reverse (TS-only field) fires ``missing_py``
    («wizard sends, Pydantic 422 rejects»).
 2. positive — a Python class whose fields match the TS interface
    exactly (in either snake_case or camelCase) produces zero drift.
 3. allow-list / waiver — ``to_camel`` aliasing is the canonical
    waiver: a Python ``snake_case`` field matches either form on the
    TS side (snake_case OR its camelCase alias). The gate has no
    other exemption mechanism by design — every PAIR is strict.
 4. edge case — empty Python class (no ``AnnAssign`` fields) parses
    cleanly; ``model_config = ConfigDict(...)`` and leading-underscore
    private fields are skipped; TS interface ``extends`` chain folds
    parent fields in; non-existent ``ts_file`` produces a structured
    ``missing_ts`` drift rather than crashing.
 5. smoke — the gate's CLI runs against the live repo's R7.34 surface
    without raising and exits 0 (parity ✅) or 1 (drift, but no crash).

@req Rule #14 (Cross-Language Schema Parity)
@req Rule #59 (Test-the-Tester)
@req SR-DSN-SCENARIO-PERSIST-006 (the R7.34 Sandbox wire surface)
@req SR-DSN-SANDBOX-WARN-004 (the R7.34 RunWarning advisory wire surface)
"""
from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_sandbox_schema_parity.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_sandbox_schema_parity", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# ---------------------------------------------------------------------------
# Synthetic-fixture helpers — build a self-contained Python module + TS file
# under ``tmp_path`` and run the parity comparison via the gate's own
# ``_compare_pair`` API. Avoids touching the live R7.34 surface.
# ---------------------------------------------------------------------------


def _write_py_class(
    tmp_path: Path,
    name: str,
    body: str,
    *,
    bases: str = "BaseModel",
) -> Path:
    """Author a ``tmp_path/<name>.py`` containing one Pydantic class."""
    src = (
        "from __future__ import annotations\n"
        "from typing import List, Optional, Any\n"
        "from pydantic import BaseModel, ConfigDict, Field\n"
        "\n"
        f"class {name}({bases}):\n"
        f"{body}\n"
    )
    f = tmp_path / f"{name.lower()}.py"
    f.write_text(src, encoding="utf-8")
    return f


def _write_ts_interface(
    tmp_path: Path,
    name: str,
    body: str,
    *,
    extends: str | None = None,
) -> Path:
    """Author a ``tmp_path/<name>.ts`` containing one TypeScript interface."""
    extends_clause = f" extends {extends}" if extends else ""
    src = (
        f"export interface {name}{extends_clause} {{\n"
        f"{body}\n"
        "}\n"
    )
    f = tmp_path / f"{name.lower()}.ts"
    f.write_text(src, encoding="utf-8")
    return f


def _make_pair(
    gate,
    py_module: Path,
    py_class: str,
    ts_file: Path,
    ts_interface: str | None = None,
):
    """Construct a ``SandboxPair`` mirroring the gate's PAIRS-table shape."""
    return gate.SandboxPair(
        py_module=py_module,
        py_class=py_class,
        ts_file=ts_file,
        ts_interface=ts_interface or py_class,
    )


def _drift_for(
    gate,
    pair,
    py_path: Path,
    ts_path: Path,
):
    """Run the gate's per-pair comparison against ``tmp_path`` fixtures."""
    py_classes = gate.parse_python_module(py_path)
    ts_interfaces = gate.parse_ts_file(ts_path)
    py_fields = gate.collect_python_fields(
        py_classes[pair.py_class],
        py_classes,
        {pair.py_class},
    )
    ts_fields = gate.collect_ts_fields(pair.ts_interface, ts_interfaces)
    return gate._compare_pair(pair, py_fields, ts_fields)


# ---------------------------------------------------------------------------
# 1. Negative — Python field with no TS counterpart (missing_ts);
#    TS field with no Python counterpart (missing_py)
# ---------------------------------------------------------------------------


def test_negative_python_field_without_ts_counterpart(gate, tmp_path: Path) -> None:
    """A Python ``server_side_field`` (alias ``serverSideField``) that the
    TS interface lacks should fire a ``missing_ts`` drift — the wizard
    would silently drop the server's value.
    """
    py = _write_py_class(
        tmp_path,
        "DriftPy",
        "    server_side_field: int\n    shared_field: str\n",
    )
    ts = _write_ts_interface(
        tmp_path,
        "DriftPy",
        "  sharedField: string;\n",
    )
    pair = _make_pair(gate, py, "DriftPy", ts)
    drifts = _drift_for(gate, pair, py, ts)
    kinds = [d.kind for d in drifts]
    assert "missing_ts" in kinds, (
        f"expected a missing_ts drift for `server_side_field`; got {kinds!r}"
    )
    detail = next(d.detail for d in drifts if d.kind == "missing_ts")
    assert "server_side_field" in detail
    assert "serverSideField" in detail


def test_negative_ts_field_without_python_counterpart(gate, tmp_path: Path) -> None:
    """A TS ``wizardOnlyField`` with no Python counterpart fires
    ``missing_py`` — Pydantic ``extra='forbid'`` would 422 every payload
    carrying it.
    """
    py = _write_py_class(
        tmp_path,
        "WizardSurplus",
        "    shared_field: str\n",
    )
    ts = _write_ts_interface(
        tmp_path,
        "WizardSurplus",
        "  sharedField: string;\n  wizardOnlyField: number;\n",
    )
    pair = _make_pair(gate, py, "WizardSurplus", ts)
    drifts = _drift_for(gate, pair, py, ts)
    kinds = [d.kind for d in drifts]
    assert "missing_py" in kinds, (
        f"expected a missing_py drift for `wizardOnlyField`; got {kinds!r}"
    )
    detail = next(d.detail for d in drifts if d.kind == "missing_py")
    assert "wizardOnlyField" in detail
    assert "422" in detail  # the gate cites the HTTP-422 consequence


# ---------------------------------------------------------------------------
# 2. Positive — exact match in either snake or camel produces zero drift
# ---------------------------------------------------------------------------


def test_positive_exact_camel_match_clean(gate, tmp_path: Path) -> None:
    """Snake_case Python with the TS camelCase alias must yield zero drift.
    This is the canonical sandbox-pair shape (every R7.34 model goes through
    ``CamelAliasModel``)."""
    py = _write_py_class(
        tmp_path,
        "Clean",
        "    name: str\n    created_at: str\n    is_pinned: bool\n",
    )
    ts = _write_ts_interface(
        tmp_path,
        "Clean",
        "  name: string;\n  createdAt: string;\n  isPinned: boolean;\n",
    )
    pair = _make_pair(gate, py, "Clean", ts)
    drifts = _drift_for(gate, pair, py, ts)
    assert drifts == [], (
        f"camelCase-aliased fields must produce no drift; got {drifts!r}"
    )


def test_positive_optional_questionmark_field_matches(gate, tmp_path: Path) -> None:
    """TS ``foo?: number`` is harvested the same as ``foo: number`` —
    Pydantic ``Optional[int]`` is the canonical TS-optional partner."""
    py = _write_py_class(
        tmp_path,
        "OptionalPair",
        "    notes: Optional[str] = None\n    tag: str\n",
    )
    ts = _write_ts_interface(
        tmp_path,
        "OptionalPair",
        "  notes?: string;\n  tag: string;\n",
    )
    pair = _make_pair(gate, py, "OptionalPair", ts)
    drifts = _drift_for(gate, pair, py, ts)
    assert drifts == [], drifts


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — to_camel aliasing is the canonical "waiver":
#    snake_case Python matches EITHER its raw snake OR camelCase alias on the
#    TS side. The gate has no other exemption mechanism by design.
# ---------------------------------------------------------------------------


def test_waiver_snake_alias_accepted_on_ts_side(gate, tmp_path: Path) -> None:
    """A Python ``my_field`` matches either ``my_field`` or ``myField`` on
    the TS side — the camelCase alias is the canonical wire form, but
    snake on TS is also tolerated (some legacy interfaces never camel-cased
    their internal types)."""
    py = _write_py_class(
        tmp_path,
        "Alias",
        "    my_field: int\n",
    )
    ts = _write_ts_interface(
        tmp_path,
        "Alias",
        "  my_field: number;\n",  # snake on TS side — still passes
    )
    pair = _make_pair(gate, py, "Alias", ts)
    assert _drift_for(gate, pair, py, ts) == []


def test_to_camel_alias_generator_matches_pydantic(gate) -> None:
    """``to_camel`` mirrors ``CamelAliasModel`` — single-word stays as-is,
    multi-word camelCases the tail. This is the hinge between snake Python
    field names and camel TS interface names."""
    assert gate.to_camel("name") == "name"
    assert gate.to_camel("created_at") == "createdAt"
    assert gate.to_camel("is_pinned_bool") == "isPinnedBool"
    # Real R7.34 examples that ship over the wire.
    assert gate.to_camel("payload_hash") == "payloadHash"
    assert gate.to_camel("vehicle_draft") == "vehicleDraft"


# ---------------------------------------------------------------------------
# 4. Edge — empty class, model_config/private skip, extends chain, missing files
# ---------------------------------------------------------------------------


def test_edge_empty_class_no_fields_no_drift(gate, tmp_path: Path) -> None:
    """A Python class with only ``pass`` and a TS interface with an empty
    body produce zero drift and no crash — the gate degrades gracefully on
    minimal classes (relevant for ``ScenarioMeta`` placeholders during
    refactors)."""
    py = _write_py_class(tmp_path, "Empty", "    pass\n")
    ts = _write_ts_interface(tmp_path, "Empty", "")
    pair = _make_pair(gate, py, "Empty", ts)
    assert _drift_for(gate, pair, py, ts) == []


def test_edge_model_config_and_private_fields_skipped(gate, tmp_path: Path) -> None:
    """``model_config = ConfigDict(...)`` and leading-underscore private
    fields are excluded from the comparison — they're Pydantic plumbing,
    not wire fields."""
    body = (
        "    model_config = ConfigDict(populate_by_name=True)\n"
        "    _private: int = 0\n"
        "    visible: str\n"
    )
    # ``model_config`` and ``_private`` are NOT AnnAssign statements with
    # plain target=Name annotations that the gate cares about (model_config
    # is an Assign, _private starts with underscore). Only ``visible``
    # should be harvested.
    py = _write_py_class(tmp_path, "Skip", body)
    classes = gate.parse_python_module(py)
    fields = gate._own_fields(classes["Skip"])
    names = {f.name for f in fields}
    assert names == {"visible"}, (
        f"only `visible` should be harvested; got {names!r}"
    )


def test_edge_ts_extends_folds_parent_fields(gate, tmp_path: Path) -> None:
    """``Scenario`` ↔ ``Scenario extends ScenarioMeta`` is the production
    R7.34 shape — the parent's fields must be folded in via
    ``collect_ts_fields`` for the comparison to be sensible."""
    ts = tmp_path / "extended.ts"
    ts.write_text(
        "export interface Parent {\n"
        "  id: string;\n"
        "  name: string;\n"
        "}\n"
        "\n"
        "export interface Child extends Parent {\n"
        "  extra: number;\n"
        "}\n",
        encoding="utf-8",
    )
    registry = gate.parse_ts_file(ts)
    child_fields = gate.collect_ts_fields("Child", registry)
    assert {"id", "name", "extra"} <= child_fields, (
        f"extends-chain folding lost fields; got {child_fields!r}"
    )


def test_edge_missing_ts_file_reported_not_crashed(gate, tmp_path: Path) -> None:
    """When ``pair.ts_file`` doesn't exist on disk, ``run()`` emits a
    structured ``missing_ts`` drift naming the absent file. No exception
    leaks out — the gate degrades gracefully (the founding ``J-R7.7.5.6``
    bug pattern: an authoring drift renames a TS file and the gate keeps
    running)."""
    py = _write_py_class(tmp_path, "Ghost", "    x: int\n")
    ghost_ts = tmp_path / "nonexistent.ts"
    pair = _make_pair(gate, py, "Ghost", ghost_ts)
    # Monkey-patch PAIRS for the run() driver, restore on exit.
    original_pairs = gate.PAIRS
    gate.PAIRS = (pair,)
    try:
        drifts, ok = gate.run()
    finally:
        gate.PAIRS = original_pairs
    assert ok == []
    assert len(drifts) == 1
    assert drifts[0].kind == "missing_ts"
    assert "nonexistent.ts" in drifts[0].detail


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live R7.34 surface
# ---------------------------------------------------------------------------


def test_smoke_live_repo_cli_does_not_crash() -> None:
    """The live CLI run on the production R7.34 surface either exits 0
    (parity clean — current state) or 1 (drift detected). Anything else
    (exit 2 for parse failure, traceback to stderr) means the gate
    itself regressed."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1), (
        f"check_sandbox_schema_parity crashed (rc={result.returncode}):\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    # The human-readable output identifies the gate by name.
    assert "Sandbox schema parity" in result.stdout


def test_smoke_json_mode_emits_parseable_payload() -> None:
    """``--json`` mode must emit a parseable JSON document with
    ``drift_count`` + ``ok_count`` so dashboards can consume it.
    The exit code is 0 (clean) or 1 (drift)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode in (0, 1)
    import json
    payload = json.loads(result.stdout)
    assert "drift_count" in payload
    assert "ok_count" in payload
    assert isinstance(payload["drift_count"], int)
    assert isinstance(payload["ok_count"], int)


# pragma: no cover -- module-level pytest entry point (mirrors siblings)
if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
