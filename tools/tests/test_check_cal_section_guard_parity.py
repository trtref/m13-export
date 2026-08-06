"""Unit tests for :file:`tools/check_cal_section_guard_parity.py` (Rule #59).

The gate enforces J-CRT Phase 4B CAL-section guard parity. After Phase 4B the
loader guard is board-agnostic (``defined(JIHAD_HAS_CAL_SECTION)``) and each
board opts in via ``JIHAD_HAS_CAL_SECTION=1`` in its ``CMakeLists.txt``. The
gate asserts three invariants: (A) the guard references the flag and not the
old ``JIHAD_BOARD_<NAME>`` list, (B) every linker-CAL board carries the flag,
(C) no board carries the flag without the linker section.

Coverage (Rule #59 mandates >= 5 cases; we ship 9):

  1. Live-repo smoke: the real repo passes (--check exits 0)
  2. cal_capable_boards: only boards with the linker symbol are returned
  3. boards_with_cmake_flag: only boards with the =1 define are returned
  4. compute_parity positive: linker == flagged + good guard -> ok
  5. compute_parity negative: a CAL board missing the flag -> drift
  6. compute_parity negative: a stale flag (no linker section) -> drift
  7. compute_parity negative: guard regressed to JIHAD_BOARD tokens -> drift
  8. run() with a missing loader file surfaces drift (guard_uses_flag False)
  9. CLI --report never fails (exit 0) even on synthetic drift

@req Rule #59 (Test-the-Tester) + J-CRT Phase 4B (board-agnostic CAL guard).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_GATE = _REPO_ROOT / "tools" / "check_cal_section_guard_parity.py"

_GOOD_GUARD = "#if defined(__ARM_ARCH) && defined(JIHAD_HAS_CAL_SECTION)"
_REGRESSED_GUARD = (
    "#if defined(__ARM_ARCH) && (defined(JIHAD_BOARD_PIXHAWK_6X) || "
    "defined(JIHAD_BOARD_BADR3_H753))"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("cal_guard_parity", _GATE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # py3.10 dataclass needs the module registered
    spec.loader.exec_module(mod)
    return mod


M = _load_module()


# 1. Live-repo smoke -------------------------------------------------------
def test_live_repo_passes():
    rc = subprocess.run(
        [sys.executable, str(_GATE), "--check"],
        capture_output=True,
        text=True,
    )
    assert rc.returncode == 0, rc.stdout + rc.stderr


# 2. cal_capable_boards filters by linker symbol --------------------------
def test_cal_capable_boards(tmp_path: Path):
    boards = tmp_path / "boards"
    (boards / "has-cal").mkdir(parents=True)
    (boards / "has-cal" / "linker.ld").write_text(
        "SECTIONS { _cal_section_start = .; }", encoding="utf-8"
    )
    (boards / "no-cal").mkdir()
    (boards / "no-cal" / "linker.ld").write_text("SECTIONS { }", encoding="utf-8")
    (boards / "_schema").mkdir()  # no linker.ld at all
    assert M.cal_capable_boards(boards) == ["has-cal"]


# 3. boards_with_cmake_flag filters by the =1 define ----------------------
def test_boards_with_cmake_flag(tmp_path: Path):
    boards = tmp_path / "boards"
    (boards / "flagged").mkdir(parents=True)
    (boards / "flagged" / "CMakeLists.txt").write_text(
        "target_compile_definitions(b PUBLIC JIHAD_HAS_CAL_SECTION=1)",
        encoding="utf-8",
    )
    (boards / "comment-only").mkdir()
    (boards / "comment-only" / "CMakeLists.txt").write_text(
        "# JIHAD_HAS_CAL_SECTION mentioned only in a comment\n", encoding="utf-8"
    )
    (boards / "none").mkdir()
    (boards / "none" / "CMakeLists.txt").write_text("project(x)", encoding="utf-8")
    assert M.boards_with_cmake_flag(boards) == ["flagged"]


# 4. positive parity ------------------------------------------------------
def test_compute_parity_all_present():
    boards = ["pixhawk-6x", "micoair-h743", "badr3-h753"]
    rep = M.compute_parity(boards, boards, _GOOD_GUARD)
    assert rep.ok
    assert rep.missing_flag == []
    assert rep.stale_flag == []
    assert rep.guard_uses_flag
    assert not rep.guard_has_board_tokens


# 5. negative: board missing the flag (the founding bug class) ------------
def test_compute_parity_board_missing_flag():
    cal = ["pixhawk-6x", "micoair-h743", "badr3-h753"]
    flagged = ["pixhawk-6x", "micoair-h743"]
    rep = M.compute_parity(cal, flagged, _GOOD_GUARD)
    assert not rep.ok
    assert rep.missing_flag == ["badr3-h753"]


# 6. negative: stale flag (no linker CAL section) -------------------------
def test_compute_parity_stale_flag():
    cal = ["pixhawk-6x"]
    flagged = ["pixhawk-6x", "ghost-x9"]
    rep = M.compute_parity(cal, flagged, _GOOD_GUARD)
    assert not rep.ok
    assert rep.stale_flag == ["ghost-x9"]


# 7. negative: guard regressed to the explicit JIHAD_BOARD list -----------
def test_compute_parity_guard_regression():
    boards = ["pixhawk-6x", "badr3-h753"]
    rep = M.compute_parity(boards, boards, _REGRESSED_GUARD)
    assert not rep.ok
    assert rep.guard_has_board_tokens
    assert not rep.guard_uses_flag


# 8. run() with missing loader surfaces drift -----------------------------
def test_run_missing_loader(tmp_path: Path):
    boards = tmp_path / "boards"
    (boards / "b1").mkdir(parents=True)
    (boards / "b1" / "linker.ld").write_text("_cal_section_start = .;", encoding="utf-8")
    (boards / "b1" / "CMakeLists.txt").write_text(
        "JIHAD_HAS_CAL_SECTION=1", encoding="utf-8"
    )
    rep = M.run(boards_dir=boards, loader=tmp_path / "nope.cpp")
    assert not rep.ok
    assert not rep.guard_uses_flag


# 9. --report never fails CI ----------------------------------------------
def test_report_mode_exit_zero():
    rc = subprocess.run(
        [sys.executable, str(_GATE), "--report"],
        capture_output=True,
        text=True,
    )
    assert rc.returncode == 0
