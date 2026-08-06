#!/usr/bin/env python3
"""check_sandbox_schema_parity.py — Rule #14 / J-R7.34.10 CI gate.

Locks the wire-format contract between the new R7.34 Sandbox Mode
Pydantic models (``Scenario`` family in ``scenarios.py`` + ``RunWarning``
in ``_warnings.py``) and their TypeScript mirrors in ``scenario.ts`` +
``sim.ts``. Extension of the broader ``check_ts_python_schema_parity.py``
gate, scoped narrowly so a regression in the Sandbox wire surface fails
with a focused diagnostic instead of being buried in the 50+ pair report
of the main gate.

Background
----------
R7.34 (SANDBOX_MODE_PLAN.md) introduced a fresh wire surface:

  * ``POST /api/scenarios`` round-trips ``ScenarioCreate`` / ``Scenario``
    / ``ScenarioMeta`` / ``ScenarioListEntry`` / ``ScenarioUpdate`` /
    ``ScenarioRunOptions`` / ``ScenarioRunResponse`` between the wizard's
    `useScenarioStore`
    (TS, ``web/src/types/scenario.ts``) and the FastAPI server
    (Python, ``py_glue/m13_py/server/scenarios.py``).

  * ``RunResponse.warnings[]`` (J-R7.34.5) carries ``RunWarning`` entries
    so Rule #18 + Rule #32 violations ship as advisories instead of
    HTTP 422 blocks. ``RunWarning`` lives in ``_warnings.py`` (Python)
    and ``web/src/api/sim.ts`` (TS) — drift here would let the wizard
    silently strip warning details (UI banner blank) or 422 every run.

Both surfaces inherit from ``CamelAliasModel`` (Python) and mirror via
``extra="forbid"``, so any field on either side without a counterpart
on the other will reject every wizard payload with a 422 storm
(exactly the J-R7.7.5.6 bug that founded Rule #14).

Algorithm
---------
1. Parse each Python file with ``ast``. For every class in MODELS,
   extract its ``AnnAssign`` fields (snake_case → camelCase alias via
   ``to_camel`` mirror of ``_aliasing.CamelAliasModel``). Fold in
   parent-class fields when the parent is also in MODELS (mirrors how
   Pydantic's MRO inherits fields).
2. Parse each TS file with a regex-based interface walker. For every
   ``export interface Foo {...}`` extract top-level field names. When
   ``extends ParentA, ParentB`` is present, fold the parents' field
   sets in (mirrors how TS structural typing inherits).
3. Compare per pair: every Python alias must appear in the TS
   interface; every TS field must appear in the Python model as either
   the snake_case name or the camelCase alias. Pairs that drift print a
   one-line diff and the gate exits non-zero.

Scope is deliberately narrow — only the 7 new R7.34 wire models. The
broader ``check_ts_python_schema_parity.py`` keeps covering the 25+
pre-R7.34 pairs.

Exit codes
----------
  0 — parity OK across all pairs.
  1 — drift detected (printed per pair).
  2 — internal error (missing file, parse failure).

Usage
-----
    python3 tools/check_sandbox_schema_parity.py            # default report
    python3 tools/check_sandbox_schema_parity.py --report-all # show OK pairs too
    python3 tools/check_sandbox_schema_parity.py --json     # machine output

@req SR-DSN-SCENARIO-PERSIST-006 SR-DSN-SANDBOX-WARN-004 Rule #14
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Set, Tuple

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Pair table — Python source → list of (py_class, ts_interface, ts_file).
#
# ts_interface defaults to the Python class name when the two sides agree
# (every R7.34 pair does today; the tuple form is left for future
# divergence without a structural rewrite).
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SandboxPair:
    py_module: Path
    py_class: str
    ts_file: Path
    ts_interface: str


_SCENARIOS_PY = REPO / "py_glue" / "m13_py" / "server" / "scenarios.py"
_WARNINGS_PY = REPO / "py_glue" / "m13_py" / "server" / "_warnings.py"
_SCENARIO_TS = REPO / "web" / "src" / "types" / "scenario.ts"
_SIM_TS = REPO / "web" / "src" / "api" / "sim.ts"

PAIRS: Tuple[SandboxPair, ...] = (
    SandboxPair(_SCENARIOS_PY, "ScenarioMeta",        _SCENARIO_TS, "ScenarioMeta"),
    SandboxPair(_SCENARIOS_PY, "Scenario",            _SCENARIO_TS, "Scenario"),
    SandboxPair(_SCENARIOS_PY, "ScenarioListEntry",   _SCENARIO_TS, "ScenarioListEntry"),
    SandboxPair(_SCENARIOS_PY, "ScenarioCreate",      _SCENARIO_TS, "ScenarioCreate"),
    SandboxPair(_SCENARIOS_PY, "ScenarioUpdate",      _SCENARIO_TS, "ScenarioUpdate"),
    SandboxPair(_SCENARIOS_PY, "ScenarioRunOptions",  _SCENARIO_TS, "ScenarioRunOptions"),
    SandboxPair(_SCENARIOS_PY, "ScenarioRunResponse", _SCENARIO_TS, "ScenarioRunResponse"),
    SandboxPair(_WARNINGS_PY,  "RunWarning",          _SIM_TS,      "RunWarning"),
)


# ---------------------------------------------------------------------------
# Python side
# ---------------------------------------------------------------------------

def to_camel(snake: str) -> str:
    """Mirror of ``_aliasing.CamelAliasModel`` alias generator.

    Identical to the existing ``check_ts_python_schema_parity.py::_camel``
    helper — duplicated here so this gate is self-contained.
    """
    head, *tail = snake.split("_")
    return head + "".join(part.title() for part in tail)


@dataclass(frozen=True)
class PyField:
    name: str   # snake_case
    alias: str  # camelCase


def _own_fields(class_node: ast.ClassDef) -> List[PyField]:
    """Top-level ``name: annotation`` declarations only.

    Skip ``model_config = ConfigDict(...)``, private leading-underscore
    names, and any non-AnnAssign body element.
    """
    out: List[PyField] = []
    for stmt in class_node.body:
        if not isinstance(stmt, ast.AnnAssign):
            continue
        if not isinstance(stmt.target, ast.Name):
            continue
        name = stmt.target.id
        if name.startswith("_") or name == "model_config":
            continue
        out.append(PyField(name=name, alias=to_camel(name)))
    return out


def parse_python_module(path: Path) -> Dict[str, ast.ClassDef]:
    """Return ``{class_name: ClassDef}`` for every top-level class."""
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(path))
    return {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }


def collect_python_fields(
    class_node: ast.ClassDef,
    siblings: Dict[str, ast.ClassDef],
    known_classes: Set[str],
) -> List[PyField]:
    """Own fields + parent fields when the parent is one of ours.

    ``CamelAliasModel`` and ``_AliasModel`` are skipped — those have no
    fields the wizard cares about. Only parents in ``known_classes``
    (i.e. listed in the PAIRS table) get folded in, so we don't pull
    fields from ``VehicleDraft``/``SimulationScenarioDraft`` etc. (those are
    governed by their own pairs in ``check_ts_python_schema_parity.py``).
    """
    fields: List[PyField] = list(_own_fields(class_node))
    seen = {f.name for f in fields}
    for base in class_node.bases:
        if not isinstance(base, ast.Name):
            continue
        if base.id not in known_classes:
            continue
        parent = siblings.get(base.id)
        if parent is None:
            continue
        for pf in collect_python_fields(parent, siblings, known_classes):
            if pf.name not in seen:
                fields.append(pf)
                seen.add(pf.name)
    return fields


# ---------------------------------------------------------------------------
# TS side — regex walker that handles ``extends`` chains.
#
# We don't pull in `web/src/types/vehicle.ts` etc. — referenced sub-types
# (VehicleDraft, SimulationScenarioDraft, GncDraft) are governed by their own pairs
# in the broader gate. This gate only checks the R7.34 surface.
# ---------------------------------------------------------------------------

_INTERFACE_RE = re.compile(
    r"export\s+interface\s+(?P<name>\w+)"
    r"(?:\s+extends\s+(?P<parents>[\w,\s]+))?"
    r"\s*\{",
    re.MULTILINE,
)
# Field-line shape: optional whitespace, identifier, optional '?', ':'.
# We only harvest at depth 1 (interface body, no nested object literals).
_FIELD_RE = re.compile(r"^\s*(\w+)\s*\??\s*:", re.MULTILINE)


@dataclass
class TsInterface:
    name: str
    parents: List[str] = field(default_factory=list)
    own_fields: Set[str] = field(default_factory=set)


def _harvest_interface_body(text: str, body_start: int) -> Tuple[Set[str], int]:
    """Walk char-by-char from after the opening ``{``, tracking depth.

    Top-level fields are taken from lines where the regex matches AND the
    depth is exactly 1. Inline ``foo: { bar: ... }`` literals: we harvest
    the OUTER key just before descending so the depth-2 noise is skipped.

    Returns ``(field_names, end_index_after_closing_brace)``.
    """
    depth = 1
    i = body_start
    line_start = i
    fields: Set[str] = set()
    in_block_comment = False
    in_line_comment = False

    def _harvest_prefix(prefix: str) -> None:
        match = _FIELD_RE.match(prefix)
        if not match:
            return
        candidate = match.group(1)
        # Reserved words that look like fields but aren't.
        if candidate in {"export", "interface", "extends", "import", "readonly"}:
            return
        fields.add(candidate)

    n = len(text)
    while i < n and depth > 0:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            if ch == "\n":
                line_start = i + 1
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
            # Trailing comment: harvest the in-progress line before entering
            # the comment state (otherwise the \n that closes the comment
            # arrives with line_start already advanced past the field name).
            if depth == 1:
                _harvest_prefix(text[line_start:i])
            in_line_comment = True
            i += 2
            continue
        if ch == "{":
            if depth == 1:
                _harvest_prefix(text[line_start:i])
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
                _harvest_prefix(text[line_start:i])
            line_start = i + 1
        i += 1
    return fields, i


def parse_ts_file(path: Path) -> Dict[str, TsInterface]:
    """Return ``{name: TsInterface}`` for every ``export interface`` block."""
    text = path.read_text(encoding="utf-8")
    out: Dict[str, TsInterface] = {}
    for match in _INTERFACE_RE.finditer(text):
        name = match.group("name")
        parents_str = match.group("parents") or ""
        parents = [p.strip() for p in parents_str.split(",") if p.strip()]
        body_start = match.end()
        fields, _ = _harvest_interface_body(text, body_start)
        out[name] = TsInterface(name=name, parents=parents, own_fields=fields)
    return out


def collect_ts_fields(name: str, registry: Dict[str, TsInterface]) -> Set[str]:
    """Own fields + parent fields, with parent resolution from same file.

    Cross-file ``extends`` (e.g. ``Foo extends BarFromOtherFile``) is not
    supported — but the R7.34 surface is self-contained (everything
    extends ``ScenarioMeta`` in the same file, ``RunWarning`` has no
    parents). If a parent is missing from the registry we just skip it;
    the caller will see drift on the inherited fields.
    """
    iface = registry.get(name)
    if iface is None:
        return set()
    fields = set(iface.own_fields)
    for parent in iface.parents:
        fields |= collect_ts_fields(parent, registry)
    return fields


# ---------------------------------------------------------------------------
# Drift classifier
# ---------------------------------------------------------------------------

@dataclass
class Drift:
    py_module: str
    py_class: str
    ts_file: str
    ts_interface: str
    kind: str  # missing_py | missing_ts | ts_extra | py_extra
    detail: str

    def to_dict(self) -> dict:
        return {
            "py_module": self.py_module,
            "py_class": self.py_class,
            "ts_file": self.ts_file,
            "ts_interface": self.ts_interface,
            "kind": self.kind,
            "detail": self.detail,
        }


def _rel(path: Path) -> str:
    """Format ``path`` relative to REPO when possible, else as absolute.

    Synthetic tmp paths in unit tests live outside REPO; falling back to
    the absolute path keeps the gate's reporting tooling usable from any
    cwd without crashing the formatter.
    """
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return str(path)


def _compare_pair(
    pair: SandboxPair,
    py_fields: List[PyField],
    ts_fields: Set[str],
) -> List[Drift]:
    drifts: List[Drift] = []
    py_aliases = {f.alias for f in py_fields}
    py_snakes = {f.name for f in py_fields}
    # TS missing fields that Python declares (Pydantic would emit them,
    # the TS interface would silently drop the value).
    for pf in py_fields:
        if pf.alias not in ts_fields and pf.name not in ts_fields:
            drifts.append(Drift(
                py_module=_rel(pair.py_module),
                py_class=pair.py_class,
                ts_file=_rel(pair.ts_file),
                ts_interface=pair.ts_interface,
                kind="missing_ts",
                detail=(
                    f"Python field `{pf.name}` (alias `{pf.alias}`) has no "
                    f"TS counterpart — the wizard will silently drop the "
                    f"server's value."
                ),
            ))
    # Python missing fields that TS declares (Pydantic ``extra='forbid'``
    # would reject the wizard payload with HTTP 422).
    for tf in ts_fields:
        if tf in py_aliases or tf in py_snakes:
            continue
        drifts.append(Drift(
            py_module=_rel(pair.py_module),
            py_class=pair.py_class,
            ts_file=_rel(pair.ts_file),
            ts_interface=pair.ts_interface,
            kind="missing_py",
            detail=(
                f"TS field `{tf}` has no Python counterpart (neither as "
                f"snake_case nor as camelCase alias). The server will "
                f"reject every payload carrying this field with HTTP 422 "
                f"(`extra='forbid'`)."
            ),
        ))
    return drifts


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def run() -> Tuple[List[Drift], List[Tuple[SandboxPair, int]]]:
    """Return ``(drifts, ok_pairs)`` for reporting."""
    py_modules: Dict[Path, Dict[str, ast.ClassDef]] = {}
    ts_files: Dict[Path, Dict[str, TsInterface]] = {}
    known_py_classes = {p.py_class for p in PAIRS}

    drifts: List[Drift] = []
    ok_pairs: List[Tuple[SandboxPair, int]] = []

    for pair in PAIRS:
        if not pair.py_module.exists():
            drifts.append(Drift(
                py_module=_rel(pair.py_module),
                py_class=pair.py_class,
                ts_file=_rel(pair.ts_file),
                ts_interface=pair.ts_interface,
                kind="missing_py",
                detail=f"Python module {pair.py_module} not found.",
            ))
            continue
        if not pair.ts_file.exists():
            drifts.append(Drift(
                py_module=_rel(pair.py_module),
                py_class=pair.py_class,
                ts_file=_rel(pair.ts_file),
                ts_interface=pair.ts_interface,
                kind="missing_ts",
                detail=f"TS file {pair.ts_file} not found.",
            ))
            continue
        if pair.py_module not in py_modules:
            py_modules[pair.py_module] = parse_python_module(pair.py_module)
        if pair.ts_file not in ts_files:
            ts_files[pair.ts_file] = parse_ts_file(pair.ts_file)

        py_classes = py_modules[pair.py_module]
        ts_interfaces = ts_files[pair.ts_file]

        class_node = py_classes.get(pair.py_class)
        if class_node is None:
            drifts.append(Drift(
                py_module=_rel(pair.py_module),
                py_class=pair.py_class,
                ts_file=_rel(pair.ts_file),
                ts_interface=pair.ts_interface,
                kind="missing_py",
                detail=(
                    f"Python class `{pair.py_class}` not found in "
                    f"{pair.py_module.name}."
                ),
            ))
            continue
        if pair.ts_interface not in ts_interfaces:
            drifts.append(Drift(
                py_module=_rel(pair.py_module),
                py_class=pair.py_class,
                ts_file=_rel(pair.ts_file),
                ts_interface=pair.ts_interface,
                kind="missing_ts",
                detail=(
                    f"TS interface `{pair.ts_interface}` not found in "
                    f"{pair.ts_file.name}."
                ),
            ))
            continue

        py_fields = collect_python_fields(
            class_node, py_classes, known_py_classes,
        )
        ts_fields = collect_ts_fields(pair.ts_interface, ts_interfaces)
        pair_drifts = _compare_pair(pair, py_fields, ts_fields)
        if pair_drifts:
            drifts.extend(pair_drifts)
        else:
            ok_pairs.append((pair, len(py_fields)))

    return drifts, ok_pairs


def _main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json", action="store_true",
        help="Emit JSON instead of human-readable text.",
    )
    parser.add_argument(
        "--report-all", action="store_true",
        help="Show OK pairs in addition to drift.",
    )
    args = parser.parse_args(argv)

    drifts, ok_pairs = run()

    if args.json:
        payload = {
            "drift_count": len(drifts),
            "ok_count": len(ok_pairs),
            "drift": [d.to_dict() for d in drifts],
            "ok": [
                {"py_class": p.py_class, "ts_interface": p.ts_interface, "fields": n}
                for p, n in ok_pairs
            ] if args.report_all else None,
        }
        print(json.dumps(payload, indent=2))
        return 0 if not drifts else 1

    if not drifts:
        print(
            "Sandbox schema parity ✅ — no drift across "
            f"{len(ok_pairs)} pair(s)."
        )
        if args.report_all:
            for pair, n in ok_pairs:
                print(f"  OK: {pair.py_class} ↔ {pair.ts_interface} ({n} fields)")
        return 0

    print(f"Sandbox schema parity drift: {len(drifts)} issue(s)\n")
    for d in drifts:
        print(f"  [{d.kind}] {d.py_module}::{d.py_class} "
              f"↔ {d.ts_file}::{d.ts_interface}")
        print(f"    {d.detail}")
        print()
    print(
        f"FAIL — {len(drifts)} drift(s). Fix by aligning the Python model "
        f"with the TS interface (or vice versa) and re-run."
    )
    return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
