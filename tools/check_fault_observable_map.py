#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-CPG Phase 4 — fault × observable completeness drift gate.

Reads ``docs/system/FAULT_INJECTION_INVENTORY.yaml`` for every entry with
``status: wired`` and verifies that ``docs/system/FAULT_OBSERVABLE_MAP.yaml``
declares AT LEAST ONE observable surface for it. Without this, a future
commit could silently disconnect the fault → operator surface bridge
(pattern P6 from [[seven-systemic-gap-patterns]]) and nothing today would
catch it: the FAULT_INVENTORY would still say ``wired``, the operator UI
panel would still author, and the fault would still inject — but nothing
would tell the operator a fault was active.

The gate enforces three invariants:

  1. **completeness** — every wired fault has at least 1 observable
     (combination of defaults + per-entry rows; defaults apply globally
     so the baseline is "log_event + ui_authoring" without per-fault
     boilerplate).
  2. **no orphan** — every ``fault_id`` in the map cross-resolves to a
     wired entry in the inventory (catches drift where a fault is
     un-wired but the map still references it).
  3. **schema** — every observable entry declares ``kind`` from the
     canonical set, and per-kind required fields are present.

Usage::

    tools/check_fault_observable_map.py                # audit + report
    tools/check_fault_observable_map.py --check        # CI strict gate
    tools/check_fault_observable_map.py --json         # machine output

Stdlib-only — no PyYAML dependency.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
INVENTORY_PATH = REPO_ROOT / "docs" / "system" / "FAULT_INJECTION_INVENTORY.yaml"
MAP_PATH = REPO_ROOT / "docs" / "system" / "FAULT_OBSERVABLE_MAP.yaml"


CANONICAL_KINDS = frozenset(
    {
        "log_event",
        "ui_authoring",
        "sim_state_field",
        "hud_indicator",
        "cinema_effect",
        "test",
    }
)


# ---------------------------------------------------------------------------
# FAULT_INJECTION_INVENTORY.yaml — collect ids with status: wired
# ---------------------------------------------------------------------------


_INV_ID_RX = re.compile(
    r"^\s*-\s*id:\s*([A-Za-z0-9_\.]+)\s*(?:#.*)?$"
)
_INV_STATUS_RX = re.compile(
    r"^\s*status:\s*([A-Za-z_]+)\s*(?:#.*)?$"
)


def collect_wired_fault_ids(path: Path = INVENTORY_PATH) -> tuple[str, ...]:
    """Return every fault id whose entry-local status is ``wired``."""
    if not path.exists():
        raise SystemExit(f"FATAL: missing {path}")
    out: list[str] = []
    current_id: str | None = None
    saw_status = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        m_id = _INV_ID_RX.match(raw)
        if m_id:
            current_id = m_id.group(1)
            saw_status = False
            continue
        if current_id is None or saw_status:
            continue
        m_status = _INV_STATUS_RX.match(raw)
        if m_status:
            saw_status = True
            if m_status.group(1) == "wired":
                out.append(current_id)
    return tuple(out)


# ---------------------------------------------------------------------------
# FAULT_OBSERVABLE_MAP.yaml — flat-list parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Observable:
    kind: str
    description: str
    source: str = ""
    location: str = ""


@dataclass
class Entry:
    fault_id: str
    observables: list[Observable] = field(default_factory=list)
    notes: str = ""


@dataclass
class ObservableMap:
    schema_version: int
    default_observables: tuple[Observable, ...]
    entries: dict[str, Entry]


_MAP_FAULT_ID_RX = re.compile(
    r"^\s*-\s*fault_id:\s*([A-Za-z0-9_\.]+)\s*(?:#.*)?$"
)
_MAP_KIND_RX = re.compile(
    r"^\s*-\s*kind:\s*([A-Za-z_]+)\s*(?:#.*)?$"
)


def _parse_indented_block_value(raw: str) -> str | None:
    """Return the value after ``key:`` on a line that is NOT a list marker,
    stripped of surrounding quotes and inline comments. Returns None when
    the line does not match ``  key: value`` shape."""
    m = re.match(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", raw)
    if not m:
        return None
    val = m.group(3).strip()
    # strip inline comment AFTER the value
    if " #" in val:
        val = val.split(" #", 1)[0].rstrip()
    if val.startswith('"') and val.endswith('"'):
        val = val[1:-1]
    if val.startswith("'") and val.endswith("'"):
        val = val[1:-1]
    return val


def _strip_yaml_block_scalar_marker(val: str) -> str:
    """``|`` and ``>`` block scalar markers are recognized as 'multiline'
    sentinel — we keep the value as-is (the body lines are not pulled in)
    so the per-entry rationale field stays non-empty for the gate."""
    return val.replace("|", "").replace(">", "").strip()


def load_observable_map(path: Path = MAP_PATH) -> ObservableMap:
    """Parse the hand-curated flat YAML. The parser is intentionally
    schema-aware (not a generic YAML reader) — every observable record
    needs ``kind`` + per-kind required fields, and we want SystemExit on
    malformed input rather than a silent-default.
    """
    if not path.exists():
        raise SystemExit(f"FATAL: missing {path}")
    src = path.read_text(encoding="utf-8")
    lines = src.splitlines()

    schema_version: int | None = None
    in_defaults = False
    in_defaults_observables = False
    in_entries = False
    current_entry: Entry | None = None
    current_obs_kind: str | None = None
    current_obs_fields: dict[str, str] = {}
    default_observables: list[Observable] = []
    entries: dict[str, Entry] = {}

    def flush_observable(target: list[Observable]) -> None:
        nonlocal current_obs_kind, current_obs_fields
        if current_obs_kind is None:
            return
        if current_obs_kind not in CANONICAL_KINDS:
            raise SystemExit(
                f"{path}: observable kind '{current_obs_kind}' not in "
                f"canonical set {sorted(CANONICAL_KINDS)}"
            )
        desc = current_obs_fields.get("description", "")
        desc = _strip_yaml_block_scalar_marker(desc)
        if not desc:
            raise SystemExit(
                f"{path}: observable kind={current_obs_kind} missing "
                "non-empty `description:` field"
            )
        if current_obs_kind in {"log_event"} and not current_obs_fields.get(
            "source", ""
        ):
            raise SystemExit(
                f"{path}: observable kind=log_event missing `source:` field"
            )
        if current_obs_kind in {
            "ui_authoring",
            "hud_indicator",
            "cinema_effect",
            "test",
        } and not current_obs_fields.get("location", ""):
            raise SystemExit(
                f"{path}: observable kind={current_obs_kind} missing "
                "`location:` field"
            )
        target.append(
            Observable(
                kind=current_obs_kind,
                description=desc,
                source=current_obs_fields.get("source", ""),
                location=current_obs_fields.get("location", ""),
            )
        )
        current_obs_kind = None
        current_obs_fields = {}

    def flush_entry() -> None:
        nonlocal current_entry
        if current_entry is None:
            return
        # Per-entry-tail observable
        if in_entries:
            flush_observable(current_entry.observables)
        entries[current_entry.fault_id] = current_entry
        current_entry = None

    for raw in lines:
        # `schema_version:` at top level
        if schema_version is None:
            m = re.match(r"^\s*schema_version:\s*(\d+)\s*$", raw)
            if m:
                schema_version = int(m.group(1))
                continue
        # section markers
        if re.match(r"^defaults:\s*$", raw):
            in_defaults = True
            in_entries = False
            continue
        if re.match(r"^entries:\s*$", raw):
            # flush any pending observable into defaults before switching
            if in_defaults_observables:
                flush_observable(default_observables)
                in_defaults_observables = False
            in_defaults = False
            in_entries = True
            continue
        # defaults section
        if in_defaults:
            if re.match(r"^\s+observables:\s*$", raw):
                in_defaults_observables = True
                continue
            if in_defaults_observables:
                m_kind = _MAP_KIND_RX.match(raw)
                if m_kind:
                    flush_observable(default_observables)
                    current_obs_kind = m_kind.group(1)
                    current_obs_fields = {}
                    continue
                if current_obs_kind is not None:
                    kv = _parse_indented_block_value(raw)
                    if kv is not None:
                        m = re.match(
                            r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", raw
                        )
                        if m:
                            key = m.group(1)
                            current_obs_fields[key] = kv
                            continue
            continue
        # entries section
        if in_entries:
            m_fault = _MAP_FAULT_ID_RX.match(raw)
            if m_fault:
                flush_entry()
                current_entry = Entry(fault_id=m_fault.group(1))
                continue
            if current_entry is not None:
                m_kind = _MAP_KIND_RX.match(raw)
                if m_kind:
                    flush_observable(current_entry.observables)
                    current_obs_kind = m_kind.group(1)
                    current_obs_fields = {}
                    continue
                if current_obs_kind is not None:
                    m = re.match(
                        r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", raw
                    )
                    if m and m.group(1) in {
                        "description",
                        "source",
                        "location",
                    }:
                        val = m.group(2).strip()
                        if " #" in val:
                            val = val.split(" #", 1)[0].rstrip()
                        if val.startswith('"') and val.endswith('"'):
                            val = val[1:-1]
                        elif val.startswith("'") and val.endswith("'"):
                            val = val[1:-1]
                        current_obs_fields[m.group(1)] = val
                        continue
                # `notes: ...` line on the entry
                m = re.match(r"^\s+notes:\s*(.*)$", raw)
                if m:
                    current_entry.notes = m.group(1).strip()
                # `observables:` opens the list — no flush needed
                if re.match(r"^\s+observables:\s*\[\s*\]\s*$", raw):
                    # explicit empty list — already []
                    flush_observable(current_entry.observables)
    # tail flush
    if in_defaults_observables:
        flush_observable(default_observables)
    flush_entry()

    if schema_version is None:
        raise SystemExit(f"{path}: missing schema_version")
    return ObservableMap(
        schema_version=schema_version,
        default_observables=tuple(default_observables),
        entries=entries,
    )


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------


@dataclass
class Issue:
    fault_id: str
    kind: str
    detail: str


@dataclass
class Verdict:
    wired_count: int
    mapped_count: int
    default_observable_count: int
    issues: tuple[Issue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues


def compute_verdict(
    inventory_path: Path = INVENTORY_PATH,
    map_path: Path = MAP_PATH,
) -> Verdict:
    wired = collect_wired_fault_ids(inventory_path)
    omap = load_observable_map(map_path)
    issues: list[Issue] = []

    wired_set = set(wired)
    mapped_set = set(omap.entries.keys())

    # 1. completeness — every wired fault must have ≥1 observable when
    #    default + per-entry are combined.
    for fault_id in wired:
        entry = omap.entries.get(fault_id)
        per_entry_count = len(entry.observables) if entry else 0
        total = per_entry_count + len(omap.default_observables)
        if total < 1:
            issues.append(
                Issue(
                    fault_id=fault_id,
                    kind="missing_observable",
                    detail=(
                        "no observable declared (defaults+entries both empty) — "
                        "every wired fault needs ≥1 observable to satisfy "
                        "pattern P6"
                    ),
                )
            )

    # 2. orphan — fault_id in map but not in wired inventory
    for fault_id in sorted(mapped_set - wired_set):
        issues.append(
            Issue(
                fault_id=fault_id,
                kind="orphan_in_map",
                detail=(
                    "fault_id present in FAULT_OBSERVABLE_MAP.yaml but not "
                    "wired in FAULT_INJECTION_INVENTORY.yaml — remove the "
                    "map entry or re-wire the fault"
                ),
            )
        )

    return Verdict(
        wired_count=len(wired),
        mapped_count=len(mapped_set),
        default_observable_count=len(omap.default_observables),
        issues=tuple(issues),
    )


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


def render_text(v: Verdict) -> str:
    out: list[str] = []
    out.append("# Fault × observable map — completeness check")
    out.append("")
    out.append(f"- wired faults:               {v.wired_count}")
    out.append(f"- mapped entries:             {v.mapped_count}")
    out.append(f"- default observables:        {v.default_observable_count}")
    out.append(f"- issues:                     {len(v.issues)}")
    out.append("")
    if v.issues:
        out.append("## Issues")
        out.append("")
        for it in v.issues:
            out.append(f"- `{it.fault_id}` [{it.kind}] {it.detail}")
        out.append("")
    else:
        out.append("(no drift; every wired fault has at least one observable)")
        out.append("")
    return "\n".join(out)


def render_json(v: Verdict) -> str:
    return json.dumps(
        {
            "wired_count": v.wired_count,
            "mapped_count": v.mapped_count,
            "default_observable_count": v.default_observable_count,
            "ok": v.ok,
            "issues": [
                {"fault_id": i.fault_id, "kind": i.kind, "detail": i.detail}
                for i in v.issues
            ],
        },
        indent=2,
        sort_keys=True,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Iterable[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--check",
        action="store_true",
        help="strict mode: exit non-zero if any issue is detected",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="emit machine-readable JSON instead of text report",
    )
    args = p.parse_args(list(argv) if argv is not None else None)

    verdict = compute_verdict()

    if args.json:
        print(render_json(verdict))
    elif not args.check:
        print(render_text(verdict))

    if args.check:
        if verdict.issues:
            print(
                f"FAIL: {len(verdict.issues)} issue(s) in fault × observable map:",
                file=sys.stderr,
            )
            for it in verdict.issues:
                print(f"  - [{it.kind}] {it.fault_id}: {it.detail}", file=sys.stderr)
            return 1
        print(
            f"OK: {verdict.wired_count} wired faults — every one has ≥1 observable.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
