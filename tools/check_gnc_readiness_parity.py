#!/usr/bin/env python3
"""check_gnc_readiness_parity.py — Rule #14 / J-STAGE3-CONSISTENCY.G8 CI gate.

Founded 2026-06-04 to close the F36-family drift on the GNC readiness
checklist: pre-G8 the section list lived in FOUR places that drifted
independently:

  * `web/src/views/stage3/Page37Review.vue::SECTION_LABELS` (hand-maintained)
  * `web/src/stores/useGncStore.ts::isReady` (`&&` chain) +
    `readinessGaps` (parallel string list)
  * `py_glue/m13_py/server/gnc_config.py::is_ready` /
    `readiness_gaps` (parallel tuples)

Each shipped session (J-ARCH-SEEKER-MOVE, J-ATH) was responsible for
remembering to update all four — and didn't. Seeker shipped with `enabled`
without joining the checklist, so an operator could sign with
`seeker.enabled=true` + `seeker.config=null` and the run rejected the
combo at the boundary; the checklist said "ready".

G8 reframes the checklist as ONE canonical list per side + this gate
asserts the two are token-identical:

  * `web/src/stores/useGncStore.ts::GNC_READINESS_SECTIONS` (TS side)
    each item carries `key`, `kind` (server | ui-only), `required(d)`,
    and `gap(d)` callbacks.
  * `py_glue/m13_py/server/gnc_config.py::_GNC_READINESS_SECTIONS` (Py side)
    each tuple carries `(attribute_name, gap_fn)`.

This gate parses both files and asserts that the TS `kind: server` section
keys MATCH the Python `_GNC_READINESS_SECTIONS` keys (set equality, order-
agnostic — both sides iterate the same logical list, the ordering is only
for display). UI-only entries (autothrottle today) live on the TS side
ONLY because `stripNavigationRunWireFields` in `web/src/api/gnc.ts` strips
those fields from the validate POST body — the server never sees them, so
including them on the Python side would be a Rule #14 phantom-field
violation.

This is the same parity-gate pattern as `check_ts_python_schema_parity.py`
(field-level parity) extended to the readiness contract (section-level
parity). When a future session adds a new GNC draft section that needs a
checklist row, the gate forces the TS + Python lists to be updated atomically.

Exit codes:
    0 — TS server-section keys ≡ Python keys
    1 — drift detected
    2 — usage error (missing files, unparseable)

Usage:
    python3 tools/check_gnc_readiness_parity.py            # blocking
    python3 tools/check_gnc_readiness_parity.py --report   # advisory
    python3 tools/check_gnc_readiness_parity.py --json     # machine output

@req SR-GNC-READINESS-001 SR-DSN-SANDBOX-WARN-004 Rule #14 Rule #29
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import List, Set, Tuple

REPO = Path(__file__).resolve().parent.parent
TS_STORE = REPO / "web" / "src" / "stores" / "useGncStore.ts"
PY_CONFIG = REPO / "py_glue" / "m13_py" / "server" / "gnc_config.py"

# Tunable: TS regex matches `key: '...'` and `kind: '...' | 'ui-only'`
# anywhere on a line (the canonical entry form puts both on the same line:
# `{ key: 'sensors', label: 'Sensors', kind: 'server', ... }`). The capture
# group is the key / kind string. We pair each key with the FIRST kind on
# the same line OR (if the entry is split across lines) the next kind line.
TS_SECTIONS_ANCHOR = "GNC_READINESS_SECTIONS"
TS_KEY_RE = re.compile(r"""\bkey:\s*['"]([\w-]+)['"]""")
TS_KIND_RE = re.compile(r"""\bkind:\s*['"](server|ui-only)['"]""")

# Python regex matches the same flat list: each entry begins with `("key",`.
# The constant body lives inside the `_GNC_READINESS_SECTIONS = (` block;
# we capture the first string literal of each tuple-line.
PY_SECTIONS_ANCHOR = "_GNC_READINESS_SECTIONS"
PY_KEY_RE = re.compile(r"""^\s*\(\s*['"]([\w-]+)['"]\s*,""")


def _read_lines(path: Path) -> List[str]:
    if not path.exists():
        raise SystemExit(f"file not found: {path}")
    return path.read_text(encoding="utf-8").splitlines()


def _parse_ts(lines: List[str]) -> Tuple[Set[str], Set[str]]:
    """Return (server_keys, ui_only_keys) parsed from the TS const array.

    The const declaration is:
        const GNC_READINESS_SECTIONS: readonly ReadinessSection[] = Object.freeze([
            { key: '...', label: '...', kind: 'server' | 'ui-only',
              required: (d) => ..., gap: (d) => ... },
            ...
        ])

    Walks from the const declaration line down to the closing `])` line
    (the only line at top-level depth-0 that contains that combination).
    Pairs each `key: '...'` with the nearest `kind: '...'` line below it.
    """
    # Find the `const GNC_READINESS_SECTIONS` declaration line — the form
    # `const GNC_READINESS_SECTIONS:` (the type-annotated assignment). We
    # avoid matching the prior `type SectionKind` or the comment mentions.
    start = None
    for i, line in enumerate(lines):
        if "const " + TS_SECTIONS_ANCHOR in line and "=" in line:
            start = i
            break
    if start is None:
        raise SystemExit(
            f"{TS_STORE.name}: declaration `const {TS_SECTIONS_ANCHOR}` not found"
        )

    # Find the closing `]);` line that terminates Object.freeze([...]).
    # Keep this syntactic boundary explicit: substring/boolean expressions
    # previously failed on the canonical semicolon form and made a valid
    # readiness contract unparseable.
    end = None
    for i in range(start + 1, len(lines)):
        stripped = lines[i].strip()
        if re.fullmatch(r"\]\)\s*(?:as\s+const)?\s*;?", stripped):
            end = i
            break
    if end is None:
        raise SystemExit(
            f"{TS_STORE.name}: closing `])` of {TS_SECTIONS_ANCHOR} not found"
        )

    server: Set[str] = set()
    ui_only: Set[str] = set()
    pending_key: str | None = None

    for i in range(start + 1, end):
        line = lines[i]
        key_match = TS_KEY_RE.search(line)
        kind_match = TS_KIND_RE.search(line)
        if key_match and kind_match:
            # Both on the same line — the canonical entry form.
            if kind_match.group(1) == "server":
                server.add(key_match.group(1))
            else:
                ui_only.add(key_match.group(1))
            pending_key = None  # any previous pending was orphaned (malformed)
            continue
        if key_match:
            pending_key = key_match.group(1)
            continue
        if kind_match and pending_key is not None:
            if kind_match.group(1) == "server":
                server.add(pending_key)
            else:
                ui_only.add(pending_key)
            pending_key = None

    return server, ui_only


def _parse_py(lines: List[str]) -> Set[str]:
    """Return the set of section keys from the Python tuple literal."""
    start = None
    for i, line in enumerate(lines):
        if PY_SECTIONS_ANCHOR in line and "=" in line:
            start = i
            break
    if start is None:
        raise SystemExit(
            f"{PY_CONFIG.name}: anchor {PY_SECTIONS_ANCHOR} not found"
        )

    keys: Set[str] = set()
    # Scan forward until the closing `)` of the tuple. Each entry begins
    # with `(` at the start of a stripped line.
    for i in range(start + 1, len(lines)):
        line = lines[i]
        # Stop at the outer `)` of the tuple literal (a line that is just
        # `)` after the entries — the inner entry tuples close with `),`).
        stripped = line.strip()
        if stripped == ")":
            break
        m = PY_KEY_RE.match(line)
        if m:
            keys.add(m.group(1))
    return keys


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #14 / J-STAGE3-CONSISTENCY.G8 GNC readiness parity gate"
    )
    parser.add_argument("--report", action="store_true",
                        help="Advisory mode (always exit 0)")
    parser.add_argument("--json", action="store_true",
                        help="Machine-readable output")
    args = parser.parse_args()

    ts_lines = _read_lines(TS_STORE)
    py_lines = _read_lines(PY_CONFIG)

    ts_server, ts_ui_only = _parse_ts(ts_lines)
    py_keys = _parse_py(py_lines)

    only_in_ts = sorted(ts_server - py_keys)
    only_in_py = sorted(py_keys - ts_server)

    result = {
        "ts_server_sections": sorted(ts_server),
        "ts_ui_only_sections": sorted(ts_ui_only),
        "py_sections": sorted(py_keys),
        "only_in_ts": only_in_ts,
        "only_in_py": only_in_py,
        "drift": bool(only_in_ts or only_in_py),
    }

    if args.json:
        print(json.dumps(result, indent=2))
    elif not result["drift"]:
        print(
            f"✅ GNC readiness parity gate — TS server sections ≡ Python sections "
            f"({len(ts_server)} sections: {', '.join(sorted(ts_server))})"
        )
        if ts_ui_only:
            print(
                f"   UI-only sections (TS): {', '.join(sorted(ts_ui_only))} "
                f"(intentionally absent on the Python side — stripped from "
                f"the validate POST body in `stripNavigationRunWireFields`)"
            )
    else:
        print()
        print("=" * 70)
        print("  GNC readiness parity gate — drift detected")
        print("=" * 70)
        if only_in_ts:
            print(
                f"\n  ✗ Sections declared `kind: 'server'` in TS but MISSING from "
                f"Python `_GNC_READINESS_SECTIONS`:\n"
                f"      {', '.join(only_in_ts)}"
            )
        if only_in_py:
            print(
                f"\n  ✗ Sections in Python `_GNC_READINESS_SECTIONS` but MISSING "
                f"from TS `GNC_READINESS_SECTIONS` (kind: 'server'):\n"
                f"      {', '.join(only_in_py)}"
            )
        print()
        print("  Fix: add the missing entries to BOTH sides:")
        print(f"    TS: {TS_STORE.relative_to(REPO)}")
        print(f"    Py: {PY_CONFIG.relative_to(REPO)}")
        print(
            "  If the new field is run-wire-only (stripped from the validate "
            "body), declare it as `kind: 'ui-only'` in TS so it stays UI-only."
        )
        print()

    if result["drift"] and not args.report:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
