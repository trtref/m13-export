"""Unit tests for ``tools/check_warning_not_block_rules.py`` — the
J-R7.34.10 Sandbox Mode reframing gate.

Locked invariants
-----------------
  * A bare ``raise HTTPException(422)`` in scope is rejected.
  * The ``status_code=422`` keyword form is rejected identically.
  * The legitimate strict-mode raise in ``maybe_raise_on_strict`` is
    ALLOWED (function-name allow-list).
  * An inline ``# allowed-by-rule-18-strict-mode`` comment whitelist a
    raise. Same for ``-32-``.
  * The waiver comment is recognised within ±2 lines (covers
    multi-line ``raise HTTPException(...)`` blocks where the waiver
    lives on the closing paren).
  * 4xx codes other than 422 are NOT flagged (the gate is narrow).
  * The live gate (no fixtures) reports zero violations on HEAD.

@req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #13 Rule #14
"""
from __future__ import annotations

import importlib.util
import sys
import subprocess
import textwrap
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_warning_not_block_rules.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "check_warning_not_block_rules", _TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_warning_not_block_rules"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


def _write(tmp_path: Path, src: str) -> Path:
    p = tmp_path / "synthetic.py"
    p.write_text(textwrap.dedent(src).lstrip())
    return p


# ---------------------------------------------------------------------------
# 1. Positive: a bare 422 raise in scope is rejected.
# ---------------------------------------------------------------------------

def test_bare_422_in_free_function_is_flagged(tool, tmp_path):
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def reject_combo(family, mode):
            if family == "cruise_missile" and mode == "spin":
                raise HTTPException(status_code=422, detail={})
    """)
    violations = tool.check_file(p)
    assert len(violations) == 1
    assert violations[0].enclosing_function == "reject_combo"
    assert "422" in violations[0].line


def test_positional_422_form_is_flagged(tool, tmp_path):
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def reject(family):
            raise HTTPException(422, "physics_incompatible")
    """)
    violations = tool.check_file(p)
    assert len(violations) == 1


def test_raise_in_module_scope_is_flagged(tool, tmp_path):
    """A 422 outside any function still falls under the rule."""
    p = _write(tmp_path, """
        from fastapi import HTTPException

        raise HTTPException(status_code=422)
    """)
    violations = tool.check_file(p)
    assert len(violations) == 1
    assert violations[0].enclosing_function is None


# ---------------------------------------------------------------------------
# 2. Allowed: maybe_raise_on_strict + waiver comment
# ---------------------------------------------------------------------------

def test_raise_inside_maybe_raise_on_strict_is_allowed(tool, tmp_path):
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def maybe_raise_on_strict(warnings, strict):
            if not strict:
                return
            raise HTTPException(status_code=422, detail={})
    """)
    assert tool.check_file(p) == []


def test_async_strict_wrapper_also_allowed(tool, tmp_path):
    """The allow-list looks at function name, so async def counts too."""
    p = _write(tmp_path, """
        from fastapi import HTTPException

        async def maybe_raise_on_strict(w, strict):
            raise HTTPException(status_code=422)
    """)
    assert tool.check_file(p) == []


def test_inline_waiver_rule_18(tool, tmp_path):
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def reject():
            # allowed-by-rule-18-strict-mode (J-R8.0 — cert lane)
            raise HTTPException(status_code=422)
    """)
    assert tool.check_file(p) == []


def test_inline_waiver_rule_32(tool, tmp_path):
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def reject():
            # allowed-by-rule-32-strict-mode
            raise HTTPException(status_code=422)
    """)
    assert tool.check_file(p) == []


def test_waiver_on_trailing_line_within_two(tool, tmp_path):
    """Multi-line raise with waiver on the closing-paren line."""
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def reject():
            raise HTTPException(
                status_code=422,
                detail={"reason": "rule-32"},
            )  # allowed-by-rule-32-strict-mode
    """)
    assert tool.check_file(p) == []


def test_waiver_outside_two_line_window_is_ignored(tool, tmp_path):
    """A waiver six lines below the raise does NOT cover it."""
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def reject():
            raise HTTPException(status_code=422)
            x = 1
            x = 2
            x = 3
            x = 4
            x = 5
            # allowed-by-rule-18-strict-mode  (too far away)
    """)
    violations = tool.check_file(p)
    assert len(violations) == 1


# ---------------------------------------------------------------------------
# 3. Narrow: other 4xx codes are NOT flagged
# ---------------------------------------------------------------------------

def test_404_is_not_flagged(tool, tmp_path):
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def lookup():
            raise HTTPException(status_code=404, detail="not found")
    """)
    assert tool.check_file(p) == []


def test_403_is_not_flagged(tool, tmp_path):
    p = _write(tmp_path, """
        from fastapi import HTTPException

        def auth():
            raise HTTPException(403, "forbidden")
    """)
    assert tool.check_file(p) == []


# ---------------------------------------------------------------------------
# 4. Resilience: missing file + syntax error
# ---------------------------------------------------------------------------

def test_missing_file_returns_empty(tool, tmp_path):
    """A vanished scope file just yields no violations — the test
    suite can still run if a file is renamed."""
    assert tool.check_file(tmp_path / "nope.py") == []


def test_syntax_error_surfaces_as_violation(tool, tmp_path):
    """An unparseable file gets a single zero-line violation so the
    operator notices the broken state."""
    p = tmp_path / "broken.py"
    p.write_text("def foo(:\n")
    violations = tool.check_file(p)
    assert len(violations) == 1
    assert violations[0].line_no == 0


# ---------------------------------------------------------------------------
# 5. Live tree zero-violations assertion
# ---------------------------------------------------------------------------

def test_live_tree_zero_violations():
    """The reason the gate exists — HEAD must be clean."""
    r = subprocess.run(
        [sys.executable, str(_TOOL_PATH)],
        capture_output=True, text=True, cwd=_REPO_ROOT,
    )
    assert r.returncode == 0, (
        f"Rule #18/#32 reframing gate failed on HEAD.\n"
        f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
    )


def test_live_tree_json_smoke():
    import json
    r = subprocess.run(
        [sys.executable, str(_TOOL_PATH), "--json"],
        capture_output=True, text=True, cwd=_REPO_ROOT,
    )
    assert r.returncode == 0
    payload = json.loads(r.stdout)
    assert payload["violation_count"] == 0
    assert payload["violations"] == []


def test_report_mode_never_fails(tool, tmp_path, monkeypatch):
    """--report exits 0 even on violations (informational mode)."""
    bad = _write(tmp_path, """
        from fastapi import HTTPException
        def reject():
            raise HTTPException(status_code=422)
    """)
    monkeypatch.setattr(tool, "SCOPE", (bad,))
    rc = tool._main(["--report"])
    assert rc == 0


# ---------------------------------------------------------------------------
# 6. Function-finder picks the innermost def
# ---------------------------------------------------------------------------

def test_function_finder_innermost(tool, tmp_path):
    """Nested defs: the gate should report the inner function name."""
    import ast
    src = textwrap.dedent("""
        def outer():
            def maybe_raise_on_strict(w, strict):
                raise HTTPException(status_code=422)
    """).lstrip()
    p = tmp_path / "n.py"
    p.write_text(src)
    tree = ast.parse(src)
    raise_line = next(
        i for i, ln in enumerate(src.splitlines(), 1)
        if "raise" in ln
    )
    assert tool._function_at_line(tree, raise_line) == "maybe_raise_on_strict"
    # And since maybe_raise_on_strict is on the allow-list, it should
    # be filtered out.
    assert tool.check_file(p) == []
