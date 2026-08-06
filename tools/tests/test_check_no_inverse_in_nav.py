"""Rule #59 — unit tests for `tools/check_no_inverse_in_nav.py` (Rule #12 / J-R7.6.1).

The gate bans `Eigen::*.inverse()` calls inside `core_cpp/src/nav/` (and,
optionally, `core_cpp/src/gnc/`). Every such call was the root cause of the
NaN-poisoning bug J-R7.6.1 closed: `S.inverse()` on a singular `S` produces
NaN silently, then `NaN > threshold == false` bypasses the chi² gate and
corrupts the filter state. The allowed alternative is `Eigen::LDLT<Matrix>`
with explicit `.info()` + `.isPositive()` rejection.

The 5 mandatory test cases per Rule #59:
 1. negative — `S.inverse()` is detected as a leak.
 2. positive — `S.ldlt().solve(...)` does not trigger the gate.
 3. waiver — `// allow-inverse: <reason>` and backtick-quoted mentions
 are skipped.
 4. edge case — comments, empty files, and non-cpp files are handled.
 5. smoke — the gate's CLI runs against the live `core_cpp/src/nav/` tree.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_inverse_in_nav.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_no_inverse_in_nav", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — `S.inverse()` is detected as a leak
# ---------------------------------------------------------------------------


def test_negative_inverse_call_detected(tmp_path: Path, gate) -> None:
 """The classic `S.inverse()` pattern on a hot path must be caught."""
 nav = tmp_path / "nav"
 nav.mkdir()
 (nav / "ekf15.cpp").write_text(
 "void update() {\n"
 " auto S_inv = S.inverse();\n"
 " double chi2 = y.dot(S_inv * y);\n"
 "}\n",
 encoding="utf-8",
 )
 hits = gate.scan(nav)
 assert len(hits) == 1
 path, lineno, _line = hits[0]
 assert path.name == "ekf15.cpp"
 assert lineno == 2


def test_negative_inverse_call_buried_in_expression(tmp_path: Path, gate) -> None:
 """`(A + B).inverse()` mid-expression is the same hazard."""
 nav = tmp_path / "nav"
 nav.mkdir()
 (nav / "ukf15.cpp").write_text(
 "x = (A + B).inverse() * y;\n",
 encoding="utf-8",
 )
 assert len(gate.scan(nav)) == 1


# ---------------------------------------------------------------------------
# 2. Positive — `ldlt().solve(...)` is NOT flagged
# ---------------------------------------------------------------------------


def test_positive_ldlt_solve_passes(tmp_path: Path, gate) -> None:
 """The Rule #12 sanctioned alternative must not produce a hit."""
 nav = tmp_path / "nav"
 nav.mkdir()
 (nav / "ekf15.cpp").write_text(
 "auto ldlt = S.ldlt();\n"
 "if (ldlt.info() != Eigen::Success) return;\n"
 "double chi2 = y.dot(ldlt.solve(y));\n",
 encoding="utf-8",
 )
 assert gate.scan(nav) == []


# ---------------------------------------------------------------------------
# 3. Waiver / allow-list — `// allow-inverse:` + backticked mentions skipped
# ---------------------------------------------------------------------------


def test_waiver_allow_inverse_suppresses_hit(tmp_path: Path, gate) -> None:
 """The inline `// allow-inverse: <reason>` waiver is honored."""
 nav = tmp_path / "nav"
 nav.mkdir()
 (nav / "legacy.cpp").write_text(
 "auto S_inv = S.inverse(); // allow-inverse: J-R7.6.1 design-time path\n",
 encoding="utf-8",
 )
 assert gate.scan(nav) == []


def test_waiver_backtick_quoted_mention_skipped(tmp_path: Path, gate) -> None:
 """A `.inverse()` mention inside `backticks` is documentation, not code."""
 nav = tmp_path / "nav"
 nav.mkdir()
 (nav / "doc.cpp").write_text(
 "// Use ldlt().solve() instead of `S.inverse()` to stay PSD.\n",
 encoding="utf-8",
 )
 assert gate.scan(nav) == []


# ---------------------------------------------------------------------------
# 4. Edge — comments, inline-comments, empty files, .hpp files
# ---------------------------------------------------------------------------


def test_edge_pure_comment_line_skipped(tmp_path: Path, gate) -> None:
 """`// ... .inverse() ...` opening with // is comment, never a hit."""
 nav = tmp_path / "nav"
 nav.mkdir()
 (nav / "notes.cpp").write_text("// pre-fix used S.inverse() — kept for context\n", encoding="utf-8")
 assert gate.scan(nav) == []


def test_edge_inline_trailing_comment_stripped(tmp_path: Path, gate) -> None:
 """Trailing `// ... .inverse() ...` after legitimate code is documentation."""
 nav = tmp_path / "nav"
 nav.mkdir()
 (nav / "ok.cpp").write_text(
 "double x = 1.0; // not S.inverse() — just a placeholder\n",
 encoding="utf-8",
 )
 assert gate.scan(nav) == []


def test_edge_empty_directory_no_crash(tmp_path: Path, gate) -> None:
 """An empty nav directory yields zero hits, no crash."""
 nav = tmp_path / "nav"
 nav.mkdir()
 assert gate.scan(nav) == []


def test_edge_hpp_files_not_scanned(tmp_path: Path, gate) -> None:
 """Only .cpp is scanned (the hot path); headers are skipped."""
 nav = tmp_path / "nav"
 nav.mkdir()
 (nav / "leak.hpp").write_text("auto x = S.inverse();\n", encoding="utf-8")
 assert gate.scan(nav) == []


# ---------------------------------------------------------------------------
# 5. Smoke — the gate's CLI runs against the live core_cpp/src/nav/ tree
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
 """The blocking CLI run on the production tree exits 0 (the post-J-R7.6.1
 contract — every `.inverse()` is replaced by `ldlt().solve()`)."""
 result = subprocess.run(
 [sys.executable, str(GATE_PATH)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 assert result.returncode == 0, (
 f"check_no_inverse_in_nav regressed:\n"
 f"--- STDOUT ---\n{result.stdout}\n"
 f"--- STDERR ---\n{result.stderr}"
 )
 assert "OK" in result.stdout


def test_smoke_include_gnc_flag_accepted() -> None:
 """The `--include-gnc` flag widens the scope to core_cpp/src/gnc/. Even
 if the flag adds violations in legacy code, the CLI must still parse + run."""
 result = subprocess.run(
 [sys.executable, str(GATE_PATH), "--include-gnc"],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 # Exit code 0 (clean) or 1 (leaks in gnc/) are both valid; exit 2 is
 # usage error (the dir doesn't exist) — we only assert no crash.
 assert result.returncode in (0, 1)
