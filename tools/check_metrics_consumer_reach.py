#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-MOC Phase 1 — Metrics → UI Consumer drift gate.

Closes the output-side reach gap (system-wide pattern P3 — "Observe-only
metrics"): a `Field(...)` declaration in `py_glue/m13_py/server/acceptance.py`
that crosses the wire to `RunResponse` and reaches NO operator-facing
surface (HUD, chart, map, review card). Pre-fix, ~4 launcher metrics shipped
this way (see MOCK_DEBT `launcher-release-metrics-observe-only`). Without
a gate, every new metric can repeat the pattern silently.

This gate enforces, for every `Field(...)` inside `LauncherReleaseMetrics`
and `AcceptanceReport` Pydantic models, one of:

  (a) ``status: wired``            — ≥1 entry in `consumers` with `kind:` +
                                     `location: file:line` of an operator-
                                     visible consumer.
  (b) ``status: observe_only``     — computed today, no UI surface yet; MUST
                                     carry a `mock_debt_id` (pointing to
                                     `docs/system/MOCK_DEBT.yaml`) and a
                                     `promotion_session` (the J-XXX session
                                     expected to flip status to `wired`).
  (c) ``status: internal_design_only`` — qualifier / annotation never
                                     directly displayed; MUST carry a
                                     `rationale`.
  (d) ``status: deprecated``       — slated for removal; MUST carry a
                                     `remove_session`.

Rule #15 single-source-of-truth: the metric set is parsed AT GATE TIME from
`acceptance.py` AST, so adding a `Field(...)` automatically widens the
gate's scope without a separate registry of which metrics exist.

Companion of `tools/check_runtime_reachability.py` (input-side reach) and
`tools/check_acceptance_completeness.py` (Rule #17 completeness, distinct
invariant) — same exit-code contract, same waiver pattern.

Exit codes:

    0   every metric is registered AND its registry entry satisfies its
        own status contract.
    1   one or more metrics are unregistered OR carry an invalid entry
        (missing consumer / missing mock_debt / missing rationale).
    2   usage error (bad CLI / missing source files / malformed YAML).

Usage:

    python3 tools/check_metrics_consumer_reach.py            # check, fail on drift
    python3 tools/check_metrics_consumer_reach.py --report   # audit mode, exit 0
    python3 tools/check_metrics_consumer_reach.py --json     # machine-readable

@req SR-MOC-METRIC-REACH-001 Output-side reach invariant for AcceptanceReport
                             and LauncherReleaseMetrics.
"""
from __future__ import annotations

import argparse
import ast
import dataclasses
import json
import re
import sys
from pathlib import Path
from typing import Iterable


try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    print("ERROR: PyYAML not installed. `pip install pyyaml`.", file=sys.stderr)
    sys.exit(2)

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE_PY = REPO_ROOT / "py_glue" / "m13_py" / "server" / "acceptance.py"
REGISTRY_YAML = REPO_ROOT / "docs" / "system" / "METRICS_CONSUMER_REGISTRY.yaml"
MOCK_DEBT_YAML = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

# Pydantic classes that emit operator-facing metrics across the wire. The
# gate scopes itself to these two classes (Rule #15 — list lives here,
# but it must match acceptance.py exactly; widening the scope means adding
# a class here in the same commit that adds it to acceptance.py).
SCOPED_CLASSES = ("LauncherReleaseMetrics", "AcceptanceReport")

VALID_STATUSES = frozenset(
    {"wired", "observe_only", "internal_design_only", "deprecated"}
)
VALID_CONSUMER_KINDS = frozenset({"ui", "ci_gate", "review_card"})


@dataclasses.dataclass
class Issue:
    metric_id: str
    kind: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return dataclasses.asdict(self)


# ---------------------------------------------------------------------------
# Source-of-truth parsing
# ---------------------------------------------------------------------------
def _class_to_namespace(class_name: str) -> str:
    """`LauncherReleaseMetrics` → `launcher_release_metrics`."""
    out: list[str] = []
    for i, ch in enumerate(class_name):
        if ch.isupper() and i > 0:
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


def _parse_acceptance_fields() -> dict[str, tuple[str, int]]:
    """Return ``{metric_id: (relpath, lineno)}`` for every ``Field(...)``
    declaration inside one of `SCOPED_CLASSES`. The lineno is the line of
    the AnnAssign target (the field name), which is what the registry's
    `schema_location` points at.
    """
    src = ACCEPTANCE_PY.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(ACCEPTANCE_PY))
    relpath = str(ACCEPTANCE_PY.relative_to(REPO_ROOT))
    out: dict[str, tuple[str, int]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        if node.name not in SCOPED_CLASSES:
            continue
        namespace = _class_to_namespace(node.name)
        for stmt in node.body:
            # We want `field_name: type = Field(...)` — AnnAssign with a
            # Call value whose func is `Field`.
            if not isinstance(stmt, ast.AnnAssign):
                continue
            if not isinstance(stmt.target, ast.Name):
                continue
            if not isinstance(stmt.value, ast.Call):
                continue
            func = stmt.value.func
            if not (isinstance(func, ast.Name) and func.id == "Field"):
                continue
            metric_id = f"{namespace}.{stmt.target.id}"
            out[metric_id] = (relpath, stmt.target.lineno)
    return out


# ---------------------------------------------------------------------------
# Registry loading
# ---------------------------------------------------------------------------
def _load_registry() -> tuple[list[dict], dict[str, dict]]:
    """Return (raw_entries_list, {metric_id: entry}). Raises on malformed
    YAML or duplicate metric_id (Rule #15 — registry is the SoT, no
    duplicates allowed).
    """
    raw = yaml.safe_load(REGISTRY_YAML.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise RuntimeError(
            f"{REGISTRY_YAML} root must be a mapping, got {type(raw).__name__}"
        )
    entries = raw.get("entries") or []
    if not isinstance(entries, list):
        raise RuntimeError(
            f"{REGISTRY_YAML} `entries` must be a list, got {type(entries).__name__}"
        )
    index: dict[str, dict] = {}
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise RuntimeError(
                f"{REGISTRY_YAML} entry #{i} must be a mapping, got "
                f"{type(entry).__name__}"
            )
        mid = entry.get("metric_id")
        if not isinstance(mid, str) or not mid:
            raise RuntimeError(
                f"{REGISTRY_YAML} entry #{i} missing/invalid `metric_id`"
            )
        if mid in index:
            raise RuntimeError(
                f"{REGISTRY_YAML} duplicate `metric_id` {mid!r} — Rule #15"
            )
        index[mid] = entry
    return entries, index


# ---------------------------------------------------------------------------
# MOCK_DEBT cross-check for `observe_only` entries
# ---------------------------------------------------------------------------
def _load_mock_debt_ids() -> set[str]:
    """Return the set of `id:` values present in MOCK_DEBT.yaml so an
    `observe_only` entry's `mock_debt_id` can be verified to actually
    exist. Returns an empty set if the YAML is unreadable (the gate then
    skips the cross-check rather than failing — the MOCK_DEBT scanner
    owns its own integrity gate).
    """
    try:
        raw = load_mock_debt(MOCK_DEBT_YAML, include_archive=True)
    except (OSError, ValueError):
        return set()
    entries = raw.get("entries") or []
    out: set[str] = set()
    for entry in entries:
        if isinstance(entry, dict):
            mid = entry.get("id")
            if isinstance(mid, str):
                out.add(mid)
    return out


# ---------------------------------------------------------------------------
# Consumer location verification
# ---------------------------------------------------------------------------
_FILE_LINE_RE = re.compile(r"^(?P<path>[^:]+):(?P<line>\d+)$")


def _validate_file_line(value: object) -> str | None:
    """Return None if `value` is a well-formed `path:lineno` string AND the
    file exists. Return an error reason string otherwise.
    """
    if not isinstance(value, str):
        return f"expected `path:lineno` string, got {type(value).__name__}"
    m = _FILE_LINE_RE.match(value)
    if not m:
        return f"not in `path:lineno` form: {value!r}"
    path = REPO_ROOT / m.group("path")
    if not path.exists():
        return f"file does not exist: {value}"
    return None


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------
def audit() -> tuple[list[Issue], dict]:
    """Run the gate. Returns (issues, summary)."""
    fields = _parse_acceptance_fields()
    _, registry = _load_registry()
    debt_ids = _load_mock_debt_ids()

    issues: list[Issue] = []
    summary: dict[str, object] = {
        "fields_in_source": sorted(fields.keys()),
        "entries_in_registry": sorted(registry.keys()),
        "by_status": {s: [] for s in sorted(VALID_STATUSES)},
    }

    # (1) every Field in source must have a registry entry.
    for metric_id in sorted(fields.keys()):
        if metric_id not in registry:
            relpath, lineno = fields[metric_id]
            issues.append(
                Issue(
                    metric_id=metric_id,
                    kind="missing_entry",
                    detail=(
                        f"`Field(...)` declared at {relpath}:{lineno} has no "
                        f"entry in {REGISTRY_YAML.relative_to(REPO_ROOT)}. "
                        f"Add an entry with `status:` from "
                        f"{sorted(VALID_STATUSES)!r}."
                    ),
                )
            )

    # (2) every registry entry must correspond to a Field in source.
    for metric_id in sorted(registry.keys()):
        if metric_id not in fields:
            issues.append(
                Issue(
                    metric_id=metric_id,
                    kind="orphan_entry",
                    detail=(
                        f"registry entry exists but no matching `Field(...)` in "
                        f"{ACCEPTANCE_PY.relative_to(REPO_ROOT)} under "
                        f"{SCOPED_CLASSES}. Remove the entry or restore the "
                        f"field (Rule #15)."
                    ),
                )
            )

    # (3) per-entry status contract.
    for metric_id, entry in sorted(registry.items()):
        if metric_id not in fields:
            # Already flagged as orphan above; skip per-entry contract checks.
            continue
        status = entry.get("status")
        if status not in VALID_STATUSES:
            issues.append(
                Issue(
                    metric_id=metric_id,
                    kind="invalid_status",
                    detail=(
                        f"status={status!r} not in {sorted(VALID_STATUSES)!r}"
                    ),
                )
            )
            continue
        summary["by_status"][status].append(metric_id)

        # `schema_location` must match the Field's file:line exactly.
        relpath, lineno = fields[metric_id]
        expected = f"{relpath}:{lineno}"
        actual = entry.get("schema_location")
        if actual != expected:
            issues.append(
                Issue(
                    metric_id=metric_id,
                    kind="schema_location_mismatch",
                    detail=(
                        f"registry says schema_location={actual!r} but "
                        f"`Field(...)` is at {expected!r}. Update the "
                        f"registry (Rule #15)."
                    ),
                )
            )

        if status == "wired":
            consumers = entry.get("consumers")
            if not isinstance(consumers, list) or not consumers:
                issues.append(
                    Issue(
                        metric_id=metric_id,
                        kind="wired_no_consumer",
                        detail=(
                            "status=wired requires at least one `consumers:` "
                            "entry with `kind:` + `location: file:line`."
                        ),
                    )
                )
            else:
                for i, c in enumerate(consumers):
                    if not isinstance(c, dict):
                        issues.append(
                            Issue(
                                metric_id=metric_id,
                                kind="wired_malformed_consumer",
                                detail=f"consumer #{i} not a mapping",
                            )
                        )
                        continue
                    kind = c.get("kind")
                    if kind not in VALID_CONSUMER_KINDS:
                        issues.append(
                            Issue(
                                metric_id=metric_id,
                                kind="wired_invalid_consumer_kind",
                                detail=(
                                    f"consumer #{i} kind={kind!r} not in "
                                    f"{sorted(VALID_CONSUMER_KINDS)!r}"
                                ),
                            )
                        )
                    err = _validate_file_line(c.get("location"))
                    if err:
                        issues.append(
                            Issue(
                                metric_id=metric_id,
                                kind="wired_invalid_consumer_location",
                                detail=f"consumer #{i}: {err}",
                            )
                        )
                    if not isinstance(c.get("purpose"), str) or not c.get(
                        "purpose"
                    ):
                        issues.append(
                            Issue(
                                metric_id=metric_id,
                                kind="wired_consumer_missing_purpose",
                                detail=(
                                    f"consumer #{i} missing non-empty "
                                    f"`purpose` (Rule #36 — say WHAT the "
                                    f"surface shows)."
                                ),
                            )
                        )
        elif status == "observe_only":
            debt_id = entry.get("mock_debt_id")
            if not isinstance(debt_id, str) or not debt_id:
                issues.append(
                    Issue(
                        metric_id=metric_id,
                        kind="observe_only_missing_mock_debt",
                        detail=(
                            "status=observe_only requires `mock_debt_id:` "
                            "pointing to a MOCK_DEBT.yaml entry."
                        ),
                    )
                )
            elif debt_ids and debt_id not in debt_ids:
                issues.append(
                    Issue(
                        metric_id=metric_id,
                        kind="observe_only_dangling_mock_debt",
                        detail=(
                            f"mock_debt_id={debt_id!r} not found in "
                            f"{MOCK_DEBT_YAML.relative_to(REPO_ROOT)}"
                        ),
                    )
                )
            if not isinstance(
                entry.get("promotion_session"), str
            ) or not entry.get("promotion_session"):
                issues.append(
                    Issue(
                        metric_id=metric_id,
                        kind="observe_only_missing_promotion_session",
                        detail=(
                            "status=observe_only requires `promotion_session:` "
                            "(the J-XXX session that flips status to wired)."
                        ),
                    )
                )
        elif status == "internal_design_only":
            if not isinstance(entry.get("rationale"), str) or not entry.get(
                "rationale"
            ):
                issues.append(
                    Issue(
                        metric_id=metric_id,
                        kind="internal_missing_rationale",
                        detail=(
                            "status=internal_design_only requires a "
                            "`rationale:` explaining why no operator-facing "
                            "surface is needed (Rule #38 honesty)."
                        ),
                    )
                )
        elif status == "deprecated":
            if not isinstance(
                entry.get("remove_session"), str
            ) or not entry.get("remove_session"):
                issues.append(
                    Issue(
                        metric_id=metric_id,
                        kind="deprecated_missing_remove_session",
                        detail=(
                            "status=deprecated requires `remove_session:` "
                            "(Rule #11 closure discipline)."
                        ),
                    )
                )

    summary["issue_count"] = len(issues)
    return issues, summary


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def _print_report(summary: dict, issues: Iterable[Issue]) -> None:
    print()
    print("Output-side reach (J-MOC Phase 1) — registry coverage report")
    print(f"  source:    {ACCEPTANCE_PY.relative_to(REPO_ROOT)}")
    print(f"  registry:  {REGISTRY_YAML.relative_to(REPO_ROOT)}")
    print()
    print(f"  fields in source:     {len(summary['fields_in_source'])}")
    print(f"  entries in registry:  {len(summary['entries_in_registry'])}")
    print()
    print("  by status:")
    for status, ids in sorted(summary["by_status"].items()):
        print(f"    {status:<22}  {len(ids):>3}")
        for mid in ids:
            print(f"        {mid}")
    print()
    issues = list(issues)
    if issues:
        print(f"  ({len(issues)} blocker(s) — see `python3 {Path(__file__).name}`)")
    print()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Output-side reach gate — every `Field(...)` in acceptance.py must "
            "have a registered consumer classification (wired / observe_only / "
            "internal_design_only / deprecated). Companion of "
            "check_runtime_reachability.py for the inverse direction."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Default gate mode — fail on drift (exit 1). Kept for parity "
        "with sibling gates; the bare script is already check-mode.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Strict gate mode (J-MOC.PHASE6 closure). On top of default-"
        "mode drift checks, also fail (exit 1) on any metric with status="
        "`observe_only` — no in-progress free passes. `internal_design_only`"
        " entries are still allowed in strict mode but MUST carry a non-"
        "empty `rationale` field; otherwise strict fails too.",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print the per-status coverage report (audit mode, exit 0).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit the audit as machine-readable JSON (exit 0 on any input).",
    )
    args = parser.parse_args()

    try:
        issues, summary = audit()
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(
            json.dumps(
                {
                    "issues": [issue.to_dict() for issue in issues],
                    "summary": summary,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if args.report:
        _print_report(summary, issues)
        return 0

    # J-MOC.PHASE6 — strict mode: on top of the default-mode drift checks,
    # promote any `observe_only` entry to a hard fail. Default mode keeps
    # `observe_only` allowed so in-progress promotion work doesn't break
    # CI before the consumer surface lands. Strict mode is the steady
    # state — `tools/local_ci.sh` invokes this flag now that Phase 4 + 5
    # closed the last two observe_only entries.
    if args.strict:
        observe_ids = summary["by_status"]["observe_only"]
        if observe_ids:
            for metric_id in observe_ids:
                issues.append(
                    Issue(
                        metric_id=metric_id,
                        kind="strict_observe_only_disallowed",
                        detail=(
                            "Strict-mode gate (J-MOC.PHASE6) disallows "
                            "status=`observe_only`: every emitted metric "
                            "must have at least one UI / CLI / test "
                            "consumer cite. Either promote the entry to "
                            "`wired` with `consumers: [...]` populated, "
                            "or — if the metric is genuinely internal — "
                            "reclassify as `internal_design_only` with a "
                            "documented `rationale:`."
                        ),
                    )
                )

    if not issues:
        n = len(summary["fields_in_source"])
        wired = len(summary["by_status"]["wired"])
        observe = len(summary["by_status"]["observe_only"])
        internal = len(summary["by_status"]["internal_design_only"])
        strict_tag = " [strict]" if args.strict else ""
        print(
            f"OK: J-MOC output-side reach{strict_tag} — {n} metric(s) registered "
            f"({wired} wired, {observe} observe_only, {internal} "
            f"internal_design_only)."
        )
        return 0

    print(
        f"FAIL: J-MOC output-side reach — {len(issues)} drift issue(s) "
        f"between {ACCEPTANCE_PY.relative_to(REPO_ROOT)} and "
        f"{REGISTRY_YAML.relative_to(REPO_ROOT)}."
    )
    print()
    for issue in issues:
        print(f"  [{issue.kind}] {issue.metric_id}")
        for line in issue.detail.splitlines():
            print(f"    {line}")
    print()
    return 1


if __name__ == "__main__":
    sys.exit(main())
