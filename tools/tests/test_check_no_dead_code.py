# SPDX-License-Identifier: Apache-2.0
"""Contract tests for ``tools/check_no_dead_code.py`` (Rule #44).

Pins the SHAPE of the JSF-AV §4.24 AV 186-187 dead/useless code gate.
No YAML allow-list — uses `[[maybe_unused]]` C++17 attribute or
`// allow-dead-code:` waiver comments.

@req J-R7.45.x (Rule #44 — No Unreachable / Useless Code)
@req Rule #11 (Session Closure — gates that already exist cannot regress)
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    mod_name = f"_test_{name}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod  # required by dataclass under Py3.10
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_no_dead_code")


def _write_cpp(repo: Path, rel: str, content: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_vacuous_pass_when_scope_empty(tmp_path: Path):
    hits = gate.scan(tmp_path)
    assert hits == []


def test_fail_on_if_false(tmp_path: Path):
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f() {\n    if (false) {\n        do_thing();\n    }\n}\n')
    hits = gate.scan(tmp_path)
    assert len(hits) == 1
    assert hits[0].kind == "if_false"


def test_fail_on_if_zero(tmp_path: Path):
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f() {\n    if (0) {\n        dead_code();\n    }\n}\n')
    hits = gate.scan(tmp_path)
    assert len(hits) == 1
    assert hits[0].kind == "if_false"


def test_fail_on_if_empty_semi(tmp_path: Path):
    """`if (x);` (semicolon typo after if)."""
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f() {\n    if (cond);\n    body();\n}\n')
    hits = gate.scan(tmp_path)
    assert any(h.kind == "if_empty_semi" for h in hits)


def test_fail_on_discarded_cast(tmp_path: Path):
    """static_cast<T>(x); standalone (cast result discarded)."""
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f() {\n  static_cast<int>(some_var);\n  use(other);\n}\n')
    hits = gate.scan(tmp_path)
    assert any(h.kind == "cast_discarded" for h in hits)


def test_fail_on_comparison_discarded(tmp_path: Path):
    """`x == y;` standalone (comparison-as-statement typo)."""
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f() {\n  state.x == new_x;\n}\n')
    hits = gate.scan(tmp_path)
    assert any(h.kind == "comparison_discarded" for h in hits)


def test_skip_multiline_assignment_continuation(tmp_path: Path):
    """Lines ending in `=` continue to next line — next line static_cast
    is NOT a discarded cast."""
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f() {\n'
               '  state.y =\n'
               '      static_cast<double>(value);\n'
               '}\n')
    hits = gate.scan(tmp_path)
    assert hits == []


def test_skip_assert_comparison(tmp_path: Path):
    """JIHAD_ASSERT/assert/EXPECT lines are intentional comparisons."""
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f() {\n  JIHAD_ASSERT(state.x == new_x);\n}\n')
    hits = gate.scan(tmp_path)
    assert hits == []


def test_inline_waiver_skips_line(tmp_path: Path):
    """// allow-dead-code: <reason> skips."""
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f() { if (false) { dead(); } }  // allow-dead-code: regression case\n')
    hits = gate.scan(tmp_path)
    assert hits == []


def test_skip_maybe_unused_attribute(tmp_path: Path):
    """[[maybe_unused]] attribute is the C++17 idiom."""
    _write_cpp(tmp_path, "core_cpp/src/nav/x.cpp",
               'void f([[maybe_unused]] int unused_param) { use(other); }\n')
    hits = gate.scan(tmp_path)
    assert hits == []


def test_smoke_live_repository_gate_passes():
    hits = gate.scan(_REPO_ROOT)
    assert hits == []
