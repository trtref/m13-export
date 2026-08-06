#!/usr/bin/env python3
"""Rule #59 contract tests for tools/check_no_recursion_in_flight.py."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_no_recursion_in_flight.py"


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_no_recursion_in_flight", _TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_no_recursion_in_flight"] = mod
    spec.loader.exec_module(mod)
    return mod


M = _load()


# 1 — negative: genuine direct self-recursion flagged
def test_direct_self_recursion_flagged():
    text = "int fac(int n) {\n  if (n <= 1) return 1;\n  return n * fac(n - 1);\n}\n"
    vs = M.scan_text(text, "x.cpp")
    assert any(v.function == "fac" for v in vs)


# 2 — positive: member call on another object is NOT recursion
def test_member_call_not_flagged():
    # Imm::predict calling m.filter->predict(imu) — different object.
    text = (
        "void Imm::predict(const X& imu) {\n"
        "  for (auto& m : models_) { m.filter->predict(imu); }\n"
        "}\n"
    )
    assert M.scan_text(text, "imm.cpp") == []


# 3 — positive: qualified other-class call is NOT recursion
def test_qualified_call_not_flagged():
    text = "void D::run() {\n  Base::run();\n}\n"
    assert M.scan_text(text, "d.cpp") == []


# 4 — regression: C++14 digit separator must not over-extend the body so a
#     later cross-method call is mis-attributed (the soft_reset_ bug).
def test_digit_separator_no_false_attribution():
    text = (
        "HalStatus Drv::soft_reset_() {\n"
        "  delay(2'000);\n"
        "  return OK;\n"
        "}\n"
        "HalStatus Drv::init() {\n"
        "  auto st = soft_reset_();   // legit cross-method call\n"
        "  return st;\n"
        "}\n"
    )
    vs = M.scan_text(text, "drv.cpp")
    # soft_reset_ must NOT be flagged: its body is [open..return OK], and the
    # init() call to soft_reset_() is a different function (not recursion).
    assert all(v.function != "Drv::soft_reset_" for v in vs)
    assert vs == []


# 5 — string-literal mask: a name inside a log string is not a call
def test_name_in_string_not_flagged():
    text = (
        "bool S::add_task(Task t) {\n"
        '  std::fprintf(stderr, "add_task(\'%s\') rejected");\n'
        "  return false;\n"
        "}\n"
    )
    assert M.scan_text(text, "s.cpp") == []


# 6 — design_only files are skipped
def test_design_only_skipped():
    text = (
        "// CATEGORY: design_only\n"
        "int solve(int n) { return solve(n - 1); }\n"
    )
    assert M.scan_text(text, "solver.cpp") == []


# 7 — ctor/dtor self-name is construction, not recursion
def test_ctor_not_flagged():
    text = "Foo::Foo() {\n  Foo();\n}\n"
    assert M.scan_text(text, "foo.cpp") == []


# 8 — live gate runs clean (overload-delegation residue is allow-listed)
def test_live_gate_runs_clean():
    r = subprocess.run(
        [sys.executable, str(_TOOL_PATH)],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no direct recursion" in r.stdout
