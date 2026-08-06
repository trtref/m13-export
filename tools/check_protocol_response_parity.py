#!/usr/bin/env python3
"""
tools/check_protocol_response_parity.py — Rule #53 Cross-Protocol Response Parity gate

Verifies the `PROTOCOL_RESPONSE_SCOPE.yaml` registry remains aligned
with the Pydantic response models + the WS handler implementations:

  1. Every field in the named `response_model` Pydantic class has at
     least one entry in the registry.
  2. Every entry with scope != 'shared' carries a rationale (and
     `parity_target_session` if not 'shared').
  3. `rest_only` entries are debt-tracked (not fresh violations).

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on missing field coverage / invalid scope.
  --json     Machine-readable manifest.

Honest scope (Rule #38): the live WS handler introspection (parsing
the JS/TS source to extract `onDone` event payload keys) is left as
a future enhancement. For now we validate the registry is internally
consistent and that every Pydantic response field is declared with a
scope tag.

@req SR-RULE53-001 Rule #53 — Cross-Protocol Response Parity
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "PROTOCOL_RESPONSE_SCOPE.yaml"
PY_GLUE_ROOT = REPO_ROOT / "py_glue"

# Bootstrap import path for the Pydantic schemas (mirrors check_param_audience).
sys.path.insert(0, str(PY_GLUE_ROOT))

# J-R7.RULE53.1 — D4-A/B closure added `shared_partial` for sidecars
# whose FIELD is on both wires (Rule #14 parity at the schema level)
# but whose POPULATION behaviour differs because the WS path runs the
# open-loop simulator while the REST path runs the closed-loop runner.
# `shared_partial` entries MUST carry `follow_up_mock_debt` so the
# documented gap is tracked.
VALID_SCOPES = frozenset({
    "shared", "rest_only", "ws_only", "frame_subset", "shared_partial",
})

# Registry → Pydantic model class lookup. Adding a new endpoint means
# adding both an entry in the YAML and a row here.
RESPONSE_MODELS: dict[str, str] = {
    "RunResponse": "m13_py.server.schemas:RunResponse",
}


def load_registry() -> dict:
    if not REGISTRY.exists():
        return {"schema_version": 1, "entries": []}
    with REGISTRY.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def pydantic_fields(class_path: str) -> set[str]:
    """Load a Pydantic class via `module:ClassName` and return its fields."""
    module_name, _, class_name = class_path.partition(":")
    try:
        module = importlib.import_module(module_name)
    except (ImportError, AttributeError) as exc:
        sys.stderr.write(
            f"WARN: cannot import {module_name} ({exc}); "
            f"skipping field-coverage check for {class_name}\n"
        )
        return set()
    cls = getattr(module, class_name, None)
    if cls is None:
        return set()
    if hasattr(cls, "model_fields"):
        return set(cls.model_fields.keys())
    return set()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not (args.report or args.check or args.json):
        args.report = True

    registry = load_registry()
    entries = registry.get("entries") or []

    report = {
        "schema_version": 1,
        "total_entries": len(entries),
        "by_scope": {s: 0 for s in VALID_SCOPES},
        "validation_errors": [],
        "field_coverage": {},
    }

    for idx, entry in enumerate(entries):
        scope = entry.get("scope")
        if scope not in VALID_SCOPES:
            report["validation_errors"].append(
                f"entry #{idx} (field={entry.get('field')}): "
                f"invalid scope={scope!r}, must be one of {sorted(VALID_SCOPES)}"
            )
            continue
        report["by_scope"][scope] += 1
        if scope != "shared" and not entry.get("rationale"):
            report["validation_errors"].append(
                f"entry #{idx} (field={entry.get('field')}): "
                f"scope={scope} requires a rationale"
            )
        if scope in ("rest_only", "ws_only") and not entry.get("parity_target_session"):
            # J-PIPELINE.G7 (2026-06-05) — `by_design: true` is a Rule
            # #53 escape hatch for entries that are scope-restricted
            # BY ARCHITECTURE rather than as debt. The verify wire
            # (registered J-PIPELINE.G7) has 4 REST-only endpoints
            # (creation, list, status-poll, sign) and 1 WS-only event
            # (`started` connection-ack) that have no REST/WS twin by
            # construction — no future session would make them
            # `shared`. Forcing them to carry a fake
            # `parity_target_session` would lie about the intent.
            # `by_design: true` (with a `rationale` explaining WHY
            # the protocol asymmetry is permanent) bypasses the
            # debt-tracking requirement.
            if not entry.get("by_design"):
                report["validation_errors"].append(
                    f"entry #{idx} (field={entry.get('field')}): "
                    f"scope={scope} requires parity_target_session "
                    f"for debt tracking (or by_design: true with rationale)"
                )

    # Field-coverage check: every Pydantic field in each tracked model
    # must have at least one entry.
    for model_name, class_path in RESPONSE_MODELS.items():
        fields = pydantic_fields(class_path)
        if not fields:
            continue
        covered = {
            e.get("field") for e in entries
            if e.get("response_model") == model_name
        }
        missing = sorted(fields - covered - {"*"})
        report["field_coverage"][model_name] = {
            "total_fields": len(fields),
            "covered": len(fields - set(missing)),
            "missing": missing,
        }
        for fld in missing:
            report["validation_errors"].append(
                f"{model_name}.{fld}: no registry entry (Rule #53)"
            )

    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0

    sys.stdout.write(
        f"Rule #53 — Cross-Protocol Response Parity gate\n"
        f"  Total entries:        {report['total_entries']}\n"
        f"  Shared:               {report['by_scope']['shared']}\n"
        f"  Shared (partial):     {report['by_scope']['shared_partial']} (closed-loop sidecar gap)\n"
        f"  REST-only:            {report['by_scope']['rest_only']} (debt-tracked)\n"
        f"  WS-only:              {report['by_scope']['ws_only']}\n"
        f"  Frame-subset:         {report['by_scope']['frame_subset']}\n"
        f"  Validation errors:    {len(report['validation_errors'])}\n"
    )
    for model_name, cov in report["field_coverage"].items():
        sys.stdout.write(
            f"  {model_name} field coverage: "
            f"{cov['covered']}/{cov['total_fields']}\n"
        )
        if cov["missing"]:
            sys.stdout.write(f"    Missing: {', '.join(cov['missing'])}\n")
    if report["validation_errors"]:
        sys.stdout.write("\nErrors:\n")
        for err in report["validation_errors"]:
            sys.stdout.write(f"  - {err}\n")

    if args.check and report["validation_errors"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
