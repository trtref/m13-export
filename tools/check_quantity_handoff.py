#!/usr/bin/env python3
"""check_quantity_handoff.py — Rule #41 / J-R7.RULE41.1 CI gate.

Founded after the launch-angle → pitch-program discontinuity (F36): the
operator sets a launch pitch angle on Stage 2.3 (it seeds only the t=0
initial-condition quaternion), while the boost pitch program holds a
hardcoded 45 deg and ignores it. Each side is independently "wired"
(Rule #16) and passes its own single-page round-trip inspection
(Rule #31), but the HANDOFF of the shared physical quantity (vehicle
pitch attitude) between Stage 2.3 and Stage 3.3 was unowned — a physical
discontinuity nobody checked.

This gate reads `docs/system/QUANTITY_HANDOFF.yaml` — the registry of every
physical quantity that is established by one feature/stage and re-commanded
by another connected feature/stage — and enforces:

  1. Schema completeness — every required key present.
  2. Anti-drift — the declared establisher/commander files + `file::symbol`
     anchors actually exist (so a refactor that moves either endpoint trips
     the gate instead of silently rotting the registry).
  3. status: discontinuous ⇒ requires `tracker` (MOCK_DEBT id) +
     `remove_by_session` — a discontinuity may exist, but never SILENTLY.
  4. status: continuous    ⇒ requires `handoff_evidence` (the test / code
     link proving the establisher's value flows into the commander).

It cannot PROVE physical continuity statically (continuity is a runtime
property), so — like the Rule #37 input-derived-physics gate — its job is
to force every shared-quantity handoff to be REGISTERED and CLASSIFIED.
A discontinuous handoff is resolved by wiring the establisher's value into
the commander (and flipping the entry to `continuous` + evidence), or by
keeping the MOCK_DEBT tracker until the scheduled fix session.

Exit codes:
    0 — registry valid (no violations), or --report
    1 — violations (default blocking, or --strict)

Usage:
    python3 tools/check_quantity_handoff.py            # blocking (CI)
    python3 tools/check_quantity_handoff.py --report   # advisory (exit 0)
    python3 tools/check_quantity_handoff.py --json

@req SR-RULE41-GATE-001 (J-R7.RULE41.1 — Rule #41 physical-quantity handoff)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

REGISTRY_REL = "docs/system/QUANTITY_HANDOFF.yaml"

REQUIRED_TOP = ("id", "quantity", "establisher", "commander", "status")
REQUIRED_ESTABLISHER = ("stage", "ui", "wire_field", "consumer")
REQUIRED_COMMANDER = ("stage", "ui", "backend", "commanded")
VALID_STATUS = ("continuous", "discontinuous")

# J-STAGE3-CONSISTENCY.RULE41-EXT (2026-06-04) — Rule #41 was widened from
# "physical quantity only" to "any operator-commanded quantity" via Rule #24
# open-closed extension. The optional `kind:` field lets each handoff entry
# classify itself; backward-compatible default is `physical_quantity` so every
# entry authored before this extension stays valid without edit.
#
#   physical_quantity              — the founding F36 pattern (launch-angle →
#                                    pitch-program, mass, velocity, target pose
#                                    etc.). Used by the 5 founding entries.
#   ux_state_handoff               — operator decision on page N silently makes
#                                    feature on page M inert (G7: sensor matrix
#                                    on Page 3.1 ↔ nav backend on Page 3.2).
#   physical_architecture_coupling — architecture choice (propulsion, controller,
#                                    actuator) nullifies a commanded value on
#                                    another page (G9: cruise altitude on
#                                    Page 3.3 ↔ propulsion.kind in Stage 1.3 —
#                                    rocket cannot hold a cruise altitude
#                                    because it lacks throttle).
#
# `kind` is OPTIONAL — when omitted, the gate treats the entry as
# `physical_quantity` so the 5 pre-extension entries remain valid without
# touching them. Adding the field for new entries is the documentation
# half of Rule #41's widened scope.
VALID_KINDS = (
    "physical_quantity",
    "ux_state_handoff",
    "physical_architecture_coupling",
)
DEFAULT_KIND = "physical_quantity"


def _anchor_error(root: Path, anchor: str, field: str) -> str | None:
    """Return an error string if a `path` or `path::symbol` anchor is missing.

    A bare path is checked for existence; a `path::symbol` anchor additionally
    requires the literal symbol to appear in the file (anti-drift).
    """
    file_part, _, symbol = anchor.partition("::")
    fpath = root / file_part.strip()
    if not fpath.is_file():
        return f"{field}: file not found — {file_part.strip()}"
    if symbol:
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return f"{field}: cannot read {file_part.strip()} ({type(exc).__name__})"
        if symbol.strip() not in text:
            return (f"{field}: symbol '{symbol.strip()}' not found in "
                    f"{file_part.strip()}")
    return None


def validate_entry(entry: dict, root: Path, seen_ids: set[str]) -> list[str]:
    errs: list[str] = []
    eid = entry.get("id", "<missing-id>")

    for key in REQUIRED_TOP:
        if key not in entry or entry[key] in (None, ""):
            errs.append(f"[{eid}] missing required key: {key}")

    if not isinstance(eid, str) or not eid:
        return errs  # cannot continue without a usable id
    if eid in seen_ids:
        errs.append(f"[{eid}] duplicate id")
    seen_ids.add(eid)

    status = entry.get("status")
    if status not in VALID_STATUS:
        errs.append(f"[{eid}] status must be one of {VALID_STATUS}; got {status!r}")

    # J-STAGE3-CONSISTENCY.RULE41-EXT: `kind:` is optional but must be a
    # known value when present. Missing ⇒ treated as `physical_quantity`
    # (backward-compatible with the 5 founding entries).
    if "kind" in entry and entry["kind"] is not None:
        if entry["kind"] not in VALID_KINDS:
            errs.append(
                f"[{eid}] kind must be one of {VALID_KINDS}; "
                f"got {entry['kind']!r}"
            )

    est = entry.get("establisher")
    if isinstance(est, dict):
        for key in REQUIRED_ESTABLISHER:
            if key not in est or est[key] in (None, ""):
                errs.append(f"[{eid}] establisher missing key: {key}")
        if est.get("ui"):
            e = _anchor_error(root, str(est["ui"]), f"[{eid}] establisher.ui")
            if e:
                errs.append(e)
        if est.get("consumer"):
            e = _anchor_error(root, str(est["consumer"]),
                              f"[{eid}] establisher.consumer")
            if e:
                errs.append(e)
    else:
        errs.append(f"[{eid}] establisher must be a mapping")

    cmd = entry.get("commander")
    if isinstance(cmd, dict):
        for key in REQUIRED_COMMANDER:
            if key not in cmd or cmd[key] in (None, ""):
                errs.append(f"[{eid}] commander missing key: {key}")
        if cmd.get("ui"):
            e = _anchor_error(root, str(cmd["ui"]), f"[{eid}] commander.ui")
            if e:
                errs.append(e)
        if cmd.get("backend"):
            e = _anchor_error(root, str(cmd["backend"]),
                              f"[{eid}] commander.backend")
            if e:
                errs.append(e)
    else:
        errs.append(f"[{eid}] commander must be a mapping")

    if status == "discontinuous":
        if not entry.get("tracker"):
            errs.append(f"[{eid}] status=discontinuous requires a `tracker` "
                        f"(MOCK_DEBT id) — no SILENT discontinuity (Rule #41)")
        if not entry.get("remove_by_session"):
            errs.append(f"[{eid}] status=discontinuous requires "
                        f"`remove_by_session` (J-RX.Y.Z)")
    elif status == "continuous":
        if not entry.get("handoff_evidence"):
            errs.append(f"[{eid}] status=continuous requires `handoff_evidence` "
                        f"(the test / code link proving the value flows)")

    return errs


def scan(root: Path) -> tuple[list[str], int]:
    """Return (errors, entry_count)."""
    reg = root / REGISTRY_REL
    if not reg.is_file():
        return ([f"registry not found: {REGISTRY_REL}"], 0)
    if yaml is None:
        return (["PyYAML not available — cannot parse the registry"], 0)
    try:
        data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return ([f"registry YAML parse error: {exc}"], 0)

    handoffs = data.get("handoffs")
    if handoffs is None:
        return (["registry missing top-level `handoffs:` list"], 0)
    if not isinstance(handoffs, list):
        return (["`handoffs` must be a list"], 0)

    errs: list[str] = []
    seen: set[str] = set()
    for entry in handoffs:
        if not isinstance(entry, dict):
            errs.append(f"handoff entry must be a mapping; got {type(entry).__name__}")
            continue
        errs.extend(validate_entry(entry, root, seen))
    return (errs, len(handoffs))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #41 physical-quantity handoff continuity checker")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--report", action="store_true",
                        help="Advisory: print but exit 0")
    parser.add_argument("--strict", action="store_true",
                        help="Blocking (default): exit 1 on any violation")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    errs, count = scan(root)

    if args.json:
        import json
        print(json.dumps({"errors": errs, "handoff_count": count},
                         indent=2, ensure_ascii=False))
    elif errs:
        print(f"\n{'=' * 70}")
        print(f"  Rule #41 Physical-Quantity Handoff — {len(errs)} violation(s)")
        print(f"{'=' * 70}\n")
        for e in errs:
            print(f"  ✗ {e}")
        print()
        print("  Fix: register/repair the handoff in docs/system/"
              "QUANTITY_HANDOFF.yaml.")
        print("  A discontinuous handoff needs `tracker` + `remove_by_session`;")
        print("  a continuous one needs `handoff_evidence`. Drifted anchors")
        print("  mean the establisher/commander moved — update the registry.")
        print()
    else:
        print(f"✅ Rule #41 Physical-Quantity Handoff: {count} handoff(s) "
              f"registered, all valid.")

    if errs and not args.report:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
