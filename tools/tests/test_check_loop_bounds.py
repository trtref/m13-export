#!/usr/bin/env python3
"""Rule #59 contract tests for tools/check_loop_bounds.py (Rule #26 / Holzmann-2)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_loop_bounds.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_loop_bounds", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_loop_bounds"] = mod
    spec.loader.exec_module(mod)
    return mod


M = _load()


# 1 — negative: while(true) flagged
def test_while_true_flagged():
    vs = M.scan_text("void f() {\n  while (true) { tick(); }\n}\n", "f.cpp")
    assert len(vs) == 1 and vs[0].line_no == 2


# 2 — negative: for(;;) flagged
def test_for_ever_flagged():
    vs = M.scan_text("void g() {\n  for (;;) { tick(); }\n}\n", "g.cpp")
    assert len(vs) == 1


# 3 — negative: while(1) flagged
def test_while_one_flagged():
    vs = M.scan_text("void h() {\n  while ( 1 ) { tick(); }\n}\n", "h.cpp")
    assert len(vs) == 1


# 4 — positive: counted + condition loops NOT flagged
def test_bounded_loops_not_flagged():
    src = (
        "void k() {\n"
        "  for (int i = 0; i < kMax; ++i) {}\n"
        "  while (running_) { step(); }\n"
        "}\n"
    )
    assert M.scan_text(src, "k.cpp") == []


# 5 — inline waiver suppresses
def test_inline_waiver_suppresses():
    src = "void task() {\n  for (;;) {  // allow-unbounded-loop: RTOS task main\n    tick();\n  }\n}\n"
    assert M.scan_text(src, "task.cpp") == []


# 6 — comment + string occurrences NOT flagged
def test_comment_and_string_not_flagged():
    src = (
        "void m() {\n"
        "  // while (true) in a comment\n"
        '  log("for (;;) inside a string");\n'
        "  int x = 0;\n"
        "}\n"
    )
    assert M.scan_text(src, "m.cpp") == []


# 7 — design_only files skipped
def test_design_only_skipped():
    src = "// CATEGORY: design_only\nvoid o() {\n  while (true) {}\n}\n"
    assert M.scan_text(src, "o.cpp") == []


# 8 — live gate runs clean (flight scope has no unbounded-by-construction loops)
def test_live_gate_runs_clean():
    r = subprocess.run(
        [sys.executable, str(_TOOL_PATH)],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "declared intentional" in r.stdout
