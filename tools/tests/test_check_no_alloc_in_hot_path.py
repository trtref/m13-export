"""Unit tests for ``tools/check_no_alloc_in_hot_path.py`` — the Rule #26
(F22) hot-path allocation gate (J-R7.RCS-ALLOC-FIX founding instance).

Locked invariants:
  * ``_find_function_body`` returns the [start, end) range of a named
    function's body, handling strings, line comments, block comments,
    and nested braces correctly.
  * Each ``BannedPattern`` regex fires on the canonical anti-pattern
    and stays silent on legitimate uses.
  * The ``// allow-alloc:`` waiver silences a flagged line.
  * The live gate on project HEAD is green — adding a real allocation
    to the tick body must fail this test.

@req SR-RES-001
@req SR-RCS-WIRE-001
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_no_alloc_in_hot_path.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "check_no_alloc_in_hot_path", _TOOL_PATH,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_no_alloc_in_hot_path"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


# ───────────────────────────────────────────────────────────────────────
# 1. _find_function_body — brace/string/comment correctness
# ───────────────────────────────────────────────────────────────────────

def test_find_function_body_simple(tool):
    text = "int Foo::bar() {\n  return 0;\n}\n"
    span = tool._find_function_body(text, "Foo::bar")
    assert span is not None
    start, end = span
    assert text[start - 1] == "{"
    assert text[end] == "}"
    assert text[start:end].strip() == "return 0;"


def test_find_function_body_nested_braces(tool):
    text = (
        "int Foo::bar() {\n"
        "  if (x) { y(); }\n"
        "  while (z) {\n"
        "    a();\n"
        "  }\n"
        "}\n"
    )
    span = tool._find_function_body(text, "Foo::bar")
    assert span is not None
    body = text[span[0]:span[1]]
    assert "y();" in body
    assert "a();" in body


def test_find_function_body_braces_in_strings_dont_close(tool):
    # A `}` inside a string literal must NOT terminate the function.
    text = (
        'int Foo::bar() {\n'
        '  const char* s = "fake }} brace }";\n'
        '  return 1;\n'
        '}\n'
    )
    span = tool._find_function_body(text, "Foo::bar")
    assert span is not None
    body = text[span[0]:span[1]]
    assert "return 1;" in body


def test_find_function_body_braces_in_line_comment_dont_close(tool):
    text = (
        "int Foo::bar() {\n"
        "  // }} fake close in line comment\n"
        "  return 2;\n"
        "}\n"
    )
    span = tool._find_function_body(text, "Foo::bar")
    body = text[span[0]:span[1]]
    assert "return 2;" in body


def test_find_function_body_braces_in_block_comment_dont_close(tool):
    text = (
        "int Foo::bar() {\n"
        "  /* }} fake close in block comment\n"
        "     spanning multiple lines }} */\n"
        "  return 3;\n"
        "}\n"
    )
    span = tool._find_function_body(text, "Foo::bar")
    body = text[span[0]:span[1]]
    assert "return 3;" in body


def test_find_function_body_returns_none_when_absent(tool):
    text = "int Other::baz() {\n  return 0;\n}\n"
    assert tool._find_function_body(text, "Foo::bar") is None


def test_find_function_body_works_with_noexcept_suffix(tool):
    # The signature can carry qualifiers (noexcept, const, override, …)
    # between `)` and `{`. The regex must tolerate them.
    text = "int Foo::bar() noexcept override {\n  return 0;\n}\n"
    span = tool._find_function_body(text, "Foo::bar")
    assert span is not None


# ───────────────────────────────────────────────────────────────────────
# 2. Banned-pattern regex correctness
# ───────────────────────────────────────────────────────────────────────

def _pat(tool, name: str) -> re.Pattern[str]:
    for p in tool.BANNED_PATTERNS:
        if p.name == name:
            return p.regex
    raise KeyError(f"unknown banned pattern: {name}")


def test_vector_with_size_ctor_fires(tool):
    pat = _pat(tool, "vector-with-size-ctor")
    # Positive: the founding instance (the J-R7.RCS-ALLOC-FIX bug)
    assert pat.search("std::vector<bool> pulses(n, false);")
    assert pat.search("std::vector<int> data(static_cast<std::size_t>(n), 0);")
    assert pat.search("std::vector<double> buf(42, 0.0);")
    # Negative: default-constructed vectors (size 0, no alloc)
    assert not pat.search("std::vector<bool> pulses;")
    assert not pat.search("std::vector<int> data{};")
    # Negative: as a member type declaration (no value, no alloc)
    assert not pat.search("std::vector<bool> rcs_pulses_buf_;")


def test_container_grow_fires(tool):
    pat = _pat(tool, "container-grow")
    assert pat.search("buf.push_back(42);")
    assert pat.search("v.emplace_back(args);")
    assert pat.search("data.reserve(100);")
    assert pat.search("xs.resize(n, 0);")
    # Negative: legitimate access methods
    assert not pat.search("auto first = v.front();")
    assert not pat.search("if (v.empty()) return;")
    assert not pat.search("for (size_t i = 0; i < v.size(); ++i) {")


def test_make_unique_or_shared_fires(tool):
    pat = _pat(tool, "make-unique-or-shared")
    assert pat.search("auto p = std::make_unique<Foo>();")
    assert pat.search("auto q = std::make_shared<Bar>(arg);")
    # Negative
    assert not pat.search("std::unique_ptr<Foo> p_;")
    assert not pat.search("p->bar();")


def test_raw_new_fires(tool):
    pat = _pat(tool, "raw-new")
    assert pat.search("auto p = new MyClass();")
    assert pat.search("auto* q = new std::vector<int>();")
    assert pat.search("Foo* f = new ::Foo();")
    # Negative — these must NOT trip:
    #   * lowercase identifiers after `new` (locals, not type names)
    assert not pat.search("auto new_value = compute();")  # `new_value` identifier
    assert not pat.search("if (newline) return;")
    # `noexcept` contains "ex" not "new", false-trigger risk is on
    # `new` standing as a word — `noexcept` is fine because `new` is
    # a substring, not a word.


def test_string_concat_fires(tool):
    pat = _pat(tool, "string-concat")
    assert pat.search('auto msg = "tick: " + std::to_string(i);')
    assert pat.search('return s + "suffix";')
    # Negative: += in-place (allocation-free if capacity already big enough)
    assert not pat.search('buf += "data";')
    # Negative: addition of numeric types
    assert not pat.search("auto total = a + b;")


# ───────────────────────────────────────────────────────────────────────
# 3. _scan_entry — end-to-end on a temp file
# ───────────────────────────────────────────────────────────────────────

def test_scan_entry_clean_body_returns_empty(tool, tmp_path, monkeypatch):
    body = (
        "// CATEGORY: flight_optional\n"
        "void Foo::step() {\n"
        "    int x = 0;\n"
        "    do_thing(x);\n"
        "}\n"
    )
    p = tmp_path / "fake.cpp"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    entry = tool.HotPathEntry(
        file="fake.cpp", qualified_name="Foo::step", rationale="test",
    )
    assert tool._scan_entry(entry) == []


def test_scan_entry_flags_each_pattern(tool, tmp_path, monkeypatch):
    body = (
        "void Foo::step() {\n"
        "    std::vector<bool> bug1(10, false);\n"
        "    buf.push_back(42);\n"
        "    auto p = std::make_unique<Bar>();\n"
        "    auto* q = new Baz();\n"
        '    auto s = std::string("a") + "b";\n'
        "}\n"
    )
    p = tmp_path / "hot.cpp"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    entry = tool.HotPathEntry(
        file="hot.cpp", qualified_name="Foo::step", rationale="test",
    )
    vs = tool._scan_entry(entry)
    names = sorted(v.pattern_name for v in vs)
    assert "vector-with-size-ctor" in names
    assert "container-grow" in names
    assert "make-unique-or-shared" in names
    assert "raw-new" in names
    assert "string-concat" in names


def test_scan_entry_respects_waiver(tool, tmp_path, monkeypatch):
    body = (
        "void Foo::step() {\n"
        "    std::vector<bool> ok(10, false);  // allow-alloc: bench-only\n"
        "    std::vector<bool> bad(10, false);\n"
        "}\n"
    )
    p = tmp_path / "wv.cpp"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    entry = tool.HotPathEntry(
        file="wv.cpp", qualified_name="Foo::step", rationale="test",
    )
    vs = tool._scan_entry(entry)
    # Only the un-waived `bad` line should be flagged.
    assert len(vs) == 1
    assert "bad" in vs[0].line


def test_scan_entry_skips_comment_only_lines(tool, tmp_path, monkeypatch):
    body = (
        "void Foo::step() {\n"
        "    // std::vector<bool> fake(1, false);   // in a comment\n"
        "    /* push_back commentary */\n"
        "    do_work();\n"
        "}\n"
    )
    p = tmp_path / "cm.cpp"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    entry = tool.HotPathEntry(
        file="cm.cpp", qualified_name="Foo::step", rationale="test",
    )
    assert tool._scan_entry(entry) == []


def test_scan_entry_only_scans_named_function(tool, tmp_path, monkeypatch):
    # An allocation inside a different function (e.g. the ctor) must
    # NOT be flagged — the gate scope is the named hot-path function
    # only.
    body = (
        "Foo::Foo() {\n"
        "    // ctor — allocations here are fine\n"
        "    state_.push_back(0);\n"
        "}\n"
        "void Foo::step() {\n"
        "    use(state_);\n"
        "}\n"
    )
    p = tmp_path / "scope.cpp"
    p.write_text(body, encoding="utf-8")
    monkeypatch.setattr(tool, "REPO_ROOT", tmp_path)
    entry = tool.HotPathEntry(
        file="scope.cpp", qualified_name="Foo::step", rationale="test",
    )
    vs = tool._scan_entry(entry)
    assert vs == [], f"unexpected: {[v.line for v in vs]}"


# ───────────────────────────────────────────────────────────────────────
# 4. Live gate — project HEAD must be clean
# ───────────────────────────────────────────────────────────────────────

def test_live_gate_zero_violations(tool):
    """The actual project tree under HEAD is allocation-free in the
    declared hot-path functions. Adding a heap allocation back to
    `ClosedLoopRunner::step()` will fail this test.
    """
    violations = []
    for entry in tool.HOT_PATH_FUNCTIONS:
        violations.extend(tool._scan_entry(entry))
    assert violations == [], (
        "Rule #26 (F22) violations found in HEAD:\n"
        + "\n".join(
            f"  [{v.pattern_name}] {v.entry.file}:{v.line_no}: "
            f"{v.line.strip()}"
            for v in violations
        )
    )
