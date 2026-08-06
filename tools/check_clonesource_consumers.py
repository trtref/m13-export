#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_clonesource_consumers.py — J-CLONESOURCE-SEMANTIC-SPLIT
Workstream E anti-scope-creep gate.

The plan's central deliverable is the structural prevention of new
``cloneSource`` reader growth: the very pattern that caused the
original §54 silent-data-leak (twelve consumers reading
``vehicle.draft.cloneSource`` independently, each with subtly
different precedence assumptions, all unaware that a
family-default reset wrote the field invisibly).

Post-plan the SSOT helper ``web/src/composers/lineage.ts::
resolveLineagePresetId(draft)`` is the ONLY canonical reader. The
two legitimate direct-read sites are:

  1. ``web/src/composers/lineage.ts``                    — the helper
                                                          itself.
  2. ``web/src/composers/vehicleRecordToDraft.ts``       — the legacy-
                                                          shape backfill
                                                          (mirrors the
                                                          Pydantic
                                                          ``mode='before'``
                                                          rescue).
  3. ``web/src/stores/useVehicleStore.ts``               — the writer
                                                          + the
                                                          legacy-call
                                                          backfill.
  4. ``web/src/composers/specToDraft.ts``                — the atomic
                                                          co-writer
                                                          (library-clone
                                                          path).
  5. ``web/src/views/stage1/identity/IdentitySourcePicker.vue``
                                                       — the
                                                          deliberate
                                                          UI banner
                                                          that LABELS
                                                          the library-
                                                          clone arm.

Every other read site goes through ``resolveLineagePresetId(draft)``
OR carries a magic comment ``// J-CLONESOURCE-OPT-OUT: <reason>``
on the line above the read (the comment forces the contributor to
read this file's design notes BEFORE adding a new consumer).

Exit codes
----------
  0  No unauthorised reader.
  1  At least one unauthorised reader found. Path:line printed.
  2  Invocation / file-system error.

Usage
-----
    python3 tools/check_clonesource_consumers.py            # CI
    python3 tools/check_clonesource_consumers.py --list     # print every
                                                            # known reader,
                                                            # tagged
                                                            # allowed / opt-out
                                                            # / disallowed.

@req SR-DSN-CLONESOURCE-AUDIT-002 Rule #23 Rule #54
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterable, List, NamedTuple

_REPO_ROOT = Path(__file__).resolve().parents[1]
_WEB_SRC = _REPO_ROOT / "web" / "src"

# ---------------------------------------------------------------------------
# Allowlist — relative to web/src/. Paths NOT in this set must funnel
# through ``resolveLineagePresetId`` (or carry the opt-out magic comment).
# ---------------------------------------------------------------------------
_ALLOWED_DIRECT_READERS: frozenset[Path] = frozenset(
    Path(p)
    for p in (
        # The SSOT helper itself reads cloneSource as the
        # library-clone-arm primary source.
        "composers/lineage.ts",
        # Legacy-shape backfill — converts pre-plan record JSON to the
        # post-plan dual-field shape.
        "composers/vehicleRecordToDraft.ts",
        # Atomic co-writer — writes cloneSource + physicsLineage
        # atomically on the library-clone path.
        "composers/specToDraft.ts",
        # Pinia store — owns the cloneSource field + ships the
        # legacy-call backfill (the [[in-store-legacy-call-backfill-mirror]]
        # pattern).
        "stores/useVehicleStore.ts",
        # Deliberate UI banner labelling the library-clone arm — the
        # ONE place that surfaces the bare cloneSource string to the
        # operator.
        "views/stage1/identity/IdentitySourcePicker.vue",
    )
)

# ---------------------------------------------------------------------------
# Magic opt-out comment.
#
# A consumer that legitimately needs a direct cloneSource read (for
# example, a wizard chrome that explicitly labels one arm of the
# lineage) can opt out by placing this exact tag on the line ABOVE
# the read. The tag forces the contributor to read THIS file's design
# notes before merging, and leaves an audit trail in `git blame` so
# future readers know which arm the consumer cares about.
# ---------------------------------------------------------------------------
_OPT_OUT_TAG = "J-CLONESOURCE-OPT-OUT"
_OPT_OUT_RE = re.compile(re.escape(_OPT_OUT_TAG))

# ---------------------------------------------------------------------------
# What "a read" looks like.
#
# Grep for ``.cloneSource`` so we catch ``vehicle.draft.cloneSource``,
# ``rec.cloneSource``, ``draft.cloneSource``, ``opts.cloneSource``,
# ``patch.cloneSource``, etc. Comments + strings + the literal
# ``cloneSource:`` key in a Pydantic alias declaration are filtered
# downstream.
# ---------------------------------------------------------------------------
_READ_RE = re.compile(r"\.cloneSource\b")
# Lines that LOOK like a read but are actually:
#   * a comment
#   * a string literal
#   * a TS type / interface property declaration
#   * a re-export from the type module
_FALSE_POSITIVE_RE = re.compile(
    r"""
    ^\s*/?\*                     # `* …`, `/** …`, or `/* …` JSDoc/block comment
    | ^\s*//                     # `// ...` (single-line comment)
    | ^\s*<!--                   # HTML comment
    | ^\s*['\"]                  # leading quote (string fragment)
    """,
    re.VERBOSE,
)


class Hit(NamedTuple):
    path: Path  # absolute
    rel_path: Path  # relative to web/src/
    line_no: int
    line: str
    opted_out: bool


def _walk_web_src() -> Iterable[Path]:
    """Yield every .ts / .vue file under web/src/."""
    if not _WEB_SRC.is_dir():
        raise SystemExit(
            f"[error] web/src not found at {_WEB_SRC}. "
            f"Run this gate from the repo root."
        )
    for path in _WEB_SRC.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix not in (".ts", ".vue"):
            continue
        # Skip build artifacts + dist + node_modules + tests.
        if "node_modules" in path.parts:
            continue
        if "dist" in path.parts:
            continue
        # Test files are not gated — fixtures often need to seed
        # cloneSource directly to exercise legacy-shape paths.
        if "__tests__" in path.parts:
            continue
        yield path


def _find_hits(path: Path) -> List[Hit]:
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    rel = path.relative_to(_WEB_SRC)
    hits: List[Hit] = []
    for idx, line in enumerate(text, start=1):
        if not _READ_RE.search(line):
            continue
        if _FALSE_POSITIVE_RE.search(line):
            continue
        # Look up to 2 lines above for the opt-out tag.
        opted_out = False
        for back in range(1, 3):
            prev_idx = idx - 1 - back
            if prev_idx < 0:
                break
            if _OPT_OUT_RE.search(text[prev_idx]):
                opted_out = True
                break
        hits.append(
            Hit(
                path=path,
                rel_path=rel,
                line_no=idx,
                line=line.rstrip(),
                opted_out=opted_out,
            )
        )
    return hits


def collect_hits() -> List[Hit]:
    hits: List[Hit] = []
    for path in _walk_web_src():
        hits.extend(_find_hits(path))
    return hits


def classify(hits: List[Hit]) -> tuple[List[Hit], List[Hit], List[Hit]]:
    """Return (allowed, opt_out, disallowed) buckets."""
    allowed: List[Hit] = []
    opt_out: List[Hit] = []
    disallowed: List[Hit] = []
    for h in hits:
        if h.rel_path in _ALLOWED_DIRECT_READERS:
            allowed.append(h)
        elif h.opted_out:
            opt_out.append(h)
        else:
            disallowed.append(h)
    return allowed, opt_out, disallowed


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--list",
        action="store_true",
        help=(
            "print every known reader site tagged allowed / opt-out / "
            "disallowed and exit 0 (advisory mode)."
        ),
    )
    args = ap.parse_args(argv)

    hits = collect_hits()
    allowed, opt_out, disallowed = classify(hits)

    if args.list:
        print(f"=== ALLOWED ({len(allowed)}) ===")
        for h in allowed:
            print(f"  {h.rel_path}:{h.line_no}: {h.line.strip()}")
        print(f"=== OPT-OUT ({len(opt_out)}) ===")
        for h in opt_out:
            print(f"  {h.rel_path}:{h.line_no}: {h.line.strip()}")
        print(f"=== DISALLOWED ({len(disallowed)}) ===")
        for h in disallowed:
            print(f"  {h.rel_path}:{h.line_no}: {h.line.strip()}")
        return 0

    if disallowed:
        print(
            f"[FAIL] {len(disallowed)} unauthorised cloneSource read(s) "
            f"found outside the allowlist. The post-plan SSOT is "
            f"`resolveLineagePresetId(draft)` in "
            f"`web/src/composers/lineage.ts`; route through it OR add "
            f"the `{_OPT_OUT_TAG}: <reason>` magic comment on the line "
            f"above (after reading the design notes in this gate).",
            file=sys.stderr,
        )
        for h in disallowed:
            print(f"  {h.rel_path}:{h.line_no}: {h.line.strip()}", file=sys.stderr)
        return 1
    print(
        f"[OK] every cloneSource read site is either in the allowlist "
        f"({len(allowed)}) or carries a {_OPT_OUT_TAG} tag "
        f"({len(opt_out)}). Anti-scope-creep gate green."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
