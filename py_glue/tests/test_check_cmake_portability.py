"""Unit tests for ``tools/check_cmake_portability.py`` — Rule #21 CI gate.

Contract:
  * Each build root must set CMAKE_CXX_EXTENSIONS OFF + -Wall/-Wextra/-Wpedantic.
  * A build root missing any of them fails.
  * `-fpermissive` in any CMake file fails (commented `#` lines are ignored).
  * The live tree config is clean.

@req SR-PORTABILITY-GATE-002
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_cmake_portability.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_cmake_portability", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_cmake_portability", mod)
    spec.loader.exec_module(mod)
    return mod


_tool = _load_tool()

_GOOD_CML = (
    "set(CMAKE_CXX_STANDARD 20)\n"
    "set(CMAKE_CXX_EXTENSIONS OFF)\n"
    "add_compile_options(-Wall -Wextra -Wpedantic)\n"
)


def _make_roots(tmp_path: Path, core_text: str, emb_text: str) -> Path:
    (tmp_path / "core_cpp").mkdir()
    (tmp_path / "embedded").mkdir()
    (tmp_path / "core_cpp" / "CMakeLists.txt").write_text(core_text, encoding="utf-8")
    (tmp_path / "embedded" / "CMakeLists.txt").write_text(emb_text, encoding="utf-8")
    return tmp_path


def test_good_config_passes(tmp_path):
    root = _make_roots(tmp_path, _GOOD_CML, _GOOD_CML)
    assert _tool.check_required_settings(root) == []
    assert _tool.scan_fpermissive(root) == []


def test_missing_extensions_off_fails(tmp_path):
    bad = "add_compile_options(-Wall -Wextra -Wpedantic)\n"
    root = _make_roots(tmp_path, bad, _GOOD_CML)
    failures = _tool.check_required_settings(root)
    assert any("CMAKE_CXX_EXTENSIONS" in f for f in failures)


def test_missing_wpedantic_fails(tmp_path):
    bad = "set(CMAKE_CXX_EXTENSIONS OFF)\nadd_compile_options(-Wall -Wextra)\n"
    root = _make_roots(tmp_path, _GOOD_CML, bad)
    failures = _tool.check_required_settings(root)
    assert any("-Wpedantic" in f for f in failures)


def test_fpermissive_detected(tmp_path):
    root = _make_roots(tmp_path, _GOOD_CML, _GOOD_CML)
    (root / "embedded" / "extra.cmake").write_text(
        "add_compile_options(-fpermissive)\n", encoding="utf-8")
    hits = _tool.scan_fpermissive(root)
    assert len(hits) == 1
    assert hits[0][0].endswith("extra.cmake")


def test_commented_fpermissive_ignored(tmp_path):
    root = _make_roots(tmp_path, _GOOD_CML, _GOOD_CML)
    (root / "core_cpp" / "note.cmake").write_text(
        "# do not add -fpermissive\n", encoding="utf-8")
    assert _tool.scan_fpermissive(root) == []


def test_extensions_off_is_case_insensitive(tmp_path):
    core = "set(cmake_cxx_extensions OFF)\nadd_compile_options(-Wall -Wextra -Wpedantic)\n"
    root = _make_roots(tmp_path, core, _GOOD_CML)
    assert _tool.check_required_settings(root) == []


# ── live-tree smoke ──────────────────────────────────────────────────

def test_live_tree_cmake_config_clean():
    failures = _tool.check_required_settings(_REPO_ROOT)
    fperm = _tool.scan_fpermissive(_REPO_ROOT)
    assert failures == [], failures
    assert fperm == [], fperm
