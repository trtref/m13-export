"""GET /api/board-payload-inventory — Rule #96 + Phase -1 read endpoint.

Founded: J-WIZARD-SCOPE.T1 (2026-06-07) as the data source for Phase -1
operator-transparency UI (Phase -1 from BOARD_PAYLOAD_DELIVERY_PLAN.md
§5). The endpoint is the single source of truth for the wizard UI
surfaces (WizardScopeFooter + Page85PayloadStatus)
— per Rule #23 they all read from one place, not from a parallel TS
mirror that can drift.

What it returns:
  • The five live authority-separated package rows from
    `BOARD_PAYLOAD_INVENTORY.yaml`, parsed to JSON.
  • Cache-Control: max-age=60 so the UI doesn't re-fetch on every
    badge mount.

Why a thin pass-through:
  • The YAML is the source of truth (Rule #62 — taxonomy block lives in
    the YAML, not in code).
  • Phase 1 J-BPI.1.1 + Phase 2 J-BPI.2.1 already validate the YAML —
    this endpoint trusts the upstream validator.
  • The TS wrapper in `web/src/api/boardPayloadInventory.ts` provides
    typed access for the Vue components.

@req Rule #96 (Payload Delivery Completeness — Phase -1 UI consumer)
@req Rule #23 (Reusability — single SoT, no parallel TS mirror)
@req Rule #11 (Session Closure — the endpoint is the closure surface
     for T1+T2+T3 visibility into Phase 0+3+4 progress)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import yaml
from fastapi import APIRouter, HTTPException, status

# Resolve relative to repo root (server/__init__.py is at
# py_glue/m13_py/server/, so parents[3] is the repo root).
_REPO_ROOT = Path(__file__).resolve().parents[3]
_INVENTORY_PATH = _REPO_ROOT / "docs" / "system" / "BOARD_PAYLOAD_INVENTORY.yaml"


router = APIRouter(prefix="/api/board-payload-inventory", tags=["board-payload-inventory"])


def _load_inventory() -> Dict[str, Any]:
    """Read + parse the YAML. Raises HTTPException on fault."""
    if not _INVENTORY_PATH.exists():
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "message": "BOARD_PAYLOAD_INVENTORY.yaml not found",
                "expected_path": str(_INVENTORY_PATH),
                "rule": "Rule #96 — Payload Delivery Completeness",
                "remediation": (
                    "Run `python3 tools/check_board_payload_inventory.py` "
                    "to surface the actual cause."
                ),
            },
        )
    try:
        with _INVENTORY_PATH.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "message": "BOARD_PAYLOAD_INVENTORY.yaml parse failed",
                "reason": str(exc),
                "rule": "Rule #96",
            },
        ) from exc
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "message": "BOARD_PAYLOAD_INVENTORY.yaml root is not a mapping",
                "got_type": type(data).__name__,
                "rule": "Rule #96",
            },
        )
    return data


@router.get(
    "",
    response_model=None,  # raw pass-through dict
    summary="Board Payload Inventory (Rule #96)",
    description=(
        "Read-only snapshot of `docs/system/BOARD_PAYLOAD_INVENTORY.yaml`. "
        "Phase -1 UI surfaces (WizardScopeFooter and Page85PayloadStatus) "
        "read this endpoint to label operator-tunable "
        "inputs by delivery scope (flies-today / sim-only / unwired-pending). "
        "Rule #23 single source — do NOT mirror in TS."
    ),
)
def get_board_payload_inventory() -> Dict[str, Any]:
    """Return the full inventory as parsed dict (schema_version + taxonomy + entries)."""
    return _load_inventory()


@router.get(
    "/summary",
    response_model=None,
    summary="Inventory aggregate counts (for Stage 8 status panel)",
    description=(
        "Lightweight summary: total entries + by_category + by_status counts + "
        "wired_pct for the five authority-separated production packages."
    ),
)
def get_board_payload_summary() -> Dict[str, Any]:
    """Aggregate counts by category + status."""
    inv = _load_inventory()
    entries = inv.get("entries", [])
    by_cat: Dict[str, int] = {}
    by_status: Dict[str, int] = {}
    wired = 0
    for e in entries:
        if not isinstance(e, dict):
            continue
        c = e.get("category", "?")
        s = e.get("status", "?")
        by_cat[c] = by_cat.get(c, 0) + 1
        by_status[s] = by_status.get(s, 0) + 1
        if s == "wired":
            wired += 1
    total = sum(by_cat.values())
    pct = (wired / total * 100.0) if total else 0.0
    return {
        "total_entries": total,
        "by_category": by_cat,
        "by_status": by_status,
        "wired_pct": round(pct, 1),
        "schema_version": inv.get("schema_version"),
    }
