"""Unit tests for `tools/check_determinism.py` (Rule #59 backfill + Rule #20).

The gate scans C++ hot-path dirs + CMake for non-determinism: hidden RNG seeds
(std::random_device/rand), wall-clock-in-control-flow (system_clock /
.time_since_epoch()), mutable statics, and fast-math flags. Waiver:
`allow-nondeterminism:` on the line.

Rule #59 case classes:
  1. _is_test_or_bench — /tests/ or test_ prefix → True
  2. _is_static_pure_function — `static double foo(...)` True; `static int c=0` False
  3. _is_static_assert_or_cast — static_assert/static_cast → True
  4. scan_cpp_file RNG — std::random_device → hit
  5. scan_cpp_file clock — .time_since_epoch() (clock-as-seed) → hit
  6. scan_cpp_file mutable static → hit; static const / pure-fn → no hit
  7. scan_cpp_file waiver → no hit; excluded line pattern (std::atomic) → no hit
  8. scan_cmake_file fast-math — -ffast-math / -Ofast → hit
  9. scan_cmake_file full 4-flag determinism set → no hit
 10. scan_tree builds hot dir + CLI --report live smoke (exit 0 despite legacy hits)
 11. scan_cmake_file FP-presence (Pattern 5, J-FIX-AUDIT-2026-06-29) —
     2-of-4 flag set → fp_presence hit naming the missing flags; 4-of-4 → clean;
     commented-out anchor → clean (comment stripped); multi-line target body → checked
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_determinism as gate  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_determinism.py"


def _cpp(tmp_path, src: str):
    f = tmp_path / "x.cpp"
    f.write_text(src, encoding="utf-8")
    return gate.scan_cpp_file(f)


def _cmake(tmp_path, src: str):
    f = tmp_path / "CMakeLists.txt"
    f.write_text(src, encoding="utf-8")
    return gate.scan_cmake_file(f)


def _patterns(hits):
    return {h["pattern"] for h in hits}


# 1 ─────────────────────────────────────────────────────────────────────────
def test_is_test_or_bench():
    assert gate._is_test_or_bench(Path("core_cpp/tests/test_x.cpp"))
    assert gate._is_test_or_bench(Path("a/bench/b.cpp"))
    assert not gate._is_test_or_bench(Path("core_cpp/src/nav/ekf15.cpp"))


# 2 ─────────────────────────────────────────────────────────────────────────
def test_is_static_pure_function():
    assert gate._is_static_pure_function("static double clamp(double x) {")
    assert not gate._is_static_pure_function("static int counter = 0;")


# 3 ─────────────────────────────────────────────────────────────────────────
def test_is_static_assert_or_cast():
    assert gate._is_static_assert_or_cast("static_assert(sizeof(T) == 4);")
    assert gate._is_static_assert_or_cast("auto y = static_cast<int>(x);")
    assert not gate._is_static_assert_or_cast("static int counter = 0;")


# 4 ─────────────────────────────────────────────────────────────────────────
def test_scan_cpp_rng_flagged(tmp_path):
    hits = _cpp(tmp_path, "void f() {\n  std::random_device rd;\n}\n")
    assert "rng" in _patterns(hits)


# 5 ─────────────────────────────────────────────────────────────────────────
def test_scan_cpp_clock_as_seed_flagged(tmp_path):
    # .time_since_epoch() as a value is the J-R7.49 clock-as-seed anti-pattern.
    hits = _cpp(tmp_path, "void f() {\n  auto s = clk.now().time_since_epoch();\n}\n")
    assert "clock" in _patterns(hits)
    hits2 = _cpp(tmp_path, "void f() {\n  auto t = std::chrono::system_clock::now();\n}\n")
    assert "clock" in _patterns(hits2)


# 6 ─────────────────────────────────────────────────────────────────────────
def test_scan_cpp_mutable_static(tmp_path):
    assert "static_mutable" in _patterns(_cpp(tmp_path, "void f() {\n  static int counter = 0;\n}\n"))
    # const / constexpr / pure function are NOT mutable state
    assert _cpp(tmp_path, "static const int kMax = 5;\n") == []
    assert _cpp(tmp_path, "static double clamp(double x) { return x; }\n") == []


# 7 ─────────────────────────────────────────────────────────────────────────
def test_scan_cpp_waiver_and_excluded_line_pattern(tmp_path):
    # waiver suppresses
    assert _cpp(tmp_path, "  std::random_device rd; // allow-nondeterminism: entropy boot\n") == []
    # std::atomic static is a lock-free binding, excluded by line pattern
    assert "static_mutable" not in _patterns(
        _cpp(tmp_path, "static std::atomic<int> g_flag{0};\n")
    )


# 8 ─────────────────────────────────────────────────────────────────────────
def test_scan_cmake_fastmath_flagged(tmp_path):
    assert "fastmath" in _patterns(_cmake(tmp_path, 'add_compile_options(-ffast-math)\n'))
    assert "fastmath" in _patterns(_cmake(tmp_path, 'set(CMAKE_CXX_FLAGS "-Ofast")\n'))


# 9 ─────────────────────────────────────────────────────────────────────────
def test_scan_cmake_deterministic_flags_clean(tmp_path):
    # The full 4-flag AGENTS.md §2 determinism set must NOT be flagged.
    src = (
        'add_compile_options(-O2 -ffp-contract=off -fno-fast-math '
        '-fno-associative-math -frounding-math)\n'
    )
    assert _cmake(tmp_path, src) == []


# 10 ────────────────────────────────────────────────────────────────────────
def test_scan_tree_and_live_report_cli(tmp_path):
    nav = tmp_path / "core_cpp" / "src" / "nav"
    nav.mkdir(parents=True)
    (nav / "bad.cpp").write_text("void f() {\n  std::random_device rd;\n}\n")
    assert "rng" in _patterns(gate.scan_tree(tmp_path))

    # Live repo runs with --report in CI (tracked legacy static-mutable hits) →
    # exit 0. The FP-presence check (Pattern 5) must be CLEAN on the live tree:
    # all 5 build configs carry the full 4-flag set (J-FIX-AUDIT-2026-06-29).
    live_hits = gate.scan_tree(ROOT)
    assert "fp_presence" not in _patterns(live_hits), (
        "a build config ships an incomplete FP determinism set — "
        + "; ".join(
            f"{h['path']}:{h['lineno']}" for h in live_hits
            if h["pattern"] == "fp_presence"
        )
    )
    assert "fastmath" not in _patterns(live_hits)
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"], capture_output=True, text=True
    )
    assert r.returncode == 0


# 11 ────────────────────────────────────────────────────────────────────────
def test_scan_cmake_fp_presence_incomplete_set(tmp_path):
    # 2-of-4 flags → fp_presence hit naming the 2 missing flags.
    hits = _cmake(tmp_path, "add_compile_options(-ffp-contract=off -fno-fast-math)\n")
    assert "fp_presence" in _patterns(hits)
    msg = next(h["issue"] for h in hits if h["pattern"] == "fp_presence")
    assert "-fno-associative-math" in msg and "-frounding-math" in msg

    # 4-of-4 → clean.
    assert _cmake(
        tmp_path,
        "add_compile_options(-ffp-contract=off -fno-fast-math "
        "-fno-associative-math -frounding-math)\n",
    ) == []

    # Commented-out anchor must NOT trigger the check (comment stripped).
    assert "fp_presence" not in _patterns(
        _cmake(tmp_path, "target_compile_options(t PRIVATE\n  # -ffp-contract=off old\n  -O3\n)\n")
    )

    # Multi-line target_compile_options body checked as one invocation: a body
    # with the anchor but missing -frounding-math → hit.
    multiline = (
        "target_compile_options(jihad_core_wasm PRIVATE\n"
        "    -O3\n"
        "    -ffp-contract=off\n"
        "    -fno-fast-math\n"
        "    -fno-associative-math\n"
        ")\n"
    )
    hits_ml = _cmake(tmp_path, multiline)
    assert "fp_presence" in _patterns(hits_ml)
    msg_ml = next(h["issue"] for h in hits_ml if h["pattern"] == "fp_presence")
    assert "-frounding-math" in msg_ml

    # A waiver on the invocation suppresses the presence check.
    waived = (
        "add_compile_options(-ffp-contract=off -fno-fast-math)  "
        "# allow-nondeterminism: legacy host-only tool\n"
    )
    assert "fp_presence" not in _patterns(_cmake(tmp_path, waived))
