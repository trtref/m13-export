#!/usr/bin/env python3
"""Rule #67 — Artifact Provenance Discipline CI gate.

Reads :file:`docs/system/PROVENANCE_INVENTORY.yaml` and verifies that every
signed artifact listed there actually implements the Rule #67 contract:

  • The named ``record_class`` is defined in the source module.
  • The ``signed_hash_field`` is declared on that record (a Pydantic field).
  • The ``manifest_builder`` exists (a ``def`` OR a module-level alias such as
    ``_manifest_hash = _provenance.manifest_hash``).
  • The ``manifest_hash_fn`` exists (def or alias).
  • The ``verify_endpoint`` exists (a ``def``).
  • The ``snapshot_helper`` is referenced in the module (its last dotted
    component appears — handles both ``_provenance.build_catalog_snapshot``
    and an aliased ``_build_catalog_snapshot``).
  • The ``drift_test`` file exists on disk (the test that proves the verify
    endpoint catches tampering).

For each ``pending`` entry the gate verifies it carries ``mock_debt_id`` +
``remove_by_session`` — a gap that is honestly tracked (Rule #38 + Rule #11),
never silently forgotten.

The gate ALSO runs a completeness scan over ``py_glue/m13_py/server/*.py``:

  • Any module that defines a ``def _build*manifest`` function (the strong
    signal of a sign-manifest builder) but whose module path is NOT in the
    inventory fails the gate — a NEW signed artifact added without registering
    it is exactly the Rule #67 gap this prevents (mirror of the durable-evidence
    gate's unlisted-store scan).

Usage:
    python3 tools/check_artifact_provenance.py            # default: --check (blocking)
    python3 tools/check_artifact_provenance.py --check    # blocking, exit 1 on violation
    python3 tools/check_artifact_provenance.py --report   # advisory, always exit 0
    python3 tools/check_artifact_provenance.py --json      # machine-readable, exit 0

Exit codes:
    0 — all contracts intact (or --report / --json mode)
    1 — contract violation (--check / default mode)
    2 — inventory missing or schema-invalid

@req Rule #67 (Artifact Provenance) + Rule #59 (Test-the-Tester — this gate
     has its own unit tests at tools/tests/test_check_artifact_provenance.py)
     + Rule #62 (Registry Taxonomy — schema_version + taxonomy block)
     + Rule #38 (consistency != completeness — honest wired/pending split)
     + Rule #11 (pending gaps carry a remove_by_session).
"""
from __future__ import annotations

import argparse
import json as _json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

try:
    import yaml
except ImportError:  # pragma: no cover — PyYAML is in requirements.txt
    print("ERROR: PyYAML required (pip install pyyaml)", file=sys.stderr)
    sys.exit(2)


ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = ROOT / "docs" / "system" / "PROVENANCE_INVENTORY.yaml"
SERVER_DIR = ROOT / "py_glue" / "m13_py" / "server"

# Fields every entry must carry regardless of status.
UNIVERSAL_REQUIRED = ("id", "module", "kind", "status", "external_resources")

# Extra fields a `wired` entry must carry (then grep-verified in source).
WIRED_REQUIRED = (
    "record_class",
    "signed_hash_field",
    "snapshot_helper",
    "manifest_builder",
    "manifest_hash_fn",
    "verify_endpoint",
    "drift_test",
)

# A `def _build*manifest` function is the strong signal of a sign-manifest
# builder — any module that has one MUST be represented in the inventory.
MANIFEST_BUILDER_PATTERN = re.compile(r"^\s*def\s+_build\w*manifest\b", re.MULTILINE)


def _fail(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)


def _load_inventory(path: Path) -> dict:
    if not path.exists():
        _fail(f"inventory not found: {path}")
        sys.exit(2)
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        _fail(f"inventory YAML parse failed: {exc}")
        sys.exit(2)
    if not isinstance(data, dict):
        _fail(f"inventory root must be a mapping, got {type(data).__name__}")
        sys.exit(2)
    if data.get("schema_version") != 1:
        _fail(
            f"inventory schema_version must be 1 (Rule #62), got "
            f"{data.get('schema_version')!r}"
        )
        sys.exit(2)
    if "entries" not in data or not isinstance(data["entries"], list):
        _fail("inventory must contain a top-level `entries:` list")
        sys.exit(2)
    return data


def _symbol_defined(src: str, name: str) -> bool:
    """True if ``name`` is a ``def``/``async def`` OR a module-level alias
    (``name = ...`` or annotated ``name: T = ...``).

    Handles the vehicle/mission ``_manifest_hash = _provenance.manifest_hash``
    aliases as well as plain ``def verify_provenance(...)``."""
    def_pat = re.compile(rf"^\s*(?:async\s+)?def\s+{re.escape(name)}\b", re.MULTILINE)
    alias_pat = re.compile(rf"^\s*{re.escape(name)}\s*[:=]", re.MULTILINE)
    return bool(def_pat.search(src) or alias_pat.search(src))


def _class_defined(src: str, cls: str) -> bool:
    return bool(re.search(rf"^\s*class\s+{re.escape(cls)}\b", src, re.MULTILINE))


def _field_declared(src: str, field: str) -> bool:
    """True if ``field`` appears as a Pydantic field declaration
    (``    field: ...``) in the module."""
    return bool(re.search(rf"^\s*{re.escape(field)}\s*:", src, re.MULTILINE))


def _symbol_referenced(src: str, dotted_name: str) -> bool:
    """True if the LAST dotted component of ``dotted_name`` appears as a word.

    ``_provenance.build_catalog_snapshot`` -> checks ``build_catalog_snapshot``
    so both the direct ``_provenance.build_catalog_snapshot(...)`` call and the
    aliased ``_build_catalog_snapshot = _provenance.build_catalog_snapshot``
    forms are recognised."""
    last = dotted_name.split(".")[-1]
    return bool(re.search(rf"\b{re.escape(last)}\b", src))


def _validate_taxonomy(inv: dict, entry: dict, idx: int) -> List[str]:
    """Rule #62 — every categorical field must be in the declared enum."""
    errors: List[str] = []
    taxonomy = inv.get("taxonomy", {})
    for field, allowed in taxonomy.items():
        if not isinstance(allowed, list):
            continue
        value = entry.get(field)
        if value is None:
            continue
        if value not in allowed:
            errors.append(
                f"entry[{idx}] (id={entry.get('id')!r}): "
                f"{field}={value!r} not in declared enum {allowed}"
            )
    return errors


def _check_entry(entry: dict, idx: int) -> List[str]:
    """Verify one inventory entry against its source module + drift test."""
    errors: List[str] = []
    eid = entry.get("id", f"<entry {idx}>")

    for field in UNIVERSAL_REQUIRED:
        if field not in entry or entry[field] in (None, ""):
            errors.append(f"{eid}: missing required field `{field}`")
    if errors:
        return errors  # bail early — can't check anything without these

    status = entry["status"]

    # -- pending: must carry a tracker so the gap is never silently forgotten.
    if status == "pending":
        for field in ("mock_debt_id", "remove_by_session"):
            if not entry.get(field):
                errors.append(
                    f"{eid}: status=pending requires a `{field}` "
                    f"(Rule #11 — every gap carries a remove_by_session)"
                )
        return errors

    # -- wired: every named symbol must actually exist in the source.
    if status != "wired":
        return errors  # unknown status already caught by taxonomy check

    for field in WIRED_REQUIRED:
        if not entry.get(field):
            errors.append(
                f"{eid}: status=wired requires a non-empty `{field}`"
            )
    if errors:
        return errors

    module_path = ROOT / entry["module"]
    if not module_path.exists():
        errors.append(f"{eid}: module {entry['module']} not found on disk")
        return errors
    src = module_path.read_text(encoding="utf-8")

    if not _class_defined(src, entry["record_class"]):
        errors.append(
            f"{eid}: record_class `{entry['record_class']}` not defined "
            f"in {entry['module']}"
        )

    if not _field_declared(src, entry["signed_hash_field"]):
        errors.append(
            f"{eid}: signed_hash_field `{entry['signed_hash_field']}` not "
            f"declared on the record in {entry['module']}"
        )

    if not _symbol_defined(src, entry["manifest_builder"]):
        errors.append(
            f"{eid}: manifest_builder `{entry['manifest_builder']}` not "
            f"found (no def/alias) in {entry['module']} — the SignManifest is "
            f"not actually built (Rule #67 wiring missing)"
        )

    if not _symbol_defined(src, entry["manifest_hash_fn"]):
        errors.append(
            f"{eid}: manifest_hash_fn `{entry['manifest_hash_fn']}` not "
            f"found (no def/alias) in {entry['module']} — the manifest is "
            f"not hashed (the signed_hash would not cover the snapshot)"
        )

    if not _symbol_defined(src, entry["verify_endpoint"]):
        errors.append(
            f"{eid}: verify_endpoint `{entry['verify_endpoint']}` not found "
            f"in {entry['module']} — there is no way to detect drift "
            f"(Rule #67 verify missing)"
        )

    if not _symbol_referenced(src, entry["snapshot_helper"]):
        errors.append(
            f"{eid}: snapshot_helper `{entry['snapshot_helper']}` is never "
            f"referenced in {entry['module']} — the external resource is not "
            f"snapshotted into the manifest"
        )

    test_path = ROOT / entry["drift_test"]
    if not test_path.exists():
        errors.append(
            f"{eid}: drift_test file {entry['drift_test']} not found — the "
            f"verify endpoint has no test proving it catches tampering "
            f"(Rule #59)"
        )

    return errors


def _scan_for_unregistered_manifest_builders(inv: dict) -> List[str]:
    """Find server modules with a ``def _build*manifest`` that are NOT in the
    inventory — a new signed artifact added without registering it.

    Mirrors the durable-evidence gate's unlisted-store scan: the registry is
    the canonical inventory, and a manifest builder appearing in a module the
    registry doesn't know about is a silent Rule #67 gap."""
    errors: List[str] = []
    registered_modules = {
        entry.get("module")
        for entry in inv.get("entries", [])
        if entry.get("module")
    }
    if not SERVER_DIR.is_dir():
        return errors
    for py_file in sorted(SERVER_DIR.glob("*.py")):
        rel = py_file.relative_to(ROOT).as_posix()
        src = py_file.read_text(encoding="utf-8")
        match = MANIFEST_BUILDER_PATTERN.search(src)
        if match and rel not in registered_modules:
            line_no = src[: match.start()].count("\n") + 1
            errors.append(
                f"{rel}:{line_no}: defines a `_build*manifest` function but "
                f"the module is NOT in PROVENANCE_INVENTORY.yaml. Register "
                f"the signed artifact (record_class + manifest_builder + "
                f"manifest_hash_fn + verify_endpoint + drift_test) or mark it "
                f"`pending` with a mock_debt_id — Rule #67 requires every "
                f"signed artifact to be inventoried."
            )
    return errors


def _gather(inv: dict) -> Dict[str, List[str]]:
    """Run every check + return {entry-id-or-scan: [errors]} structure."""
    result: Dict[str, List[str]] = {}
    for idx, entry in enumerate(inv["entries"]):
        eid = entry.get("id", f"<entry {idx}>")
        errs = _validate_taxonomy(inv, entry, idx) + _check_entry(entry, idx)
        if errs:
            result.setdefault(eid, []).extend(errs)
    scan = _scan_for_unregistered_manifest_builders(inv)
    if scan:
        result.setdefault("<completeness-scan>", []).extend(scan)
    return result


def _emit_human(inv: dict, by_entry: Dict[str, List[str]]) -> int:
    wired = [e for e in inv["entries"] if e.get("status") == "wired"]
    pending = [e for e in inv["entries"] if e.get("status") == "pending"]
    all_errors = [err for errs in by_entry.values() for err in errs]

    print("Rule #67 — Artifact Provenance Discipline")
    print(f"  Inventory: {INVENTORY_PATH.relative_to(ROOT)}")
    print(f"  Wired signed artifacts: {len(wired)}")
    for entry in wired:
        print(
            f"    ✓ {entry['id']} ({entry['module']}) "
            f"→ {entry.get('verify_endpoint')}"
        )
    if pending:
        print(f"  Pending signed artifacts (tracked, not enforced): {len(pending)}")
        for entry in pending:
            print(
                f"    · {entry['id']} → MOCK_DEBT::{entry.get('mock_debt_id')} "
                f"→ {entry.get('remove_by_session')}"
            )

    if all_errors:
        print()
        print(f"=== {len(all_errors)} violation(s) ===", file=sys.stderr)
        for err in all_errors:
            print(f"  • {err}", file=sys.stderr)
        return 1

    print("\nAll Rule #67 provenance contracts intact.")
    return 0


def _emit_json(inv: dict, by_entry: Dict[str, List[str]]) -> int:
    wired = [e["id"] for e in inv["entries"] if e.get("status") == "wired"]
    pending = [
        {
            "id": e["id"],
            "mock_debt_id": e.get("mock_debt_id"),
            "remove_by_session": e.get("remove_by_session"),
        }
        for e in inv["entries"]
        if e.get("status") == "pending"
    ]
    payload = {
        "rule": "Rule #67 — Artifact Provenance Discipline",
        "inventory": INVENTORY_PATH.relative_to(ROOT).as_posix(),
        "wired": wired,
        "pending": pending,
        "violations": {k: v for k, v in by_entry.items()},
        "ok": not any(by_entry.values()),
    }
    print(_json.dumps(payload, indent=2, sort_keys=True))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true",
        help="Blocking mode (default): exit 1 on any violation",
    )
    mode.add_argument(
        "--report", action="store_true",
        help="Advisory mode: print findings + always exit 0",
    )
    mode.add_argument(
        "--json", action="store_true",
        help="Machine-readable JSON manifest + exit 0",
    )
    args = ap.parse_args(argv)

    inv = _load_inventory(INVENTORY_PATH)
    by_entry = _gather(inv)

    if args.json:
        return _emit_json(inv, by_entry)

    code = _emit_human(inv, by_entry)
    if args.report:
        if code != 0:
            print("(advisory mode — exiting 0 despite violations)")
        return 0
    return code


if __name__ == "__main__":
    sys.exit(main())
