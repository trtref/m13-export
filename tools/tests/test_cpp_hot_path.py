#!/usr/bin/env python3
"""Rule #59 contract tests for tools/_cpp_hot_path.py.

Locks the shared C++ scanner used by the Rule #26 hot-path gate family:
brace/string/comment-aware body location, the C++14 digit-separator fix
(the ina226 soft_reset_ over-run bug, J-FIX-AUDIT-2026-06-29), and the
file-wide function-definition enumerator.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MOD_PATH = _REPO_ROOT / "tools" / "_cpp_hot_path.py"


def _load():
    spec = importlib.util.spec_from_file_location("_cpp_hot_path", _MOD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_cpp_hot_path"] = mod
    spec.loader.exec_module(mod)
    return mod


M = _load()


# 1 — basic body location
def test_find_function_body_simple():
    text = "int Foo::bar() {\n  return 0;\n}\n"
    span = M.find_function_body(text, "Foo::bar")
    assert span is not None
    s, e = span
    assert text[s - 1] == "{" and text[e] == "}"
    assert text[s:e].strip() == "return 0;"


# 2 — nested braces handled
def test_find_function_body_nested():
    text = "void X::go() {\n  if (a) { b(); }\n  while (c) { d(); }\n}\n"
    span = M.find_function_body(text, "X::go")
    assert span is not None
    s, e = span
    assert "while (c)" in text[s:e]
    assert text[e] == "}"


# 3 — THE digit-separator fix: a `2'000` literal must NOT swallow braces
def test_digit_separator_does_not_break_brace_matching():
    text = (
        "HalStatus Drv::reset() {\n"
        "  if (delay != nullptr) {\n"
        "    delay(2'000);   // 2 ms — C++14 digit separator\n"
        "  }\n"
        "  return OK;\n"
        "}\n"
        "HalStatus Drv::init() {\n"
        "  return reset();\n"
        "}\n"
    )
    span = M.find_function_body(text, "Drv::reset")
    assert span is not None
    s, e = span
    body = text[s:e]
    # The body must END at reset's own closing brace, NOT run into init().
    assert "return OK;" in body
    assert "Drv::init" not in body
    assert "return reset();" not in body


# 4 — char literal still treated as a string (not a digit separator)
def test_char_literal_braces_inside_are_ignored():
    # A '{' char literal inside the body must not change brace depth.
    text = "void Y::f() {\n  char c = '{';\n  g();\n}\nvoid Y::h() {}\n"
    span = M.find_function_body(text, "Y::f")
    assert span is not None
    s, e = span
    assert "g();" in text[s:e]
    assert "Y::h" not in text[s:e]


# 5 — iter_function_bodies enumerates defs, skips control-flow keywords
def test_iter_function_bodies_enumerates_and_skips_keywords():
    text = (
        "int Foo::bar(int x) {\n"
        "  if (x) { return 1; }\n"
        "  return 0;\n"
        "}\n"
        "void qux() {\n"
        "  for (int i = 0; i < 3; ++i) {}\n"
        "}\n"
    )
    found = {(cls, name) for name, cls, *_ in M.iter_function_bodies(text)}
    assert ("Foo", "bar") in found
    assert (None, "qux") in found
    # control-flow keywords must NOT be reported as functions
    names = {name for name, *_ in M.iter_function_bodies(text)}
    assert "if" not in names and "for" not in names


# 6 — missing function returns None (no crash)
def test_find_function_body_missing_returns_none():
    assert M.find_function_body("int a;\n", "No::such") is None


# 7 — canonical hot-path set is non-empty + well-formed
def test_hot_path_set_present():
    assert len(M.HOT_PATH_FUNCTIONS) >= 1
    for e in M.HOT_PATH_FUNCTIONS:
        assert "::" in e.qualified_name
        assert e.file.endswith(".cpp")
