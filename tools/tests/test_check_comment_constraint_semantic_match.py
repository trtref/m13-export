"""Rule #59 — unit tests for ``tools/check_comment_constraint_semantic_match.py``.

Covers the Rule #93 (Comment-Constraint Semantic Match Discipline) gate:

 1. Negative — D5 founding pattern detected: a Pydantic ``Field`` whose
    preceding comment says ``> X`` (strict math) paired with ``ge=X``
    (inclusive operator) is flagged as a mismatch.
 2. Negative — opposite drift: ``>=X`` (inclusive comment) paired with
    ``gt=X`` (strict operator) is flagged with the relax-not-tighten
    remediation hint.
 3. Negative — description-only match: the math lives in the Field's
    ``description=`` keyword (not a preceding ``#`` comment) and is
    still detected (the D5 founding instance was BOTH).
 4. Positive — pure behaviour description: ``# 0 ⇒ pure integrator.
    > 0 makes it leaky`` with ``ge=0`` is NOT flagged (no declarative
    trigger in the immediate left context, behavioural ``⇒`` is
    present).
 5. Positive — conditional clause: ``Required > 0 when X is periodic``
    with ``ge=0`` is NOT flagged (the ``when`` behavioural keyword
    overrides the declarative ``Required``).
 6. Positive — well-aligned strict bound: ``# requires N > 2`` with
    ``gt=2`` passes silently (declarative + matching strictness).
 7. Positive — well-aligned inclusive bound: ``# requires N ≥ 2`` (Unicode
    ≥) with ``ge=2`` passes silently.
 8. Allow-list — a documented exception with matching ``file`` + ``field``
    suppresses the blocking marker (the finding is still emitted as a
    record with the ``ALLOW-LISTED:`` prefix, but it doesn't fail
    ``--check``).
 9. Edge — malformed file: a SyntaxError parsing one of the scope's
    files yields a finding (Rule #13 fail-loud) rather than silently
    skipping.
10. Edge — empty scope: no files in the scope → 0 findings + exit 0
    (the fresh-checkout case must not be an immediate red gate).
11. Live-repo smoke — the gate runs against the real
    ``py_glue/m13_py/server/`` scope and reports 0 blocking findings
    (the post-D5 closure state we ship from in J-R7.RULE93.SWEEP).

@req SR-RULE59-001 Test-the-tester compliance (>= 5 cases per gate).
@req SR-RULE93-001 Rule #93 — Comment-Constraint Semantic Match.
@req J-R7.RULE93.SWEEP — wider sweep founding session (XZ-222).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_comment_constraint_semantic_match.py"


# ---------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------


def _load_gate():
    """Import the gate module by path so we can call its pure helpers
    in-process (alongside the subprocess CLI tests below)."""
    spec = importlib.util.spec_from_file_location(
        "check_comment_constraint_semantic_match", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


@pytest.fixture()
def fake_scope(tmp_path: Path) -> Path:
    """A clean tmp directory that callers populate with fixture .py
    files. The gate scans every .py under the scope."""
    scope = tmp_path / "fake_server"
    scope.mkdir()
    return scope


def _write_module(scope: Path, name: str, body: str) -> Path:
    """Write a fake Pydantic module to the scope. Adds the boilerplate
    imports so the file parses as a real module."""
    text = dedent(
        '''
        from pydantic import BaseModel, Field
        '''
    ).lstrip() + body
    path = scope / name
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------
# 1. Negative — D5 founding pattern (strict comment + inclusive bound)
# ---------------------------------------------------------------------


def test_negative_d5_founding_pattern_detected(gate, fake_scope: Path):
    """The exact pre-D5 founding pattern must be flagged."""
    _write_module(
        fake_scope, "d5.py",
        dedent(
            '''
            class M(BaseModel):
                # Floor 2.0: PN convergence requires N > 2 strictly.
                pn_gain: float = Field(default=4.0, ge=2.0, le=10.0)
            '''
        ).lstrip(),
    )
    findings = gate.scan(scope=[fake_scope])
    assert len(findings) == 1
    f = findings[0]
    assert f.field_name == "pn_gain"
    assert any("INCLUSIVE `ge=2`" in m for m in f.mismatches)
    assert any("Tighten `ge` → `gt`" in m for m in f.mismatches)


# ---------------------------------------------------------------------
# 2. Negative — opposite drift (inclusive comment + strict bound)
# ---------------------------------------------------------------------


def test_negative_opposite_drift_inclusive_comment_strict_bound(
    gate, fake_scope: Path,
):
    """An ``>= 0.5`` comment with a ``gt=0.5`` bound rejects the boundary
    the math admits — the gate must call out the relax-not-tighten
    direction."""
    _write_module(
        fake_scope, "rev.py",
        dedent(
            '''
            class M(BaseModel):
                # Convergence requires margin >= 0.5 (inclusive per spec).
                margin: float = Field(default=1.0, gt=0.5, le=10.0)
            '''
        ).lstrip(),
    )
    findings = gate.scan(scope=[fake_scope])
    assert len(findings) == 1
    f = findings[0]
    assert any("STRICT `gt=0.5`" in m for m in f.mismatches)
    assert any("Relax `gt` → `ge`" in m for m in f.mismatches)


# ---------------------------------------------------------------------
# 3. Negative — description-only match (math in Field(description=))
# ---------------------------------------------------------------------


def test_negative_description_only_d5_pattern(gate, fake_scope: Path):
    """The D5 founding instance had the math BOTH in a ``#`` comment
    above the field AND in the ``description=`` string. This test
    confirms the description path alone trips the gate."""
    _write_module(
        fake_scope, "desc.py",
        dedent(
            '''
            class M(BaseModel):
                pn_gain: float = Field(
                    default=4.0,
                    ge=2.0,
                    le=10.0,
                    description=(
                        "PN navigation ratio. Convergence requires "
                        "N > 2 strictly — the homing loop diverges "
                        "at N = 2 exactly."
                    ),
                )
            '''
        ).lstrip(),
    )
    findings = gate.scan(scope=[fake_scope])
    assert len(findings) == 1
    assert findings[0].field_name == "pn_gain"


# ---------------------------------------------------------------------
# 4. Positive — pure behaviour description (no declarative trigger)
# ---------------------------------------------------------------------


def test_positive_pure_behaviour_description_not_flagged(
    gate, fake_scope: Path,
):
    """``0 ⇒ pure integrator. > 0 makes it leaky`` is a behaviour
    annotation, NOT a bound declaration — both halves are legitimate
    operating modes, so the inclusive ``ge=0`` bound is correct.
    """
    _write_module(
        fake_scope, "behav.py",
        dedent(
            '''
            class M(BaseModel):
                # 0 ⇒ pure integrator (pole at origin). > 0 makes the
                # integrator leaky (pole at -2π·fc).
                leak_hz: float = Field(default=0.0, ge=0.0, le=100.0)
            '''
        ).lstrip(),
    )
    findings = gate.scan(scope=[fake_scope])
    assert findings == [], (
        f"Expected no findings; got: {[f.mismatches for f in findings]}"
    )


# ---------------------------------------------------------------------
# 5. Positive — conditional clause ("when") overrides declarative trigger
# ---------------------------------------------------------------------


def test_positive_conditional_clause_overrides_declarative(
    gate, fake_scope: Path,
):
    """``Required > 0 when X is periodic`` has ``Required`` (declarative
    trigger) but ``when`` (behavioural override) within the immediate
    context. The conditional context wins — value can be 0 in
    non-periodic mode, so ``ge=0`` is correct.
    """
    _write_module(
        fake_scope, "cond.py",
        dedent(
            '''
            class M(BaseModel):
                # Required > 0 when maneuver_kind is periodic.
                freq_rad_s: float = Field(default=0.0, ge=0.0, le=10.0)
            '''
        ).lstrip(),
    )
    findings = gate.scan(scope=[fake_scope])
    assert findings == []


# ---------------------------------------------------------------------
# 6. Positive — well-aligned strict bound
# ---------------------------------------------------------------------


def test_positive_well_aligned_strict_bound(gate, fake_scope: Path):
    """The D5 post-fix shape: strict math + strict operator passes."""
    _write_module(
        fake_scope, "ok_strict.py",
        dedent(
            '''
            class M(BaseModel):
                # Convergence requires N > 2 strictly (Zarchan Ch.6).
                pn_gain: float = Field(default=4.0, gt=2.0, le=10.0)
            '''
        ).lstrip(),
    )
    findings = gate.scan(scope=[fake_scope])
    assert findings == []


# ---------------------------------------------------------------------
# 7. Positive — well-aligned inclusive bound (Unicode ≥)
# ---------------------------------------------------------------------


def test_positive_well_aligned_inclusive_bound_unicode(
    gate, fake_scope: Path,
):
    """Inclusive math + inclusive operator passes. Uses Unicode ≥ to
    exercise the alternate symbol form."""
    _write_module(
        fake_scope, "ok_incl.py",
        dedent(
            '''
            class M(BaseModel):
                # Stability requires margin ≥ 0.5 (inclusive per spec).
                margin: float = Field(default=1.0, ge=0.5, le=10.0)
            '''
        ).lstrip(),
    )
    findings = gate.scan(scope=[fake_scope])
    assert findings == []


# ---------------------------------------------------------------------
# 8. Allow-list — documented exception suppresses blocking
# ---------------------------------------------------------------------


def test_allow_list_suppresses_blocking(gate, fake_scope: Path, tmp_path: Path):
    """An entry in the allow-list registry must downgrade the finding
    from blocking to allow-listed (still emitted, but ``--check``
    passes)."""
    _write_module(
        fake_scope, "allowed.py",
        dedent(
            '''
            class M(BaseModel):
                # Floor 2.0: convergence requires N > 2.
                pn_gain: float = Field(default=4.0, ge=2.0, le=10.0)
            '''
        ).lstrip(),
    )
    allow_path = tmp_path / "allow.yaml"
    allow_path.write_text(
        dedent(
            '''
            schema_version: 1
            entries:
              - file: %s
                field: pn_gain
                rationale: "Documented exception for the test fixture."
                rule: permanent
            '''
        ).lstrip() % str(fake_scope / "allowed.py"),
        encoding="utf-8",
    )
    findings = gate.scan(scope=[fake_scope], allow_list_path=allow_path)
    assert len(findings) == 1
    f = findings[0]
    # The finding is still emitted (for visibility) but is no longer
    # blocking — the gate's _finding_is_blocking helper returns False.
    assert not gate._finding_is_blocking(f)
    assert any("ALLOW-LISTED:" in m for m in f.mismatches)


# ---------------------------------------------------------------------
# 9. Edge — malformed file yields a finding (Rule #13 fail-loud)
# ---------------------------------------------------------------------


def test_edge_syntax_error_in_scope_emits_finding(gate, fake_scope: Path):
    """A SyntaxError in one of the scope's files must surface as a
    finding (so the operator notices), not be silently skipped."""
    (fake_scope / "broken.py").write_text(
        "def foo(  # never closed", encoding="utf-8",
    )
    findings = gate.scan(scope=[fake_scope])
    assert len(findings) == 1
    f = findings[0]
    assert f.field_name == "<parse-error>"
    assert any("SyntaxError" in m for m in f.mismatches)


# ---------------------------------------------------------------------
# 10. Edge — empty scope returns OK
# ---------------------------------------------------------------------


def test_edge_empty_scope_returns_no_findings(gate, fake_scope: Path):
    """A fresh scope (no .py files) must not be a red gate — the
    fresh-checkout case is the canonical pre-population state."""
    findings = gate.scan(scope=[fake_scope])
    assert findings == []


# ---------------------------------------------------------------------
# 11. Live-repo smoke — gate passes on the real codebase
# ---------------------------------------------------------------------


def test_live_repo_smoke_zero_blocking_findings():
    """The post-D5 sweep state (J-R7.RULE93.SWEEP) ships with zero
    blocking mismatches across ``py_glue/m13_py/server/``. If any
    appear, this test catches the regression before merge."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, (
        f"Live-repo gate failed:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )


# ---------------------------------------------------------------------
# 12. Pure-helper unit — _is_declarative_context truth table
# ---------------------------------------------------------------------


def test_is_declarative_context_truth_table(gate):
    """Spot-check the inner heuristic so future regressions on the
    declarative-vs-behavioural cut are caught at the smallest unit."""
    # Declarative trigger LEFT, no behavioural override → True.
    text = "convergence requires N > 2"
    start = text.index(">")
    assert gate._is_declarative_context(text, start, start + 1)

    # No declarative trigger LEFT → False.
    text = "(pole at origin). > 0 makes the integrator leaky"
    start = text.index(">")
    assert not gate._is_declarative_context(text, start, start + 1)

    # Declarative trigger LEFT but behavioural override RIGHT → False.
    text = "Required > 0 when maneuver_kind is periodic"
    start = text.index(">")
    assert not gate._is_declarative_context(text, start, start + 1)

    # Declarative LEFT + behavioural ⇒ RIGHT → False.
    text = "needs > 0 ⇒ activates the controller"
    start = text.index(">")
    assert not gate._is_declarative_context(text, start, start + 1)
