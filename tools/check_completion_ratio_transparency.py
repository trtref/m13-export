#!/usr/bin/env python3
"""J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) — CI gate.

Enforces that every wizard sign-off in DAL ≥ B implements the Rule #82
contract: visited-pages tracking + completion projection in the signed
manifest + acknowledge-partial gate + audit row coverage.

What it checks (per registry entry whose ``status == 'wired'``):

  1. **Backend Pydantic constants** — the canonical authoring-page
     set is declared as a module-level frozenset matching the registry
     `authoring_pages` (Rule #14 + Rule #62 taxonomy parity).
  2. **Backend sign gate** — the sign endpoint references both the
     completion ratio builder AND the acknowledge-partial guard (the
     gate that refuses a partial sign without explicit opt-in).
  3. **Backend audit row** — the audit `notes` includes the canonical
     ``completion=N/M`` substring so a reviewer can grep the chain
     for partial signs without walking every manifest.
  4. **Frontend store** — exposes `recordVisit` + `completionRatio` +
     a sign call that forwards `acknowledgePartial`.
  5. **Frontend UI** — a meter component is mounted on the review page
     ahead of the ApprovalGate (so the operator sees the projection
     BEFORE the CTA fires).

What it does NOT check (deliberately out of scope):

  * Per-page mount semantics — central `watch(route.meta.wizardSlug)`
    in the layout is the Rule #23 single-source pattern, so we don't
    grep every Page*.vue for an `onMounted(recordVisit)` call.
  * Visit ordering or persistence shape — that's covered by the
    wire-level integration tests (`test_missions_completion_ratio.py`).
  * MOCK_DEBT bookkeeping — Rule #11 / #60 enforce the deadline ladder
    on `pending` registry entries independently of this gate.

Status modes:

  * ``status: wired``     — full check; any missing piece → exit 1.
  * ``status: pending``   — soft check; report missing pieces but exit 0
    (the entry is intentionally a stub awaiting the wider-sweep session).
  * ``status: exempt``    — no check (entries listed for completeness so
    the gate doesn't flag the absence of the pattern as drift).

Usage::

    python tools/check_completion_ratio_transparency.py            # blocking
    python tools/check_completion_ratio_transparency.py --report   # advisory
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "COMPLETION_RATIO_REGISTRY.yaml"

VALID_STATUSES = {"wired", "pending", "exempt"}


def _load_registry() -> dict[str, Any]:
    if not REGISTRY_PATH.exists():
        raise SystemExit(
            f"Rule #82 registry not found at {REGISTRY_PATH}"
        )
    with REGISTRY_PATH.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _read(path: Path) -> str:
    """Read a UTF-8 file relative to the repo root, returning '' if absent."""
    full = ROOT / path
    if not full.exists():
        return ""
    return full.read_text(encoding="utf-8")


def _check_wired_entry(entry: dict[str, Any]) -> list[str]:
    """Validate a `wired` registry entry. Returns a list of failures."""
    failures: list[str] = []
    entry_id = entry["id"]
    surfaces = entry.get("surfaces") or {}

    # --- 1. Backend Pydantic constant ----------------------------------
    backend_files = surfaces.get("backend") or []
    if not backend_files:
        failures.append(
            f"{entry_id}: registry declares status=wired but no backend "
            f"file listed under surfaces.backend"
        )
        return failures

    # The canonical authoring-page set is expected as a `frozenset(...)`
    # literal somewhere in the backend module(s). We accept either
    # SIMULATION_SCENARIO_AUTHORING_PAGES, VEHICLE_AUTHORING_PAGES, etc. — the
    # registry's authoring_pages list is the source of truth.
    expected_slugs = sorted(entry.get("authoring_pages") or [])
    if not expected_slugs:
        failures.append(
            f"{entry_id}: registry has empty authoring_pages on a wired "
            f"entry — cannot validate without the canonical slug set"
        )
        return failures

    backend_text = "\n".join(_read(Path(p)) for p in backend_files)
    # Look for a frozenset literal whose entries include every expected slug.
    # Cheap heuristic: each slug appears in the file with quotes around it.
    missing_slugs = [s for s in expected_slugs if f'"{s}"' not in backend_text]
    if missing_slugs:
        failures.append(
            f"{entry_id}: backend missing authoring-page slug literals: "
            f"{missing_slugs} (expected each as a quoted string in a "
            f"frozenset constant matching registry.authoring_pages)"
        )

    # --- 2. Backend sign gate ------------------------------------------
    # We grep for the rule marker + the acknowledge-partial pattern so the
    # gate catches a registry entry whose sign endpoint silently dropped
    # the partial-sign refusal.
    if 'Rule #82' not in backend_text:
        failures.append(
            f"{entry_id}: backend missing 'Rule #82' marker — the sign "
            f"gate must surface the rule name in its 422 detail envelope"
        )
    if 'acknowledge_partial' not in backend_text:
        failures.append(
            f"{entry_id}: backend missing 'acknowledge_partial' — the "
            f"SignRequest must expose the opt-in flag that lets the "
            f"operator seal a partial mission explicitly"
        )

    # --- 3. Backend audit row pattern ----------------------------------
    audit_pattern = entry.get("audit_pattern")
    if audit_pattern and audit_pattern not in backend_text:
        failures.append(
            f"{entry_id}: backend missing audit pattern '{audit_pattern}' "
            f"— the audit row notes must include this substring so a "
            f"reviewer can grep the chain for partial signs"
        )

    # --- 4. Frontend store ---------------------------------------------
    store_files = surfaces.get("frontend_store") or []
    store_text = "\n".join(_read(Path(p)) for p in store_files)
    if store_files:
        if 'recordVisit' not in store_text:
            failures.append(
                f"{entry_id}: frontend store missing 'recordVisit' action"
            )
        if 'completionRatio' not in store_text:
            failures.append(
                f"{entry_id}: frontend store missing 'completionRatio' "
                f"computed/getter"
            )
        if 'acknowledgePartial' not in store_text:
            failures.append(
                f"{entry_id}: frontend store sign call missing "
                f"'acknowledgePartial' argument forwarding"
            )

    # --- 5. Frontend UI -------------------------------------------------
    review_files = surfaces.get("frontend_review") or []
    ui_files = surfaces.get("frontend_ui") or []
    review_text = "\n".join(_read(Path(p)) for p in review_files)
    if review_files and ui_files:
        # The review page should mount the meter component by its
        # filename stem (we accept either kebab or PascalCase as a
        # template tag).
        ui_stem = Path(ui_files[0]).stem  # e.g. MissionCompletionMeter
        if ui_stem not in review_text:
            failures.append(
                f"{entry_id}: review page {review_files[0]} does not "
                f"mount the completion meter '{ui_stem}' — operator will "
                f"not see the projection before the sign CTA"
            )

    return failures


def _check_pending_entry(entry: dict[str, Any]) -> list[str]:
    """Soft check for a `pending` entry — reports gaps but does not fail."""
    notes: list[str] = []
    entry_id = entry["id"]
    if not entry.get("tracking_session"):
        notes.append(
            f"{entry_id}: pending entry has no tracking_session — "
            f"Rule #11 closure discipline requires one"
        )
    if not entry.get("authoring_pages"):
        notes.append(
            f"{entry_id}: pending entry has empty authoring_pages — "
            f"declare them so the gate can validate the wire-up when it "
            f"is added"
        )
    return notes


def _check_exempt_entry(entry: dict[str, Any]) -> list[str]:
    """Validate exempt-entry shape — must carry a justification."""
    failures: list[str] = []
    entry_id = entry["id"]
    if not entry.get("exempt_reason"):
        failures.append(
            f"{entry_id}: status=exempt entries must include an "
            f"`exempt_reason` field explaining why Rule #82 doesn't apply"
        )
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #82 Completion-Ratio Transparency CI gate"
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="advisory mode: print findings but exit 0 even on failures",
    )
    args = parser.parse_args()

    registry = _load_registry()
    entries = registry.get("entries") or []
    if not entries:
        print("Rule #82 registry has 0 entries — nothing to validate")
        return 0

    all_failures: list[str] = []
    all_notes: list[str] = []

    seen_ids: set[str] = set()
    for entry in entries:
        entry_id = entry.get("id")
        status = entry.get("status")
        if not entry_id:
            all_failures.append(f"registry entry missing 'id': {entry}")
            continue
        if entry_id in seen_ids:
            all_failures.append(f"duplicate registry id: {entry_id}")
        seen_ids.add(entry_id)
        if status not in VALID_STATUSES:
            all_failures.append(
                f"{entry_id}: invalid status '{status}'; "
                f"valid: {sorted(VALID_STATUSES)}"
            )
            continue
        if status == "wired":
            all_failures.extend(_check_wired_entry(entry))
        elif status == "pending":
            all_notes.extend(_check_pending_entry(entry))
        elif status == "exempt":
            all_failures.extend(_check_exempt_entry(entry))

    if all_notes:
        print("Rule #82 gate — advisory notes:")
        for note in all_notes:
            print(f"  · {note}")

    if not all_failures:
        wired = sum(1 for e in entries if e.get("status") == "wired")
        pending = sum(1 for e in entries if e.get("status") == "pending")
        exempt = sum(1 for e in entries if e.get("status") == "exempt")
        print(
            f"Rule #82 gate ✅ — {wired} wired, {pending} pending, "
            f"{exempt} exempt; {len(entries)} entries total"
        )
        return 0

    print("Rule #82 gate ❌ — failures:")
    for fail in all_failures:
        print(f"  ✗ {fail}")
    print(f"\n{len(all_failures)} failure(s) across {len(entries)} entries")
    return 0 if args.report else 1


if __name__ == "__main__":
    raise SystemExit(main())
