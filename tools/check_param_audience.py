#!/usr/bin/env python3
"""
tools/check_param_audience.py — Rule #47 UI Exposure Discipline gate

Imports every Pydantic model in the DAL ≥ B run-time scope and verifies
each Field carries an `audience` tag from the closed enum
{operator, expert, design_time, deprecated} — and that the tag's
companion contract is satisfied:

  operator     → confirmed UI consumer (UI_RUNTIME_REACH.yaml entry)
  expert       → EXPERT_PARAMS.yaml entry + description has "Consumer:"
  design_time  → MUST NOT live in the run-time scope (Rule #6 violation)
  deprecated   → MOCK_DEBT.yaml entry with remove_by_session

Modes:
  --report     Emit JSON manifest of every field + its audience tag
               (local diagnostic, exits 0 even with violations)
  --check      Exit 1 on any violation (blocking — wired in CI after
               Phase R closes the retroactive classification)
  --ratchet    Blocking CI mode while classified legacy errors remain:
               freeze the complete error-finding identity set and require
               reviewed baseline tightening whenever it shrinks
  --orphans    Print only untagged fields (one per line)
  --coverage   Scan ALL *.py in server/ for Pydantic classes not in
               EXPLICIT_SCOPE_MODULES (meta-gate — catches new modules
               added without registering them in the scope tuple)

Honest scope (Rule #38): strict ``--check`` remains red while classified
legacy debt exists. CI therefore uses ``--ratchet``: old debt is frozen by
exact identity, new or substituted violations fail, and resolved findings
must tighten the reviewed baseline in the same change.

@req SR-RULE47-002 Rule #47 — UI Exposure Discipline (CI gate)
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any, Iterable

import yaml

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_GLUE_ROOT = REPO_ROOT / "py_glue"

# Bootstrap import path — match the pytest invocation in tests/conftest.
sys.path.insert(0, str(PY_GLUE_ROOT))

from m13_py.server._audience import (  # noqa: E402  (import after sys.path edit)
    VALID_AUDIENCES,
    extract_audience,
)
from advisory_debt_ratchet import enforce as enforce_debt_ratchet

# ---------------------------------------------------------------------------
# Scope — modules whose Pydantic models live in the DAL ≥ B run-time path
# ---------------------------------------------------------------------------
#
# This is the deliberate v2 scope per UI_PARAMETER_REACH_PLAN.md §3 +
# AGENTS.md Rule #47 §Scope. Adding a module here means every Field in
# every Pydantic class it exports comes under Rule #47.
#
# Rule #38 + #15 honesty: this list is conservative on purpose. New
# `*_overrides.py` modules are auto-discovered below.

EXPLICIT_SCOPE_MODULES: tuple[str, ...] = (
    "m13_py.server.schemas",
    "m13_py.server.gnc_config",
    "m13_py.server.vehicles",
    "m13_py.server.missions",
    "m13_py.server.scenarios",
    "m13_py.server.burn",
    # ── J-PIPELINE.G5 (2026-06-05) — Stage-5 verify wire surface ──
    # Pre-G5 verify.py was outside Rule #47's enforcement scope
    # (verified by grep: 0 matches in this file). The 8 Pydantic
    # classes + 35 fields shipped across J-13.1 + J-PIPELINE.RULE75.VERIFY
    # + J-PIPELINE.STAGE5-UI + J-PIPELINE.G2 with ZERO audience tags
    # because the 3 authoring sessions never tripped this gate.
    "m13_py.server.verify",
    # ── J-PIPELINE.G5 (2026-06-05) — Tier-1 wider sweep ──
    # The DAL-A modules that constitute the certification chain
    # surface — cert_pack assembles the bundle and approvals is the
    # workflow gate write surface (Rule #50 territory). Each was outside Rule #47 by inheritance from the
    # original 2026-05-22 founding scope (which only covered the
    # wizard's primary wire surfaces).
    "m13_py.server.cert_pack",
    "m13_py.server.approvals",
    # ── J-RULE-47.TIER-2 (2026-06-28) — Tier-2 wider sweep ──
    # 8 DAL-B modules with operator-tunable Pydantic that were outside
    # G5's Tier-1 scope. All fields tagged as operator (default) since
    # these are operator-facing wire surfaces.
    "m13_py.server.acceptance",
    "m13_py.server.nav",
    "m13_py.server.launchers",
    "m13_py.server.parameters",
    "m13_py.server.validate",
)


def discover_override_modules() -> list[str]:
    """Auto-discover every ``*_overrides.py`` under ``server/`` (Phase 1-11 will land these)."""
    server_dir = PY_GLUE_ROOT / "m13_py" / "server"
    overrides = sorted(server_dir.glob("*_overrides.py"))
    return [
        f"m13_py.server.{p.stem}" for p in overrides
        if not p.stem.startswith("_")
    ]


# ---------------------------------------------------------------------------
# Field discovery (Pydantic introspection)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldRecord:
    """One Pydantic field's audience-relevant facets."""
    module: str
    class_name: str
    field_name: str
    audience: str | None  # operator | expert | design_time | deprecated | None
    description: str
    json_schema_extra: dict[str, Any] | None
    parent_model_doc: str  # parent class docstring (for context only)


def _is_pydantic_model(obj: Any) -> bool:
    """True if *obj* is a concrete Pydantic ``BaseModel`` subclass."""
    try:
        from pydantic import BaseModel
    except ImportError:
        return False
    if not isinstance(obj, type):
        return False
    if obj is BaseModel:
        return False
    try:
        return issubclass(obj, BaseModel)
    except TypeError:
        return False


def _field_json_schema_extra(field_info: Any) -> dict[str, Any] | None:
    """Read ``json_schema_extra`` off a Pydantic v2 FieldInfo, defensive."""
    extra = getattr(field_info, "json_schema_extra", None)
    if extra is None:
        return None
    if callable(extra):
        # Pydantic supports a callable; we only emit dicts, so skip.
        return None
    if isinstance(extra, dict):
        return extra
    return None


def _field_description(field_info: Any) -> str:
    desc = getattr(field_info, "description", None) or ""
    return str(desc)


class ScopeImportError(RuntimeError):
    """A declared Rule #47 scope module could not be inspected."""


def ratchet_finding_ids(report: "GateReport") -> set[str]:
    """Return stable identities for every blocking Rule #47 finding."""
    return {
        f"{v.code}:{v.record.module}::{v.record.class_name}.{v.record.field_name}"
        for v in report.violations
        if v.severity == "error"
    }


def discover_fields(
    module_names: Iterable[str],
    *,
    strict: bool = False,
) -> list[FieldRecord]:
    """Import each module and yield every Pydantic field as a record.

    Report mode isolates import failures for inventory continuity. Blocking
    modes fail loud because silently shrinking the inspected denominator
    would make the ratchet hash untrustworthy.
    """
    records: list[FieldRecord] = []
    seen: set[tuple[str, str, str]] = set()  # de-dupe re-exports

    for mod_name in module_names:
        try:
            mod = importlib.import_module(mod_name)
        except Exception as exc:  # allow-silent-except: per-module import isolation — prints the failure to stderr then continues to the next module
            if strict:
                raise ScopeImportError(
                    f"cannot import declared scope module {mod_name}: "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
            print(
                f"[check_param_audience] cannot import {mod_name}: "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            continue

        for attr_name in sorted(vars(mod)):
            if attr_name.startswith("_"):
                continue
            obj = getattr(mod, attr_name)
            if not _is_pydantic_model(obj):
                continue
            # Only iterate fields defined ON this model (skip parent inherits
            # like CamelAliasModel.model_config so we don't double-count).
            model_fields = getattr(obj, "model_fields", {}) or {}
            for field_name, field_info in model_fields.items():
                key = (mod_name, attr_name, field_name)
                if key in seen:
                    continue
                seen.add(key)
                extra = _field_json_schema_extra(field_info)
                records.append(FieldRecord(
                    module=mod_name,
                    class_name=attr_name,
                    field_name=field_name,
                    audience=extract_audience(extra),
                    description=_field_description(field_info),
                    json_schema_extra=extra,
                    parent_model_doc=(getattr(obj, "__doc__", "") or "").strip(),
                ))
    return records


# ---------------------------------------------------------------------------
# Sidecar loaders (UI_RUNTIME_REACH + EXPERT_PARAMS + MOCK_DEBT)
# ---------------------------------------------------------------------------


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        print(f"[check_param_audience] YAML parse failed: {path}: {exc}",
              file=sys.stderr)
        return {}
    return data if isinstance(data, dict) else {}


def load_ui_reach_wire_fields() -> set[str]:
    """Return the set of `wire_field` values that are currently wired."""
    data = _load_yaml(REPO_ROOT / "docs" / "system" / "UI_RUNTIME_REACH.yaml")
    out: set[str] = set()
    for entry in data.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("status") != "wired":
            continue
        wf = entry.get("wire_field")
        if isinstance(wf, str) and wf:
            out.add(wf)
    return out


def load_expert_params_ids() -> set[str]:
    """Return the set of EXPERT_PARAMS.yaml entry ids (= `field` dotted path)."""
    data = _load_yaml(REPO_ROOT / "docs" / "system" / "EXPERT_PARAMS.yaml")
    out: set[str] = set()
    for entry in data.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        # Match by either `id` or the dotted `field` path.
        for key in ("id", "field"):
            v = entry.get(key)
            if isinstance(v, str) and v:
                out.add(v)
    return out


def load_mock_debt_remove_sessions() -> set[str]:
    """Return the set of `id`s currently registered in MOCK_DEBT.yaml."""
    data = load_mock_debt(
        REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml",
        include_archive=True,
    )
    out: set[str] = set()
    for entry in data.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        eid = entry.get("id")
        if isinstance(eid, str) and eid:
            out.add(eid)
    return out


def load_semantic_audience_audit() -> dict[tuple[str, str, str], dict[str, Any]]:
    """Return the `SEMANTIC_AUDIENCE_AUDIT.yaml` entries keyed by (module-stem, class, field).

    Rule #83 founding bridge: a Pydantic field MAY legitimately be tagged
    ``audience("design_time")`` inside the Rule #47 run-time scope IF the
    representation is incompatible with the run-wire by design (e.g.
    ``NavigationConfig.q`` is the EKF covariance diagonal — the run-wire
    expects spectral densities; no faithful covariance↔density mapping).
    Such fields are documented in ``SEMANTIC_AUDIENCE_AUDIT.yaml`` with
    ``status: permanent_design_time`` and are exempted from Gate #4 here
    (the dedicated ``tools/check_semantic_audience.py`` enforces the
    Rule #83 contract instead).
    """
    data = _load_yaml(REPO_ROOT / "docs" / "system" / "SEMANTIC_AUDIENCE_AUDIT.yaml")
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for entry in data.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        module = entry.get("module")
        model = entry.get("model")
        field = entry.get("field")
        if not (isinstance(module, str) and isinstance(model, str)
                and isinstance(field, str)):
            continue
        # Module stored as path-style (`py_glue/m13_py/server/gnc_config.py`);
        # we key on its stem so the import-path comparison matches
        # `m13_py.server.gnc_config`.
        mod_stem = Path(module).stem
        out[(mod_stem, model, field)] = entry
    return out


# ---------------------------------------------------------------------------
# Gate evaluation — 4 checks per Rule #47
# ---------------------------------------------------------------------------


@dataclass
class Violation:
    severity: str  # error | warning
    code: str      # untagged | operator-no-ui | expert-no-consumer | ...
    record: FieldRecord
    detail: str

    def short(self) -> str:
        return (
            f"[{self.severity}] {self.code}: "
            f"{self.record.module}::{self.record.class_name}.{self.record.field_name} "
            f"— {self.detail}"
        )


@dataclass
class GateReport:
    records: list[FieldRecord]
    violations: list[Violation] = dc_field(default_factory=list)
    counts: dict[str, int] = dc_field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        by_audience: dict[str, int] = {}
        for r in self.records:
            key = r.audience or "<untagged>"
            by_audience[key] = by_audience.get(key, 0) + 1
        by_violation: dict[str, int] = {}
        for v in self.violations:
            by_violation[v.code] = by_violation.get(v.code, 0) + 1
        return {
            "total_fields": len(self.records),
            "by_audience": by_audience,
            "violations_total": len(self.violations),
            "by_violation_code": by_violation,
        }


# Fields that legitimately ship without an audience tag — typically
# computed/server-derived fields the caller never sets. Empty for now;
# Phase R will populate via reviewer signoff.
WAIVED_FIELDS: frozenset[str] = frozenset()


def _is_design_time_field_in_runtime_scope(
    record: FieldRecord,
    semantic_audit: dict[tuple[str, str, str], dict[str, Any]],
) -> bool:
    """A `design_time` tag is forbidden in any module in our scope.

    Rule #83 EXEMPTION: a `design_time` field IS permitted in run-time
    scope when it carries a ``status: permanent_design_time`` (or
    ``orphan_pending_retag``) entry in ``SEMANTIC_AUDIENCE_AUDIT.yaml``
    — the dedicated audit registry documents WHY the persist-side
    representation is incompatible with the run-wire. ``tools/check_
    semantic_audience.py`` enforces the Rule #83 contract independently.
    """
    if record.audience != "design_time":
        return False
    mod_stem = record.module.rsplit(".", 1)[-1]
    key = (mod_stem, record.class_name, record.field_name)
    entry = semantic_audit.get(key)
    if entry is not None:
        # The dedicated Rule #83 audit accepts this design_time field; the
        # legitimacy check happens in `check_semantic_audience.py`.
        return False
    return True


def evaluate(records: list[FieldRecord]) -> GateReport:
    """Apply Rule #47's 4 gates and return a structured report."""
    report = GateReport(records=list(records))

    ui_wire_fields = load_ui_reach_wire_fields()
    expert_ids = load_expert_params_ids()
    mock_debt_ids = load_mock_debt_remove_sessions()
    semantic_audit = load_semantic_audience_audit()

    for rec in records:
        dotted = f"{rec.module}::{rec.class_name}.{rec.field_name}"
        if dotted in WAIVED_FIELDS:
            continue

        # ── Gate #1 — every field has an audience tag ─────────────────
        if rec.audience is None:
            report.violations.append(Violation(
                severity="error",
                code="untagged",
                record=rec,
                detail="missing audience tag (Rule #47); add **audience(...) to Field(...)",
            ))
            continue  # other gates depend on a present tag

        if rec.audience not in VALID_AUDIENCES:
            report.violations.append(Violation(
                severity="error",
                code="invalid-tag",
                record=rec,
                detail=f"audience={rec.audience!r} not in {sorted(VALID_AUDIENCES)}",
            ))
            continue

        # ── Gate #2 — `operator` requires UI consumer ─────────────────
        if rec.audience == "operator":
            # Match either the snake_case field name or its alias_generator
            # camelCase output (UI_RUNTIME_REACH stores either).
            alias_camel = _to_camel(rec.field_name)
            if rec.field_name not in ui_wire_fields and alias_camel not in ui_wire_fields:
                report.violations.append(Violation(
                    severity="error",
                    code="operator-no-ui",
                    record=rec,
                    detail=(
                        f"audience=operator but no UI_RUNTIME_REACH entry "
                        f"(wire_field={rec.field_name!r} or {alias_camel!r})"
                    ),
                ))

        # ── Gate #3 — `expert` requires Consumer: + registry entry ───
        elif rec.audience == "expert":
            if "Consumer:" not in rec.description:
                report.violations.append(Violation(
                    severity="error",
                    code="expert-no-consumer-doc",
                    record=rec,
                    detail=(
                        "audience=expert but description missing `Consumer:` "
                        "token (Rule #47 — name the consumer surface)"
                    ),
                ))
            registry_id_dotted = (
                f"{rec.module.rsplit('.', 1)[-1]}.{rec.class_name}.{rec.field_name}"
            )
            registry_id_kebab = (
                f"{rec.module.rsplit('.', 1)[-1]}-"
                f"{rec.class_name.lower()}-"
                f"{rec.field_name.replace('_', '-')}"
            )
            if (registry_id_dotted not in expert_ids
                    and registry_id_kebab not in expert_ids):
                report.violations.append(Violation(
                    severity="warning",
                    code="expert-no-registry-entry",
                    record=rec,
                    detail=(
                        "audience=expert but no EXPERT_PARAMS.yaml entry; "
                        f"add `id: {registry_id_dotted}` (or kebab variant)"
                    ),
                ))

        # ── Gate #4 — `design_time` forbidden in run-time scope ───────
        # Rule #83 EXEMPTION: a SEMANTIC_AUDIENCE_AUDIT.yaml entry permits
        # legitimate design-time fields in run-time scope when the
        # representation is incompatible with the run-wire by design.
        elif rec.audience == "design_time":
            if _is_design_time_field_in_runtime_scope(rec, semantic_audit):
                report.violations.append(Violation(
                    severity="error",
                    code="design-time-in-runtime",
                    record=rec,
                    detail=(
                        "audience=design_time MUST NOT live in the run-time "
                        "scope; relocate to core_cpp/src/design/ or tools/. "
                        "If the persist-side representation is incompatible "
                        "with the run-wire (Rule #83), add an entry to "
                        "docs/system/SEMANTIC_AUDIENCE_AUDIT.yaml."
                    ),
                ))

        # ── Gate #5 — `deprecated` requires MOCK_DEBT entry ───────────
        elif rec.audience == "deprecated":
            # Convention: MOCK_DEBT id = <module>-<class-snake>-<field>-deprecated
            mod_short = rec.module.rsplit(".", 1)[-1]
            expected_id_dotted = f"{mod_short}.{rec.class_name}.{rec.field_name}"
            expected_id_kebab = (
                f"{mod_short}-{rec.class_name.lower()}-"
                f"{rec.field_name.replace('_', '-')}-deprecated"
            )
            if (expected_id_dotted not in mock_debt_ids
                    and expected_id_kebab not in mock_debt_ids):
                report.violations.append(Violation(
                    severity="warning",
                    code="deprecated-no-mock-debt",
                    record=rec,
                    detail=(
                        "audience=deprecated but no MOCK_DEBT.yaml entry "
                        f"(expected id: {expected_id_kebab})"
                    ),
                ))

    return report


def _to_camel(snake: str) -> str:
    """Mirror server._aliasing.to_camel for UI_RUNTIME_REACH lookups."""
    head, *tail = snake.split("_")
    return head + "".join(part.title() for part in tail)


# ---------------------------------------------------------------------------
# CLI surface
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="check_param_audience",
        description="Rule #47 UI Exposure Discipline gate.",
    )
    grp = p.add_mutually_exclusive_group()
    grp.add_argument("--check", action="store_true",
                     help="Exit 1 on any violation (blocking — CI gate).")
    grp.add_argument("--report", action="store_true",
                     help="Emit JSON manifest, exit 0 (default, advisory).")
    grp.add_argument(
        "--ratchet",
        action="store_true",
        help="Blocking exact-finding ratchet for acknowledged legacy debt.",
    )
    grp.add_argument("--orphans", action="store_true",
                     help="Print untagged fields only, one per line.")
    grp.add_argument("--coverage", action="store_true",
                     help="Scan ALL server/*.py for Pydantic classes outside EXPLICIT_SCOPE_MODULES.")
    p.add_argument("--include-overrides", action="store_true", default=True,
                   help="Auto-discover *_overrides.py modules (default ON).")
    return p


def run_coverage() -> int:
    """Meta-gate: scan ALL *.py in server/ for Pydantic classes not in EXPLICIT_SCOPE_MODULES.

    Mirrors the --coverage mode of check_ts_python_schema_parity.py (Rule #14).
    Uses AST to find `class X(BaseModel)` / `class X(_AliasModel)` declarations,
    subtracts modules in EXPLICIT_SCOPE_MODULES + discovered override modules,
    reports the remainder as coverage gaps.
    """
    import ast

    server_dir = PY_GLUE_ROOT / "m13_py" / "server"
    registered = set(EXPLICIT_SCOPE_MODULES)
    if True:  # include overrides
        registered.update(discover_override_modules())
    # Convert to module stems for comparison
    registered_stems = {m.rsplit('.', 1)[-1] for m in registered}

    KNOWN_BASES = {'BaseModel', '_AliasModel', 'StrictModel', 'CamelAliasModel'}

    gaps: list[tuple[str, str]] = []
    for py_file in sorted(server_dir.glob('*.py')):
        stem = py_file.stem
        if stem.startswith('_') or stem == '__init__':
            continue
        if stem in registered_stems:
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding='utf-8'), filename=str(py_file))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for base in node.bases:
                if isinstance(base, ast.Name) and base.id in KNOWN_BASES:
                    gaps.append((stem, node.name))
                    break

    if gaps:
        print(f"\n{'='*70}")
        print(f"  Rule #47 Coverage — {len(gaps)} unregistered Pydantic class(es)")
        print(f"{'='*70}\n")
        by_mod: dict[str, list[str]] = {}
        for mod, cls in gaps:
            by_mod.setdefault(mod, []).append(cls)
        for mod, classes in sorted(by_mod.items()):
            print(f"  {mod}.py ({len(classes)} class(es))")
            for cls in sorted(classes):
                print(f"    - {cls}")
            print()
        print(f"  Summary: {len(gaps)} Pydantic class(es) in {len(by_mod)} module(s)")
        print("  outside EXPLICIT_SCOPE_MODULES. Add them to the scope tuple")
        print("  or tag as server-internal if they have no operator fields.")
        print()
        return 0  # advisory — exit 0 even with gaps
    else:
        print("✅ Rule #47 coverage gate — all server modules registered.")
        print(f"  scope modules: {len(registered_stems)}")
        return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)

    if args.coverage:
        return run_coverage()

    modules: list[str] = list(EXPLICIT_SCOPE_MODULES)
    if args.include_overrides:
        modules.extend(discover_override_modules())

    try:
        records = discover_fields(
            modules,
            strict=bool(args.check or args.ratchet),
        )
    except ScopeImportError as exc:
        print(f"[check_param_audience] {exc}", file=sys.stderr)
        return 2
    report = evaluate(records)
    summary = report.summary()

    if args.orphans:
        for rec in records:
            if rec.audience is None:
                print(f"{rec.module}::{rec.class_name}.{rec.field_name}")
        return 0

    if args.check:
        # Error-severity violations only block; warnings are listed but pass.
        errors = [v for v in report.violations if v.severity == "error"]
        for v in report.violations:
            print(v.short(), file=sys.stderr)
        print(json.dumps(summary, indent=2), file=sys.stderr)
        if errors:
            print(
                f"[check_param_audience] {len(errors)} error-severity "
                f"violations (Rule #47 — UI Exposure Discipline).",
                file=sys.stderr,
            )
            return 1
        return 0

    if args.ratchet:
        finding_ids = ratchet_finding_ids(report)
        return enforce_debt_ratchet(
            "tools/check_param_audience.py",
            finding_ids,
        )

    # --report (default)
    out = {
        "summary": summary,
        "violations": [
            {
                "severity": v.severity,
                "code": v.code,
                "module": v.record.module,
                "class": v.record.class_name,
                "field": v.record.field_name,
                "audience": v.record.audience,
                "detail": v.detail,
            }
            for v in report.violations
        ],
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
