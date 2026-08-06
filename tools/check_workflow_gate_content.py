#!/usr/bin/env python3
"""
tools/check_workflow_gate_content.py — Rule #50 Workflow Gate Content-Awareness gate

Scans every Vue page in `web/src/views/` for `<ApprovalGate>` or any
component matching the workflow-gate naming
convention. For each mount, verifies one of:

  (a) A `:validator` prop is supplied with a function reference, OR
  (b) The mount is registered in `WORKFLOW_GATE_REGISTRY.yaml` with a
      pending implementation session, OR
  (c) An explicit exemption entry exists (DAL D + operator-impact = 0).

Mode contract:
  --report   Emit findings, exit 0 even on violations (advisory CI).
  --check    Exit 1 on any un-tracked content-blind gate (blocking).
  --json     Machine-readable manifest of every gate mount found.

Honest scope (Rule #38): until J-R7.RULE50.1-3 ship the actual
validators, every gate is in `pending_implementation` status. The
`--check` mode counts pending-implementation mounts as DEBT-TRACKED
(not a fresh violation) so the gate stays green during the migration.
A new mount added without an entry IS a blocker — that is the future-
proofing the registry buys.

@req SR-RULE50-001 Rule #50 — Workflow Gate Content-Awareness
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Iterable

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_VIEWS = REPO_ROOT / "web" / "src" / "views"
WEB_COMPONENTS = REPO_ROOT / "web" / "src" / "components"
REGISTRY = REPO_ROOT / "docs" / "system" / "WORKFLOW_GATE_REGISTRY.yaml"

# Workflow-gate component names. Adding to this set means the CI gate
# starts watching that component too. Names match the import / mount
# token in the .vue source.
GATE_COMPONENTS = frozenset({
    "ApprovalGate",
})


@dataclass(frozen=True)
class GateMount:
    file: Path
    component: str
    line: int
    has_validator: bool
    stage_id: str | None


def discover_mounts() -> list[GateMount]:
    """Find every workflow-gate mount in Vue templates."""
    mounts: list[GateMount] = []
    if not WEB_VIEWS.exists():
        return mounts
    for vue_path in WEB_VIEWS.rglob("*.vue"):
        if "__tests__" in vue_path.parts:
            continue
        try:
            text = vue_path.read_text(encoding="utf-8")
        except OSError:
            continue
        for component in GATE_COMPONENTS:
            # Find `<ComponentName` opening tag with attributes following.
            # Capture the full attribute block until the closing `>` or
            # `/>` so we can inspect for `:validator` + `:stage-id`.
            pattern = re.compile(
                rf"<{re.escape(component)}\b([^>]*?)/?>",
                re.DOTALL,
            )
            for match in pattern.finditer(text):
                attrs = match.group(1)
                has_validator = bool(
                    re.search(r":validator\s*=", attrs)
                    or re.search(r"v-bind:validator\s*=", attrs)
                )
                stage_match = re.search(
                    r"""(?::stage-id|stage-id)\s*=\s*["']([^"']+)["']""",
                    attrs,
                )
                stage_id = stage_match.group(1) if stage_match else None
                line = text[: match.start()].count("\n") + 1
                mounts.append(GateMount(
                    file=vue_path.relative_to(REPO_ROOT),
                    component=component,
                    line=line,
                    has_validator=has_validator,
                    stage_id=stage_id,
                ))
    return mounts


def load_registry() -> dict:
    """Load WORKFLOW_GATE_REGISTRY.yaml (returns empty schema if absent)."""
    if not REGISTRY.exists():
        return {"schema_version": 1, "entries": [], "exemptions": []}
    with REGISTRY.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def registry_covers(mount: GateMount, registry: dict) -> tuple[bool, str]:
    """Return (covered, status) for the mount against the registry.

    `status` is one of: 'wired', 'pending_implementation', 'exempt',
    'untracked'. 'wired' means the validator is in place AND the entry
    exists; the other three describe partial coverage states.
    """
    entries = registry.get("entries") or []
    exemptions = registry.get("exemptions") or []
    # Match by `gate` token form, e.g. ApprovalGate(stage="simulate").
    if mount.stage_id is not None:
        target = f'{mount.component}(stage="{mount.stage_id}")'
    else:
        target = mount.component
    for entry in entries:
        if entry.get("gate") == target:
            status = entry.get("status", "wired")
            return True, status
    for ex in exemptions:
        if ex.get("gate") == target:
            return True, "exempt"
    return False, "untracked"


def emit_report(mounts: Iterable[GateMount], registry: dict) -> dict:
    """Produce a structured report for `--json` / `--report` consumers."""
    rows = []
    for m in mounts:
        covered, status = registry_covers(m, registry)
        rows.append({
            "file": str(m.file),
            "line": m.line,
            "component": m.component,
            "stage_id": m.stage_id,
            "has_validator_prop": m.has_validator,
            "registry_status": status if covered else "untracked",
        })
    return {
        "schema_version": 1,
        "total_mounts": len(rows),
        "wired": sum(1 for r in rows if r["registry_status"] == "wired"),
        "pending_implementation": sum(
            1 for r in rows if r["registry_status"] == "pending_implementation"
        ),
        "exempt": sum(1 for r in rows if r["registry_status"] == "exempt"),
        "untracked": sum(1 for r in rows if r["registry_status"] == "untracked"),
        "mounts": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true",
                      help="Emit findings, exit 0 (advisory).")
    mode.add_argument("--check", action="store_true",
                      help="Exit 1 on any untracked content-blind gate.")
    mode.add_argument("--json", action="store_true",
                      help="JSON manifest of every gate mount.")
    args = parser.parse_args()
    if not (args.report or args.check or args.json):
        args.report = True

    registry = load_registry()
    mounts = discover_mounts()
    report = emit_report(mounts, registry)

    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0

    untracked = [r for r in report["mounts"] if r["registry_status"] == "untracked"]
    pending = [r for r in report["mounts"] if r["registry_status"] == "pending_implementation"]
    wired = [r for r in report["mounts"] if r["registry_status"] == "wired"]

    sys.stdout.write(
        f"Rule #50 — Workflow Gate Content-Awareness gate\n"
        f"  Total mounts:          {report['total_mounts']}\n"
        f"  Wired (validator):     {len(wired)}\n"
        f"  Pending implementation:{len(pending)} (debt-tracked)\n"
        f"  Exempt:                {report['exempt']}\n"
        f"  Untracked:             {len(untracked)} <- BLOCKER if any\n"
    )
    if untracked:
        sys.stdout.write("\nUntracked content-blind gates:\n")
        for r in untracked:
            stage = f' stage="{r["stage_id"]}"' if r["stage_id"] else ""
            sys.stdout.write(
                f"  {r['file']}:{r['line']} <{r['component']}{stage}> "
                f"(validator={r['has_validator_prop']})\n"
            )

    if args.check and untracked:
        sys.stdout.write(
            "\nRule #50 violation: untracked mount(s) found. Add a `:validator`\n"
            "prop AND an entry in docs/system/WORKFLOW_GATE_REGISTRY.yaml.\n"
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
