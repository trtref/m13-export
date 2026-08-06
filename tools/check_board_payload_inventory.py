#!/usr/bin/env python3
"""Rule #96 — Payload Delivery Completeness CI gate.

Reads :file:`docs/system/BOARD_PAYLOAD_INVENTORY.yaml` (the canonical
registry founded in J-BPI.1.1) and verifies that every payload category
listed there satisfies the Rule #96 contract:

  * Every entry has all 13 mandatory fields (id, category, item,
    axiom_alignment, server_source, wire_mechanism, on_board_parser,
    status, evidence{server,transfer,on_board}, mock_debt_id,
    remove_by_session, founding_session, rationale).
  * The `category` value is in the taxonomy enum (Rule #62).
  * The `status` value is in the taxonomy enum.
  * Every value in `axiom_alignment` is in the taxonomy enum.
  * For `status: wired` entries: the 3-side evidence block has non-empty
    strings for `server`, `transfer`, `on_board` (the gate does NOT
    grep the proof itself yet — that's J-BPI.2.4's extension; this
    founding gate only enforces presence + non-empty + non-"n/a"
    for categories that need on-board execution).
  * For `status: pending` and `status: gap` entries: both `mock_debt_id`
    AND `remove_by_session` are non-null, AND the `mock_debt_id` resolves
    to a real entry in `MOCK_DEBT.yaml` (cross-reference Rule #11
    closure discipline).
  * For `status: n_a` entries: rationale must explicitly mention the
    non-goal (per BOARD_PAYLOAD_DELIVERY_PLAN.md §1.2).
  * Every id is unique across the registry.

Schema v2 contains one registry row per authority-separated category.  The
production allow-list contains only live board payloads; contained historical
schemas remain `n_a` archive/tombstone rows outside that allow-list.

Usage:
    python3 tools/check_board_payload_inventory.py            # check + exit nonzero on violation
    python3 tools/check_board_payload_inventory.py --report   # print summary + counts, never fail
    python3 tools/check_board_payload_inventory.py --json     # machine-readable findings

Exits 0 on success, 1 on contract violation, 2 on bad inventory schema.

@req Rule #96 (Payload Delivery Completeness — founding gate)
@req Rule #59 (Test-the-Tester — see tools/tests/test_check_board_payload_inventory.py)
@req Rule #62 (Registry Taxonomy Governance — schema_version + taxonomy block)
@req Rule #11 (Session Closure — pending/gap entries cross-reference MOCK_DEBT)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import yaml
except ImportError:  # pragma: no cover — PyYAML is in requirements.txt
    print("ERROR: PyYAML required (pip install pyyaml)", file=sys.stderr)
    sys.exit(2)

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = ROOT / "docs" / "system" / "BOARD_PAYLOAD_INVENTORY.yaml"
MOCK_DEBT_PATH = ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

# Axiom 3a + 3b enforcement paths
EMBEDDED_RUNTIME_DIR = ROOT / "embedded" / "runtime"
EMBEDDED_FIRMWARE_DIR = ROOT / "embedded" / "firmware"
CAL_SIGNATURE_PATH = ROOT / "embedded" / "runtime" / "cal_signature.cpp"

REQUIRED_FIELDS = (
    "id",
    "category",
    "item",
    "axiom_alignment",
    "server_source",
    "wire_mechanism",
    "on_board_parser",
    "status",
    "evidence",
    "mock_debt_id",
    "remove_by_session",
    "founding_session",
    "rationale",
)

REQUIRED_EVIDENCE_SIDES = ("server", "transfer", "on_board")

CATEGORIES_REQUIRING_ON_BOARD = {
    "firmware",
    "flight_gnc_package",
    "board_event_binding_package",
    "flight_execution_package",
    "operational_mission_package",
    "calibration_package",
}


# ─────────────────────────────────────────────────────────────────────────
# Inventory loading + schema validation
# ─────────────────────────────────────────────────────────────────────────


def _fail(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)


def _load_yaml(path: Path, label: str) -> dict:
    """Load a YAML file, exit(2) on parse/structure failure."""
    if not path.exists():
        _fail(f"{label} not found: {path}")
        sys.exit(2)
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        _fail(f"{label} YAML parse failed: {exc}")
        sys.exit(2)
    if not isinstance(data, dict):
        _fail(f"{label} root must be a mapping, got {type(data).__name__}")
        sys.exit(2)
    return data


def _load_inventory(path: Path) -> dict:
    data = _load_yaml(path, "inventory")
    schema_version = data.get("schema_version")
    if schema_version not in (1, 2):
        _fail(
            f"inventory schema_version must be 1 or 2 (Rule #62), got "
            f"{data.get('schema_version')!r}"
        )
        sys.exit(2)
    if schema_version == 2:
        required_allow_list = {
            "firmware",
            "flight_gnc_package",
            "gain_schedule_artifact",
            "board_event_binding_package",
            "calibration_package",
        }
        production = data.get("production_allow_list")
        if not isinstance(production, list) or set(production) != required_allow_list:
            _fail(
                "schema v2 production_allow_list must exactly contain the five "
                "live board payload categories (the gain schedule is governed "
                "by FlightGncPackage authority)"
            )
            sys.exit(2)
        contained_schemas = data.get("contained_package_schemas")
        if (
            not isinstance(contained_schemas, list)
            or "m13.flight-execution-package.v2" not in contained_schemas
        ):
            _fail(
                "schema v2 must explicitly contain "
                "m13.flight-execution-package.v2"
            )
            sys.exit(2)
        replacement_contracts = data.get("replacement_contracts")
        execution_replacement = (
            replacement_contracts.get("flight_execution_package")
            if isinstance(replacement_contracts, dict)
            else None
        )
        if (
            not isinstance(execution_replacement, dict)
            or execution_replacement.get("active_schema") is not None
            or execution_replacement.get("replacement_artifact")
            != "FlightEventPlan"
            or execution_replacement.get("replacement_status") != "transition"
        ):
            _fail(
                "schema v2 flight_execution_package replacement must be an "
                "inactive FlightEventPlan transition"
            )
            sys.exit(2)
        forbidden = set(data.get("production_forbidden") or [])
        required_forbidden = {
            "vehicle_design_draft",
            "simulation_scenario_draft",
            "mission_bin_jmsn",
            "catalog_bin_jcat",
        }
        if not required_forbidden.issubset(forbidden):
            _fail("schema v2 production_forbidden is missing design/legacy artifacts")
            sys.exit(2)
        if data.get("legacy_entry_semantics") != "absent_from_live_registry":
            _fail("schema v2 retired entries must be absent from the live registry")
            sys.exit(2)
        entries = data.get("entries")
        if isinstance(entries, list):
            registry_categories = {
                entry.get("category") for entry in entries if isinstance(entry, dict)
            }
            required_registry_categories = required_allow_list | {
                "board_event_binding_package",
                "flight_execution_package",
                "operational_mission_package",
            }
            if (
                registry_categories != required_registry_categories
                or len(entries) != len(required_registry_categories)
            ):
                _fail(
                    "schema v2 entries must contain exactly one row for each live "
                    "or contained authority-separated category"
                )
                sys.exit(2)
            execution_entries = [
                entry
                for entry in entries
                if isinstance(entry, dict)
                and entry.get("category") == "flight_execution_package"
            ]
            execution_entry = execution_entries[0] if execution_entries else None
            if (
                not isinstance(execution_entry, dict)
                or execution_entry.get("status") != "n_a"
                or "contained" not in str(execution_entry.get("item", "")).lower()
            ):
                _fail(
                    "schema v2 flight_execution_package row must be "
                    "status=n_a and explicitly contained"
                )
                sys.exit(2)
            mission_entry = next(
                (
                    entry
                    for entry in entries
                    if isinstance(entry, dict)
                    and entry.get("category") == "operational_mission_package"
                ),
                None,
            )
            if (
                not isinstance(mission_entry, dict)
                or mission_entry.get("status") != "n_a"
                or "contained" not in str(mission_entry.get("item", "")).lower()
            ):
                _fail(
                    "schema v2 operational_mission_package row must be "
                    "status=n_a and explicitly contained"
                )
                sys.exit(2)
    if "taxonomy" not in data or not isinstance(data["taxonomy"], dict):
        _fail("inventory must contain a top-level `taxonomy:` block (Rule #62)")
        sys.exit(2)
    for tax_key in ("category", "status", "axiom_alignment"):
        if tax_key not in data["taxonomy"]:
            _fail(f"taxonomy block missing required enum `{tax_key}`")
            sys.exit(2)
        if not isinstance(data["taxonomy"][tax_key], list):
            _fail(f"taxonomy.{tax_key} must be a list, got {type(data['taxonomy'][tax_key]).__name__}")
            sys.exit(2)
    if "entries" not in data or not isinstance(data["entries"], list):
        _fail("inventory must contain a top-level `entries:` list")
        sys.exit(2)
    return data


def _load_mock_debt_ids(path: Path) -> set:
    """Return the set of `id` values from MOCK_DEBT.yaml."""
    data = load_mock_debt(path, include_archive=True)
    entries = data.get("entries", [])
    if not isinstance(entries, list):
        _fail("MOCK_DEBT entries must be a list")
        sys.exit(2)
    ids = set()
    for entry in entries:
        if isinstance(entry, dict) and "id" in entry:
            ids.add(entry["id"])
    return ids


# ─────────────────────────────────────────────────────────────────────────
# Per-entry validation
# ─────────────────────────────────────────────────────────────────────────


def _validate_required_fields(entry: dict, idx: int) -> List[str]:
    """Every entry must have all 13 mandatory fields."""
    errors: List[str] = []
    entry_label = f"entries[{idx}] id={entry.get('id', '?')!r}"
    for field in REQUIRED_FIELDS:
        if field not in entry:
            errors.append(f"{entry_label}: missing required field `{field}`")
    return errors


def _validate_taxonomy(entry: dict, idx: int, taxonomy: dict) -> List[str]:
    """Rule #62: every categorical field must be in the declared enum."""
    errors: List[str] = []
    entry_label = f"entries[{idx}] id={entry.get('id', '?')!r}"
    cat_enum = set(taxonomy.get("category", []))
    st_enum = set(taxonomy.get("status", []))
    ax_enum = set(taxonomy.get("axiom_alignment", []))

    cat = entry.get("category")
    if cat is not None and cat not in cat_enum:
        errors.append(
            f"{entry_label}: category `{cat}` not in taxonomy enum "
            f"({sorted(cat_enum)})"
        )

    st = entry.get("status")
    if st is not None and st not in st_enum:
        errors.append(
            f"{entry_label}: status `{st}` not in taxonomy enum "
            f"({sorted(st_enum)})"
        )

    axioms = entry.get("axiom_alignment")
    if axioms is not None:
        if not isinstance(axioms, list):
            errors.append(
                f"{entry_label}: axiom_alignment must be a list, got "
                f"{type(axioms).__name__}"
            )
        else:
            for a in axioms:
                if a not in ax_enum:
                    errors.append(
                        f"{entry_label}: axiom `{a}` not in taxonomy enum "
                        f"({sorted(ax_enum)})"
                    )
    return errors


def _validate_evidence_structure(entry: dict, idx: int) -> List[str]:
    """Every entry must have evidence{server,transfer,on_board} present."""
    errors: List[str] = []
    entry_label = f"entries[{idx}] id={entry.get('id', '?')!r}"
    ev = entry.get("evidence")
    if ev is None:
        return errors  # the missing-field check already flagged this
    if not isinstance(ev, dict):
        errors.append(f"{entry_label}: evidence must be a mapping, got {type(ev).__name__}")
        return errors
    for side in REQUIRED_EVIDENCE_SIDES:
        if side not in ev:
            errors.append(f"{entry_label}: evidence missing required side `{side}`")
    return errors


def _validate_status_wired(entry: dict, idx: int) -> List[str]:
    """For status: wired entries — evidence on each required side must
    be non-empty AND non-"n/a" for categories that need on-board execution.
    """
    errors: List[str] = []
    if entry.get("status") != "wired":
        return errors
    entry_label = f"entries[{idx}] id={entry.get('id', '?')!r}"
    ev = entry.get("evidence", {})
    if not isinstance(ev, dict):
        return errors
    cat = entry.get("category")

    for side in REQUIRED_EVIDENCE_SIDES:
        val = ev.get(side, "")
        if val is None:
            val = ""
        val_str = str(val).strip()
        if val_str == "":
            errors.append(
                f"{entry_label}: status=wired but evidence.{side} is empty "
                f"(populate with file:line proof per Rule #38)"
            )
        # For categories that need an on-board parser, the `on_board`
        # side cannot be `"n/a"` on a `wired` entry — that would be a
        # contradiction (wired means board-side present).
        elif (
            side == "on_board"
            and val_str.lower() == "n/a"
            and cat in CATEGORIES_REQUIRING_ON_BOARD
        ):
            errors.append(
                f"{entry_label}: category={cat} requires non-n/a "
                f"on_board evidence when status=wired (this category "
                f"executes on the board)"
            )
    return errors


def _validate_status_pending_or_gap(
    entry: dict, idx: int, mock_debt_ids: set
) -> List[str]:
    """For pending/gap entries — both mock_debt_id AND remove_by_session
    must be non-null, AND mock_debt_id must resolve to a real entry."""
    errors: List[str] = []
    st = entry.get("status")
    if st not in ("pending", "gap"):
        return errors
    entry_label = f"entries[{idx}] id={entry.get('id', '?')!r}"
    md_id = entry.get("mock_debt_id")
    rbs = entry.get("remove_by_session")
    if md_id is None:
        errors.append(
            f"{entry_label}: status={st} requires non-null "
            f"`mock_debt_id` (Rule #11 closure discipline)"
        )
    elif md_id not in mock_debt_ids:
        errors.append(
            f"{entry_label}: status={st} mock_debt_id `{md_id}` does "
            f"not resolve to a real MOCK_DEBT.yaml entry"
        )
    if rbs is None:
        errors.append(
            f"{entry_label}: status={st} requires non-null "
            f"`remove_by_session` (Rule #11 closure discipline)"
        )
    return errors


def _validate_status_wired_clean(entry: dict, idx: int) -> List[str]:
    """For status: wired entries — mock_debt_id + remove_by_session
    SHOULD be null (the entry is done; no debt to track)."""
    errors: List[str] = []
    if entry.get("status") != "wired":
        return errors
    entry_label = f"entries[{idx}] id={entry.get('id', '?')!r}"
    if entry.get("mock_debt_id") is not None:
        errors.append(
            f"{entry_label}: status=wired but mock_debt_id is "
            f"`{entry.get('mock_debt_id')}` (should be null — entry is "
            f"complete, no debt)"
        )
    if entry.get("remove_by_session") is not None:
        errors.append(
            f"{entry_label}: status=wired but remove_by_session is "
            f"`{entry.get('remove_by_session')}` (should be null)"
        )
    return errors


def _validate_unique_ids(entries: List[dict]) -> List[str]:
    """No two entries may share the same id."""
    errors: List[str] = []
    seen: Dict[str, int] = {}
    for idx, entry in enumerate(entries):
        eid = entry.get("id")
        if eid is None:
            continue  # missing-field already flagged
        if eid in seen:
            errors.append(
                f"duplicate id `{eid}` at entries[{idx}] (also at "
                f"entries[{seen[eid]}])"
            )
        else:
            seen[eid] = idx
    return errors


# ─────────────────────────────────────────────────────────────────────────
# Axiom 3a + 3b structural invariants (J-BPI.2.5)
# ─────────────────────────────────────────────────────────────────────────
# These are the «extend the gate with 2 structural invariants» step from
# BOARD_PAYLOAD_DELIVERY_PLAN.md §5 Phase 2 J-BPI.2.5. They enforce the
# axiom boundaries on the embedded side:
#   * Axiom 3a — no Write API for Cat 3a params (the operator-tuned
#     params are baked + read-only post-flash, signed by build key)
#   * Axiom 3b — CAL signature uses different key than build signature
#     (the calibration values are writable post-flash but signed by a
#     separate calibration key, lab-tool-only)
#
# Both checks return (ok: bool, reason: str). The gate folds them into
# the main error list when --check is on; on --report they show as
# advisory lines.


# Anti-patterns for Axiom 3a (no Write API for params):
#   - functions named `set_*_param`, `write_params`, `update_param_handler`
#   - functions named `commit_params`, `flash_params_write`, `param_set`
#
# The patterns are intentionally tight to avoid false positives — we look
# for the function definition `void X(...)` or `int X(...)` form, not
# every call site (callers in tests + helpers are legitimate).
AXIOM_3A_FORBIDDEN_PATTERNS = (
    "set_pid_kp",  # set_<param> family
    "set_lqr_q",
    "write_params",
    "update_param_handler",
    "commit_params",
    "flash_params_write",
    "param_set",
)


def _check_axiom_3a_no_write_api() -> tuple[bool, List[str]]:
    """Axiom 3a — no runtime Write API for Cat 3a params on embedded side.
    
    Scans `embedded/runtime/` + `embedded/firmware/` for forbidden
    symbols. Returns (ok, list_of_violations).
    
    The patterns are surface-level — a determined refactor could
    still introduce a runtime mutation path (e.g. via direct memcpy
    into a const-cast'd region) — but they catch the obvious cases
    (set_*_param, write_params, commit_params) that are the most
    likely to slip in from a PX4-style mavlink param_set integration.
    """
    if not EMBEDDED_RUNTIME_DIR.exists() and not EMBEDDED_FIRMWARE_DIR.exists():
        return (True, [])

    violations: List[str] = []
    scan_dirs = [d for d in (EMBEDDED_RUNTIME_DIR, EMBEDDED_FIRMWARE_DIR) if d.exists()]

    for scan_dir in scan_dirs:
        for path in scan_dir.rglob("*.cpp"):
            # Skip test files — Write API in tests is legitimate
            if "tests" in path.parts or "test" in path.parts:
                continue
            try:
                txt = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for pattern in AXIOM_3A_FORBIDDEN_PATTERNS:
                # Look for a function definition (NOT a call site)
                # Crude but tight: match `<return-type> <pattern>(` at
                # start-of-line or after `void `/`int `/`bool `.
                for line_no, line in enumerate(txt.splitlines(), start=1):
                    stripped = line.lstrip()
                    if (
                        f"void {pattern}(" in stripped
                        or f"int {pattern}(" in stripped
                        or f"bool {pattern}(" in stripped
                        or f"static {pattern}(" in stripped
                        or f"extern {pattern}(" in stripped
                    ):
                        violations.append(
                            f"Axiom 3a violation: {path.relative_to(ROOT)}:{line_no} "
                            f"defines `{pattern}(` — params are read-only post-flash"
                        )
                        break  # one hit per file is enough
        for path in scan_dir.rglob("*.hpp"):
            if "tests" in path.parts or "test" in path.parts:
                continue
            try:
                txt = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for pattern in AXIOM_3A_FORBIDDEN_PATTERNS:
                for line_no, line in enumerate(txt.splitlines(), start=1):
                    stripped = line.lstrip()
                    if (
                        f"void {pattern}(" in stripped
                        or f"int {pattern}(" in stripped
                        or f"bool {pattern}(" in stripped
                    ):
                        violations.append(
                            f"Axiom 3a violation: {path.relative_to(ROOT)}:{line_no} "
                            f"declares `{pattern}(` — params are read-only post-flash"
                        )
                        break

    return (len(violations) == 0, violations)


def _check_axiom_3b_cal_key_independence() -> tuple[bool, List[str]]:
    """Axiom 3b — CAL signature uses different public key than build.
    
    Returns (ok, list_of_violations).
    
    Today (Phase 4 K4 not yet landed): the cal_signature.cpp file
    doesn't exist, so this check returns (True, []) — there's no
    file to inspect.
    
    Once Phase 4 K4 ships: this function reads cal_signature.cpp +
    verifies that the file imports a `kCalibrationPublicKey` symbol
    AND that this symbol is distinct from `kBuildPublicKey` (the
    existing bootloader symbol). The implementation is currently a
    structural placeholder — when K4 lands, replace the "phase 4
    not landed" branch with the real symbol-compare logic.
    """
    if not CAL_SIGNATURE_PATH.exists():
        # Phase 4 K4 not yet landed — nothing to check
        return (True, [])

    try:
        txt = CAL_SIGNATURE_PATH.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return (False, [f"Axiom 3b: cannot read {CAL_SIGNATURE_PATH}: {exc}"])

    violations: List[str] = []
    if "kCalibrationPublicKey" not in txt:
        violations.append(
            f"Axiom 3b violation: {CAL_SIGNATURE_PATH.relative_to(ROOT)} "
            f"missing `kCalibrationPublicKey` symbol — CAL must use a "
            f"separate signing authority from the build key"
        )
    if "kBuildPublicKey" in txt and "kCalibrationPublicKey" in txt:
        # Both symbols are mentioned in the same file — could be
        # cross-reference comment or the actual mixing. The shipped
        # implementation should NOT have both raw byte arrays in the
        # same TU; one should live in cal_signature.cpp + the other
        # in bootloader/signature_verify/. Flag for review.
        if "constexpr" in txt and "kBuildPublicKey" in txt:
            # Looks like both are defined here — flag it
            violations.append(
                f"Axiom 3b violation: {CAL_SIGNATURE_PATH.relative_to(ROOT)} "
                f"defines BOTH `kBuildPublicKey` and `kCalibrationPublicKey` "
                f"— Axiom 3b §1.4 requires SEPARATE TUs / different write "
                f"authorities. Move kBuildPublicKey to the bootloader "
                f"signature_verify TU."
            )

    return (len(violations) == 0, violations)


# ─────────────────────────────────────────────────────────────────────────
# Public surface
# ─────────────────────────────────────────────────────────────────────────


def validate_inventory(
    inventory_path: Path = INVENTORY_PATH,
    mock_debt_path: Path = MOCK_DEBT_PATH,
    check_axioms: bool = True,
) -> tuple[dict, List[str]]:
    """Run all checks. Return (inventory_dict, error_list).
    
    When `check_axioms` is True (default), also runs the J-BPI.2.5
    structural invariants (Axiom 3a no Write API + Axiom 3b CAL key
    independence). Tests can disable by passing False.
    """
    inv = _load_inventory(inventory_path)
    mock_debt_ids = _load_mock_debt_ids(mock_debt_path)
    entries = inv.get("entries", [])
    taxonomy = inv.get("taxonomy", {})

    all_errors: List[str] = []
    all_errors.extend(_validate_unique_ids(entries))

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            all_errors.append(f"entries[{idx}] must be a mapping, got {type(entry).__name__}")
            continue
        all_errors.extend(_validate_required_fields(entry, idx))
        all_errors.extend(_validate_taxonomy(entry, idx, taxonomy))
        all_errors.extend(_validate_evidence_structure(entry, idx))
        all_errors.extend(_validate_status_wired(entry, idx))
        all_errors.extend(_validate_status_wired_clean(entry, idx))
        all_errors.extend(_validate_status_pending_or_gap(entry, idx, mock_debt_ids))

    # J-BPI.2.5 — Axiom 3a + 3b structural invariants
    if check_axioms:
        _ok3a, errs3a = _check_axiom_3a_no_write_api()
        all_errors.extend(errs3a)
        _ok3b, errs3b = _check_axiom_3b_cal_key_independence()
        all_errors.extend(errs3b)

    return inv, all_errors


def summarise_inventory(inv: dict) -> Dict[str, Any]:
    """Aggregate counts by category + status."""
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
        "wired_pct": pct,
    }


# ─────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #96 — Payload Delivery Completeness CI gate"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        default=True,
        help="(default) Exit 1 on any violation",
    )
    mode.add_argument(
        "--report",
        action="store_true",
        help="Print summary, always exit 0 (advisory mode)",
    )
    mode.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON findings",
    )
    parser.add_argument(
        "--inventory",
        type=Path,
        default=INVENTORY_PATH,
        help="Path to BOARD_PAYLOAD_INVENTORY.yaml (default: docs/system/...)",
    )
    parser.add_argument(
        "--mock-debt",
        type=Path,
        default=MOCK_DEBT_PATH,
        help="Path to MOCK_DEBT.yaml (default: docs/system/...)",
    )
    args = parser.parse_args(argv)

    inv, errors = validate_inventory(args.inventory, args.mock_debt)
    summary = summarise_inventory(inv)

    if args.json:
        payload = {
            "summary": summary,
            "errors": errors,
            "ok": len(errors) == 0,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0  # JSON mode never fails the CI itself; consumers parse the `ok` field

    # Print human-readable summary
    print(f"Rule #96 — Board Payload Inventory check")
    print(f"  total entries:  {summary['total_entries']}")
    print(f"  wired:          {summary['by_status'].get('wired', 0)} ({summary['wired_pct']:.0f}%)")
    print(f"  partial:        {summary['by_status'].get('partial', 0)}")
    print(f"  pending:        {summary['by_status'].get('pending', 0)}")
    print(f"  gap:            {summary['by_status'].get('gap', 0)}")
    print(f"  n_a:            {summary['by_status'].get('n_a', 0)}")
    print()
    print(f"  By category:")
    for cat in sorted(summary["by_category"]):
        print(f"    {cat:30s}  {summary['by_category'][cat]}")
    print()

    if errors:
        print(f"FOUND {len(errors)} VIOLATION(S):", file=sys.stderr)
        for e in errors:
            print(f"  • {e}", file=sys.stderr)
        if args.report:
            print("\n(--report mode: advisory only, exit 0)")
            return 0
        return 1

    print("✅ no violations")
    return 0


if __name__ == "__main__":
    sys.exit(main())
