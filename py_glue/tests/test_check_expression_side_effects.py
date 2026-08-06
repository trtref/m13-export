"""Unit tests for ``tools/check_expression_side_effects.py`` — Rule #40 gate.

Contract:
  * `f(i++, i++)` / `i++ + i++` / `a[i++] = i++` / `n = ++n` are flagged (the
    same object is modified twice between sequence points → undefined order).
  * Two DIFFERENT objects (`f(i++, j++)`) are well-defined → NOT flagged.
  * A lone `i++` statement and a `for(init; cond; i++)` header are NOT flagged.
  * `++` inside a comment or a string literal never false-matches.
  * `// allow-side-effects:` suppresses.
  * The live DAL ≥ B tree is clean (regression guard, not vacuous).

@req SR-EXPR-ORDER-GATE-001
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_expression_side_effects.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_expr_order", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_expr_order", mod)
    spec.loader.exec_module(mod)
    return mod


_tool = _load_tool()


def _scan(tmp_path: Path, src: str) -> list[dict]:
    p = tmp_path / "expr.cpp"
    p.write_text(src, encoding="utf-8")
    return _tool.scan_file(p)


# ── statement-level UB detection ─────────────────────────────────────

def test_double_postinc_same_var_is_ub():
    assert _tool._statement_is_ub("f(i++, i++)")


def test_add_of_two_incs_is_ub():
    assert _tool._statement_is_ub("x = i++ + i++")


def test_index_and_value_inc_is_ub():
    assert _tool._statement_is_ub("a[i++] = i++")


def test_assign_and_preinc_same_var_is_ub():
    assert _tool._statement_is_ub("n = ++n")


def test_two_different_vars_not_ub():
    assert not _tool._statement_is_ub("f(i++, j++)")


def test_single_increment_not_ub():
    assert not _tool._statement_is_ub("i++")
    assert not _tool._statement_is_ub("a[i] = b[j++]")


# ── file-level (comments / strings / for-header / waiver) ────────────

def test_for_header_not_flagged(tmp_path):
    assert _scan(tmp_path, "for (int i = 0; i < n; i++) { sum += i; }\n") == []


def test_increment_in_comment_not_flagged(tmp_path):
    assert _scan(tmp_path, "// f(i++, i++) is UB — do not do this\nint x = 0;\n") == []


def test_increment_in_string_not_flagged(tmp_path):
    assert _scan(tmp_path, 'const char* s = "i++ and i++ in a docstring";\n') == []


def test_real_ub_in_file_flagged(tmp_path):
    hits = _scan(tmp_path, "void g(int i) {\n  use(i++, i++);\n}\n")
    assert len(hits) == 1
    assert hits[0]["lineno"] == 2


def test_waiver_suppresses(tmp_path):
    src = "void g(int i) {\n  use(i++, i++);  // allow-side-effects: legacy, tracked\n}\n"
    assert _scan(tmp_path, src) == []


def test_multiline_statement_flagged(tmp_path):
    src = "void g(int i) {\n  use(i++,\n      i++);\n}\n"
    hits = _scan(tmp_path, src)
    assert len(hits) == 1


# ── live tree ────────────────────────────────────────────────────────

def test_live_tree_clean():
    hits = _tool.scan_tree(_REPO_ROOT)
    assert hits == [], (
        "Rule #40 expression-order regression — unsequenced double-modification:\n"
        + "\n".join(f"  {h['path']}:{h['lineno']} {h['stmt']}" for h in hits)
    )
