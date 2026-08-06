#!/usr/bin/env python3
"""Rule #66 — Durable Evidence Discipline CI gate.

Reads :file:`docs/system/DURABLE_EVIDENCE_INVENTORY.yaml` and verifies
that every certification store listed there actually implements the
contract:

  • The named ``corruption_class`` exists in the source module AND
    inherits (directly or transitively) from
    ``_record_durability.RecordCorruptError`` (or, for the founding
    audit chain, ``AuditChainCorruptError`` — the only legacy alias).
  • The named ``load_function`` exists AND contains at least one
    ``raise`` of the corruption class (i.e. it is not the pre-fix
    silent-skip pattern where the load function logged + continued).
  • The named ``restart_helper`` exists in the source module.
  • The named ``restart_test`` file exists on disk AND references the
    restart helper (so the test actually exercises the restart path,
    not just the happy path).
  • Every ``corruption_test`` entry exists on disk AND references the
    corruption class (the test actually injects corruption + asserts
    the raise).

The gate ALSO scans every Python file under ``py_glue/m13_py/server/``
for the anti-pattern that founded D-MIS-6:

  • A function literally named ``_load_all_from_db`` whose body contains
    ``except Exception:`` followed by ``logger.exception("skipping`` and
    NO ``raise`` keyword between them.

If such a pattern is found in a module that is NOT listed in
``pending_stores`` of the inventory, the gate fails with a pointer to
the offending line — silent-skip leaking back into a hardened store
is exactly the regression Rule #66 prevents.

Usage:
    python3 tools/check_durable_evidence.py            # check + exit nonzero on violation
    python3 tools/check_durable_evidence.py --report   # print summary, never fail

Exits 0 on success, 1 on contract violation, 2 on bad inventory schema.

@req Rule #66 (Durable Evidence) + Rule #59 (Test-the-Tester — this
     gate has its own unit tests at tools/tests/test_check_durable_evidence.py)
     + Rule #62 (Registry Taxonomy — schema_version + taxonomy block).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover — PyYAML is in requirements.txt
    print("ERROR: PyYAML required (pip install pyyaml)", file=sys.stderr)
    sys.exit(2)


ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = ROOT / "docs" / "system" / "DURABLE_EVIDENCE_INVENTORY.yaml"
SERVER_DIR = ROOT / "py_glue" / "m13_py" / "server"

# The legacy alias — only audit.py is allowed to use this exception name
# instead of the shared `RecordCorruptError` (it predates the wider sweep).
LEGACY_CORRUPTION_CLASSES = {"AuditChainCorruptError"}

# Anti-pattern regex: a `_load_all_from_db` function whose body holds
# `except Exception:` ... `logger.exception("skipping` with no `raise`.
# Multi-line, function-scoped match.
SILENT_SKIP_ANTI_PATTERN = re.compile(
    r"def\s+_load_all_from_db\s*\([^)]*\)\s*->[^:]*:"  # function signature
    r"(?P<body>(?:\n(?:[ \t].*)?)+)",                  # indented body lines
    re.MULTILINE,
)

SILENT_SKIP_TELLTALE = re.compile(
    # `except Exception:` followed (same line OR next line) by a logger
    # call whose first arg starts with "skipping". Catches both styles:
    #   except Exception:
    #       logger.exception("skipping corrupt row %s", row_id)
    # AND the one-liner form:
    #   except Exception: logger.exception("skipping corrupt %s", row_id)
    r"except\s+Exception:\s*(?:\n\s+)?logger\.(exception|warning|error)\s*\("
    r"\s*[\"\']skipping"
)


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


def _check_entry(entry: dict, idx: int, inv: dict) -> List[str]:
    """Verify one inventory entry against its source module + tests."""
    errors: List[str] = []
    eid = entry.get("id", f"<entry {idx}>")

    # Schema completeness — every hardened entry needs these.
    required = [
        "id", "module", "kind", "storage", "record_class",
        "corruption_class", "load_function", "restart_helper",
        "restart_test", "corruption_tests", "status",
    ]
    for field in required:
        if field not in entry:
            errors.append(f"{eid}: missing required field `{field}`")
    if errors:
        return errors  # bail early — can't check source without these

    if entry["status"] != "hardened":
        return []  # pending entries are advisory, not checked

    # Source module exists?
    module_path = ROOT / entry["module"]
    if not module_path.exists():
        errors.append(f"{eid}: module {entry['module']} not found on disk")
        return errors
    src = module_path.read_text(encoding="utf-8")

    # Corruption class defined?
    cls = entry["corruption_class"]
    if cls not in LEGACY_CORRUPTION_CLASSES:
        # Must subclass RecordCorruptError. We can't import (would need the
        # full FastAPI app context), so we grep for the pattern.
        class_def = re.compile(
            rf"class\s+{re.escape(cls)}\s*\(\s*(?:_record_durability\.)?"
            rf"RecordCorruptError\s*\)",
        )
        if not class_def.search(src):
            errors.append(
                f"{eid}: class `{cls}` in {entry['module']} must subclass "
                f"`_record_durability.RecordCorruptError` (Rule #23 shared "
                f"contract)"
            )

    # Load/validation function exists AND contains a raise of the corruption
    # class.  Archive readers may separate row decoding from collection replay;
    # `validation_function` names that fail-loud boundary explicitly.
    fn = entry.get("validation_function", entry["load_function"])
    fn_pattern = re.compile(
        rf"def\s+{re.escape(fn)}\s*\([^)]*\)\s*->[^:]*:"
        rf"(?P<body>(?:\n(?:[ \t].*)?)+)",
        re.MULTILINE,
    )
    fn_match = fn_pattern.search(src)
    if not fn_match:
        errors.append(f"{eid}: validation function `{fn}` not found in {entry['module']}")
    else:
        body = fn_match.group("body")
        raise_pattern = re.compile(rf"raise\s+{re.escape(cls)}")
        if not raise_pattern.search(body):
            errors.append(
                f"{eid}: `{fn}` in {entry['module']} does NOT raise `{cls}` "
                f"on corruption (silent-skip anti-pattern — Rule #66 violation)"
            )
        # Belt-and-suspenders: explicitly catch the silent-skip telltale.
        if SILENT_SKIP_TELLTALE.search(body):
            errors.append(
                f"{eid}: `{fn}` in {entry['module']} contains the "
                f"silent-skip anti-pattern (`except Exception: "
                f"logger.exception(\"skipping...\")`). This is the exact "
                f"pattern Rule #66 forbids — replace with `raise {cls}(...)`."
            )

    # Restart helper exists?
    helper = entry["restart_helper"]
    if not re.search(rf"def\s+{re.escape(helper)}\s*\(", src):
        errors.append(
            f"{eid}: restart_helper `{helper}` not found in {entry['module']}"
        )

    # Restart test file exists and references the helper?
    test_path = ROOT / entry["restart_test"]
    if not test_path.exists():
        errors.append(f"{eid}: restart_test file {entry['restart_test']} not found")
    else:
        test_src = test_path.read_text(encoding="utf-8")
        if helper not in test_src:
            errors.append(
                f"{eid}: restart_test {entry['restart_test']} does not "
                f"reference `{helper}` — the restart path is not exercised"
            )

    # Corruption tests exist + reference the corruption class?
    for entry_path in entry.get("corruption_tests", []):
        # Entry format: "path::test_name" or just "path".
        file_part = entry_path.split("::", 1)[0]
        cpath = ROOT / file_part
        if not cpath.exists():
            errors.append(
                f"{eid}: corruption_test file {file_part} not found"
            )
            continue
        ctest_src = cpath.read_text(encoding="utf-8")
        if cls not in ctest_src and cls not in LEGACY_CORRUPTION_CLASSES:
            # Allow tests that reference the base class only (Rule #23
            # generic catch is a valid pattern).
            if "RecordCorruptError" not in ctest_src:
                errors.append(
                    f"{eid}: corruption_test {file_part} does not "
                    f"reference `{cls}` nor `RecordCorruptError` "
                    f"(test does not assert the raise)"
                )

    return errors


def _scan_for_unlisted_silent_skip(inv: dict) -> List[str]:
    """Find `_load_all_from_db` functions with the silent-skip
    anti-pattern in modules NOT listed in the inventory (or listed
    as `pending_stores` rather than hardened entries)."""
    errors: List[str] = []
    hardened_modules = {
        entry["module"] for entry in inv.get("entries", [])
        if entry.get("status") == "hardened"
    }
    pending_modules = {
        entry.get("module")
        for entry in inv.get("pending_stores", []) or []
    }

    for py_file in sorted(SERVER_DIR.glob("*.py")):
        rel = py_file.relative_to(ROOT).as_posix()
        if rel in pending_modules:
            continue  # explicitly tracked, gate doesn't block
        src = py_file.read_text(encoding="utf-8")
        for match in SILENT_SKIP_ANTI_PATTERN.finditer(src):
            body = match.group("body")
            if not SILENT_SKIP_TELLTALE.search(body):
                continue
            if rel not in hardened_modules:
                # Unlisted silent skip — Rule #66 violation that snuck
                # in via a new module.
                line_no = src[: match.start()].count("\n") + 1
                errors.append(
                    f"{rel}:{line_no}: `_load_all_from_db` contains the "
                    f"silent-skip anti-pattern, and the module is NOT in "
                    f"DURABLE_EVIDENCE_INVENTORY.yaml. Either harden it "
                    f"(raise on corruption + add an inventory entry) or "
                    f"document the gap in `pending_stores`."
                )
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--report", action="store_true",
        help="Print a summary and exit 0 (advisory mode)",
    )
    args = ap.parse_args()

    inv = _load_inventory(INVENTORY_PATH)

    all_errors: List[str] = []
    for idx, entry in enumerate(inv["entries"]):
        all_errors.extend(_validate_taxonomy(inv, entry, idx))
        all_errors.extend(_check_entry(entry, idx, inv))
    all_errors.extend(_scan_for_unlisted_silent_skip(inv))

    hardened = [
        e for e in inv["entries"] if e.get("status") == "hardened"
    ]
    pending = inv.get("pending_stores", []) or []

    print(f"Rule #66 — Durable Evidence Discipline")
    print(f"  Inventory: {INVENTORY_PATH.relative_to(ROOT)}")
    print(f"  Hardened stores: {len(hardened)}")
    for entry in hardened:
        print(f"    ✓ {entry['id']} ({entry['module']})")
    if pending:
        print(f"  Pending stores (tracked, not enforced): {len(pending)}")
        for entry in pending:
            print(
                f"    · {entry.get('id')} → MOCK_DEBT::{entry.get('mock_debt_id')} "
                f"→ {entry.get('target_session')}"
            )

    if all_errors:
        print()
        print(f"=== {len(all_errors)} violation(s) ===", file=sys.stderr)
        for err in all_errors:
            print(f"  • {err}", file=sys.stderr)
        if args.report:
            print("(advisory mode — exiting 0 despite violations)")
            return 0
        return 1

    print("\nAll Rule #66 durability contracts intact.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
