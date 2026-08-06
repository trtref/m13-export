"""J-R7.RULE74.1 — unit tests for `tools/check_cross_field_invariants.py`.

Per Rule #59 (Test-the-Tester Discipline) every CI gate carries ≥ 5
unit tests covering: negative (the gate catches the violation it
advertises), positive (legitimate input passes), schema edge cases,
exemption/deferred handling, live-repo smoke.

This gate enforces Rule #74 (Cross-Field Invariant Discipline) — the
registry contract for cross-field validators in Pydantic models.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE_PATH = REPO_ROOT / "tools" / "check_cross_field_invariants.py"


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("gate74", GATE_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def gate():
    return _load_gate_module()


@pytest.fixture
def tmp_workspace(tmp_path, gate, monkeypatch):
    """Mirror the on-disk layout the gate expects: docs/system/ +
    py_glue/m13_py/server/. Each test populates the registry + the
    _invariants.py stub it needs."""
    (tmp_path / "docs" / "system").mkdir(parents=True)
    (tmp_path / "py_glue" / "m13_py" / "server").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        gate, "REGISTRY", Path("docs/system/CROSS_FIELD_INVARIANTS.yaml")
    )
    monkeypatch.setattr(
        gate, "INVARIANTS_MODULE",
        Path("py_glue/m13_py/server/_invariants.py"),
    )
    monkeypatch.setattr(
        gate, "SERVER_DIR", Path("py_glue/m13_py/server"),
    )
    return {
        "root":         tmp_path,
        "registry":     tmp_path / "docs/system/CROSS_FIELD_INVARIANTS.yaml",
        "invariants":   tmp_path / "py_glue/m13_py/server/_invariants.py",
        "server":       tmp_path / "py_glue/m13_py/server",
    }


def _write_invariants_module(workspace, predicate_names: list[str]) -> None:
    """Emit a minimal `_invariants.py` that the gate can introspect for
    `ALL_PREDICATES` dict keys."""
    dict_body = "\n".join(
        f'    "{name}": "stub",' for name in predicate_names
    )
    workspace["invariants"].write_text(
        f"ALL_PREDICATES: dict[str, str] = {{\n{dict_body}\n}}\n",
        encoding="utf-8",
    )


def _write_validator_file(
    workspace, filename: str, class_name: str, method_name: str
) -> None:
    """Emit a server-side `.py` containing a class with the named
    `@model_validator(mode="after")` decorator — the gate greps for
    this pattern."""
    (workspace["server"] / filename).write_text(
        f"from pydantic import BaseModel, model_validator\n\n"
        f"class {class_name}(BaseModel):\n"
        f'    @model_validator(mode="after")\n'
        f"    def {method_name}(self):\n"
        f"        return self\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Test 1 — NEGATIVE: enforced entry without predicate fails.
# ---------------------------------------------------------------------------
def test_enforced_without_predicate_fails(tmp_workspace, gate, capsys):
    """An entry declaring `status: enforced` MUST carry both `predicate`
    and `enforcement_site` — the contract that makes the rule actionable."""
    _write_invariants_module(tmp_workspace, ["foo_bar"])
    tmp_workspace["registry"].write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: missing_predicate\n"
        "    status: enforced\n"
        "    predicate: null\n"
        "    enforcement_site: null\n"
        "    model: TestModel\n"
        "    fields: [a, b]\n"
        "    rationale: stub\n"
        "    founding_sg: SG-test\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 1
    err = capsys.readouterr().err
    assert "requires `predicate`" in err or "predicate" in err.lower()


# ---------------------------------------------------------------------------
# Test 2 — POSITIVE: enforced entry with valid predicate + site passes.
# ---------------------------------------------------------------------------
def test_enforced_with_valid_predicate_and_site_passes(
    tmp_workspace, gate, capsys
):
    """The canonical happy path: enforced entry, predicate exists in
    `_invariants.py::ALL_PREDICATES`, the named method exists with the
    `@model_validator(mode="after")` decorator on the named class."""
    _write_invariants_module(tmp_workspace, ["foo_bar"])
    _write_validator_file(
        tmp_workspace, "models.py", "MyModel", "_validate_foo"
    )
    tmp_workspace["registry"].write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: foo_bar\n"
        "    status: enforced\n"
        "    predicate: foo_bar\n"
        "    enforcement_site: models.py::MyModel::_validate_foo\n"
        "    model: MyModel\n"
        "    fields: [a, b]\n"
        "    rationale: stub\n"
        "    founding_sg: SG-test\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    assert "OK" in out
    assert "1 enforced" in out


# ---------------------------------------------------------------------------
# Test 3 — DEFERRED: tracked debt requires remove_by_session.
# ---------------------------------------------------------------------------
def test_deferred_without_remove_by_session_fails(
    tmp_workspace, gate, capsys
):
    """A `status: deferred` entry MUST carry a `remove_by_session`
    ticket so the debt doesn't silently disappear from the radar."""
    _write_invariants_module(tmp_workspace, [])
    tmp_workspace["registry"].write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: pending_invariant\n"
        "    status: deferred\n"
        "    predicate: null\n"
        "    enforcement_site: null\n"
        "    model: MyModel\n"
        "    fields: [a, b]\n"
        "    rationale: stub\n"
        "    founding_sg: SG-test\n",  # no remove_by_session
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 1
    err = capsys.readouterr().err
    assert "remove_by_session" in err


def test_deferred_with_remove_by_session_passes(
    tmp_workspace, gate, capsys
):
    """A properly-tracked deferred entry passes (predicate may be
    null because the work is intentionally postponed)."""
    _write_invariants_module(tmp_workspace, [])
    tmp_workspace["registry"].write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: pending_invariant\n"
        "    status: deferred\n"
        "    predicate: null\n"
        "    enforcement_site: null\n"
        "    model: MyModel\n"
        "    fields: [a, b]\n"
        "    rationale: stub\n"
        "    founding_sg: SG-test\n"
        "    remove_by_session: J-R7.RULE74.2\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 0, capsys.readouterr().err


# ---------------------------------------------------------------------------
# Test 4 — predicate missing from _invariants.py is rejected.
# ---------------------------------------------------------------------------
def test_predicate_not_in_invariants_module_fails(
    tmp_workspace, gate, capsys
):
    """Registry referenced `predicate: nonexistent` but the helper
    module doesn't export it — the gate catches the drift."""
    _write_invariants_module(tmp_workspace, ["other_predicate"])
    _write_validator_file(
        tmp_workspace, "models.py", "MyModel", "_validate_foo"
    )
    tmp_workspace["registry"].write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: foo_bar\n"
        "    status: enforced\n"
        "    predicate: nonexistent_predicate\n"
        "    enforcement_site: models.py::MyModel::_validate_foo\n"
        "    model: MyModel\n"
        "    fields: [a, b]\n"
        "    rationale: stub\n"
        "    founding_sg: SG-test\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 1
    err = capsys.readouterr().err
    assert "not found in _invariants.py" in err


# ---------------------------------------------------------------------------
# Test 5 — enforcement_site that doesn't grep-match is rejected.
# ---------------------------------------------------------------------------
def test_enforcement_site_must_grep_match(tmp_workspace, gate, capsys):
    """Registry pointed at `models.py::MyModel::_validate_foo` but no
    such validator exists in that file — the gate catches it."""
    _write_invariants_module(tmp_workspace, ["foo_bar"])
    # File exists but no validator with that name.
    (tmp_workspace["server"] / "models.py").write_text(
        "from pydantic import BaseModel\n\n"
        "class MyModel(BaseModel):\n"
        "    pass\n",
        encoding="utf-8",
    )
    tmp_workspace["registry"].write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: foo_bar\n"
        "    status: enforced\n"
        "    predicate: foo_bar\n"
        "    enforcement_site: models.py::MyModel::_validate_foo\n"
        "    model: MyModel\n"
        "    fields: [a, b]\n"
        "    rationale: stub\n"
        "    founding_sg: SG-test\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 1
    err = capsys.readouterr().err
    assert "does not grep-match" in err


# ---------------------------------------------------------------------------
# Test 6 — duplicate ids are rejected.
# ---------------------------------------------------------------------------
def test_duplicate_ids_rejected(tmp_workspace, gate, capsys):
    _write_invariants_module(tmp_workspace, ["foo_bar"])
    _write_validator_file(
        tmp_workspace, "models.py", "MyModel", "_validate_foo"
    )
    tmp_workspace["registry"].write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: foo_bar\n"
        "    status: enforced\n"
        "    predicate: foo_bar\n"
        "    enforcement_site: models.py::MyModel::_validate_foo\n"
        "    model: MyModel\n"
        "    fields: [a]\n"
        "    rationale: stub\n"
        "    founding_sg: SG-test\n"
        "  - id: foo_bar\n"  # duplicate
        "    status: deferred\n"
        "    predicate: null\n"
        "    enforcement_site: null\n"
        "    model: MyModel\n"
        "    fields: [b]\n"
        "    rationale: stub\n"
        "    founding_sg: SG-test\n"
        "    remove_by_session: J-R7.RULE74.2\n",
        encoding="utf-8",
    )
    rc = gate.main([])
    assert rc == 1
    err = capsys.readouterr().err
    assert "duplicate id" in err


# ---------------------------------------------------------------------------
# Test 7 — LIVE-REPO SMOKE: the gate succeeds on the real repo state.
# ---------------------------------------------------------------------------
def test_live_repo_passes(gate):
    """Essential Rule #59 smoke test: the gate MUST exit 0 against the
    real repo state (J-R7.RULE74.1 founding registry + 4 enforced +
    7 deferred invariants)."""
    real_gate = _load_gate_module()
    import os
    old_cwd = os.getcwd()
    try:
        os.chdir(REPO_ROOT)
        rc = real_gate.main([])
    finally:
        os.chdir(old_cwd)
    assert rc == 0
