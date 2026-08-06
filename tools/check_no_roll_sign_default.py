#!/usr/bin/env python3
"""J-FRG-PRE-P0A-FALLBACK-PURGE — CI grep guard for the FRG roll-sign fields.

Rule #12 (adversarial) + Rule #13 (fail-loud) applied to the FRG per-stage
roll-control sign fields. Historically the two fields
    FusedReserveConfig::roll_control_sign_boost
    FusedReserveConfig::roll_control_sign_post_sep
defaulted to `jihad::Scalar{1}`, and the setter silently coerced a bad input
to `+1`. Both fallbacks swallowed missing catalog authoring: a caller who
forgot to author the sign would still get a "fake-neutral" +Cll_δ roll
command, and a −Cll_δ vehicle would fly with POSITIVE roll feedback (roll
departure) without any diagnostic. Per §0.7 of
PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md the fallbacks are now
banned; this guard makes their re-introduction a CI failure.

The guard scans:
    core_cpp/include/jihad/gnc_fused/fused_gnc.hpp
    core_cpp/src/gnc_fused/fused_gnc.cpp
for these patterns:
    roll_control_sign_boost    = jihad::Scalar{...    (banned literal default)
    roll_control_sign_post_sep = jihad::Scalar{...    (banned literal default)
    if (... !std::isfinite ...) return ... Scalar{1}  (silent +1 coerce in the setter)

Exit 0 clean, exit 1 with a message naming J-FRG-PRE-P0A-FALLBACK-PURGE and
the offending line numbers.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TARGET_HEADER = _REPO_ROOT / "core_cpp" / "include" / "jihad" / "gnc_fused" / "fused_gnc.hpp"
_TARGET_SOURCE = _REPO_ROOT / "core_cpp" / "src" / "gnc_fused" / "fused_gnc.cpp"

# Banned literal-default patterns on the two fields.
_BANNED_FIELD_DEFAULT = re.compile(
    r"roll_control_sign_(boost|post_sep)\s*=\s*jihad::Scalar\s*\{"
)
# Banned silent-coerce inside the setter: `if (...!std::isfinite...) ... return ... Scalar{1}`
# WITHOUT a `throw` in between (i.e. the whole non-finite branch just yields +1
# instead of raising). The negative lookahead `(?!throw)` rejects any window
# that contains a throw between the isfinite check and the +1 return, so the
# new fail-loud implementation (which throws instead of returning) is NOT
# mis-flagged. DOTALL so the pattern can cross a newline.
_BANNED_SILENT_COERCE = re.compile(
    r"!std::isfinite(?:(?!throw).)*?return\s+jihad::Scalar\s*\{\s*1\s*\}",
    re.DOTALL,
)


def _scan_file(path: Path) -> List[Tuple[int, str, str]]:
    """Return list of (line_number, pattern_label, snippet)."""
    if not path.exists():
        return [(0, "MISSING_FILE", str(path))]
    text = path.read_text(encoding="utf-8", errors="replace")
    hits: List[Tuple[int, str, str]] = []

    # Line-by-line for the literal field default.
    for idx, line in enumerate(text.splitlines(), start=1):
        if _BANNED_FIELD_DEFAULT.search(line):
            hits.append((idx, "field_literal_default", line.strip()))

    # Multiline scan for the silent coerce (setter body).
    for match in _BANNED_SILENT_COERCE.finditer(text):
        # Report the starting line number of the match.
        start_line = text.count("\n", 0, match.start()) + 1
        snippet = text[match.start():match.end()].strip().replace("\n", " \\n ")
        # Truncate for message clarity.
        if len(snippet) > 160:
            snippet = snippet[:157] + "..."
        hits.append((start_line, "silent_coerce_to_plus_one", snippet))

    return hits


def main(argv: List[str] | None = None) -> int:
    del argv  # unused, no CLI args
    all_hits: List[Tuple[Path, int, str, str]] = []
    for target in (_TARGET_HEADER, _TARGET_SOURCE):
        for line_no, label, snippet in _scan_file(target):
            all_hits.append((target, line_no, label, snippet))

    if not all_hits:
        print(
            "tools/check_no_roll_sign_default.py: clean "
            "(no banned roll-sign defaults; J-FRG-PRE-P0A-FALLBACK-PURGE)"
        )
        return 0

    print(
        "tools/check_no_roll_sign_default.py: FAIL — banned roll-sign "
        "fallback re-introduced (J-FRG-PRE-P0A-FALLBACK-PURGE).",
        file=sys.stderr,
    )
    print(
        "The following patterns silently swallow missing catalog authoring "
        "and were banned by §0.7 of PLANS/FUSED_RESERVE_GNC/"
        "00_FUSED_RESERVE_GNC_PLAN.md; Rule #12 (adversarial) + Rule #13 "
        "(fail-loud) require the config to throw at authoring, not neutral-"
        "fallback at fin cmd. Offending sites:",
        file=sys.stderr,
    )
    for target, line_no, label, snippet in all_hits:
        try:
            rel = target.relative_to(_REPO_ROOT)
        except ValueError:
            rel = target
        print(
            f"  {rel}:{line_no}  [{label}]  {snippet}", file=sys.stderr
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
