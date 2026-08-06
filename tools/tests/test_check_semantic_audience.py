"""Rule #59 + Rule #83 — Unit tests for tools/check_semantic_audience.py.

Eight tests covering:

  1. negative — orphan operator-tagged field (no execution consumer) flagged
  2. positive — wired operator-tagged field (consumer hit) passes silently
  3. positive — alias-only match (camelCase) also satisfies the consumer probe
  4. allow-list — SEMANTIC_AUDIENCE_AUDIT entry with status=permanent_design_time
                  for an `operator`-tagged field is itself a violation (the
                  Pydantic source-of-truth should be retagged)
  5. allow-list — SEMANTIC_AUDIENCE_AUDIT entry with status=orphan_pending_retag
                  downgrades the violation to a warning
  6. mock-debt — MOCK_DEBT::semantic_audience_drift entry downgrades to warning
  7. CLI smoke — --orphans mode lists field paths one per line
  8. live-repo smoke — the founding-instance pattern (NavigationConfig.q
                  retagged + audit entry) is reported as design_time and
                  does NOT raise an operator-no-execution-consumer error.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Resolve repo root + ensure tools/ on sys.path.
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

# Bootstrap py_glue/ so the gate can import m13_py.server._audience.
sys.path.insert(0, str(REPO_ROOT / "py_glue"))

import check_semantic_audience as gate  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers — synthetic field records + consumer probe
# ---------------------------------------------------------------------------


def _make_record(
    *,
    module: str = "m13_py.server.gnc_config",
    cls: str = "NavigationConfig",
    field: str = "q",
    alias: str | None = None,
    audience: str | None = "operator",
) -> gate.FieldRecord:
    return gate.FieldRecord(
        module=module,
        class_name=cls,
        field_name=field,
        alias=alias,
        audience=audience,
    )


def _make_probe(**files: str) -> gate.ConsumerProbe:
    """Build a hermetic ConsumerProbe over synthetic file paths."""
    sources = {Path(name): content for name, content in files.items()}
    return gate.ConsumerProbe(sources=sources)


# ---------------------------------------------------------------------------
# 1. Negative — orphan operator-tagged field flagged
# ---------------------------------------------------------------------------


def test_orphan_operator_field_raises_error_violation(tmp_path: Path) -> None:
    rec = _make_record(field="orphan_knob")
    probe = _make_probe(
        gnc_factories="# no consumer here",
        app="# no consumer here",
        sim_store="// no consumer here",
        binding="// no consumer here",
    )

    # Stub audit + mock-debt to empty (the orphan has no acknowledgement).
    with patch.object(gate, "load_semantic_audience_audit", return_value={}), \
         patch.object(gate, "load_mock_debt_semantic_drift", return_value=set()):
        report = gate.evaluate([rec], probe=probe)

    errors = [v for v in report.violations if v.severity == "error"]
    assert len(errors) == 1
    assert errors[0].code == "operator-no-execution-consumer"
    assert "orphan_knob" in errors[0].detail


# ---------------------------------------------------------------------------
# 2. Positive — wired operator-tagged field passes silently
# ---------------------------------------------------------------------------


def test_wired_operator_field_passes_silently() -> None:
    rec = _make_record(field="pn_gain")
    probe = _make_probe(
        gnc_factories=(
            "def build_guidance(params):\n"
            "    return PnGuidance(n=params.pn_gain)\n"
        ),
        app="# no hit needed here",
        sim_store="// no hit needed here",
        binding="// no hit needed here",
    )
    with patch.object(gate, "load_semantic_audience_audit", return_value={}), \
         patch.object(gate, "load_mock_debt_semantic_drift", return_value=set()):
        report = gate.evaluate([rec], probe=probe)

    assert report.violations == []


# ---------------------------------------------------------------------------
# 3. Positive — alias (camelCase) match satisfies the probe
# ---------------------------------------------------------------------------


def test_alias_match_satisfies_consumer_probe() -> None:
    rec = _make_record(
        field="accel_cmd_max",
        alias="accelCmdMax",
    )
    # Consumer file uses the camelCase alias only (e.g. TS useSimStore).
    probe = _make_probe(
        gnc_factories="# no hit on snake_case",
        app="# no hit",
        sim_store=(
            "function buildPayload() {\n"
            "  return { accelCmdMax: draft.accelCmdMax }\n"
            "}\n"
        ),
        binding="// no hit",
    )
    with patch.object(gate, "load_semantic_audience_audit", return_value={}), \
         patch.object(gate, "load_mock_debt_semantic_drift", return_value=set()):
        report = gate.evaluate([rec], probe=probe)

    assert report.violations == []


# ---------------------------------------------------------------------------
# 4. Allow-list — permanent_design_time entry on operator field = ERROR
# ---------------------------------------------------------------------------


def test_permanent_design_time_audit_on_operator_field_is_error() -> None:
    """The audit verdict (`permanent_design_time`) contradicts the Pydantic
    tag (`operator`). The source-of-truth must be retagged to design_time."""
    rec = _make_record(field="legacy_knob")
    probe = _make_probe(
        gnc_factories="# no hit",
        app="# no hit",
        sim_store="// no hit",
        binding="// no hit",
    )
    audit = {
        ("gnc_config", "NavigationConfig", "legacy_knob"): {
            "id": "gnc-config-navigationconfig-legacy-knob-design-reference",
            "status": "permanent_design_time",
            "module": "py_glue/m13_py/server/gnc_config.py",
            "model": "NavigationConfig",
            "field": "legacy_knob",
        },
    }
    with patch.object(gate, "load_semantic_audience_audit", return_value=audit), \
         patch.object(gate, "load_mock_debt_semantic_drift", return_value=set()):
        report = gate.evaluate([rec], probe=probe)

    errors = [v for v in report.violations if v.severity == "error"]
    assert len(errors) == 1
    assert errors[0].code == "operator-but-audit-says-design-time"


# ---------------------------------------------------------------------------
# 5. Allow-list — orphan_pending_retag entry downgrades to WARNING
# ---------------------------------------------------------------------------


def test_orphan_pending_retag_audit_downgrades_to_warning() -> None:
    rec = _make_record(field="impact_angle_n2")
    probe = _make_probe(
        gnc_factories="# no hit",
        app="# no hit",
        sim_store="// no hit",
        binding="// no hit",
    )
    audit = {
        ("gnc_config", "GuidanceConfig", "impact_angle_n2"): {
            "id": "gnc-config-guidanceconfig-impact-angle-n2-pending",
            "status": "orphan_pending_retag",
            "module": "py_glue/m13_py/server/gnc_config.py",
            "model": "GuidanceConfig",
            "field": "impact_angle_n2",
        },
    }
    rec_in_audit = _make_record(
        cls="GuidanceConfig", field="impact_angle_n2",
    )
    with patch.object(gate, "load_semantic_audience_audit", return_value=audit), \
         patch.object(gate, "load_mock_debt_semantic_drift", return_value=set()):
        report = gate.evaluate([rec_in_audit], probe=probe)

    errors = [v for v in report.violations if v.severity == "error"]
    warnings = [v for v in report.violations if v.severity == "warning"]
    assert len(errors) == 0
    assert len(warnings) == 1
    assert warnings[0].code == "operator-orphan-acknowledged"


# ---------------------------------------------------------------------------
# 6. MOCK_DEBT — semantic_audience_drift entry downgrades to WARNING
# ---------------------------------------------------------------------------


def test_mock_debt_entry_downgrades_to_warning() -> None:
    rec = _make_record(
        cls="GuidanceConfig",
        field="bang_bang_lambda",
    )
    probe = _make_probe(
        gnc_factories="# no hit",
        app="# no hit",
        sim_store="// no hit",
        binding="// no hit",
    )
    debt_ids = {
        # Convention: semantic-audience-<module>-<class-lower>-<field-kebab>-pending
        "semantic-audience-gnc_config-guidanceconfig-bang-bang-lambda-pending",
    }
    with patch.object(gate, "load_semantic_audience_audit", return_value={}), \
         patch.object(gate, "load_mock_debt_semantic_drift", return_value=debt_ids):
        report = gate.evaluate([rec], probe=probe)

    errors = [v for v in report.violations if v.severity == "error"]
    warnings = [v for v in report.violations if v.severity == "warning"]
    assert len(errors) == 0
    assert len(warnings) == 1
    assert warnings[0].code == "operator-orphan-mock-debt"


# ---------------------------------------------------------------------------
# 7. CLI smoke — --orphans mode lists field paths one per line
# ---------------------------------------------------------------------------


def test_cli_orphans_mode_lists_paths(capsys: pytest.CaptureFixture[str]) -> None:
    """The --orphans mode short-circuits to stdout listing; exit 0."""
    rec = _make_record(field="lonely_field")
    probe = _make_probe(
        gnc_factories="# no hit",
        app="# no hit",
        sim_store="// no hit",
        binding="// no hit",
    )

    # We stub evaluate + discover to inject the synthetic record + probe.
    with patch.object(gate, "discover_fields", return_value=[rec]), \
         patch.object(gate, "discover_override_modules", return_value=[]), \
         patch.object(gate, "load_semantic_audience_audit", return_value={}), \
         patch.object(gate, "load_mock_debt_semantic_drift", return_value=set()), \
         patch.object(gate.ConsumerProbe, "build", return_value=probe):
        exit_code = gate.main(["--orphans"])

    assert exit_code == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out == ["m13_py.server.gnc_config::NavigationConfig.lonely_field"]


# ---------------------------------------------------------------------------
# 8. Live-repo smoke — the founding D2 pattern is correctly recognised
# ---------------------------------------------------------------------------


def test_live_founding_d2_pattern_is_recognised() -> None:
    """NavigationConfig.q is retagged to ``design_time`` AND has an audit
    entry. The gate must NOT raise operator-no-execution-consumer for it.

    Live-repo smoke (Rule #59): proves the gate, the audit registry, and
    the Pydantic source-of-truth are all in lock-step. If anyone retags
    NavigationConfig.q back to ``operator`` without wiring an execution
    consumer, this test (combined with the audit's
    ``operator-but-audit-says-design-time`` violation) flags it.
    """
    # Use the real discover path against the live codebase (no stubs).
    records = gate.discover_fields(gate.EXPLICIT_SCOPE_MODULES)
    nav_q = [
        r for r in records
        if r.module.endswith(".gnc_config")
        and r.class_name == "NavigationConfig"
        and r.field_name == "q"
    ]
    # The Pydantic model exposes the field.
    assert len(nav_q) == 1, (
        "NavigationConfig.q not discovered — did gnc_config.py rename it?"
    )
    # And the field is now design_time (the D2 retag landed).
    assert nav_q[0].audience == "design_time", (
        f"NavigationConfig.q audience is {nav_q[0].audience!r} but Rule #83 "
        "founding instance requires design_time (J-D2.RULE83.1). Either retag "
        "the Pydantic Field or update the audit registry."
    )

    # Live evaluate — there must be ZERO operator-no-execution-consumer
    # errors raised against NavigationConfig.q.
    report = gate.evaluate(records)
    nav_q_errors = [
        v for v in report.violations
        if v.record.module.endswith(".gnc_config")
        and v.record.class_name == "NavigationConfig"
        and v.record.field_name == "q"
        and v.code == "operator-no-execution-consumer"
    ]
    assert nav_q_errors == [], (
        "Rule #83 founding instance NavigationConfig.q raised "
        "operator-no-execution-consumer in the live repo — the retag to "
        "design_time should have prevented this. Violations: "
        f"{[v.short() for v in nav_q_errors]}"
    )


def test_discover_fields_import_failure_is_fatal_in_blocking_mode() -> None:
    """A missing declared scope must fail loud instead of changing the hash."""
    with pytest.raises(gate.ScopeImportError):
        gate.discover_fields(
            ["m13_py.server.this_does_not_exist"],
            strict=True,
        )


def test_ratchet_finding_ids_include_errors_only() -> None:
    rec = _make_record(field="runtime_knob")
    report = gate.GateReport(
        records=[rec],
        violations=[
            gate.Violation(
                "error",
                "operator-no-execution-consumer",
                rec,
                "missing",
            ),
            gate.Violation(
                "warning",
                "operator-orphan-mock-debt",
                rec,
                "acknowledged",
            ),
        ],
    )
    assert gate.ratchet_finding_ids(report) == {
        "operator-no-execution-consumer:"
        "m13_py.server.gnc_config::NavigationConfig.runtime_knob"
    }
