"""Unit tests for `tools/check_magic_numbers.py` (Rule #59 backfill + Rule #25).

The gate flags numeric literals used directly in comparisons (ast.Compare) in
py_glue/m13_py/server/ — magic numbers that should be named constants — unless
the value is in the allow-list {0,1,-1,2,0.5,...} or the line is `# noqa: magic`
or the enclosing function is __init__/__post_init__.

Rule #59 case classes:
  1. _is_numeric — int/float true, bool/str false
  2. _enclosing_function — resolves the nearest FunctionDef name
  3. scan_file negative — `if x > 16.27` → magic hit
  4. scan_file positive — `if x > THRESHOLD` → no hit
  5. scan_file allow-listed values (0/1/-1/2/0.5) → not flagged
  6. scan_file skips __init__ / __post_init__
  7. scan_file honors `# noqa: magic`
  8. scan_file: boolean comparison (== True) not numeric → not flagged
  9. scan_directory excludes tests/ dir + conftest.py
 10. CLI --strict exit 1 on temp tree; default mode on live repo exit 0 [smoke]
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_magic_numbers as gate  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_magic_numbers.py"


def _scan(tmp_path, src: str, name: str = "m.py"):
    f = tmp_path / name
    f.write_text(src, encoding="utf-8")
    return gate.scan_file(f, src.splitlines())


# 1 ─────────────────────────────────────────────────────────────────────────
def test_is_numeric_excludes_bool_and_str():
    assert gate._is_numeric(3.14)
    assert gate._is_numeric(42)
    assert not gate._is_numeric(True)
    assert not gate._is_numeric("16.27")


# 2 ─────────────────────────────────────────────────────────────────────────
def test_enclosing_function_resolves_name():
    src = "def outer():\n    if x > 9.9:\n        pass\n"
    tree = ast.parse(src)
    parents = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            parents[id(c)] = n
    cmp_node = next(n for n in ast.walk(tree) if isinstance(n, ast.Compare))
    assert gate._enclosing_function(cmp_node, parents) == "outer"


# 3 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_flags_magic_comparison(tmp_path):
    hits = _scan(tmp_path, "def f(x):\n    return x > 16.27\n")
    assert len(hits) == 1
    assert hits[0][2] == 16.27


# 4 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_named_constant_clean(tmp_path):
    src = "THRESHOLD = 16.27\n\n\ndef f(x):\n    return x > THRESHOLD\n"
    assert _scan(tmp_path, src) == []


# 5 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_allowed_values_not_flagged(tmp_path):
    src = "def f(x):\n    return x > 0 or x < 1 or x == 2 or x >= 0.5 or x <= -1\n"
    assert _scan(tmp_path, src) == []


# 6 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_skips_init_functions(tmp_path):
    src = "class C:\n    def __init__(self, x):\n        if x > 99.9:\n            pass\n"
    assert _scan(tmp_path, src) == []


# 7 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_honors_noqa(tmp_path):
    assert _scan(tmp_path, "def f(x):\n    return x > 16.27  # noqa: magic\n") == []


# 8 ─────────────────────────────────────────────────────────────────────────
def test_scan_file_boolean_comparison_not_flagged(tmp_path):
    assert _scan(tmp_path, "def f(x):\n    return x == True\n") == []


# 9 ─────────────────────────────────────────────────────────────────────────
def test_scan_directory_excludes_tests_and_conftest(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "t.py").write_text("def f(x):\n    return x > 16.27\n")
    (tmp_path / "conftest.py").write_text("def f(x):\n    return x > 16.27\n")
    (tmp_path / "real.py").write_text("def f(x):\n    return x > 16.27\n")
    hits = gate.scan_directory(tmp_path)
    paths = {h[0].name for h in hits}
    assert paths == {"real.py"}  # tests/ + conftest.py excluded


# 10 ────────────────────────────────────────────────────────────────────────
def test_cli_strict_exit_1_and_live_default_exit_0(tmp_path):
    server = tmp_path / "py_glue" / "m13_py" / "server"
    server.mkdir(parents=True)
    (server / "x.py").write_text("def f(x):\n    return x > 16.27\n")
    r_strict = subprocess.run(
        [sys.executable, str(GATE_PATH), "--strict", "--repo-root", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert r_strict.returncode == 1

    # Live repo, default (advisory) mode → exit 0 despite legacy hits.
    r_live = subprocess.run(
        [sys.executable, str(GATE_PATH)], capture_output=True, text=True
    )
    assert r_live.returncode == 0
