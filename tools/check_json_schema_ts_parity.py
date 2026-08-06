#!/usr/bin/env python3
"""
tools/check_json_schema_ts_parity.py — Rule #64 boundary gate (JSON Schema ↔ TS).

Rule #64 (Cross-Language Parity Universal) catalogues SIX cross-language
boundaries. This gate guards the `json_schema_ts` boundary: the canonical
catalog schema

    web/public/data/rocket_models/_schema/universal_spec_v2.json

and its hand-written TypeScript mirror

    web/src/types/rocket.ts :: interface RocketYamlV2

The `RocketYamlV2` interface self-documents as "mirror of
universal_spec_v2.json" — but nothing enforced it. A schema property added
without updating the TS interface drifts silently (F64): the catalog YAML
carries the new section, the TS type doesn't declare it, so every Vue
consumer that reads it through `RocketYamlV2` either type-errors or silently
sees `undefined`. The founding instance (J-R7.RULE64.JSON, 2026-06-29): the
schema had 16 top-level properties, `RocketYamlV2` declared only 14 —
`recommended_gnc` + `recommended_mission` were missing, so a PARALLEL typed
path (`rocketStore.propertiesById`) emerged to read them (the exact symptom
the rule warns about).

Scope (deliberately top-level): the gate compares the schema's top-level
`properties` keys against the field names of `RocketYamlV2`. Top-level parity
catches the highest-impact drift class — a whole catalog section missing from
the TS mirror. Deeper per-field nested parity (meta.*, geometry.*, …) is a
documented follow-up; those sub-fields are far more stable than the top-level
section list.

The schema uses snake_case keys and `RocketYamlV2` mirrors the RAW YAML
(also snake_case: `schema_version`, `mass`, `recommended_gnc`), so names are
compared verbatim — no alias generator (unlike the TS↔Pydantic boundary,
which uses camelCase aliases and is guarded by check_ts_python_schema_parity).

Intentional divergence (a schema property a TS consumer deliberately ignores,
or a TS-only convenience field) is recorded in
`docs/system/JSON_SCHEMA_TS_PARITY_ALLOW_LIST.yaml` with a per-entry rationale.

Modes:
  --check    Exit 1 on any unallowed drift (CI default). Ships blocking + clean.
  --report   Emit findings, always exit 0 (advisory — local nudges).
  --json     Machine-readable manifest, exit 0 always.

@req SR-RULE64-001 Rule #64 — Cross-Language Parity Universal (json_schema_ts)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print(
        "Rule #64 json_schema_ts gate requires PyYAML. Install: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA = (
    REPO_ROOT
    / "web"
    / "public"
    / "data"
    / "rocket_models"
    / "_schema"
    / "universal_spec_v2.json"
)
TS_MIRROR = REPO_ROOT / "web" / "src" / "types" / "rocket.ts"
TS_INTERFACE = "RocketYamlV2"
ALLOW_LIST = REPO_ROOT / "docs" / "system" / "JSON_SCHEMA_TS_PARITY_ALLOW_LIST.yaml"


def extract_schema_properties(schema_text: str) -> set[str]:
    """Top-level `properties` keys of the JSON Schema document."""
    data = json.loads(schema_text)
    props = data.get("properties", {})
    if not isinstance(props, dict):
        return set()
    return set(props.keys())


def extract_ts_interface_fields(ts_text: str, interface: str) -> set[str]:
    """Field names declared in `export interface <interface> { ... }`.

    Brace-depth walker (not a single regex) so nested object-literal types
    inside the interface don't leak their inner keys. Only fields declared at
    interface depth 1 are returned.
    """
    # Find the interface opening line.
    open_re = re.compile(
        r"export\s+interface\s+" + re.escape(interface) + r"\s*\{"
    )
    m = open_re.search(ts_text)
    if not m:
        raise ValueError(
            f"interface {interface} not found in TS mirror (gate contract broken)"
        )

    fields: set[str] = set()
    depth = 0
    started = False
    # Walk character regions line-by-line from the opening brace.
    body = ts_text[m.end() - 1:]  # start at the `{`
    field_re = re.compile(r"^\s*(\w+)\??\s*:")
    for raw_line in body.splitlines():
        # Update brace depth using this line's net braces.
        opens = raw_line.count("{")
        closes = raw_line.count("}")
        if not started:
            # The first line carries the opening `{`.
            depth += opens - closes
            started = True
            continue
        # A field declared at interface depth 1 (before this line's braces).
        if depth == 1:
            fm = field_re.match(raw_line)
            if fm:
                fields.add(fm.group(1))
        depth += opens - closes
        if depth <= 0:
            break
    return fields


def load_allow_list() -> dict[str, Any]:
    """Parse the intentional-divergence allow-list (schema_only / ts_only)."""
    out: dict[str, set[str]] = {"schema_only": set(), "ts_only": set()}
    if not ALLOW_LIST.is_file():
        return {"schema_only": set(), "ts_only": set(), "raw": []}
    data = yaml.safe_load(ALLOW_LIST.read_text(encoding="utf-8")) or {}
    raw = data.get("entries", []) or []
    for e in raw:
        if not isinstance(e, dict):
            continue
        side = e.get("side")
        prop = e.get("property")
        if side in out and prop:
            out[side].add(str(prop))
    out["raw"] = raw  # type: ignore[assignment]
    return out  # type: ignore[return-value]


def run_checks(
    schema_path: Path = SCHEMA,
    ts_path: Path = TS_MIRROR,
    interface: str = TS_INTERFACE,
) -> dict[str, Any]:
    """Pure check: diff schema top-level properties against the TS mirror."""
    if not schema_path.is_file():
        return _err(f"schema not found: {schema_path}")
    if not ts_path.is_file():
        return _err(f"TS mirror not found: {ts_path}")

    try:
        schema_props = extract_schema_properties(
            schema_path.read_text(encoding="utf-8")
        )
    except (json.JSONDecodeError, ValueError) as exc:
        return _err(f"cannot parse schema: {exc}")

    try:
        ts_fields = extract_ts_interface_fields(
            ts_path.read_text(encoding="utf-8"), interface
        )
    except ValueError as exc:
        return _err(str(exc))

    allow = load_allow_list()
    schema_only = (schema_props - ts_fields) - allow["schema_only"]
    ts_only = (ts_fields - schema_props) - allow["ts_only"]

    issues: list[str] = []
    for p in sorted(schema_only):
        issues.append(
            f"schema property '{p}' missing from TS interface {interface} "
            f"(add it to {ts_path.name} or allow-list it)"
        )
    for p in sorted(ts_only):
        issues.append(
            f"TS field '{p}' in {interface} has no matching schema property "
            f"(remove it, fix the schema, or allow-list it)"
        )

    return {
        "ok": not issues,
        "issues": issues,
        "schema_property_count": len(schema_props),
        "ts_field_count": len(ts_fields),
        "schema_only": sorted(schema_only),
        "ts_only": sorted(ts_only),
        "allow_listed": len(allow["schema_only"]) + len(allow["ts_only"]),
    }


def _err(msg: str) -> dict[str, Any]:
    return {
        "ok": False,
        "issues": [msg],
        "schema_property_count": 0,
        "ts_field_count": 0,
        "schema_only": [],
        "ts_only": [],
        "allow_listed": 0,
    }


def _print_human(summary: dict[str, Any]) -> None:
    print("Rule #64 — JSON Schema ↔ TS parity (json_schema_ts boundary)")
    print(
        f"  schema properties: {summary['schema_property_count']}  "
        f"TS {TS_INTERFACE} fields: {summary['ts_field_count']}  "
        f"allow-listed: {summary['allow_listed']}"
    )
    if summary["issues"]:
        print("  DRIFT:")
        for issue in summary["issues"]:
            print(f"    - {issue}")
    else:
        print(
            "  OK: every schema top-level property is mirrored in "
            f"{TS_INTERFACE} (or allow-listed)."
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Rule #64 JSON-Schema ↔ TS parity meta-gate"
    )
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="exit 1 on drift (CI)")
    g.add_argument("--report", action="store_true", help="advisory, always exit 0")
    g.add_argument("--json", action="store_true", help="machine-readable, exit 0")
    args = ap.parse_args(argv)

    summary = run_checks()

    if args.json:
        print(json.dumps(summary, indent=2))
        return 0

    _print_human(summary)

    if args.check:
        return 1 if summary["issues"] else 0
    return 0  # --report / default


if __name__ == "__main__":
    raise SystemExit(main())
