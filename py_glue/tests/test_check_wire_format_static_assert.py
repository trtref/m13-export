"""Unit tests for ``tools/check_wire_format_static_assert.py`` — Rule #21 gate.

Contract:
  * A struct inside a `#pragma pack(push)` block is detected as packed.
  * A `__attribute__((packed))` struct is detected as packed.
  * A non-packed struct is NOT flagged (decode/host structs are exempt).
  * A packed struct without static_assert(sizeof) is flagged.
  * A packed struct WITH static_assert(sizeof) passes.
  * `// allow-wire-format:` suppresses.
  * The live tree detects real packed structs (not vacuously passing) and
    every one of them is size-locked (0 violations).

@req SR-PORTABILITY-GATE-003
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_wire_format_static_assert.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_wire_fmt", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_wire_fmt", mod)
    spec.loader.exec_module(mod)
    return mod


_tool = _load_tool()


def _scan(tmp_path: Path, src: str, name: str = "wire.hpp") -> list[dict]:
    p = tmp_path / name
    p.write_text(src, encoding="utf-8")
    return _tool.scan_file(p)


# ── detection ────────────────────────────────────────────────────────

def test_detects_pragma_packed_struct():
    src = "#pragma pack(push, 1)\nstruct Frame { uint16_t a; };\n#pragma pack(pop)\n"
    packed = _tool.find_packed_structs(src)
    assert ("Frame", 2) in packed


def test_detects_attribute_packed_struct():
    src = "struct __attribute__((packed)) Wire { uint32_t a; };\n"
    names = [n for n, _ in _tool.find_packed_structs(src)]
    assert "Wire" in names


def test_ignores_non_packed_struct():
    src = "struct Decoded { uint32_t a; double b; };\n"
    assert _tool.find_packed_structs(src) == []


def test_pop_closes_the_packed_block():
    src = (
        "#pragma pack(push, 1)\nstruct A { uint8_t x; };\n#pragma pack(pop)\n"
        "struct B { uint8_t y; };\n"   # outside the block — not packed
    )
    names = [n for n, _ in _tool.find_packed_structs(src)]
    assert names == ["A"]


# ── size-assert presence ─────────────────────────────────────────────

def test_packed_struct_without_assert_flagged(tmp_path):
    src = "#pragma pack(push, 1)\nstruct Frame { uint16_t a; };\n#pragma pack(pop)\n"
    hits = _scan(tmp_path, src)
    assert len(hits) == 1
    assert hits[0]["struct"] == "Frame"


def test_packed_struct_with_assert_passes(tmp_path):
    src = (
        "#pragma pack(push, 1)\nstruct Frame { uint16_t a; uint16_t b; };\n"
        "#pragma pack(pop)\nstatic_assert(sizeof(Frame) == 4, \"layout\");\n"
    )
    assert _scan(tmp_path, src) == []


def test_attribute_packed_with_assert_passes(tmp_path):
    src = (
        "struct __attribute__((packed)) W { uint32_t a; };\n"
        "static_assert(sizeof(W) == 4, \"layout\");\n"
    )
    assert _scan(tmp_path, src) == []


def test_waiver_suppresses(tmp_path):
    src = (
        "#pragma pack(push, 1)\n"
        "struct Frame { uint16_t a; };  // allow-wire-format: vendor blob, size checked elsewhere\n"
        "#pragma pack(pop)\n"
    )
    # the waiver on the struct line exempts that struct
    assert _scan(tmp_path, src) == []


# ── live tree ────────────────────────────────────────────────────────

def test_live_tree_detects_real_packed_structs_all_locked():
    # Proves the gate is not vacuously passing: the known packed wire structs
    # must be detected, and every packed struct on the tree is size-locked.
    bmp = _REPO_ROOT / "embedded/drivers/baro/bmp388/registers.hpp"
    if bmp.is_file():
        names = [n for n, _ in _tool.find_packed_structs(bmp.read_text())]
        assert "CalibrationRaw" in names, "gate failed to detect a known packed struct"

    hits = _tool.scan_tree(_REPO_ROOT)
    assert hits == [], (
        "Rule #21 wire-format regression — packed struct(s) without "
        "static_assert(sizeof):\n"
        + "\n".join(f"  {h['path']}:{h['lineno']} {h['struct']}" for h in hits)
    )
