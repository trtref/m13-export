#!/usr/bin/env python3
"""Rule #113 gate: catalog semantics must reach a typed operator surface."""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Any, Sequence

import yaml


ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "CATALOG_UI_REACH.yaml"

VALID_AUDIENCES = {
    "operator_authorable",
    "operator_visible",
    "internal_only",
}
REQUIRED_FIELDS = {
    "id",
    "catalog_path",
    "audience",
    "parser_field",
    "runtime_consumer",
    "api_field",
    "ui_component",
    "display_region",
    "source_field",
    "stage_binding",
    "tests",
    "closed_in_session",
}
PATH_REF_FIELDS = {
    "catalog_path",
    "parser_field",
    "runtime_consumer",
    "api_field",
    "ui_component",
    "source_field",
    "stage_binding",
}

# ── Auto-discovery (Rule #113 root-cause hardening) ───────────────────────
# The founding gate only validated *registered* entries, so a new catalog
# interpretation scalar (e.g. aero.moment_reference_point_m) could reach the
# C++ runtime yet stay invisible to the operator AND to this gate. Completeness
# was proven by the validity of the registered set, never by the completeness
# of the actual field set. The discovery pass closes that: it scans every
# catalog for scalar keys under the declared interpretation blocks and fails
# on any key that is not classified below.
CATALOG_ROOT = ROOT / "web" / "public" / "data" / "rocket_models"
SCOPE_COVERAGE_PATH = ROOT / "docs" / "system" / "RULE_SCOPE_COVERAGE.yaml"

# ── Parser-reach axis (J-RULE113.PARSER-REACH) ────────────────────────────
# The catalog only *assigns a value* to a field; it never *defines* whether the
# field exists. A physics interpretation scalar the parser reads with a default
# still changes the run even when zero catalogs author it (the parser applies
# the default). So completeness cannot be measured by scanning catalog YAML —
# the foundation is the *parser*: every interpretation scalar `_load_v2_props`
# reads must reach the operator (or be tracked as debt). This axis AST-extracts
# those keys straight from the parser so a new one can never stay invisible.
PARSER_SOURCE_PATH = ROOT / "py_glue" / "m13_py" / "server" / "rockets.py"
PARSER_FUNCTION = "_load_v2_props"
# Dispositions a parser interpretation scalar may carry: it must reach the
# operator, or be a time-boxed debt. It can NEVER be metadata/table/internal —
# a field the runtime reads to change the physics is, by definition, operator
# semantics.
_PARSER_ALLOWED_DISPOSITIONS = {"operator_authorable", "operator_visible", "debt"}

# Closed taxonomy (Rule #62) for how a discovered scalar is dispositioned.
VALID_DISPOSITIONS = {
    "operator_authorable",  # full entries[] chain + author control
    "operator_visible",     # full entries[] chain, read-only reference
    "table_reference",      # CSV/table pointer; content reaches UI via rows
    "metadata",             # free-text annotation, not a physics/control scalar
    "internal_only",        # physics-affecting but intentionally not surfaced
    "debt",                 # physics-affecting gap; declared with removal session
}
# Dispositions that must point at a full entries[].id reach chain.
_ENTRY_DISPOSITIONS = {"operator_authorable", "operator_visible"}
# Dispositions satisfied by a non-empty rationale alone.
_RATIONALE_DISPOSITIONS = {"table_reference", "metadata", "internal_only"}


def _load_registry_doc(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _load_registry(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return []
    entries = data.get("entries", [])
    return entries if isinstance(entries, list) else []


def _validate_path_ref(entry_id: str, field: str, value: Any) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        return [f"[{entry_id}] {field} must be a non-empty path:fragment reference"]
    raw_path, separator, fragment = value.partition(":")
    path = ROOT / raw_path
    issues: list[str] = []
    if not path.is_file():
        issues.append(f"[{entry_id}] {field} file does not exist: {raw_path!r}")
        return issues
    if not separator or not fragment.strip():
        issues.append(f"[{entry_id}] {field} must include a non-empty :fragment")
        return issues
    if fragment.strip() not in path.read_text(encoding="utf-8"):
        issues.append(
            f"[{entry_id}] {field} fragment {fragment.strip()!r} is absent from {raw_path!r}"
        )
    return issues


def _validate_entry(entry: dict[str, Any]) -> list[str]:
    entry_id = entry.get("id", "<unknown-id>")
    missing = REQUIRED_FIELDS - set(entry)
    if missing:
        return [f"[{entry_id}] missing required fields: {sorted(missing)}"]

    issues: list[str] = []
    audience = entry.get("audience")
    if audience not in VALID_AUDIENCES:
        issues.append(
            f"[{entry_id}] invalid audience {audience!r}; expected one of "
            f"{sorted(VALID_AUDIENCES)}"
        )

    for field in PATH_REF_FIELDS:
        issues.extend(_validate_path_ref(str(entry_id), field, entry.get(field)))

    display_region = entry.get("display_region")
    if not isinstance(display_region, str) or not display_region.strip():
        issues.append(f"[{entry_id}] display_region must be a non-empty string")

    tests = entry.get("tests")
    if not isinstance(tests, list) or not tests:
        issues.append(f"[{entry_id}] tests must contain at least one path:proof reference")
    else:
        for test_ref in tests:
            issues.extend(_validate_path_ref(str(entry_id), "tests", test_ref))

    if audience == "internal_only":
        operator_paths = (entry.get("api_field"), entry.get("ui_component"))
        if any(isinstance(value, str) and value.strip() for value in operator_paths):
            issues.append(
                f"[{entry_id}] internal_only cannot declare operator API/UI surfaces"
            )
    return issues


def _iter_block_scalars(node: Any, blocks: Sequence[str]):
    """Yield (block, key) for every scalar leaf under a scanned block."""
    if not isinstance(node, dict):
        return
    for block in blocks:
        blk = node.get(block)
        if isinstance(blk, dict):
            for key, value in blk.items():
                if isinstance(value, (str, int, float, bool)):
                    yield block, key


def discover_catalog_scalars(
    catalog_root: Path, blocks: Sequence[str]
) -> dict[str, set[str]]:
    """Scan every catalog manifest for scalar keys under the declared
    interpretation blocks (top-level + per-stage overrides).

    Returns a map of ``block.key`` → set of catalog files that declare it.
    """
    found: dict[str, set[str]] = {}
    if not blocks or not catalog_root.is_dir():
        return found
    for yaml_path in sorted(catalog_root.rglob("rocket_properties.yaml")):
        try:
            doc = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            continue
        if not isinstance(doc, dict):
            continue
        nodes: list[Any] = [doc]
        stages = doc.get("stages")
        if isinstance(stages, list):
            nodes.extend(s for s in stages if isinstance(s, dict))
        try:
            rel = str(yaml_path.relative_to(ROOT))
        except ValueError:
            rel = str(yaml_path)
        for node in nodes:
            for block, key in _iter_block_scalars(node, blocks):
                found.setdefault(f"{block}.{key}", set()).add(rel)
    return found


def discover_parser_fields(
    source_path: Path, function_name: str, blocks: Sequence[str]
) -> tuple[set[str], bool]:
    """AST-extract every interpretation-scalar key the parser reads from the
    declared blocks — the ``"key" in block`` / ``block["key"]`` / ``block.get(
    "key", ...)`` accesses inside ``function_name``.

    Returns ``(fields, function_found)``. ``fields`` is a set of ``block.key``
    strings; ``function_found`` is False when the parser function is absent
    (so the caller can fail loudly rather than silently pass on 0 fields).

    This makes the *parser* the source of truth for "what fields exist",
    independent of whether any catalog authors them (Rule #113 + user mandate:
    the UI is the foundation, even for a field the catalog never sets).
    """
    fields: set[str] = set()
    if not blocks or not source_path.is_file():
        return fields, False
    try:
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
    except SyntaxError:
        return fields, False
    fn = next(
        (
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == function_name
        ),
        None,
    )
    if fn is None:
        return fields, False
    blockset = set(blocks)
    for node in ast.walk(fn):
        # ``"key" in block``
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and isinstance(node.ops[0], ast.In)
            and isinstance(node.left, ast.Constant)
            and isinstance(node.left.value, str)
            and len(node.comparators) == 1
            and isinstance(node.comparators[0], ast.Name)
            and node.comparators[0].id in blockset
        ):
            fields.add(f"{node.comparators[0].id}.{node.left.value}")
        # ``block["key"]``
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id in blockset
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            fields.add(f"{node.value.id}.{node.slice.value}")
        # ``block.get("key", ...)``
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in blockset
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            fields.add(f"{node.func.value.id}.{node.args[0].value}")
    return fields, True


def _validate_parser_reach(
    classified: dict[str, dict[str, Any]],
    parser_fields: set[str],
    function_found: bool,
) -> list[str]:
    """Every interpretation scalar the parser reads must reach the operator.

    This is the foundation axis: it does not care whether any catalog authors
    the field. A parser field that is unclassified, or classified as something
    that never reaches the operator (table_reference/metadata/internal_only),
    is a Rule #113 violation regardless of catalog presence.
    """
    if not function_found:
        return [
            f"[parser-reach] parser function {PARSER_FUNCTION!r} was not found "
            f"in {PARSER_SOURCE_PATH.relative_to(ROOT)}; cannot verify that "
            "every interpretation scalar reaches the operator. The parser is "
            "the source of truth for which physics fields exist."
        ]
    issues: list[str] = []
    for key in sorted(parser_fields):
        item = classified.get(key)
        if item is None:
            issues.append(
                f"[parser-reach:{key}] the {PARSER_FUNCTION} parser reads this "
                "interpretation scalar (it changes the physics via its default "
                "even when no catalog authors it) but it is NOT classified in "
                "discovery.classified. The UI is the foundation: classify it "
                "operator_authorable/operator_visible with a co-located "
                "value+source surface, or debt (+remove_by_session)."
            )
            continue
        disp = item.get("disposition")
        if disp not in _PARSER_ALLOWED_DISPOSITIONS:
            issues.append(
                f"[parser-reach:{key}] disposition {disp!r} is not allowed for "
                "a parser interpretation scalar; a field the runtime reads to "
                "change the physics must reach the operator "
                "(operator_authorable/operator_visible) or be tracked as debt "
                "(+remove_by_session), never table_reference/metadata/"
                "internal_only."
            )
    return issues


def _validate_deferred(deferred: Any) -> list[str]:
    """A ``deferred`` scope names a physics-scalar block that is not auto-scanned
    yet. It must carry a rationale + removal session so the broader gap is
    visible and time-boxed, never silent (Rule #113 + Rule #7)."""
    issues: list[str] = []
    if deferred is None:
        return issues
    if not isinstance(deferred, list):
        return ["[discovery] deferred must be a list of scope mappings"]
    for item in deferred:
        if not isinstance(item, dict) or not isinstance(item.get("block"), str):
            issues.append("[discovery] each deferred scope needs a string 'block'")
            continue
        block = item["block"]
        if not str(item.get("rationale", "")).strip():
            issues.append(f"[discovery:deferred:{block}] requires a non-empty 'rationale'")
        if not str(item.get("remove_by_session", "")).strip():
            issues.append(
                f"[discovery:deferred:{block}] requires a non-empty 'remove_by_session'"
            )
    return issues


def _validate_discovery(
    doc: dict[str, Any],
    entry_ids: set[str],
    catalog_root: Path,
    check_parser_reach: bool = False,
) -> tuple[list[str], dict[str, Any]]:
    """Fail on any catalog interpretation scalar that is not classified.

    This is the root-cause guard: completeness is proven by the completeness
    of the *discovered* field set, not by the validity of the registered set.
    """
    empty_summary = {
        "discovered": 0,
        "classified": 0,
        "unregistered": 0,
        "stale": 0,
        "parser_fields": 0,
    }
    discovery = doc.get("discovery")
    if not isinstance(discovery, dict):
        return (
            [
                "[discovery] CATALOG_UI_REACH.yaml is missing the required "
                "'discovery' section (auto-scan of catalog interpretation "
                "scalars). Without it a new physics field can reach the runtime "
                "yet stay invisible to the operator and to this gate."
            ],
            empty_summary,
        )

    issues: list[str] = []
    blocks = discovery.get("scanned_blocks")
    if (
        not isinstance(blocks, list)
        or not blocks
        or not all(isinstance(b, str) and b.strip() for b in blocks)
    ):
        issues.append(
            "[discovery] scanned_blocks must be a non-empty list of block names"
        )
        blocks = []

    scanned_fields = discovery.get("scanned_fields", [])
    if (
        not isinstance(scanned_fields, list)
        or not all(
            isinstance(field, str)
            and field.count(".") == 1
            and all(part.strip() for part in field.split("."))
            for field in scanned_fields
        )
    ):
        issues.append(
            "[discovery] scanned_fields must be a list of 'block.field' names"
        )
        scanned_fields = []

    classified_raw = discovery.get("classified")
    if not isinstance(classified_raw, list):
        issues.append(
            "[discovery] classified must be a list of {key, disposition} mappings"
        )
        classified_raw = []

    classified: dict[str, dict[str, Any]] = {}
    for item in classified_raw:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            issues.append("[discovery] each classified item needs a string 'key'")
            continue
        key = item["key"]
        if key in classified:
            issues.append(f"[discovery:{key}] duplicate classification")
        classified[key] = item
        disp = item.get("disposition")
        if disp not in VALID_DISPOSITIONS:
            issues.append(
                f"[discovery:{key}] invalid disposition {disp!r}; expected one of "
                f"{sorted(VALID_DISPOSITIONS)}"
            )
            continue
        if disp in _ENTRY_DISPOSITIONS:
            ref = item.get("entry")
            if not isinstance(ref, str) or ref not in entry_ids:
                issues.append(
                    f"[discovery:{key}] disposition {disp!r} must reference an "
                    f"existing entries[].id via 'entry' (got {ref!r})"
                )
        elif disp == "debt":
            if not str(item.get("rationale", "")).strip():
                issues.append(f"[discovery:{key}] debt requires a non-empty 'rationale'")
            if not str(item.get("remove_by_session", "")).strip():
                issues.append(
                    f"[discovery:{key}] debt requires a non-empty 'remove_by_session'"
                )
        elif disp in _RATIONALE_DISPOSITIONS:
            if not str(item.get("rationale", "")).strip():
                issues.append(f"[discovery:{key}] {disp} requires a non-empty 'rationale'")

    issues.extend(_validate_deferred(discovery.get("deferred")))

    discovered = discover_catalog_scalars(catalog_root, blocks) if blocks else {}
    explicit_fields = set(scanned_fields)
    explicit_blocks = sorted({field.split(".", 1)[0] for field in explicit_fields})
    if explicit_blocks:
        explicit_discovered = discover_catalog_scalars(
            catalog_root, explicit_blocks
        )
        for key in explicit_fields:
            if key in explicit_discovered:
                discovered.setdefault(key, set()).update(explicit_discovered[key])
    for key in sorted(k for k in discovered if k not in classified):
        srcs = sorted(discovered[key])
        issues.append(
            f"[discovery:{key}] catalog interpretation scalar is not classified "
            f"in CATALOG_UI_REACH.yaml discovery.classified (found in "
            f"{len(srcs)} catalog(s), e.g. {srcs[0]}). Classify it as "
            f"operator_visible/operator_authorable (+entry), table_reference/"
            f"metadata/internal_only (+rationale), or debt (+rationale "
            f"+remove_by_session)."
        )
    stale = sorted(k for k in classified if k not in discovered)

    # ── Parser-reach axis: the foundation. Every interpretation scalar the
    #    parser reads must reach the operator, even when NO catalog authors it
    #    (the parser applies the default, which still changes the physics). ──
    parser_fields: set[str] = set()
    if check_parser_reach:
        parser_fields, parser_found = discover_parser_fields(
            PARSER_SOURCE_PATH, PARSER_FUNCTION, blocks
        )
        if explicit_blocks:
            explicit_parser_fields, explicit_parser_found = discover_parser_fields(
                PARSER_SOURCE_PATH, PARSER_FUNCTION, explicit_blocks
            )
            parser_fields.update(explicit_parser_fields & explicit_fields)
            parser_found = parser_found and explicit_parser_found
        issues.extend(_validate_parser_reach(classified, parser_fields, parser_found))

    return issues, {
        "discovered": len(discovered),
        "classified": len(classified),
        "unregistered": sum(1 for k in discovered if k not in classified),
        "stale": len(stale),
        "parser_fields": len(parser_fields),
    }


def derive_coverage(doc: dict[str, Any]) -> dict[str, Any]:
    """Derive Rule #61 coverage numbers for Rule #113 from the registry itself.

    A "surface" here is a physics/control interpretation scalar that owes the
    operator a co-located value+source display:
      * wired   = classified operator_authorable / operator_visible (full chain)
      * pending = classified debt (reaches runtime, no operator surface yet)
      * total   = wired + pending
    table_reference / metadata / internal_only are out of scope for the value
    surface count (their content reaches the operator via file rows, or they
    carry no runtime interpretation).
    """
    discovery = doc.get("discovery")
    classified = (
        discovery.get("classified") if isinstance(discovery, dict) else None
    )
    if not isinstance(classified, list):
        classified = []
    wired: list[str] = []
    pending: list[str] = []
    for item in classified:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            continue
        disp = item.get("disposition")
        if disp in _ENTRY_DISPOSITIONS:
            wired.append(item["key"])
        elif disp == "debt":
            pending.append(item["key"])
    return {
        "wired_surfaces": len(wired),
        "total_surfaces": len(wired) + len(pending),
        "pending_surfaces": sorted(pending),
    }


def _validate_coverage_sync(
    doc: dict[str, Any], scope_path: Path = SCOPE_COVERAGE_PATH
) -> list[str]:
    """Cross-check RULE_SCOPE_COVERAGE.yaml Rule #113 numbers against the
    registry-derived truth, so the coverage counts can no longer be
    hand-faked (the founding `2/2 closed` hid five tracked debt surfaces)."""
    derived = derive_coverage(doc)
    if not scope_path.exists():
        return []
    try:
        scope_doc = yaml.safe_load(scope_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return [f"[coverage] RULE_SCOPE_COVERAGE.yaml is not valid YAML: {exc}"]
    entries = scope_doc.get("entries") if isinstance(scope_doc, dict) else None
    if not isinstance(entries, list):
        return ["[coverage] RULE_SCOPE_COVERAGE.yaml has no 'entries' list"]
    entry = next(
        (
            e
            for e in entries
            if isinstance(e, dict) and e.get("rule_number") == 113
        ),
        None,
    )
    if entry is None:
        return ["[coverage] RULE_SCOPE_COVERAGE.yaml is missing the Rule #113 entry"]
    issues: list[str] = []
    for field_name in ("total_surfaces", "wired_surfaces"):
        actual = entry.get(field_name)
        expected = derived[field_name]
        if actual != expected:
            issues.append(
                f"[coverage] RULE_SCOPE_COVERAGE.yaml Rule #113 {field_name}="
                f"{actual!r} but the registry derives {expected} "
                f"(wired={derived['wired_surfaces']}, "
                f"pending={derived['pending_surfaces']}). Update the entry from "
                f"the registry — the numbers must not be hand-authored."
            )
    declared_pending = entry.get("pending_surfaces")
    if declared_pending is not None:
        declared = sorted(declared_pending) if isinstance(declared_pending, list) else None
        if declared != derived["pending_surfaces"]:
            issues.append(
                f"[coverage] RULE_SCOPE_COVERAGE.yaml Rule #113 pending_surfaces="
                f"{declared_pending!r} but the registry derives "
                f"{derived['pending_surfaces']}."
            )
    return issues


def run_audit(registry_path: Path | None = None) -> dict[str, Any]:
    entries = _load_registry(registry_path or REGISTRY_PATH)
    issues: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            issues.append("[<unknown-id>] registry entry must be a mapping")
            continue
        entry_id = entry.get("id")
        if isinstance(entry_id, str) and entry_id in seen:
            issues.append(f"[{entry_id}] duplicate registry id")
        elif isinstance(entry_id, str):
            seen.add(entry_id)
        issues.extend(_validate_entry(entry))
    disc_issues, disc_summary = _validate_discovery(
        _load_registry_doc(registry_path or REGISTRY_PATH),
        entry_ids=seen,
        catalog_root=CATALOG_ROOT,
        check_parser_reach=(registry_path or REGISTRY_PATH) == REGISTRY_PATH,
    )
    issues.extend(disc_issues)
    doc = _load_registry_doc(registry_path or REGISTRY_PATH)
    if (registry_path or REGISTRY_PATH) == REGISTRY_PATH:
        issues.extend(_validate_coverage_sync(doc))
    return {
        "summary": {
            "entries": len(entries),
            "operator_authorable": sum(
                1 for entry in entries if entry.get("audience") == "operator_authorable"
            ),
            **disc_summary,
            "issues": len(issues),
        },
        "issues": issues,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail when issues exist")
    mode.add_argument("--report", action="store_true", help="report without failing")
    mode.add_argument("--json", action="store_true", help="print JSON report")
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    args = parser.parse_args(argv)

    result = run_audit(args.registry)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for issue in result["issues"]:
            print(f"F113: {issue}")
        summary = result["summary"]
        print(
            "Rule #113 catalog-to-UI reach: "
            f"{summary['entries']} entries, "
            f"{summary.get('discovered', 0)} discovered scalars "
            f"({summary.get('unregistered', 0)} unregistered), "
            f"{summary.get('parser_fields', 0)} parser fields, "
            f"{summary['issues']} issue(s)"
        )
    if args.report or args.json:
        return 0
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
