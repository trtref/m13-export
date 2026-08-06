#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-R31-Page12-physical-envelope — Rule #32 Physical Envelope CI gate.

Reads `docs/system/PHYSICAL_ENVELOPE.yaml` and verifies for every entry:

  1. Schema completeness — required fields (id, quantity, units, min,
     max, dal, rationale, citation, enforced_in) are present and well-
     typed; bounds are finite + ordered (min < max); dal ∈ {A,B,C,D}.
  2. Live bound parity — for each `enforced_in[*]`, the file exists AND
     the `pattern` substring (or regex) appears within ±5 lines of
     `location`. This catches the F26 fault class where the Vue clamp
     or Pydantic bound silently drifts from the canonical value.
  3. Consumer reachability — for each `consumer_in[*]`, the file path
     exists (symbol-level resolution is the J-R7.19.1 expansion).
  4. C++ assertion tracker integrity — when `cpp_assertion: null`, the
     `tracker_id` MUST appear in `docs/system/MOCK_DEBT.yaml` entries
     so the deferral is auditable (no orphan TODOs). When
     `cpp_assertion: file:line` is set, the file must exist and the
     referenced line must contain an assertion-like pattern.
  5. Bound monotonicity — min must be < max; both must be finite.

Why this gate matters: Rule #32 was founded 2026-05-24 after the
Ariane 5 Flight 501 post-mortem. The failure root cause was a value
that was numerically valid (not NaN, not Inf) and dimensionally
correct, but physically outside the system's design envelope. Vue
clamps + Pydantic bounds catch the value at the boundary; this
registry + gate ensure the bounds themselves stay consistent across
the layers and carry physical justification (no arbitrary numbers).

The gate is intentionally lenient for the J-R31 founding scope (4
Page 1.2 entries). Full enforcement — including the C++ assertion
sweep across nav/gnc/dynamics — expands in J-R7.19.1, scheduled in
the rule's own Enforcement section.

Usage:
  python3 tools/check_physical_envelope.py
  python3 tools/check_physical_envelope.py --json
  python3 tools/check_physical_envelope.py --strict      # exit 1 on any drift

Output: zero-issue ⇒ exit 0 + "Rule #32 physical envelope gate ✅".
        any drift  ⇒ exit 1 + per-issue diagnostic.

@req SR-DSN-RULE32-GATE-001 Rule #32 CI gate
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Iterable

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML not installed. `pip install pyyaml`.", file=sys.stderr)
    sys.exit(2)

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parents[1]
ENVELOPE_YAML = REPO_ROOT / "docs" / "system" / "PHYSICAL_ENVELOPE.yaml"
MOCK_DEBT_YAML = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

VALID_DALS = frozenset({"A", "B", "C", "D"})
LINE_WINDOW = 5  # ±5 lines around `location` to grep for `pattern`

REQUIRED_TOP_LEVEL = frozenset({
    "id", "quantity", "units", "min", "max", "dal",
    "rationale", "citation", "enforced_in",
})
REQUIRED_ENFORCED_FIELDS = frozenset({"file", "layer", "location", "pattern"})
REQUIRED_CONSUMER_FIELDS = frozenset({"file", "layer", "location"})


@dataclasses.dataclass
class Issue:
    entry_id: str
    kind: str
    detail: str


# ──────────────────────────────────────────────────────────────────────
# MOCK_DEBT cross-reference helper (mirrors check_runtime_reachability)
# ──────────────────────────────────────────────────────────────────────
def _load_mock_debt_ids() -> set[str]:
    if not MOCK_DEBT_YAML.is_file():
        return set()
    try:
        raw = load_mock_debt(MOCK_DEBT_YAML, include_archive=True)
    except (OSError, ValueError):
        return set()
    out: set[str] = set()
    if not isinstance(raw, dict):
        return out
    entries = raw.get("entries", [])
    if not isinstance(entries, list):
        return out
    for entry in entries:
        if isinstance(entry, dict) and "id" in entry:
            out.add(str(entry["id"]))
    return out


# ──────────────────────────────────────────────────────────────────────
# File / pattern helpers
# ──────────────────────────────────────────────────────────────────────
def _parse_location_line(location: str) -> int | None:
    """Extract the trailing `:<line>` from a `symbol:line` location."""
    m = re.search(r":(\d+)\s*$", location)
    if not m:
        return None
    return int(m.group(1))


def _file_exists(rel: str) -> Path | None:
    p = (REPO_ROOT / rel).resolve()
    return p if p.is_file() else None


def _grep_pattern_near_line(
    path: Path,
    pattern: str,
    target_line: int | None,
) -> bool:
    """Return True when `pattern` (treated as a regex, falling back to
    substring) appears within ±LINE_WINDOW of `target_line` in `path`.
    When `target_line` is None, search the whole file (slower but more
    forgiving for line-anchor drift).
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    if target_line is None:
        haystack = "\n".join(lines)
    else:
        # 1-indexed → 0-indexed slice.
        lo = max(0, target_line - 1 - LINE_WINDOW)
        hi = min(len(lines), target_line + LINE_WINDOW)
        haystack = "\n".join(lines[lo:hi])

    # Regex first (the YAML allows patterns like 'gt=0.0,\s*\n?\s*le=30.0'
    # for multiline Pydantic Field declarations); fall back to literal
    # substring on regex compile failure.
    try:
        if re.search(pattern, haystack, re.MULTILINE):
            return True
    except re.error:
        pass
    return pattern in haystack


def _extract_pydantic_bounds(pattern: str) -> tuple[float | None, float | None]:
    """Parse a Pydantic ``Field`` pattern and pull the (lower, upper) bound
    pair if present.

    Recognises both inclusive (``ge=``, ``le=``) and exclusive (``gt=``,
    ``lt=``) constraint forms. Returns ``(None, None)`` when neither is
    present (defensive — non-Pydantic patterns like Vue ``clamp(...)``
    fall through silently).

    Used by :func:`audit_entries` to enforce numeric parity between the
    Pydantic Field bound and the registry ``min``/``max`` — closing the
    Gap C defense-in-depth hole where ``gt=0.0`` slipped sub-registry
    values past the wire (J-R7.31.11, 2026-05-24).
    """
    lo: float | None = None
    hi: float | None = None
    m_lo = re.search(r"\b(?:ge|gt)\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)", pattern)
    if m_lo:
        try:
            lo = float(m_lo.group(1))
        except ValueError:
            lo = None
    m_hi = re.search(r"\b(?:le|lt)\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)", pattern)
    if m_hi:
        try:
            hi = float(m_hi.group(1))
        except ValueError:
            hi = None
    return lo, hi


def _line_contains_assertion(path: Path, line_no: int) -> bool:
    """Return True when `line_no` (1-indexed) of `path` contains an
    assertion-like construct (JIHAD_ASSERT, JIHAD_THROW_OR_TRAP,
    JIHAD_VERIFY, `assert(`, `static_assert(`, `if (...) throw`).
    Used to validate `cpp_assertion: file:line` entries.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    # Allow ±2 lines for multi-line assertions split by formatter.
    lo = max(0, line_no - 1 - 2)
    hi = min(len(lines), line_no + 2)
    chunk = "\n".join(lines[lo:hi])
    return bool(re.search(
        r"\b(JIHAD_(ASSERT|THROW_OR_TRAP|VERIFY)|static_assert|assert\(|throw\b)",
        chunk,
    ))


# ──────────────────────────────────────────────────────────────────────
# Main audit
# ──────────────────────────────────────────────────────────────────────
def audit_entries(entries: Iterable[dict]) -> list[Issue]:
    issues: list[Issue] = []
    known_debt_ids = _load_mock_debt_ids()

    for entry in entries:
        if not isinstance(entry, dict):
            issues.append(Issue(
                "(non-dict)", "shape", "entry is not a mapping",
            ))
            continue
        eid = str(entry.get("id") or "(missing-id)")

        # ── schema completeness ──────────────────────────────────────
        missing = REQUIRED_TOP_LEVEL - set(entry.keys())
        if missing:
            issues.append(Issue(eid, "schema_incomplete", (
                f"missing required field(s): {sorted(missing)}"
            )))
            # Continue — partial entries can still be audited for the
            # fields they do have.

        # ── dal validity ─────────────────────────────────────────────
        dal = entry.get("dal")
        if dal not in VALID_DALS:
            issues.append(Issue(eid, "dal_invalid", (
                f"dal={dal!r} not in {sorted(VALID_DALS)}"
            )))

        # ── rationale non-empty (Rule #32 demands physical justification) ──
        rationale = entry.get("rationale", "")
        if not isinstance(rationale, str) or not rationale.strip():
            issues.append(Issue(eid, "rationale_empty", (
                "rationale must be a non-empty string (Rule #32 demands "
                "physical justification, not arbitrary numbers)"
            )))

        citation = entry.get("citation", "")
        if not isinstance(citation, str) or not citation.strip():
            issues.append(Issue(eid, "citation_empty", (
                "citation must be a non-empty string (paper / textbook / "
                "spec / fleet inventory reference)"
            )))

        # ── bound monotonicity + finiteness ──────────────────────────
        lo_v = entry.get("min")
        hi_v = entry.get("max")
        for name, v in (("min", lo_v), ("max", hi_v)):
            if not isinstance(v, (int, float)):
                issues.append(Issue(eid, "bound_type", (
                    f"{name}={v!r} must be a number"
                )))
            elif not math.isfinite(float(v)):
                issues.append(Issue(eid, "bound_non_finite", (
                    f"{name}={v!r} must be finite"
                )))
        if (
            isinstance(lo_v, (int, float)) and isinstance(hi_v, (int, float))
            and math.isfinite(float(lo_v)) and math.isfinite(float(hi_v))
            and float(lo_v) >= float(hi_v)
        ):
            issues.append(Issue(eid, "bound_inverted", (
                f"min={lo_v} must be < max={hi_v}"
            )))

        # ── enforced_in: each entry shape + live bound parity ────────
        enforced = entry.get("enforced_in", [])
        if not isinstance(enforced, list) or not enforced:
            issues.append(Issue(eid, "enforced_in_missing", (
                "enforced_in must be a non-empty list of "
                "{file, layer, location, pattern} mappings"
            )))
        else:
            for idx, ein in enumerate(enforced):
                if not isinstance(ein, dict):
                    issues.append(Issue(
                        eid, "enforced_in_shape",
                        f"enforced_in[{idx}] must be a mapping",
                    ))
                    continue
                missing_fields = REQUIRED_ENFORCED_FIELDS - set(ein.keys())
                if missing_fields:
                    issues.append(Issue(
                        eid, "enforced_in_fields_missing",
                        f"enforced_in[{idx}] missing: {sorted(missing_fields)}",
                    ))
                    continue
                f_rel = str(ein["file"])
                p = _file_exists(f_rel)
                if p is None:
                    issues.append(Issue(
                        eid, "enforced_in_file_missing",
                        f"enforced_in[{idx}].file {f_rel!r} not found",
                    ))
                    continue
                location = str(ein["location"])
                pattern = str(ein["pattern"])
                line = _parse_location_line(location)
                # J-R7.59 — line anchors are HINTS, not hard constraints.
                # A `location: Symbol:NNN` anchor drifts whenever the source
                # is edited ABOVE the field, so the registry line numbers fall
                # tens of lines behind over time → chronic false-RED even
                # though the bound is still present + correct. Search the
                # ±LINE_WINDOW window around the hint FIRST (precise when the
                # line is current), then fall back to a whole-file search
                # before reporting drift, so a stale line number ALONE never
                # fails the gate — only a genuinely-absent bound does. Mirrors
                # the symbol-resolution hardening J-R7.57 applied to the
                # sibling check_runtime_reachability gate. The numeric
                # bound-parity check below still pins the actual value.
                found = _grep_pattern_near_line(p, pattern, line)
                if not found and line is not None:
                    found = _grep_pattern_near_line(p, pattern, None)
                if not found:
                    issues.append(Issue(
                        eid, "enforced_in_pattern_missing",
                        f"enforced_in[{idx}]: pattern {pattern!r} not "
                        f"found near {location!r} in {f_rel} "
                        f"(±{LINE_WINDOW} lines or whole-file). Check that "
                        f"the bound hasn't drifted from the registry value.",
                    ))

                # ── J-R7.31.11 — Pydantic bound numeric parity ────────
                #
                # For Pydantic-layer enforcements, parse the ge/gt/le/lt
                # constraints out of the pattern and verify them against
                # the registry's ``min`` / ``max``. Two policies:
                #
                #   * ``pydantic_run_path`` — must match registry EXACTLY
                #     on both bounds. The runtime is the canonical
                #     envelope, so any drift here lets out-of-band data
                #     reach the C++ side.
                #   * ``pydantic_save_path`` — min must match registry
                #     exactly (defense-in-depth at save time). Max may
                #     be wider than registry on purpose: the wizard
                #     accepts WIP drafts that exceed the current
                #     runtime envelope so the operator never loses
                #     authored work. Tighter-than-registry max here
                #     would silently truncate values the runtime would
                #     accept — that drift still fires.
                #
                # This catches the Gap C class of drift where the
                # pattern still grep-matches but the number itself has
                # slipped (e.g. someone tightens ``le=50.0`` to
                # ``le=40.0`` on the Pydantic side without touching the
                # registry, or — the founding instance — leaves
                # ``gt=0.0`` after the registry adopted a positive
                # ``min``).
                layer = str(ein.get("layer", ""))
                if layer.startswith("pydantic"):
                    pyd_lo, pyd_hi = _extract_pydantic_bounds(pattern)
                    if pyd_lo is None and pyd_hi is None:
                        issues.append(Issue(
                            eid, "pydantic_bounds_unparseable",
                            f"enforced_in[{idx}] layer={layer!r}: "
                            f"pattern {pattern!r} carries no parseable "
                            f"ge=/gt=/le=/lt= constraint. The bound-"
                            f"parity check requires at least one.",
                        ))
                    else:
                        # Min: BOTH layers must match registry exactly.
                        if pyd_lo is not None and pyd_lo != lo_v:
                            issues.append(Issue(
                                eid, "pydantic_min_drift",
                                f"enforced_in[{idx}] layer={layer!r}: "
                                f"pattern lower bound {pyd_lo} != "
                                f"registry min {lo_v}. Update the "
                                f"Pydantic Field constraint to match "
                                f"the canonical value (or the registry "
                                f"if the physics envelope changed).",
                            ))
                        # Max: run path = exact; save path = may be
                        # wider (>=) but never tighter than registry.
                        if pyd_hi is not None:
                            if layer == "pydantic_save_path":
                                if pyd_hi < hi_v:
                                    issues.append(Issue(
                                        eid, "pydantic_max_save_too_tight",
                                        f"enforced_in[{idx}] layer="
                                        f"{layer!r}: pattern upper bound "
                                        f"{pyd_hi} < registry max {hi_v}. "
                                        f"Save path may be wider than "
                                        f"the runtime envelope (to allow "
                                        f"WIP drafts) but it must never "
                                        f"reject values the runtime "
                                        f"would accept.",
                                    ))
                            else:
                                if pyd_hi != hi_v:
                                    issues.append(Issue(
                                        eid, "pydantic_max_drift",
                                        f"enforced_in[{idx}] layer="
                                        f"{layer!r}: pattern upper bound "
                                        f"{pyd_hi} != registry max "
                                        f"{hi_v}. Update the Pydantic "
                                        f"Field constraint to match.",
                                    ))

        # ── consumer_in: file existence (symbol resolution deferred) ──
        consumers = entry.get("consumer_in", []) or []
        if not isinstance(consumers, list):
            issues.append(Issue(eid, "consumer_in_shape", (
                "consumer_in must be a list of {file, layer, location} "
                "mappings (may be empty for terminal entries)"
            )))
        else:
            for idx, cin in enumerate(consumers):
                if not isinstance(cin, dict):
                    issues.append(Issue(
                        eid, "consumer_in_shape",
                        f"consumer_in[{idx}] must be a mapping",
                    ))
                    continue
                missing_fields = REQUIRED_CONSUMER_FIELDS - set(cin.keys())
                if missing_fields:
                    issues.append(Issue(
                        eid, "consumer_in_fields_missing",
                        f"consumer_in[{idx}] missing: {sorted(missing_fields)}",
                    ))
                    continue
                if _file_exists(str(cin["file"])) is None:
                    issues.append(Issue(
                        eid, "consumer_in_file_missing",
                        f"consumer_in[{idx}].file {cin['file']!r} not found",
                    ))

        # ── cpp_assertion vs tracker_id cross-doc integrity ──────────
        cpp_assert = entry.get("cpp_assertion")
        tracker = entry.get("tracker_id")
        if cpp_assert is None:
            # Deferred — must have an audit trail.
            if not tracker:
                issues.append(Issue(eid, "tracker_missing", (
                    "cpp_assertion is null but tracker_id is empty — "
                    "Rule #32 requires every deferred C++ enforcement to "
                    "point at a MOCK_DEBT entry for auditability"
                )))
            elif str(tracker) not in known_debt_ids:
                issues.append(Issue(eid, "tracker_not_found", (
                    f"tracker_id={tracker!r} does not appear in "
                    f"docs/system/MOCK_DEBT.yaml entries"
                )))
        else:
            # Live assertion — verify it points at real code.
            assert_ref = str(cpp_assert)
            if ":" not in assert_ref:
                issues.append(Issue(eid, "cpp_assertion_shape", (
                    f"cpp_assertion {assert_ref!r} must be `file:line`"
                )))
            else:
                f_part, l_part = assert_ref.rsplit(":", 1)
                p = _file_exists(f_part)
                if p is None:
                    issues.append(Issue(eid, "cpp_assertion_file_missing", (
                        f"cpp_assertion file {f_part!r} not found"
                    )))
                else:
                    try:
                        line_no = int(l_part)
                    except ValueError:
                        issues.append(Issue(eid, "cpp_assertion_line", (
                            f"cpp_assertion line {l_part!r} is not an integer"
                        )))
                    else:
                        if not _line_contains_assertion(p, line_no):
                            issues.append(Issue(
                                eid, "cpp_assertion_pattern_missing",
                                f"cpp_assertion {assert_ref}: no assertion-"
                                f"like construct (JIHAD_ASSERT / "
                                f"JIHAD_THROW_OR_TRAP / static_assert / "
                                f"assert / throw) found at line {line_no} "
                                f"(±2). Either the assertion was removed "
                                f"or the line anchor drifted.",
                            ))

        # ── waiver cross-doc integrity ──────────────────────────────
        waiver = entry.get("waiver")
        if waiver and str(waiver) not in known_debt_ids:
            issues.append(Issue(eid, "waiver_not_found", (
                f"waiver={waiver!r} does not appear in "
                f"docs/system/MOCK_DEBT.yaml entries"
            )))

    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json", action="store_true",
        help="emit a JSON drift report",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help="exit non-zero on warnings too (default: only on hard errors)",
    )
    _ = parser.parse_args()

    if not ENVELOPE_YAML.is_file():
        print(
            f"ERROR: registry not found at {ENVELOPE_YAML}",
            file=sys.stderr,
        )
        return 2
    raw = yaml.safe_load(ENVELOPE_YAML.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        print(
            f"ERROR: {ENVELOPE_YAML} top-level must be a mapping",
            file=sys.stderr,
        )
        return 2
    entries = raw.get("entries", [])
    if not isinstance(entries, list):
        print(
            f"ERROR: {ENVELOPE_YAML} `entries` must be a list",
            file=sys.stderr,
        )
        return 2

    issues = audit_entries(entries)
    args = parser.parse_args()

    if args.json:
        print(json.dumps(
            [dataclasses.asdict(i) for i in issues],
            indent=2,
        ))
    elif not issues:
        print("Rule #32 physical envelope gate ✅ — no drift detected.")
        print(f"  entries checked: {len(entries)}")
    else:
        print(f"Rule #32 physical envelope drift: {len(issues)} issue(s)")
        for i in issues:
            print(f"  - [{i.entry_id}] {i.kind}: {i.detail}")

    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
