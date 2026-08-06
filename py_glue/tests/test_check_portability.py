"""Unit tests for ``tools/check_portability.py`` — the Rule #21 CI gate.

Locks the gate's contract:

  * Non-portable ``__builtin_<x>`` (bswap/clz/ctz/popcount/expect/
    prefetch/unreachable) is flagged.
  * ``__builtin_trap`` is NOT flagged (sanctioned freestanding fail-stop,
    Rule #12 + JIHAD_THROW_OR_TRAP).
  * ``__attribute__((packed))`` + ``#pragma pack(push|n)`` are flagged;
    ``#pragma pack(pop)`` is benign and NOT flagged.
  * ``__forceinline`` / ``__declspec`` are flagged.
  * ``-fpermissive`` in CMake is flagged.
  * ``//`` lines, ``/* ... */`` blocks, and `` `...` `` backtick spans
    never trigger.
  * ``// allow-portability: <reason>`` suppresses the line.
  * raw-int findings are advisory (never blocking on the live tree).
  * The live source tree is clean (0 blocking findings).

Synthetic-source tests via the scan functions — no binding build.

@req SR-PORTABILITY-GATE-001
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_portability.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_portability", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_portability", mod)
    spec.loader.exec_module(mod)
    return mod


_tool = _load_tool()


def _scan_cpp(tmp_path: Path, src: str, name: str = "fixture.cpp") -> list[dict]:
    p = tmp_path / name
    p.write_text(src, encoding="utf-8")
    return _tool.scan_cpp_file(p)


def _patterns(hits) -> list[str]:
    return [h["pattern"] for h in hits]


# ── builtins ─────────────────────────────────────────────────────────

def test_builtin_bswap_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "uint32_t f(uint32_t x){return __builtin_bswap32(x);}\n")
    assert "builtin" in _patterns(hits)


def test_builtin_unreachable_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "void f(){__builtin_unreachable();}\n")
    assert "builtin" in _patterns(hits)


def test_builtin_expect_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "if (__builtin_expect(x, 0)) g();\n")
    assert "builtin" in _patterns(hits)


def test_builtin_trap_NOT_flagged(tmp_path):
    # __builtin_trap is the sanctioned freestanding fail-stop (Rule #12).
    hits = _scan_cpp(tmp_path, "void die(){__builtin_trap();}\n")
    assert hits == []


# ── packed / pragma pack ─────────────────────────────────────────────

def test_attribute_packed_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "struct __attribute__((packed)) W { int a; };\n")
    assert "packed" in _patterns(hits)


def test_pragma_pack_push_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "#pragma pack(push, 1)\nstruct W { char a; };\n")
    assert "pragma_pack" in _patterns(hits)


def test_pragma_pack_numeric_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "#pragma pack(1)\n")
    assert "pragma_pack" in _patterns(hits)


def test_pragma_pack_pop_NOT_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "#pragma pack(pop)\n")
    assert hits == []


# ── MSVC extensions ──────────────────────────────────────────────────

def test_forceinline_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "__forceinline int f(){return 1;}\n")
    assert "msvc_ext" in _patterns(hits)


def test_declspec_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "__declspec(dllexport) void f();\n")
    assert "msvc_ext" in _patterns(hits)


# ── comment / backtick immunity ──────────────────────────────────────

def test_line_comment_not_flagged(tmp_path):
    hits = _scan_cpp(tmp_path, "// we replaced __builtin_clzll with a portable shift\n")
    assert hits == []


def test_block_comment_not_flagged(tmp_path):
    src = "/* note: __builtin_bswap32 and #pragma pack(1) are banned */\nint x = 0;\n"
    assert _scan_cpp(tmp_path, src) == []


def test_multiline_block_comment_not_flagged(tmp_path):
    src = "/*\n  __attribute__((packed))\n  __forceinline\n*/\nint x = 0;\n"
    assert _scan_cpp(tmp_path, src) == []


def test_backtick_span_not_flagged(tmp_path):
    src = "// doc: use `__builtin_bswap32` only via std::byteswap\n"
    assert _scan_cpp(tmp_path, src) == []


# ── waiver ───────────────────────────────────────────────────────────

def test_inline_waiver_suppresses(tmp_path):
    src = "void f(){__builtin_unreachable();}  // allow-portability: exhaustiveness, std::unreachable is C++23\n"
    assert _scan_cpp(tmp_path, src) == []


# ── cmake -fpermissive ───────────────────────────────────────────────

def test_fpermissive_flagged(tmp_path):
    p = tmp_path / "CMakeLists.txt"
    p.write_text("add_compile_options(-fpermissive)\n", encoding="utf-8")
    hits = _tool.scan_cmake_file(p)
    assert "fpermissive" in _patterns(hits)


def test_cmake_comment_fpermissive_not_flagged(tmp_path):
    p = tmp_path / "CMakeLists.txt"
    p.write_text("# never add -fpermissive here\n", encoding="utf-8")
    assert _tool.scan_cmake_file(p) == []


# ── raw-int advisory ─────────────────────────────────────────────────

def test_raw_int_detected_by_advisory_scan(tmp_path):
    p = tmp_path / "fixture.cpp"
    p.write_text("int sensor_value = 0;\n", encoding="utf-8")
    hits = _tool.scan_raw_int(p)
    assert "raw_int" in _patterns(hits)


def test_fixed_width_int_not_advisory(tmp_path):
    p = tmp_path / "fixture.cpp"
    p.write_text("std::int32_t sensor_value = 0;\n", encoding="utf-8")
    assert _tool.scan_raw_int(p) == []


# ── live-tree smoke (the contract that matters for CI) ────────────────

def test_live_tree_has_zero_blocking_violations():
    hits = _tool.scan_tree(_REPO_ROOT, raw_int=False)
    blocking = [h for h in hits if h["pattern"] != "raw_int"]
    assert blocking == [], (
        "Rule #21 portability regression — new non-portable construct(s):\n"
        + "\n".join(f"  {h['path']}:{h['lineno']} [{h['pattern']}]" for h in blocking)
    )
