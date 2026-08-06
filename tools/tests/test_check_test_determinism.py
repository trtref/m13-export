"""Unit tests for `tools/check_test_determinism.py` (Rule #59 backfill + Rule #20).

The gate ensures TESTS are deterministic: no std::random_device / unseeded
random.* / wall-clock assertions in test dirs (core_cpp/tests, py_glue/tests,
...). Waiver: `allow-nondeterministic-test:` on the line.

Rule #59 case classes:
  1. _is_excluded — _deps/build/node_modules parts → True
  2. _is_generated — *_generated.* → True
  3. _file_has_seed — random.seed(42) present → True; absent → False
  4. scan_cpp_test negative — std::random_device → hit
  5. scan_cpp_test positive — std::mt19937_64 rng(42) → no hit
  6. scan_cpp_test wall-clock assertion → hit
  7. scan_cpp_test waiver line → no hit
  8. scan_py_test negative — random.random() unseeded → hit
  9. scan_py_test seeded → no hit; seed(None) → always hit
 10. scan_tree builds TEST_DIRS + CLI live smoke (default exit 0)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_test_determinism as gate  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_test_determinism.py"


def _cpp(tmp_path, src: str):
    f = tmp_path / "t.cpp"
    f.write_text(src, encoding="utf-8")
    return gate.scan_cpp_test(f)


def _py(tmp_path, src: str):
    f = tmp_path / "t.py"
    f.write_text(src, encoding="utf-8")
    return gate.scan_py_test(f)


# 1 ─────────────────────────────────────────────────────────────────────────
def test_is_excluded():
    assert gate._is_excluded(Path("a/_deps/b.cpp"))
    assert gate._is_excluded(Path("a/build/b.cpp"))
    assert not gate._is_excluded(Path("core_cpp/tests/test_x.cpp"))


# 2 ─────────────────────────────────────────────────────────────────────────
def test_is_generated():
    assert gate._is_generated(Path("foo_generated.cpp"))
    assert not gate._is_generated(Path("foo.cpp"))


# 3 ─────────────────────────────────────────────────────────────────────────
def test_file_has_seed():
    assert gate._file_has_seed("random.seed(42)\nx = random.random()\n")
    assert not gate._file_has_seed("x = random.random()\n")
    assert not gate._file_has_seed("random.seed(None)\n")  # None is not \\d+


# 4 ─────────────────────────────────────────────────────────────────────────
def test_scan_cpp_random_device_flagged(tmp_path):
    hits = _cpp(tmp_path, "TEST(F, X) {\n  std::random_device rd;\n}\n")
    assert len(hits) == 1 and hits[0]["pattern"] == "cpp_rng"


# 5 ─────────────────────────────────────────────────────────────────────────
def test_scan_cpp_seeded_rng_clean(tmp_path):
    assert _cpp(tmp_path, "TEST(F, X) {\n  std::mt19937_64 rng(42);\n}\n") == []


# 6 ─────────────────────────────────────────────────────────────────────────
def test_scan_cpp_wall_clock_assertion_flagged(tmp_path):
    src = "TEST(F, X) {\n  EXPECT_LT(std::chrono::system_clock::now() - t0, x);\n}\n"
    hits = _cpp(tmp_path, src)
    assert any(h["pattern"] == "cpp_clock_assert" for h in hits)


# 7 ─────────────────────────────────────────────────────────────────────────
def test_scan_cpp_waiver_suppresses(tmp_path):
    src = "TEST(F, X) {\n  std::random_device rd; // allow-nondeterministic-test: hw entropy probe\n}\n"
    assert _cpp(tmp_path, src) == []


# 8 ─────────────────────────────────────────────────────────────────────────
def test_scan_py_unseeded_random_flagged(tmp_path):
    hits = _py(tmp_path, "def test_x():\n    return random.random()\n")
    assert len(hits) == 1 and hits[0]["pattern"] == "py_rng"


# 9 ─────────────────────────────────────────────────────────────────────────
def test_scan_py_seeded_clean_but_seed_none_flagged(tmp_path):
    assert _py(tmp_path, "random.seed(42)\n\ndef t():\n    return random.random()\n") == []
    # seed(None) is always flagged even if a numeric seed appears elsewhere
    hits = _py(tmp_path, "random.seed(42)\nrandom.seed(None)\n")
    assert any("seed(None)" in h["line"] or "None" in h["issue"] for h in hits)


# 10 ────────────────────────────────────────────────────────────────────────
def test_scan_tree_and_live_cli(tmp_path):
    td = tmp_path / "core_cpp" / "tests"
    td.mkdir(parents=True)
    (td / "test_bad.cpp").write_text("TEST(F,X){ std::random_device rd; }\n")
    assert len(gate.scan_tree(tmp_path)) == 1

    # Live repo default mode is clean (blocking) → exit 0.
    r = subprocess.run(
        [sys.executable, str(GATE_PATH)], capture_output=True, text=True
    )
    assert r.returncode == 0
