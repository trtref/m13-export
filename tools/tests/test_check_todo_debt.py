"""Rule #59 — unit tests for `tools/check_todo_debt.py`
(Rule #22 / J-R7.11.11).

The gate enforces that every `TODO` / `FIXME` / `HACK` / `XXX` in JIHAD
production code carries:
 1. An owner in parentheses: `TODO(carlos)` or `FIXME(team)`.
 2. A tracker reference: `J-RX.Y.Z` or `MOCK_DEBT::<id>`.

Bare TODOs without owner + tracker grow into untracked silent debt.

The 5 mandatory test cases per Rule #59:
 1. negative — `# TODO: fix later` (no owner, no tracker) is detected
 with BOTH issues.
 2. positive — `# TODO(carlos): J-R8.3 — refactor` (owner + tracker)
 passes; `# TODO(team): MOCK_DEBT::burn-x` also passes.
 3. waiver — `# allow-todo: <reason>` suppresses; YAML sentinels
 (`'# TODO: from Page X.Y'`) and `SR-XXX` false-positives are skipped.
 4. edge — only canonical extensions are scanned; tests + conftest
 are excluded; `XXX` is case-sensitive (lowercase `xxx` doesn't match).
 5. smoke — `scan_tree(REPO_ROOT)` runs without crashing.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_todo_debt.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_todo_debt", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — bare TODO without owner + tracker is detected
# ---------------------------------------------------------------------------


def test_negative_bare_todo_missing_owner_and_tracker(tmp_path: Path, gate) -> None:
 f = tmp_path / "main.py"
 f.write_text("# TODO: fix later\n", encoding="utf-8")
 hits = gate.scan_file(f)
 assert len(hits) == 1
 assert any("missing owner" in i for i in hits[0]["issues"])
 assert any("missing tracker" in i for i in hits[0]["issues"])


def test_negative_fixme_in_cpp_detected(tmp_path: Path, gate) -> None:
 f = tmp_path / "foo.cpp"
 f.write_text("// FIXME handle edge case\n", encoding="utf-8")
 hits = gate.scan_file(f)
 assert len(hits) == 1


def test_negative_bare_hack_detected(tmp_path: Path, gate) -> None:
 f = tmp_path / "ts.ts"
 f.write_text("// HACK temporary patch\n", encoding="utf-8")
 hits = gate.scan_file(f)
 assert len(hits) == 1


def test_negative_only_owner_without_tracker_fails(tmp_path: Path, gate) -> None:
 """`TODO(carlos): refactor` has owner but no tracker — still flagged."""
 f = tmp_path / "x.py"
 f.write_text("# TODO(carlos): refactor this\n", encoding="utf-8")
 hits = gate.scan_file(f)
 assert len(hits) == 1
 assert any("missing tracker" in i for i in hits[0]["issues"])


# ---------------------------------------------------------------------------
# 2. Positive — owner + tracker passes
# ---------------------------------------------------------------------------


def test_positive_owner_plus_session_id_passes(tmp_path: Path, gate) -> None:
 f = tmp_path / "ok.py"
 f.write_text("# TODO(carlos): J-R8.3 — refactor ablation model\n", encoding="utf-8")
 assert gate.scan_file(f) == []


def test_positive_owner_plus_mock_debt_ref_passes(tmp_path: Path, gate) -> None:
 f = tmp_path / "ok.py"
 f.write_text("# FIXME(team): MOCK_DEBT::burn-ablation-pending\n", encoding="utf-8")
 assert gate.scan_file(f) == []


def test_positive_alpha_phase_session_id_accepted(tmp_path: Path, gate) -> None:
 """Tracker pattern accepts `J-GS.QNORM.F`, `J-AIR.5.1`, etc."""
 f = tmp_path / "ok.py"
 f.write_text(
 "# TODO(eng): J-GS.QNORM.F — review tuning\n"
 "# TODO(eng): J-AIR.5.1 — air-launch envelope\n",
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


# ---------------------------------------------------------------------------
# 3. Waiver — allow-todo + false positives + YAML sentinels
# ---------------------------------------------------------------------------


def test_waiver_allow_todo_marker_suppresses(tmp_path: Path, gate) -> None:
 f = tmp_path / "waived.py"
 f.write_text("# TODO: sentinel for wizard page # allow-todo: see Rule #25\n",
 encoding="utf-8")
 assert gate.scan_file(f) == []


def test_waiver_sr_xxx_false_positive_skipped(tmp_path: Path, gate) -> None:
 """`SR-XXX` is a documentation placeholder for SR numbering — not a
 TODO marker."""
 f = tmp_path / "doc.py"
 f.write_text("# Defined per SR-XXX-001 (placeholder)\n", encoding="utf-8")
 assert gate.scan_file(f) == []


def test_waiver_yaml_sentinel_skipped(tmp_path: Path, gate) -> None:
 """YAML-export sentinels '# TODO: from Page X.Y' are design-intentional."""
 f = tmp_path / "preset.yaml"
 f.write_text("foo: '# TODO: from Page 1.1'\n", encoding="utf-8")
 assert gate.scan_file(f) == []


# ---------------------------------------------------------------------------
# 4. Edge — extension filter, test path, lowercase xxx, malformed
# ---------------------------------------------------------------------------


def test_edge_test_path_filtered_in_scan_tree(gate) -> None:
 """`_is_test_file` correctly identifies test paths."""
 assert gate._is_test_file(Path("foo/tests/bar.py"))
 assert gate._is_test_file(Path("foo/__tests__/bar.ts"))
 assert gate._is_test_file(Path("test_x.py"))
 assert gate._is_test_file(Path("conftest.py"))
 assert gate._is_test_file(Path("page.spec.ts"))
 assert not gate._is_test_file(Path("foo/bar.py"))


def test_edge_excluded_dirs_filtered(gate) -> None:
 assert gate._is_excluded_dir(Path("a/_deps/foo.py"))
 assert gate._is_excluded_dir(Path("a/.github/bar.py"))
 assert gate._is_excluded_dir(Path("a/build/baz.py"))
 assert not gate._is_excluded_dir(Path("a/core_cpp/quux.py"))


def test_edge_lowercase_xxx_not_matched(tmp_path: Path, gate) -> None:
 """The TODO_PATTERN matches `XXX` case-sensitively (Knuth convention);
 `x.xxx m` (a format placeholder) must NOT match."""
 f = tmp_path / "fmt.py"
 f.write_text(
 'def fmt(x): return f"{x:.xxx m}"\n'
 'id_ = "xxx-y-zzz"\n',
 encoding="utf-8",
 )
 assert gate.scan_file(f) == []


# ---------------------------------------------------------------------------
# 5. Smoke — live repo + CLI exit codes
# ---------------------------------------------------------------------------


def test_smoke_scan_tree_runs_on_live_repo(gate) -> None:
 """`scan_tree(REPO_ROOT)` returns a list (possibly empty, possibly with
 hits) without crashing on the live tree."""
 hits = gate.scan_tree(REPO_ROOT)
 assert isinstance(hits, list)


def test_smoke_cli_report_mode_always_exits_zero() -> None:
 result = subprocess.run(
 [sys.executable, str(GATE_PATH), "--report"],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=60,
 )
 assert result.returncode == 0
