#!/usr/bin/env python3
"""
tools/check_semantic_audience.py — Rule #83 Semantic Audience Audit gate

Rule #47 (UI Exposure Discipline) enforces the STRUCTURAL conditions of
each ``audience`` tag — every ``audience("operator")`` field must have a
Vue input + ``<ModifiedBadge>`` + ``UI_RUNTIME_REACH.yaml`` entry, every
``audience("expert")`` field must name a ``Consumer:`` in its
description, etc.

Rule #83 (Semantic Audience Audit Discipline) closes the orthogonal gap:
**every ``audience("operator")`` field must also have an EXECUTION
consumer** — the value must flow from the wire to a decision that
affects the trajectory / control / navigation. The field that lives only
in persist + display + signature consumers (the founding D2 instance
``NavigationConfig.q``) is a *semantic lie*: the wizard knob promises
flight impact but the run uses defaults.

This gate audits the Rule #47 ``operator``-tagged surface for that
semantic gap. For every ``audience("operator")`` field discovered:

  1. grep the field name (snake_case + camelCase alias) in the EXECUTION
     consumer files:
       • py_glue/m13_py/server/gnc_factories.py
       • py_glue/m13_py/server/app.py
       • web/src/stores/useSimStore.ts
       • py_glue/bindings/jihad_py_module.cpp (when present)

  2. if ≥ 1 hit ⇒ the field is wired (PASS).

  3. if 0 hits, check ``docs/system/SEMANTIC_AUDIENCE_AUDIT.yaml``:
       • entry with ``status: orphan_pending_retag`` ⇒ acknowledged
         debt (warn, do not block)
       • entry with ``status: wired_after_followup`` + valid
         ``remove_by_session`` ⇒ acknowledged debt (warn)
       • entry with ``status: permanent_design_time`` ⇒ this should be
         tagged ``design_time``, NOT ``operator`` — block (the audit
         already proved the field is design-only)

  4. if 0 hits AND no audit entry AND no MOCK_DEBT entry ⇒ violation.

Modes:
  --report    Emit JSON manifest (advisory, exit 0)   [default]
  --check     Exit 1 on any violation (blocking)
  --orphans   Print orphan fields only (one per line)

Honest scope (Rule #38): this gate ships in advisory mode at founding
because only 3 D2 entries are classified today. After
J-R7.RULE83.WIDER-SWEEP populates the remaining ``operator``-tagged
fields in ``gnc_config.py`` + ``schemas.py`` + ``vehicles.py`` +
``missions.py``, we flip to ``--check`` blocking (Rule #60 advisory
sunset: deadline 2026-07-15).

@req SR-RULE83-001 Rule #83 — Semantic Audience Audit Discipline
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any, Iterable

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_GLUE_ROOT = REPO_ROOT / "py_glue"
WEB_ROOT = REPO_ROOT / "web"

# Bootstrap import path — match the pytest invocation in tests/conftest.
sys.path.insert(0, str(PY_GLUE_ROOT))

from m13_py.server._audience import VALID_AUDIENCES  # noqa: E402
from advisory_debt_ratchet import enforce as enforce_debt_ratchet
from mock_debt_registry import load_mock_debt

# ---------------------------------------------------------------------------
# Scope — same modules as Rule #47 (sibling gate)
# ---------------------------------------------------------------------------

EXPLICIT_SCOPE_MODULES: tuple[str, ...] = (
    "m13_py.server.schemas",
    "m13_py.server.gnc_config",
    "m13_py.server.vehicles",
    "m13_py.server.missions",
    "m13_py.server.scenarios",
    "m13_py.server.burn",
)


def discover_override_modules() -> list[str]:
    """Auto-discover every ``*_overrides.py`` under ``server/``."""
    server_dir = PY_GLUE_ROOT / "m13_py" / "server"
    overrides = sorted(server_dir.glob("*_overrides.py"))
    return [
        f"m13_py.server.{p.stem}" for p in overrides
        if not p.stem.startswith("_")
    ]


# ---------------------------------------------------------------------------
# Execution-consumer files (Rule #83 §Scope — the 4 canonical surfaces)
# ---------------------------------------------------------------------------

EXECUTION_CONSUMER_FILES: tuple[Path, ...] = (
    PY_GLUE_ROOT / "m13_py" / "server" / "gnc_factories.py",
    PY_GLUE_ROOT / "m13_py" / "server" / "app.py",
    WEB_ROOT / "src" / "stores" / "useSimStore.ts",
    PY_GLUE_ROOT / "bindings" / "jihad_py_module.cpp",
)


# ---------------------------------------------------------------------------
# Field discovery (Pydantic introspection)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldRecord:
    """One Pydantic field's audience-relevant facets."""
    module: str
    class_name: str
    field_name: str
    alias: str | None
    audience: str | None


def _is_pydantic_model(obj: Any) -> bool:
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


def _field_audience(field_info: Any) -> str | None:
    """Read the ``audience`` tag from a Pydantic v2 FieldInfo."""
    extra = getattr(field_info, "json_schema_extra", None)
    if not isinstance(extra, dict):
        return None
    aud = extra.get("audience")
    return aud if isinstance(aud, str) and aud in VALID_AUDIENCES else None


def _field_alias(field_info: Any) -> str | None:
    """Read the camelCase alias if any (Rule #14 cross-language naming)."""
    alias = getattr(field_info, "alias", None)
    return alias if isinstance(alias, str) and alias else None


class ScopeImportError(RuntimeError):
    """A declared Rule #83 scope module could not be inspected."""


def ratchet_finding_ids(report: "GateReport") -> set[str]:
    """Return stable identities for every blocking Rule #83 finding."""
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
    """Import each module and yield every Pydantic field as a record."""
    records: list[FieldRecord] = []
    seen: set[tuple[str, str, str]] = set()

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
                f"[check_semantic_audience] cannot import {mod_name}: "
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
            model_fields = getattr(obj, "model_fields", {}) or {}
            for field_name, field_info in model_fields.items():
                key = (mod_name, attr_name, field_name)
                if key in seen:
                    continue
                seen.add(key)
                records.append(FieldRecord(
                    module=mod_name,
                    class_name=attr_name,
                    field_name=field_name,
                    alias=_field_alias(field_info),
                    audience=_field_audience(field_info),
                ))
    return records


# ---------------------------------------------------------------------------
# Execution-consumer detection (the heart of Rule #83)
# ---------------------------------------------------------------------------


def _to_camel(snake: str) -> str:
    """Mirror server._aliasing.to_camel."""
    head, *tail = snake.split("_")
    return head + "".join(part.title() for part in tail)


def _word_pattern(name: str) -> re.Pattern[str]:
    """Build a word-boundary regex for an identifier (snake_case-safe)."""
    return re.compile(r"\b" + re.escape(name) + r"\b")


_IDENTIFIER_RE = re.compile(r"\b[A-Za-z_$][A-Za-z0-9_$]*\b")


@dataclass
class ConsumerProbe:
    """Cache the execution-consumer file contents (read once)."""
    sources: dict[Path, str] = dc_field(default_factory=dict)
    identifiers: dict[Path, frozenset[str]] = dc_field(default_factory=dict)

    @classmethod
    def build(
        cls,
        files: Iterable[Path],
        *,
        strict: bool = False,
    ) -> "ConsumerProbe":
        probe = cls()
        for f in files:
            try:
                source = f.read_text(encoding="utf-8")
            except OSError as exc:
                if strict:
                    raise ScopeImportError(
                        f"cannot read declared execution consumer {f}: "
                        f"{type(exc).__name__}: {exc}"
                    ) from exc
                source = ""
            probe.sources[f] = source
            probe.identifiers[f] = frozenset(_IDENTIFIER_RE.findall(source))
        return probe

    def find_consumers(self, names: Iterable[str]) -> list[tuple[Path, str]]:
        """Return (file, matched_name) for every hit across cached sources."""
        hits: list[tuple[Path, str]] = []
        candidates = [name for name in names if name]
        for path, src in self.sources.items():
            if not src:
                continue
            identifiers = self.identifiers.get(path)
            if identifiers is None:
                identifiers = frozenset(_IDENTIFIER_RE.findall(src))
            for name in candidates:
                if (
                    name in identifiers
                    or (
                        _IDENTIFIER_RE.fullmatch(name) is None
                        and _word_pattern(name).search(src)
                    )
                ):
                    hits.append((path, name))
                    break  # one hit per file is enough; another field name might re-add
        return hits


# ---------------------------------------------------------------------------
# Sidecar loaders
# ---------------------------------------------------------------------------


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        print(
            f"[check_semantic_audience] YAML parse failed: {path}: {exc}",
            file=sys.stderr,
        )
        return {}
    return data if isinstance(data, dict) else {}


def load_semantic_audience_audit() -> dict[tuple[str, str, str], dict[str, Any]]:
    """Index the SEMANTIC_AUDIENCE_AUDIT entries by (module-stem, model, field)."""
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
        mod_stem = Path(module).stem
        out[(mod_stem, model, field)] = entry
    return out


def load_mock_debt_semantic_drift() -> set[str]:
    """Return MOCK_DEBT ids in the ``semantic_audience_drift`` kind."""
    data = load_mock_debt(
        REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml",
        include_archive=True,
    )
    out: set[str] = set()
    for entry in data.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        eid = entry.get("id")
        if kind == "semantic_audience_drift" and isinstance(eid, str) and eid:
            out.add(eid)
    return out


# ---------------------------------------------------------------------------
# Gate evaluation
# ---------------------------------------------------------------------------


@dataclass
class Violation:
    severity: str  # error | warning
    code: str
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

    def summary(self) -> dict[str, Any]:
        by_audience: dict[str, int] = {}
        for r in self.records:
            by_audience[r.audience or "<untagged>"] = by_audience.get(
                r.audience or "<untagged>", 0
            ) + 1
        by_violation: dict[str, int] = {}
        for v in self.violations:
            by_violation[v.code] = by_violation.get(v.code, 0) + 1
        return {
            "total_fields": len(self.records),
            "by_audience": by_audience,
            "violations_total": len(self.violations),
            "by_violation_code": by_violation,
        }


def evaluate(records: list[FieldRecord], probe: ConsumerProbe | None = None) -> GateReport:
    """Apply Rule #83 to every operator-tagged field.

    Args:
        records: Pydantic field records (the discover output).
        probe:   Cached execution-consumer probe. ``None`` ⇒ build from
                 the canonical 4 files. Tests inject a hermetic probe.
    """
    report = GateReport(records=list(records))

    if probe is None:
        probe = ConsumerProbe.build(EXECUTION_CONSUMER_FILES)

    semantic_audit = load_semantic_audience_audit()
    mock_debt_drift = load_mock_debt_semantic_drift()

    for rec in records:
        if rec.audience != "operator":
            continue

        # Build the candidate names: snake_case + alias + camelCase fallback.
        names = {rec.field_name}
        if rec.alias:
            names.add(rec.alias)
        names.add(_to_camel(rec.field_name))

        hits = probe.find_consumers(names)
        if hits:
            continue  # PASS — field reaches an execution consumer

        # No execution consumer — consult the audit registry.
        mod_stem = rec.module.rsplit(".", 1)[-1]
        audit_entry = semantic_audit.get((mod_stem, rec.class_name, rec.field_name))

        if audit_entry is not None:
            status = audit_entry.get("status")
            if status == "permanent_design_time":
                # The audit acknowledges this — but the field is STILL tagged
                # `operator`. The audit's verdict is `design_time`; the source
                # of truth (the Pydantic Field) must be retagged.
                report.violations.append(Violation(
                    severity="error",
                    code="operator-but-audit-says-design-time",
                    record=rec,
                    detail=(
                        f"SEMANTIC_AUDIENCE_AUDIT entry has status="
                        f"'permanent_design_time' but Pydantic Field is still "
                        f"audience('operator') — retag to audience('design_time')"
                    ),
                ))
            elif status in ("orphan_pending_retag", "wired_after_followup"):
                # Acknowledged debt — warning only (Rule #60 advisory deadline
                # applies to the registry entry's `remove_by_session`).
                report.violations.append(Violation(
                    severity="warning",
                    code="operator-orphan-acknowledged",
                    record=rec,
                    detail=(
                        f"no execution consumer found in any of "
                        f"{[p.name for p in probe.sources]}; "
                        f"acknowledged in SEMANTIC_AUDIENCE_AUDIT "
                        f"(status={status!r})"
                    ),
                ))
            else:
                # Unknown status — treat as error (taxonomy drift, Rule #62).
                report.violations.append(Violation(
                    severity="error",
                    code="audit-entry-invalid-status",
                    record=rec,
                    detail=f"SEMANTIC_AUDIENCE_AUDIT entry has unknown status={status!r}",
                ))
            continue

        # No execution consumer + no audit entry — check MOCK_DEBT drift.
        expected_debt_id = (
            f"semantic-audience-{mod_stem}-{rec.class_name.lower()}-"
            f"{rec.field_name.replace('_', '-')}-pending"
        )
        if expected_debt_id in mock_debt_drift:
            report.violations.append(Violation(
                severity="warning",
                code="operator-orphan-mock-debt",
                record=rec,
                detail=(
                    f"no execution consumer; tracked in MOCK_DEBT as "
                    f"{expected_debt_id!r}"
                ),
            ))
            continue

        # True orphan — Rule #83 violation.
        report.violations.append(Violation(
            severity="error",
            code="operator-no-execution-consumer",
            record=rec,
            detail=(
                f"audience('operator') but no execution consumer found in "
                f"{[p.name for p in probe.sources]} (searched names: "
                f"{sorted(names)!r}); either wire up a consumer in "
                f"gnc_factories.py / app.py / useSimStore.ts / pybind, retag "
                f"to audience('design_time') with an entry in "
                f"docs/system/SEMANTIC_AUDIENCE_AUDIT.yaml, or register "
                f"MOCK_DEBT.yaml id={expected_debt_id!r}"
            ),
        ))

    return report


# ---------------------------------------------------------------------------
# CLI surface
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="check_semantic_audience",
        description="Rule #83 Semantic Audience Audit Discipline gate.",
    )
    grp = p.add_mutually_exclusive_group()
    grp.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 on any error violation (blocking — CI gate).",
    )
    grp.add_argument(
        "--report",
        action="store_true",
        help="Emit JSON manifest, exit 0 (default, advisory).",
    )
    grp.add_argument(
        "--ratchet",
        action="store_true",
        help="Blocking exact-finding ratchet for acknowledged legacy debt.",
    )
    grp.add_argument(
        "--orphans",
        action="store_true",
        help="Print orphan operator-tagged fields only, one per line.",
    )
    p.add_argument(
        "--include-overrides", action="store_true", default=True,
        help="Auto-discover *_overrides.py modules (default ON).",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)

    modules: list[str] = list(EXPLICIT_SCOPE_MODULES)
    if args.include_overrides:
        modules.extend(discover_override_modules())

    try:
        records = discover_fields(
            modules,
            strict=bool(args.check or args.ratchet),
        )
        probe = ConsumerProbe.build(
            EXECUTION_CONSUMER_FILES,
            strict=bool(args.check or args.ratchet),
        )
    except ScopeImportError as exc:
        print(f"[check_semantic_audience] {exc}", file=sys.stderr)
        return 2
    report = evaluate(records, probe=probe)
    summary = report.summary()

    if args.orphans:
        for v in report.violations:
            if v.code in (
                "operator-no-execution-consumer",
                "operator-but-audit-says-design-time",
                "operator-orphan-acknowledged",
                "operator-orphan-mock-debt",
            ):
                print(
                    f"{v.record.module}::{v.record.class_name}.{v.record.field_name}"
                )
        return 0

    if args.check:
        errors = [v for v in report.violations if v.severity == "error"]
        for v in report.violations:
            print(v.short(), file=sys.stderr)
        print(json.dumps(summary, indent=2), file=sys.stderr)
        if errors:
            print(
                f"[check_semantic_audience] {len(errors)} error-severity "
                f"violations (Rule #83 — Semantic Audience Audit).",
                file=sys.stderr,
            )
            return 1
        return 0

    if args.ratchet:
        finding_ids = ratchet_finding_ids(report)
        return enforce_debt_ratchet(
            "tools/check_semantic_audience.py",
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
                "alias": v.record.alias,
                "detail": v.detail,
            }
            for v in report.violations
        ],
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
