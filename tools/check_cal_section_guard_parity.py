#!/usr/bin/env python3
"""J-CRT Phase 4B — CAL-section guard parity gate (AGENTS.md Rule #59).

Founding context
----------------
``embedded/runtime/calibration_loader.cpp`` selects the *real* flash loader
(``load_calibration_from_flash`` reading the linker-defined ``CAL_SECTION``)
behind an ARM preprocessor guard. Phase 4A widened an explicit per-board list::

    #if defined(__ARM_ARCH) && (defined(JIHAD_BOARD_PIXHAWK_6X) || ...)

after badr3-h753 was silently excluded → host stub → calibration-blind
(``MOCK_DEBT::badr3-excluded-cal-guard``). Phase 4B removes the per-board list
entirely (Rule #15 structural fix). The guard is now board-agnostic::

    #if defined(__ARM_ARCH) && defined(JIHAD_HAS_CAL_SECTION)

and each board opts in by defining ``JIHAD_HAS_CAL_SECTION=1`` in its own
``CMakeLists.txt`` (co-located with ``JIHAD_BOARD_<NAME>=1``), mirrored by
``capabilities: [..., cal_section]`` in its ``board.yaml``.

This gate makes the latent class impossible. It asserts THREE invariants:

  (A) The loader guard references ``JIHAD_HAS_CAL_SECTION`` (and does NOT
      regress to enumerating ``JIHAD_BOARD_<NAME>`` tokens).
  (B) Every board whose ``linker.ld`` exports ``_cal_section_start`` defines
      ``JIHAD_HAS_CAL_SECTION`` in its ``CMakeLists.txt`` — otherwise that
      board links the host stub and ships calibration-blind.
  (C) No board defines ``JIHAD_HAS_CAL_SECTION`` without the linker symbol
      (a stale flag that would dereference a missing section on ARM).

Adding a fourth CAL board that forgets the flag now fails CI instead of
shipping a calibration-blind firmware image, and ``calibration_loader.cpp`` is
never touched again.

Usage
-----
    python3 tools/check_cal_section_guard_parity.py            # check (default)
    python3 tools/check_cal_section_guard_parity.py --report   # advisory
    python3 tools/check_cal_section_guard_parity.py --json     # machine output

Exit codes: 0 = parity holds, 1 = drift.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# Repo root = parent of this tools/ directory.
_REPO_ROOT = Path(__file__).resolve().parent.parent

_BOARDS_DIR = _REPO_ROOT / "embedded" / "boards"
_LOADER = _REPO_ROOT / "embedded" / "runtime" / "calibration_loader.cpp"

# The linker symbol that marks a board as CAL-section-capable.
_CAL_SECTION_SYMBOL = "_cal_section_start"

# The board-agnostic opt-in flag (Phase 4B).
_CAL_FLAG = "JIHAD_HAS_CAL_SECTION"

# Legacy per-board macro tokens, e.g. JIHAD_BOARD_BADR3_H753. Their presence
# in the guard after Phase 4B means the explicit-list regression returned.
_BOARD_TOKEN_RE = re.compile(r"\bJIHAD_BOARD_[A-Z0-9_]+\b")


def cal_capable_boards(boards_dir: Path = _BOARDS_DIR) -> list[str]:
    """Return sorted board-dir names whose ``linker.ld`` exports the CAL symbol."""
    out: list[str] = []
    if not boards_dir.is_dir():
        return out
    for entry in sorted(boards_dir.iterdir()):
        if not entry.is_dir():
            continue
        linker = entry / "linker.ld"
        if not linker.is_file():
            continue
        try:
            text = linker.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _CAL_SECTION_SYMBOL in text:
            out.append(entry.name)
    return out


def boards_with_cmake_flag(boards_dir: Path = _BOARDS_DIR) -> list[str]:
    """Return sorted board-dir names whose ``CMakeLists.txt`` defines the flag."""
    out: list[str] = []
    if not boards_dir.is_dir():
        return out
    for entry in sorted(boards_dir.iterdir()):
        if not entry.is_dir():
            continue
        cmake = entry / "CMakeLists.txt"
        if not cmake.is_file():
            continue
        try:
            text = cmake.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # Match the define form `JIHAD_HAS_CAL_SECTION=1` (the
        # target_compile_definitions form), not a bare mention in a comment.
        if re.search(rf"\b{_CAL_FLAG}\s*=\s*1\b", text):
            out.append(entry.name)
    return out


def extract_arm_guard(loader_text: str) -> str:
    """Return the first ``#if defined(__ARM_ARCH) ...`` guard (joined lines).

    The guard may be backslash-continued across multiple physical lines.
    """
    lines = loader_text.splitlines()
    capture: list[str] = []
    capturing = False
    for line in lines:
        stripped = line.strip()
        if not capturing:
            if stripped.startswith("#if") and "__ARM_ARCH" in stripped:
                capturing = True
                capture.append(line)
                if not stripped.endswith("\\"):
                    break
            continue
        capture.append(line)
        if not stripped.endswith("\\"):
            break
    return "\n".join(capture)


@dataclass
class ParityReport:
    cal_boards: list[str] = field(default_factory=list)
    flagged_boards: list[str] = field(default_factory=list)
    # boards with a CAL section whose CMakeLists lacks the flag (the real bug)
    missing_flag: list[str] = field(default_factory=list)
    # boards with the flag but no linker CAL section (stale / dangling)
    stale_flag: list[str] = field(default_factory=list)
    guard_uses_flag: bool = False
    guard_has_board_tokens: bool = False

    @property
    def ok(self) -> bool:
        return (
            not self.missing_flag
            and not self.stale_flag
            and self.guard_uses_flag
            and not self.guard_has_board_tokens
        )


def compute_parity(
    cal_boards: list[str],
    flagged_boards: list[str],
    guard_blob: str,
) -> ParityReport:
    """Pure parity computation — the testable core (Rule #59)."""
    cal_set = set(cal_boards)
    flag_set = set(flagged_boards)
    return ParityReport(
        cal_boards=sorted(cal_set),
        flagged_boards=sorted(flag_set),
        missing_flag=sorted(cal_set - flag_set),
        stale_flag=sorted(flag_set - cal_set),
        guard_uses_flag=_CAL_FLAG in guard_blob,
        guard_has_board_tokens=bool(_BOARD_TOKEN_RE.search(guard_blob)),
    )


def run(boards_dir: Path = _BOARDS_DIR, loader: Path = _LOADER) -> ParityReport:
    """Compute parity from the live repo files."""
    boards = cal_capable_boards(boards_dir)
    flagged = boards_with_cmake_flag(boards_dir)
    if not loader.is_file():
        return ParityReport(
            cal_boards=sorted(boards),
            flagged_boards=sorted(flagged),
            missing_flag=sorted(set(boards) - set(flagged)),
            stale_flag=sorted(set(flagged) - set(boards)),
            guard_uses_flag=False,
            guard_has_board_tokens=False,
        )
    guard = extract_arm_guard(loader.read_text(encoding="utf-8", errors="replace"))
    return compute_parity(boards, flagged, guard)


def _format_human(report: ParityReport) -> str:
    if report.ok:
        return (
            "CAL-section guard parity OK — "
            f"{len(report.cal_boards)} CAL board(s) all carry "
            f"{_CAL_FLAG} ({', '.join(report.cal_boards)}); guard is board-agnostic."
        )
    lines = ["CAL-section guard parity DRIFT:"]
    if not report.guard_uses_flag:
        lines.append(
            f"  - calibration_loader.cpp ARM guard does NOT reference "
            f"{_CAL_FLAG} (Phase 4B board-agnostic guard missing)."
        )
    if report.guard_has_board_tokens:
        lines.append(
            "  - calibration_loader.cpp ARM guard REGRESSED to enumerating "
            "JIHAD_BOARD_<NAME> tokens (Phase 4B removed the explicit list)."
        )
    for b in report.missing_flag:
        lines.append(
            f"  - board '{b}' exports {_CAL_SECTION_SYMBOL} but its "
            f"CMakeLists.txt does not define {_CAL_FLAG}=1 "
            f"(firmware links the host stub → calibration-blind)."
        )
    for b in report.stale_flag:
        lines.append(
            f"  - board '{b}' defines {_CAL_FLAG}=1 but its linker.ld has no "
            f"{_CAL_SECTION_SYMBOL} (dangling flag → bad section deref on ARM)."
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking (default)")
    mode.add_argument("--report", action="store_true", help="advisory (exit 0)")
    mode.add_argument("--json", action="store_true", help="machine-readable JSON")
    args = parser.parse_args(argv)

    report = run()

    if args.json:
        print(
            json.dumps(
                {
                    "ok": report.ok,
                    "cal_boards": report.cal_boards,
                    "flagged_boards": report.flagged_boards,
                    "missing_flag": report.missing_flag,
                    "stale_flag": report.stale_flag,
                    "guard_uses_flag": report.guard_uses_flag,
                    "guard_has_board_tokens": report.guard_has_board_tokens,
                },
                indent=2,
            )
        )
        return 0 if report.ok else 1

    print(_format_human(report))
    if args.report:
        return 0
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
