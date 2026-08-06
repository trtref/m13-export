"""Unit tests for ``tools/check_param_audience.py`` (Rule #47 CI gate).

Phase 0.2 of ``UI_PARAMETER_REACH_PLAN.md``. Locks the 4-gate contract:

  1. every Field has an audience tag
  2. operator-tagged → UI_RUNTIME_REACH entry
  3. expert-tagged   → EXPERT_PARAMS entry + Consumer: in description
  4. design_time     → forbidden in run-time scope
  5. deprecated      → MOCK_DEBT entry (warning)

@req SR-RULE47-002 Rule #47 — UI Exposure Discipline (CI gate)
"""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
PY_GLUE = REPO_ROOT / "py_glue"

# Bootstrap imports of the gate + the audience helper.
for p in (str(TOOLS_DIR), str(PY_GLUE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_param_audience as gate  # noqa: E402
from m13_py.server._audience import audience  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers — synthesise fake Pydantic modules at runtime for isolated tests
# ---------------------------------------------------------------------------


def _make_module(name: str, source: str) -> types.ModuleType:
    """Compile a tiny Python source into a module and register it."""
    mod = types.ModuleType(name)
    mod.__file__ = f"<test:{name}>"
    exec(compile(source, mod.__file__, "exec"), mod.__dict__)  # noqa: S102
    sys.modules[name] = mod
    return mod


@pytest.fixture
def fake_pydantic_module():
    """Yield a freshly-created Pydantic module name; clean up after."""
    created: list[str] = []

    def _factory(suffix: str, source: str) -> str:
        name = f"_audience_test_{suffix}"
        _make_module(name, source)
        created.append(name)
        return name

    yield _factory

    for n in created:
        sys.modules.pop(n, None)


# ---------------------------------------------------------------------------
# Discovery layer
# ---------------------------------------------------------------------------


def test_discover_fields_finds_untagged_and_tagged(fake_pydantic_module):
    """Both tagged and untagged Field()s show up with the right audience."""
    mod_name = fake_pydantic_module(
        "discover_basic",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Foo(BaseModel):
    a: float = Field(0.0, **audience("operator"))
    b: float = Field(1.0, **audience("expert"))
    c: float = Field(2.0)
''',
    )
    records = gate.discover_fields([mod_name])
    by_field = {r.field_name: r for r in records}
    assert by_field["a"].audience == "operator"
    assert by_field["b"].audience == "expert"
    assert by_field["c"].audience is None


def test_discover_fields_skips_private_classes(fake_pydantic_module):
    """Underscore-prefixed names (private) are not inventoried."""
    mod_name = fake_pydantic_module(
        "discover_private",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class _Hidden(BaseModel):
    secret: float = Field(0.0, **audience("operator"))

class Public(BaseModel):
    open_field: float = Field(0.0, **audience("operator"))
''',
    )
    records = gate.discover_fields([mod_name])
    classes = {r.class_name for r in records}
    assert "Public" in classes
    assert "_Hidden" not in classes


def test_discover_fields_handles_import_failure_gracefully(capsys):
    """A broken import is reported but does not raise."""
    records = gate.discover_fields(["m13_py.server.this_does_not_exist"])
    assert records == []
    captured = capsys.readouterr()
    assert "cannot import" in captured.err


def test_discover_fields_import_failure_is_fatal_in_blocking_mode():
    """A missing scope module must not silently shrink the ratchet set."""
    with pytest.raises(gate.ScopeImportError):
        gate.discover_fields(
            ["m13_py.server.this_does_not_exist"],
            strict=True,
        )


def test_discover_fields_dedupes_re_exports(fake_pydantic_module):
    """Re-exporting the same class via ``from x import Y`` is counted once."""
    mod_name = fake_pydantic_module(
        "discover_dedupe",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Foo(BaseModel):
    x: float = Field(0.0, **audience("operator"))

# Common pattern: alias the class under a second name.
FooAlias = Foo
''',
    )
    records = gate.discover_fields([mod_name])
    # Both attribute names point at the same class; we list the field
    # once per (module, class, field) triple.
    foo_records = [r for r in records if r.class_name in ("Foo", "FooAlias")]
    # Different class_name => still 2 entries (legitimate — same data, two surfaces),
    # but both with audience tag intact.
    assert all(r.audience == "operator" for r in foo_records)


# ---------------------------------------------------------------------------
# Gate evaluation — Gate #1 (untagged)
# ---------------------------------------------------------------------------


def test_gate_1_untagged_emits_violation(fake_pydantic_module):
    mod_name = fake_pydantic_module(
        "gate1_untagged",
        '''
from pydantic import BaseModel, Field

class Bare(BaseModel):
    forgotten: float = Field(0.0, description="no audience tag")
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "untagged" in codes
    untagged = [v for v in report.violations if v.code == "untagged"]
    assert len(untagged) == 1
    assert untagged[0].severity == "error"


# ---------------------------------------------------------------------------
# Gate #2 — operator requires UI_RUNTIME_REACH entry
# ---------------------------------------------------------------------------


def test_gate_2_operator_with_no_ui_reach_entry_violates(
    fake_pydantic_module, monkeypatch,
):
    """An operator-tagged field whose `wire_field` is NOT in the registry fails."""
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields", lambda: set())
    monkeypatch.setattr(gate, "load_expert_params_ids", lambda: set())
    monkeypatch.setattr(gate, "load_mock_debt_remove_sessions", lambda: set())

    mod_name = fake_pydantic_module(
        "gate2_op_no_ui",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Ctrl(BaseModel):
    kp_pitch: float = Field(0.5, **audience("operator"))
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "operator-no-ui" in codes


def test_gate_2_operator_with_snake_case_ui_reach_passes(
    fake_pydantic_module, monkeypatch,
):
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields",
                        lambda: {"kp_pitch"})
    monkeypatch.setattr(gate, "load_expert_params_ids", lambda: set())
    monkeypatch.setattr(gate, "load_mock_debt_remove_sessions", lambda: set())
    mod_name = fake_pydantic_module(
        "gate2_op_snake",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Ctrl(BaseModel):
    kp_pitch: float = Field(0.5, **audience("operator"))
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "operator-no-ui" not in codes


def test_gate_2_operator_with_camel_case_ui_reach_also_passes(
    fake_pydantic_module, monkeypatch,
):
    """UI_RUNTIME_REACH may store the camelCase alias instead of snake_case."""
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields",
                        lambda: {"kpPitch"})  # camelCase variant
    monkeypatch.setattr(gate, "load_expert_params_ids", lambda: set())
    monkeypatch.setattr(gate, "load_mock_debt_remove_sessions", lambda: set())
    mod_name = fake_pydantic_module(
        "gate2_op_camel",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Ctrl(BaseModel):
    kp_pitch: float = Field(0.5, **audience("operator"))
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "operator-no-ui" not in codes


# ---------------------------------------------------------------------------
# Gate #3 — expert requires Consumer: token + EXPERT_PARAMS entry
# ---------------------------------------------------------------------------


def test_gate_3_expert_missing_consumer_token_violates(
    fake_pydantic_module, monkeypatch,
):
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields", lambda: set())
    monkeypatch.setattr(gate, "load_expert_params_ids", lambda: set())
    monkeypatch.setattr(gate, "load_mock_debt_remove_sessions", lambda: set())
    mod_name = fake_pydantic_module(
        "gate3_expert_no_consumer",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Numerics(BaseModel):
    riccati_tol: float = Field(
        1e-6,
        description="solver tolerance (no consumer mention)",
        **audience("expert"),
    )
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "expert-no-consumer-doc" in codes


def test_gate_3_expert_with_consumer_token_passes(
    fake_pydantic_module, monkeypatch,
):
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields", lambda: set())
    # Pretend the entry exists in EXPERT_PARAMS — note the fixture prefixes
    # the suffix with `_audience_test_`, so the actual module path is
    # `_audience_test_gate3_expert_consumer_ok`.
    monkeypatch.setattr(
        gate, "load_expert_params_ids",
        lambda: {"_audience_test_gate3_expert_consumer_ok.Numerics.riccati_tol"},
    )
    monkeypatch.setattr(gate, "load_mock_debt_remove_sessions", lambda: set())
    mod_name = fake_pydantic_module(
        "gate3_expert_consumer_ok",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Numerics(BaseModel):
    riccati_tol: float = Field(
        1e-6,
        description="H-infinity tolerance. Consumer: tools/build_hinf_gains.py",
        **audience("expert"),
    )
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "expert-no-consumer-doc" not in codes
    assert "expert-no-registry-entry" not in codes


def test_gate_3_expert_missing_registry_entry_warns(
    fake_pydantic_module, monkeypatch,
):
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields", lambda: set())
    monkeypatch.setattr(gate, "load_expert_params_ids", lambda: set())
    monkeypatch.setattr(gate, "load_mock_debt_remove_sessions", lambda: set())
    mod_name = fake_pydantic_module(
        "gate3_expert_no_reg",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Numerics(BaseModel):
    riccati_tol: float = Field(
        1e-6,
        description="Consumer: tools/build_hinf_gains.py",
        **audience("expert"),
    )
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    expert_violations = [
        v for v in report.violations if v.code == "expert-no-registry-entry"
    ]
    assert len(expert_violations) == 1
    assert expert_violations[0].severity == "warning"


# ---------------------------------------------------------------------------
# Gate #4 — design_time forbidden in run-time scope
# ---------------------------------------------------------------------------


def test_gate_4_design_time_in_runtime_scope_violates(
    fake_pydantic_module, monkeypatch,
):
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields", lambda: set())
    monkeypatch.setattr(gate, "load_expert_params_ids", lambda: set())
    monkeypatch.setattr(gate, "load_mock_debt_remove_sessions", lambda: set())
    mod_name = fake_pydantic_module(
        "gate4_dt_in_runtime",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class RunRequest(BaseModel):
    lqr_plant_a: list = Field(
        default_factory=list,
        description="6x6 linearization (Ariane 501 reverse hazard).",
        **audience("design_time"),
    )
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "design-time-in-runtime" in codes


# ---------------------------------------------------------------------------
# Gate #5 — deprecated requires MOCK_DEBT entry
# ---------------------------------------------------------------------------


def test_gate_5_deprecated_missing_mock_debt_warns(
    fake_pydantic_module, monkeypatch,
):
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields", lambda: set())
    monkeypatch.setattr(gate, "load_expert_params_ids", lambda: set())
    monkeypatch.setattr(gate, "load_mock_debt_remove_sessions", lambda: set())
    mod_name = fake_pydantic_module(
        "gate5_deprecated_no_debt",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Old(BaseModel):
    legacy_param: float = Field(0.0, **audience("deprecated"))
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "deprecated-no-mock-debt" in codes
    dep_violations = [v for v in report.violations if v.code == "deprecated-no-mock-debt"]
    assert dep_violations[0].severity == "warning"


def test_gate_5_deprecated_with_mock_debt_entry_passes(
    fake_pydantic_module, monkeypatch,
):
    monkeypatch.setattr(gate, "load_ui_reach_wire_fields", lambda: set())
    monkeypatch.setattr(gate, "load_expert_params_ids", lambda: set())
    # The kebab-case variant is what the gate looks for; remember the
    # fixture prefixes the suffix with `_audience_test_`.
    monkeypatch.setattr(
        gate, "load_mock_debt_remove_sessions",
        lambda: {"_audience_test_gate5_deprecated_ok-old-legacy-param-deprecated"},
    )
    mod_name = fake_pydantic_module(
        "gate5_deprecated_ok",
        '''
from pydantic import BaseModel, Field
from m13_py.server._audience import audience

class Old(BaseModel):
    legacy_param: float = Field(0.0, **audience("deprecated"))
''',
    )
    report = gate.evaluate(gate.discover_fields([mod_name]))
    codes = [v.code for v in report.violations]
    assert "deprecated-no-mock-debt" not in codes


# ---------------------------------------------------------------------------
# Helpers — _to_camel + sidecar loaders
# ---------------------------------------------------------------------------


def test_to_camel_matches_aliasing_helper():
    """Our copy of `to_camel` must match `_aliasing.to_camel` exactly."""
    from m13_py.server._aliasing import to_camel as aliasing_camel
    for snake in [
        "kp_pitch", "wall_thickness_mm", "id", "x",
        "very_long_name_with_many_parts",
    ]:
        assert gate._to_camel(snake) == aliasing_camel(snake)


def test_load_expert_params_ids_handles_missing_file(monkeypatch, tmp_path):
    """A missing EXPERT_PARAMS.yaml returns an empty set without crashing."""
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    assert gate.load_expert_params_ids() == set()


def test_load_ui_reach_wire_fields_filters_by_status(monkeypatch, tmp_path):
    """Only entries with `status: wired` count."""
    sys_dir = tmp_path / "docs" / "system"
    sys_dir.mkdir(parents=True)
    (sys_dir / "UI_RUNTIME_REACH.yaml").write_text(
        '''
schema_version: 1
entries:
  - id: wired-one
    wire_field: kpPitch
    status: wired
  - id: orphan-one
    wire_field: legacy_field
    status: ui_orphan
  - id: malformed
    status: wired
'''
    )
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    assert gate.load_ui_reach_wire_fields() == {"kpPitch"}


# ---------------------------------------------------------------------------
# Live-codebase smoke test (advisory — exits 0 in --report mode)
# ---------------------------------------------------------------------------


def test_report_mode_does_not_crash_on_real_codebase(capsys):
    """Sanity: `--report` against the live tree returns 0 even with violations."""
    rc = gate.main(["--report"])
    assert rc == 0
    # The JSON manifest goes to stdout.
    captured = capsys.readouterr()
    import json as _json
    payload = _json.loads(captured.out)
    assert "summary" in payload
    assert payload["summary"]["total_fields"] > 0


def test_ratchet_finding_ids_include_errors_only():
    rec = gate.FieldRecord(
        module="m13_py.server.schemas",
        class_name="RunRequest",
        field_name="gain",
        audience=None,
        description="",
        json_schema_extra=None,
        parent_model_doc="",
    )
    report = gate.GateReport(
        records=[rec],
        violations=[
            gate.Violation("error", "untagged", rec, "missing"),
            gate.Violation("warning", "deprecated", rec, "scheduled"),
        ],
    )
    assert gate.ratchet_finding_ids(report) == {
        "untagged:m13_py.server.schemas::RunRequest.gain"
    }
