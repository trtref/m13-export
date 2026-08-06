#!/usr/bin/env python3
"""check_manifest_enum_parity.py — Rule #14 / J-R7.8.2 CI gate.

Locks every enum value used inside a data manifest (`data/**/*.json`,
`data/**/*.yaml`, `web/public/data/**/*.json`) against the canonical
taxonomy declared in the Python source-of-truth modules.

Background
----------
The manifest `web/public/data/rocket_models/index.json` was found
during the J-R7.7.5.6 audit to use UI-shorthand labels for `family`
(`'tactical'`, `'sounding'`, `'glide'`) while the Python canonical
taxonomy (`vehicle_taxonomy_generated.py::CANONICAL_FAMILIES`) expects
fully-qualified ids like `'single_stage_tactical'`. The TS-side
`inferFamily()` helper silently dropped every unknown label to `null`,
which then cascaded into a 422 from `POST /api/vehicles` for every
catalog open — for ~6 months — without anyone noticing.

J-R7.7.5.6 patched the symptom (added an explicit
`MANIFEST_LABEL_TO_CANONICAL` lookup in `web/src/composers/specToDraft.ts`).
This gate locks the ROOT cause: a manifest enum value that has no
canonical mapping (or a typo'd one) is now a CI-time failure rather
than a runtime silent drop.

Rules
-----
For every manifest field that we declare to be a "canonical-bound enum",
every observed value must satisfy ONE of:

  1. Be a member of the canonical Python tuple directly, OR
  2. Be a member of the explicit "label-to-canonical" mapping table
     in `web/src/composers/specToDraft.ts`, OR
  3. Be in `MANUAL_WAIVERS` here with a one-line reason and a planned
     removal session.

Usage
-----
    python3 tools/check_manifest_enum_parity.py            # default
    python3 tools/check_manifest_enum_parity.py --json     # machine

Exit codes
----------
  0  every observed enum value resolves.
  1  one or more values are unmapped.
  2  usage error.

@req Rule #14 (cross-language schema parity)
@req SR-SCHEMA-PARITY-002 (manifest enum gate)
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Field bindings — what counts as a "canonical-bound enum"?
# ---------------------------------------------------------------------------
#
# Each entry says: "in this manifest, the field at this dotted path is
# bound to the canonical taxonomy named here". The taxonomy is loaded
# from a Python module by attribute name.

@dataclasses.dataclass(frozen=True)
class EnumBinding:
    manifest_glob: str           # repo-relative glob pattern
    path: tuple[str, ...]        # dotted path inside each record
    record_root: tuple[str, ...] # how to reach the LIST of records
    canonical_module: str        # py_glue.m13_py.server.* import path
    canonical_name: str          # tuple/list attribute on the module
    label_map_ts: str | None     # TS file holding the UI-label -> canonical
                                 # mapping table; "None" disables mapping
    label_map_const: str | None  # name of the const in that TS file


BINDINGS: tuple[EnumBinding, ...] = (
    # rocket_models/index.json — `family` is the canonical taxonomy via
    # the UI-label mapping table introduced in J-R7.7.5.6.
    EnumBinding(
        manifest_glob="web/public/data/rocket_models/index.json",
        path=("family",),
        record_root=("rockets",),
        canonical_module="m13_py.server.vehicle_taxonomy_generated",
        canonical_name="CANONICAL_FAMILIES",
        label_map_ts="web/src/composers/specToDraft.ts",
        label_map_const="MANIFEST_LABEL_TO_CANONICAL",
    ),
)


# Each entry: (manifest_relpath, dotted_path, value, reason, planned_session)
# Use sparingly — these are explicit IOUs, not free passes.
MANUAL_WAIVERS: tuple[tuple[str, str, str, str, str], ...] = ()


# ---------------------------------------------------------------------------
# Loading helpers
# ---------------------------------------------------------------------------

def _load_yaml_or_json(p: Path) -> Any:
    """Return parsed structure, picking the loader by suffix."""
    if p.suffix == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    if p.suffix in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover
            raise SystemExit(
                f"PyYAML is required to lint {p}; "
                f"`pip install pyyaml`"
            ) from exc
        return yaml.safe_load(p.read_text(encoding="utf-8"))
    raise ValueError(f"Unknown manifest format: {p}")


def _load_canonical(module: str, name: str) -> set[str]:
    """Import the Python source-of-truth module and grab the named tuple."""
    import importlib
    sys.path.insert(0, str(REPO_ROOT / "py_glue"))
    try:
        mod = importlib.import_module(module)
        values = getattr(mod, name)
        return set(values)
    finally:
        sys.path.pop(0)


def _load_ts_label_map(ts_path: Path, const_name: str) -> set[str]:
    """Pull the LHS keys of a TS const-record table.

    Tolerates Vue / TS comment-laden source. We only need the first-level
    object literal keys, so a regex pass is sufficient: `<key>:` lines at
    the top level after `const <const_name> ... = {`.
    """
    if not ts_path.exists():
        return set()
    text = ts_path.read_text(encoding="utf-8")
    pat = re.compile(
        rf"const\s+{re.escape(const_name)}[^=]*=\s*{{",
        re.MULTILINE,
    )
    m = pat.search(text)
    if not m:
        return set()
    start = m.end()
    depth = 1
    keys: set[str] = []
    keys_set: set[str] = set()
    i = start
    n = len(text)
    line_start = i
    in_block_comment = False
    in_line_comment = False
    key_re = re.compile(r"^\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?\s*:")

    while i < n and depth > 0:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
                line_start = i + 1
            i += 1
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "{":
            depth += 1
            i += 1
            continue
        if ch == "}":
            depth -= 1
            i += 1
            if depth == 0:
                break
            continue
        if ch == "\n":
            if depth == 1:
                line = text[line_start:i]
                fm = key_re.match(line)
                if fm:
                    keys_set.add(fm.group(1))
            line_start = i + 1
        i += 1
    _ = keys  # appease linters; we use the set
    return keys_set


def _walk_records(root: Any, path: tuple[str, ...]) -> list[Any]:
    """Descend `path` then return the list at the bottom (or [] / [scalar])."""
    cursor: Any = root
    for key in path:
        if not isinstance(cursor, dict):
            return []
        cursor = cursor.get(key)
        if cursor is None:
            return []
    if isinstance(cursor, list):
        return cursor
    return [cursor]


def _record_value(rec: Any, path: tuple[str, ...]) -> str | None:
    cursor: Any = rec
    for key in path:
        if not isinstance(cursor, dict):
            return None
        cursor = cursor.get(key)
        if cursor is None:
            return None
    if isinstance(cursor, str):
        return cursor
    return None


# ---------------------------------------------------------------------------
# Drift class + main
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class EnumDrift:
    manifest: str
    field: str
    value: str
    record_id: str
    canonical_size: int
    label_map_size: int

    def to_dict(self) -> dict[str, str | int]:
        return dataclasses.asdict(self)


def _scan_binding(b: EnumBinding) -> list[EnumDrift]:
    canonical = _load_canonical(b.canonical_module, b.canonical_name)
    label_map: set[str] = set()
    if b.label_map_ts and b.label_map_const:
        label_map = _load_ts_label_map(REPO_ROOT / b.label_map_ts, b.label_map_const)

    drifts: list[EnumDrift] = []
    for manifest_path in REPO_ROOT.glob(b.manifest_glob):
        try:
            data = _load_yaml_or_json(manifest_path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            drifts.append(EnumDrift(
                manifest=str(manifest_path.relative_to(REPO_ROOT)),
                field=".".join(b.path),
                value=f"<load error: {exc}>",
                record_id="<root>",
                canonical_size=len(canonical),
                label_map_size=len(label_map),
            ))
            continue

        records = _walk_records(data, b.record_root)
        for rec in records:
            value = _record_value(rec, b.path)
            if value is None:
                continue
            if value in canonical:
                continue
            if value in label_map:
                continue
            # check waivers
            rel = str(manifest_path.relative_to(REPO_ROOT))
            dotted = ".".join(b.path)
            if any(
                w[0] == rel and w[1] == dotted and w[2] == value
                for w in MANUAL_WAIVERS
            ):
                continue
            rec_id = (
                rec.get("id") if isinstance(rec, dict) else None
            ) or "<unknown>"
            drifts.append(EnumDrift(
                manifest=rel,
                field=dotted,
                value=value,
                record_id=str(rec_id),
                canonical_size=len(canonical),
                label_map_size=len(label_map),
            ))
    return drifts


def run() -> list[EnumDrift]:
    drifts: list[EnumDrift] = []
    for b in BINDINGS:
        drifts.extend(_scan_binding(b))
    return drifts


def _main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json", action="store_true",
                   help="Emit JSON instead of human-readable text.")
    args = p.parse_args(argv)

    drifts = run()

    if args.json:
        print(json.dumps({
            "drift_count": len(drifts),
            "drift": [d.to_dict() for d in drifts],
        }, indent=2))
        return 0 if not drifts else 1

    if not drifts:
        print("Rule #14 manifest enum parity gate ✅ — no drift detected.")
        print(f"  bindings checked: {len(BINDINGS)}")
        print(f"  manual waivers: {len(MANUAL_WAIVERS)}")
        return 0

    print(f"Rule #14 manifest enum drift: {len(drifts)} issue(s)\n")
    for d in drifts:
        print(f"  [{d.manifest}] {d.field}=`{d.value}` "
              f"(record id `{d.record_id}`)")
        print(f"    canonical taxonomy ({d.canonical_size} values) does "
              f"not contain it; UI label map ({d.label_map_size}) does "
              f"not either.")
        print(f"    Either (a) update the manifest to a canonical id, "
              f"(b) add a UI-label entry, or (c) declare a waiver in "
              f"MANUAL_WAIVERS with a planned removal session.")
        print()
    return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
