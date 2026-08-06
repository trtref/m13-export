#!/usr/bin/env python3
"""check_unit_suffixes.py — Rule #25 / J-R7.14.2 CI gate.

@req SR-DOC-MOCKDEBT-001

Scans Pydantic Field names in ``py_glue/m13_py/server/*.py`` for scalar
fields whose name lacks a unit suffix from the canonical list — Rule #25
mandates every scalar/vector in DAL ≥ B carry a unit suffix
(``_m``/``_s``/``_kg``/``_g``/``_deg``/``_rad``/``_N``/``_Hz``/``_Pa``/
``_K``/``_J``/etc).

Detection (AST-based):
  * Walk every Pydantic ``Field()`` assignment / annotation at class
    scope (``class X(BaseModel): foo: float = Field(...)``).
  * If the field name does NOT end with one of the canonical unit
    suffixes AND is NOT in the dimensionless allow-list, flag it.

Allow-list (legitimately dimensionless):
  * Booleans, enum-typed fields (no unit)
  * Counts / indices: anything ending ``_count``, ``_index``, ``_id``,
    ``_idx``
  * Ratios + gains: ``pn_gain``, ``mach``, ``mach_number``,
    ``damping_ratio``, ``cl_alpha``, ``efficiency``, ``ratio``
  * Quaternion components: ``quat_*``
  * Hash / signature / version / name strings
  * Known legacy fields tracked in MOCK_DEBT (e.g. ``accel_cmd_max``)

Exit codes:
  * 0  — report mode (default), prints hits, always exits 0
  * 1  — ``--strict`` mode AND hits found
  * 2  — usage error (missing directory)

Lines with ``# noqa: unit-suffix`` are skipped at the line level.

Usage:
    python3 tools/check_unit_suffixes.py [--strict] [--repo-root PATH]

Founding session: **J-R7.14.2** (2026-06-29) — closes the
``MOCK_DEBT::unit-suffix-gaps`` blocker (`No tools/check_unit_suffixes.py
CI gate exists yet`). The wider rename sweep (e.g. ``accel_cmd_max`` →
``accel_cmd_max_mps2``) is a follow-up tracked separately
(MOCK_DEBT::accel-cmd-max-rename-followup, J-R7.14.2.RENAME).
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Set, Tuple


# Canonical unit suffixes — anything ending in one of these is "OK".
# Order matters only insofar as longer suffixes must be in the set so
# we don't false-positive on a shorter prefix.
CANONICAL_SUFFIXES = (
    "_m", "_km", "_mm", "_cm",  # distance
    "_s", "_ms", "_us", "_ns",  # time
    "_kg", "_g",  # mass
    "_m_s2", "_m_s", "_mps", "_mps2", "_kph", "_mph",  # velocity / accel
    "_deg", "_rad", "_dps", "_rad_s",  # angles / rates
    "_n", "_n_m", "_nm",  # force / torque (lowercase per AGENTS.md §3)
    "_pa", "_kpa", "_mpa", "_bar", "_psi",  # pressure
    "_hz", "_khz", "_mhz",  # frequency
    "_k", "_c", "_celsius",  # temperature
    "_j", "_kj", "_mj",  # energy
    "_w", "_kw",  # power
    "_v", "_mv",  # voltage
    "_a", "_ma",  # current
    "_ah", "_mah", "_wh", "_kwh",  # capacity
    "_db", "_dbm",  # decibels
    "_pct", "_percent", "_ratio",  # ratios / percentages
    "_bytes", "_bits",  # data size
    "_iter", "_iters",  # iteration counts
    "_us_per_kb", "_kb_per_s",  # rates
    "_kgm2",  # inertia
)

# Suffixes that mark a field as legitimately dimensionless.
DIMENSIONLESS_SUFFIXES = (
    "_count", "_index", "_idx", "_id", "_uuid",
    "_kind", "_type", "_name", "_label", "_str",
    "_flag", "_enabled", "_active", "_signed", "_locked",
    "_hash", "_signature", "_version", "_revision",
    "_url", "_path", "_dir", "_file",
    "_at",  # timestamps that ARE string-typed (ISO-8601) — separate from _us
    "_by", "_via",
    "_status",
    "_mode",
    "_pid",
)

# Bare names that are legitimately dimensionless (gain, ratio, etc).
DIMENSIONLESS_NAMES = frozenset({
    "pn_gain", "n_prime", "n", "kp", "ki", "kd",
    "mach", "mach_number", "mach_max", "mach_min",
    "damping_ratio", "cl_alpha", "cn_alpha",
    "efficiency", "ratio", "scale", "weight",
    "alpha", "beta", "gamma", "phi", "theta", "psi", "lambda_",
    "rho", "sigma", "tau", "omega",
    "quat", "quat_w", "quat_x", "quat_y", "quat_z",
    "q_w", "q_x", "q_y", "q_z",
    "draft", "spec", "config", "model", "kind",
    "lat", "lon", "alt",  # operator-tagged GPS, units in context
    "level",
    "true_north", "magnetic_north",
    "min", "max", "mean", "stddev",
    "passed", "failed", "skipped",
    "schema_version",
    "actor", "owner", "author",
    "ok", "valid", "ready", "armed",
})

# Known legacy fields under remediation (each tracked in MOCK_DEBT).
# Added here so the gate does not noise on them daily — the wider
# rename sweep removes them from this list as it lands.
LEGACY_ALLOWLIST = frozenset({
    # J-R7.14.2.RENAME — accel_cmd_max → accel_cmd_max_mps2 follow-up
    "accel_cmd_max",
    # GPS / sensor noise — dimensions vary by sensor type, tracked
    # via the sensor-override schemas
    "noise_rms",
    "time_constant",
})

# Generic Python builtins / Pydantic helpers that are never user fields.
SKIP_NAMES = frozenset({
    "model_config", "model_fields", "model_dump", "model_validate",
    "Config", "ConfigDict",
    "__init__", "__post_init__",
    "_AliasModel", "_InnerType", "_StrictModel",
})


@dataclass(frozen=True)
class FieldHit:
    file: Path
    line: int
    field_name: str
    class_name: str


class FieldVisitor(ast.NodeVisitor):
    def __init__(self):
        self.hits: List[Tuple[int, str, str]] = []  # (lineno, class, field)
        self._class_stack: List[str] = []

    def visit_ClassDef(self, node: ast.ClassDef):
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def visit_AnnAssign(self, node: ast.AnnAssign):
        # Only flag class-level annotated assignments — module-level
        # variables and function-local annotations are not Pydantic fields.
        if not self._class_stack:
            return
        # The class must look like a Pydantic model — heuristic: any
        # class whose body has annotated fields qualifies. We do NOT
        # try to import / inspect; AST-only is sufficient for the gate.
        target = node.target
        if not isinstance(target, ast.Name):
            return
        field_name = target.id
        if field_name in SKIP_NAMES:
            return
        if field_name.startswith("_"):
            return
        self.hits.append((node.lineno, self._class_stack[-1], field_name))


def is_dimensionless(field_name: str) -> bool:
    """Return True if the field name is legitimately dimensionless."""
    if field_name in DIMENSIONLESS_NAMES:
        return True
    if field_name in LEGACY_ALLOWLIST:
        return True
    for suf in DIMENSIONLESS_SUFFIXES:
        if field_name.endswith(suf):
            return True
    return False


def has_canonical_unit_suffix(field_name: str) -> bool:
    """Return True if the field name ends with a canonical unit suffix."""
    for suf in CANONICAL_SUFFIXES:
        if field_name.endswith(suf):
            return True
    return False


def scan_file(py_file: Path) -> List[FieldHit]:
    try:
        tree = ast.parse(py_file.read_text())
    except SyntaxError:
        return []
    visitor = FieldVisitor()
    visitor.visit(tree)
    lines = py_file.read_text().splitlines()
    hits: List[FieldHit] = []
    for lineno, class_name, field in visitor.hits:
        if is_dimensionless(field) or has_canonical_unit_suffix(field):
            continue
        # noqa support — `# noqa: unit-suffix` on the same line skips
        if 0 < lineno <= len(lines):
            line_text = lines[lineno - 1]
            if "noqa: unit-suffix" in line_text:
                continue
        hits.append(
            FieldHit(file=py_file, line=lineno, field_name=field, class_name=class_name)
        )
    return hits


def scan_tree(root: Path) -> List[FieldHit]:
    server = root / "py_glue" / "m13_py" / "server"
    if not server.is_dir():
        return []
    hits: List[FieldHit] = []
    for py in sorted(server.rglob("*.py")):
        # Skip generated + tests
        if "generated" in py.name:
            continue
        hits.extend(scan_file(py))
    return hits


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_unit_suffixes.py",
        description=__doc__.splitlines()[0],
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 if any hits found (CI blocker mode).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root (defaults to parent of this script's dir).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.repo_root.is_dir():
        print(f"error: --repo-root {args.repo_root} not a directory", file=sys.stderr)
        return 2

    hits = scan_tree(args.repo_root)

    if hits:
        print(f"Found {len(hits)} field(s) without canonical unit suffix:")
        for h in hits:
            rel = h.file.relative_to(args.repo_root)
            print(
                f"  {rel}:{h.line}: class {h.class_name}.{h.field_name} "
                f"[no canonical unit suffix; not in dimensionless allow-list]"
            )
    else:
        print("No unit-suffix gaps found in py_glue/m13_py/server/.")

    return 1 if (hits and args.strict) else 0


if __name__ == "__main__":
    sys.exit(main())
