#!/usr/bin/env python3
"""JIHAD — Rule #59 semantic enforcement for CI-gate tests.

Every ``tools/check_*.py`` gate, including this meta-gate, must have at
least five pytest-collectable tests. Counting names is not sufficient:
each counted case must execute code and contain a non-trivial oracle, and
distinct tests must prove the negative, positive, edge, and live-repository
smoke roles. A distinct exemption proof is also required when the gate
implements an executable allow-list/waiver surface.

Legacy suites whose domain-specific names predate the role convention are
bound to exact pytest nodes in
``docs/system/GATE_TEST_ROLE_OVERRIDES.yaml``. The registry is not a waiver:
missing, duplicate, superficial, or stale nodes fail closed.

Mode flags:
    --check       blocking static semantic-contract audit
    --run-tests   audit, then execute every evidence module
    --report      advisory human-readable audit
    --json        emit the complete evidence map
    --orphans     emit missing-test gate paths one per line

@req SR-RULE-59-001 Rule #59 enforcement
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
TESTS_DIR = REPO_ROOT / "tools" / "tests"
PY_GLUE_TESTS_DIR = REPO_ROOT / "py_glue" / "tests"
EXEMPTIONS_PATH = REPO_ROOT / "docs" / "system" / "GATE_TEST_EXEMPTIONS.yaml"
ROLE_OVERRIDES_PATH = (
    REPO_ROOT / "docs" / "system" / "GATE_TEST_ROLE_OVERRIDES.yaml"
)
MOCK_DEBT_PATH = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

MIN_TEST_FUNCTIONS = 5
TEST_PREFIX = "test_"
BASE_REQUIRED_ROLES = ("negative", "positive", "edge", "smoke")
EXEMPTION_ROLE = "exemption"
ALL_ROLES = (*BASE_REQUIRED_ROLES, EXEMPTION_ROLE)

ROLE_TOKENS: dict[str, frozenset[str]] = {
    "negative": frozenset({
        "negative", "reject", "rejects", "rejected", "fail", "fails",
        "failure", "detect", "detects", "detected", "flag", "flags",
        "flagged", "block", "blocks", "blocked", "violation", "violations",
        "drift", "stale", "broken", "error", "errors",
    }),
    "positive": frozenset({
        "positive", "pass", "passes", "passing", "accept", "accepts",
        "accepted", "valid", "clean", "compliant", "preserve", "preserves",
        "success", "succeeds", "matching", "matches", "allowed",
    }),
    "exemption": frozenset({
        "allowlist", "allow", "exempt", "exemption", "waiver", "waived",
        "ignore", "ignored", "skip", "skips", "deferred", "pending",
        "outofscope", "notapplicable", "comment", "generated", "tracked",
        "legacy", "suppresses",
    }),
    "edge": frozenset({
        "edge", "empty", "malformed", "syntax", "zero", "boundary",
        "duplicate", "unknown", "absent", "missing", "invalid", "none",
        "short", "long", "degenerate",
    }),
    "smoke": frozenset({
        "smoke", "live", "repository", "repo", "realtree", "realrepo",
        "currentrepo",
    }),
}

_EXEMPTION_SURFACE_RE = re.compile(
    r"(?:^|_)(?:allow_?list|allowlist|exemption|exemptions|waiver|waivers"
    r"|suppression|suppressions)(?:$|_)",
)


@dataclass(frozen=True)
class TestEvidence:
    """One top-level pytest function and its structural evidence."""

    path: Path
    name: str
    qualname: str
    node: ast.FunctionDef | ast.AsyncFunctionDef
    docstring: str
    substantive: bool

    @property
    def node_id(self) -> str:
        pytest_parts = self.qualname.split(".")
        return (
            f"{self.path.relative_to(REPO_ROOT)}::"
            + "::".join(pytest_parts)
        )


def list_check_gates() -> list[Path]:
    """Every tools/check_*.py is a candidate gate.

    The meta-gate is deliberately included.  Reading and validating its own
    test module is not recursive execution; excluding it would create the
    only hard-coded Rule #59 bypass.
    """
    return sorted(TOOLS_DIR.glob("check_*.py"))


def matching_test_file(gate_path: Path) -> Path:
    """`tools/check_foo.py` → `tools/tests/test_check_foo.py` (canonical location)."""
    return TESTS_DIR / f"test_{gate_path.name}"


# Some gate tests live under py_glue/tests/ (gates whose subject matter is the
# Python server, e.g. check_ts_python_schema_parity, check_portability). A test
# in EITHER location satisfies Rule #59 — counting only tools/tests/ falsely
# orphans 6 genuinely-tested gates (Rule #38 honesty: a tested gate must not be
# reported as needing tests).
def candidate_test_files(gate_path: Path) -> list[Path]:
    """All locations a gate's test may live in (tools/tests + py_glue/tests)."""
    name = f"test_{gate_path.name}"
    return [TESTS_DIR / name, PY_GLUE_TESTS_DIR / name]


def count_tests_for_gate(gate_path: Path) -> int:
    """Sum top-level test functions across every candidate test location."""
    return sum(count_test_functions(p) for p in candidate_test_files(gate_path))


def count_test_functions(test_path: Path) -> int:
    """Count top-level sync/async `test_*` functions via AST.

    AST parsing avoids false positives from string literals or
    commented-out code.  Nested functions do not count: pytest does not
    collect them as module tests.
    """
    if not test_path.is_file():
        return 0
    try:
        tree = ast.parse(test_path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return 0
    return len(_collect_pytest_functions(tree))


def _collect_pytest_functions(
    tree: ast.Module,
) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """Mirror pytest's module functions and Test* class methods.

    Nested helper functions remain excluded because pytest does not collect
    them as independent cases.
    """
    collected: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith(TEST_PREFIX):
                collected.append((node.name, node))
            continue
        if not isinstance(node, ast.ClassDef) or not node.name.startswith("Test"):
            continue
        for child in node.body:
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if child.name.startswith(TEST_PREFIX):
                    collected.append((f"{node.name}.{child.name}", child))
    return collected


def _snake_tokens(value: str) -> set[str]:
    """Return normalized semantic tokens from a test name/docstring."""
    words = re.findall(r"[a-z0-9]+", value.lower().replace("-", "_"))
    tokens = set(words)
    # Preserve compound spellings used in the closed role vocabulary.
    collapsed = "".join(words)
    for compound in ("allowlist", "outofscope", "notapplicable",
                     "realtree", "realrepo", "currentrepo"):
        if compound in collapsed:
            tokens.add(compound)
    return tokens


def _is_trivial_assert(test: ast.expr) -> bool:
    """Reject assertions whose truth is independent of the gate."""
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        left = test.left
        right = test.comparators[0]
        if ast.dump(left, include_attributes=False) == ast.dump(
            right, include_attributes=False
        ):
            return True
        try:
            left_value = ast.literal_eval(left)
            right_value = ast.literal_eval(right)
        except (ValueError, TypeError):
            return False
        op = test.ops[0]
        if isinstance(op, ast.Eq):
            return left_value == right_value
        if isinstance(op, ast.NotEq):
            return left_value != right_value
        if isinstance(op, ast.Is):
            return left_value is right_value
        if isinstance(op, ast.IsNot):
            return left_value is not right_value
    return False


def _call_name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts = [func.attr]
        value = func.value
        while isinstance(value, ast.Attribute):
            parts.append(value.attr)
            value = value.value
        if isinstance(value, ast.Name):
            parts.append(value.id)
        return ".".join(reversed(parts))
    return ""


def _function_has_substantive_oracle(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    helpers: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    *,
    seen: frozenset[str] = frozenset(),
) -> bool:
    """Find a non-constant oracle directly or through a local helper.

    `pass`, ellipsis, `assert True`, `assert 1 == 1`, and `assert x == x`
    are rejected.  `pytest.raises`, unittest-style `assert*`, and
    subprocess `check_call`/`check_output` are explicit executable oracles.
    """
    for child in ast.walk(node):
        if isinstance(child, ast.Assert) and not _is_trivial_assert(child.test):
            return True
        if not isinstance(child, ast.Call):
            continue
        name = _call_name(child)
        leaf = name.rsplit(".", 1)[-1]
        if name.endswith("pytest.raises") or leaf == "raises":
            return True
        if leaf.startswith("assert") and leaf != "assert_called":
            return True
        if leaf in {"check_call", "check_output", "run_module"}:
            return True
        helper = helpers.get(leaf)
        if helper is not None and leaf not in seen:
            if _function_has_substantive_oracle(
                helper, helpers, seen=seen | {leaf}
            ):
                return True
    return False


def _function_exercises_code(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    helpers: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    *,
    seen: frozenset[str] = frozenset(),
) -> bool:
    """Require an executable call, directly or through a local helper."""
    ignored = {
        "bool", "dict", "float", "int", "isinstance", "len", "list", "max",
        "min", "print", "repr", "set", "sorted", "str", "tuple", "type",
    }
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        name = _call_name(child)
        leaf = name.rsplit(".", 1)[-1]
        helper = helpers.get(leaf)
        if helper is not None and leaf not in seen:
            if _function_exercises_code(helper, helpers, seen=seen | {leaf}):
                return True
            continue
        if leaf and leaf not in ignored:
            return True
    return False


def parse_test_evidence(test_path: Path) -> tuple[list[TestEvidence], list[str]]:
    """Parse one module into top-level test evidence and diagnostics."""
    if not test_path.is_file():
        return [], []
    try:
        source = test_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(test_path))
    except (SyntaxError, UnicodeDecodeError) as exc:
        return [], [f"{test_path.relative_to(REPO_ROOT)}: unparseable: {exc}"]

    helpers = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    evidence: list[TestEvidence] = []
    for qualname, node in _collect_pytest_functions(tree):
        substantive = (
            _function_has_substantive_oracle(node, helpers)
            and _function_exercises_code(node, helpers)
        )
        evidence.append(TestEvidence(
            path=test_path,
            name=node.name,
            qualname=qualname,
            node=node,
            docstring=ast.get_docstring(node) or "",
            substantive=substantive,
        ))
    return evidence, []


def _automatic_roles(evidence: TestEvidence) -> set[str]:
    tokens = _snake_tokens(f"{evidence.name} {evidence.docstring}")
    roles: set[str] = set()
    for role, vocabulary in ROLE_TOKENS.items():
        if tokens & vocabulary:
            roles.add(role)
    # Avoid the classic `invalid` → `valid` and `not_flagged` → negative
    # polarity mistakes.
    if "invalid" in tokens:
        roles.discard("positive")
    if {"not", "flagged"} <= tokens or {"not", "detected"} <= tokens:
        roles.discard("negative")
        roles.add("positive")
    return roles


def gate_has_exemption_surface(gate_path: Path) -> bool:
    """Detect executable allow-list/waiver APIs, ignoring prose/comments."""
    try:
        tree = ast.parse(gate_path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return True  # fail closed: require exemption proof on malformed gates
    identifiers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            identifiers.add(node.id.lower())
        elif isinstance(node, ast.Attribute):
            identifiers.add(node.attr.lower())
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            identifiers.add(node.name.lower())
    return any(_EXEMPTION_SURFACE_RE.search(name) for name in identifiers)


def _required_roles_for_gate(gate_path: Path) -> tuple[str, ...]:
    roles = list(BASE_REQUIRED_ROLES)
    if gate_has_exemption_surface(gate_path):
        roles.append(EXEMPTION_ROLE)
    return tuple(roles)


def load_exemptions() -> set[str]:
    """Gates explicitly exempted (e.g. thin wrappers).

    Returns the set of gate filenames (basenames). Schema:

        schema_version: 1
        exemptions:
          - gate: check_foo.py
            rationale: |
              ...

    Missing file or missing yaml = empty exemption set (Rule #13:
    fail-loud — if the file is malformed, exemptions don't silently
    grant amnesty).
    """
    if not EXEMPTIONS_PATH.is_file() or yaml is None:
        return set()
    try:
        data = yaml.safe_load(EXEMPTIONS_PATH.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return set()
    if not isinstance(data, dict):
        return set()
    entries = data.get("exemptions", [])
    if not isinstance(entries, list):
        return set()
    out: set[str] = set()
    for entry in entries:
        if isinstance(entry, dict):
            gate = entry.get("gate")
            if isinstance(gate, str):
                out.add(gate)
    return out


def load_role_overrides() -> tuple[dict[str, dict[str, str]], list[str]]:
    """Load explicit role mappings for legacy non-canonical test names.

    Overrides do not waive structural checks: every referenced node must exist,
    be unique, and contain an executable non-trivial oracle.
    """
    if not ROLE_OVERRIDES_PATH.is_file():
        return {}, []
    if yaml is None:
        return {}, ["PyYAML unavailable; role overrides cannot be validated"]
    try:
        data = yaml.safe_load(ROLE_OVERRIDES_PATH.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return {}, [f"{ROLE_OVERRIDES_PATH.relative_to(REPO_ROOT)}: {exc}"]
    errors: list[str] = []
    if not isinstance(data, dict):
        return {}, ["gate-test role overrides must be a mapping"]
    if data.get("schema_version") != 1:
        errors.append("gate-test role overrides require schema_version: 1")
    taxonomy = data.get("taxonomy")
    if not isinstance(taxonomy, dict) or taxonomy.get("role") != list(ALL_ROLES):
        errors.append(
            "gate-test role override taxonomy.role must exactly equal "
            f"{list(ALL_ROLES)}"
        )
    entries = data.get("entries")
    if not isinstance(entries, list):
        errors.append("gate-test role overrides entries must be a list")
        return {}, errors
    out: dict[str, dict[str, str]] = {}
    for index, entry in enumerate(entries):
        label = f"role override entry #{index + 1}"
        if not isinstance(entry, dict):
            errors.append(f"{label}: must be a mapping")
            continue
        gate = entry.get("gate")
        rationale = entry.get("rationale")
        roles = entry.get("roles")
        if not isinstance(gate, str) or not re.fullmatch(r"check_[a-z0-9_]+\.py", gate):
            errors.append(f"{label}: invalid gate basename")
            continue
        if gate in out:
            errors.append(f"{label}: duplicate gate {gate}")
            continue
        if not isinstance(rationale, str) or len(rationale.strip()) < 40:
            errors.append(f"{label}: rationale must contain at least 40 characters")
        if not isinstance(roles, dict) or not roles:
            errors.append(f"{label}: roles must be a non-empty mapping")
            continue
        normalized: dict[str, str] = {}
        for role, node_id in roles.items():
            if role not in ALL_ROLES:
                errors.append(f"{label}: unknown role {role!r}")
                continue
            if not isinstance(node_id, str) or "::test_" not in node_id:
                errors.append(f"{label}: {role} must name path::test_node")
                continue
            normalized[role] = node_id
        out[gate] = normalized
    return out, errors


def load_mock_debt_backfill_entries() -> set[str]:
    """Return still-open historical Rule #59 debt for diagnostics.

    Open debt no longer grants amnesty: ``--check`` blocks both tracked and
    untracked missing suites. Keeping the distinction makes stale registry
    state visible without weakening the gate.
    """
    if not MOCK_DEBT_PATH.is_file():
        return set()
    try:
        data = load_mock_debt(MOCK_DEBT_PATH, include_archive=True)
    except (OSError, ValueError):
        return set()
    out: set[str] = set()
    for entry in data.get("entries", []):
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") != "gate_test_backfill_debt":
            continue
        if entry.get("status") != "open":
            continue
        ref = entry.get("references")
        if isinstance(ref, list):
            for r in ref:
                if isinstance(r, str) and r.startswith("tools/check_"):
                    out.add(Path(r).name)
        elif isinstance(ref, str) and ref.startswith("tools/check_"):
            out.add(Path(ref).name)
    return out


def _assign_distinct_roles(
    evidence: list[TestEvidence],
    required_roles: tuple[str, ...],
    explicit: dict[str, str],
) -> tuple[dict[str, str], list[str]]:
    """Assign one unique substantive test node to every required role."""
    by_id = {item.node_id: item for item in evidence}
    assigned: dict[str, str] = {}
    used: set[str] = set()
    errors: list[str] = []

    for role, node_id in explicit.items():
        if role not in required_roles:
            errors.append(
                f"override declares inapplicable role {role!r}; "
                "remove it or add an executable exemption surface"
            )
            continue
        item = by_id.get(node_id)
        if item is None:
            errors.append(f"override {role} references missing node {node_id}")
            continue
        if not item.substantive:
            errors.append(f"override {role} references superficial node {node_id}")
            continue
        if node_id in used:
            errors.append(f"override reuses node {node_id} for multiple roles")
            continue
        assigned[role] = node_id
        used.add(node_id)

    remaining = [role for role in required_roles if role not in assigned]
    candidates: dict[str, list[str]] = {}
    for role in remaining:
        candidates[role] = sorted(
            item.node_id
            for item in evidence
            if item.substantive
            and item.node_id not in used
            and role in _automatic_roles(item)
        )

    ordered = sorted(remaining, key=lambda role: (len(candidates[role]), role))

    def search(index: int) -> bool:
        if index == len(ordered):
            return True
        role = ordered[index]
        for node_id in candidates[role]:
            if node_id in used:
                continue
            used.add(node_id)
            assigned[role] = node_id
            if search(index + 1):
                return True
            assigned.pop(role, None)
            used.remove(node_id)
        return False

    if not search(0):
        for role in remaining:
            if role not in assigned:
                if not candidates[role]:
                    errors.append(
                        f"missing substantive {role} evidence "
                        "(use a canonical test name or an explicit role override)"
                    )
                else:
                    errors.append(
                        f"{role} evidence is not distinct from the other roles"
                    )
    return assigned, errors


def audit_gate_test_quality(
    gate_path: Path,
    explicit_roles: dict[str, str],
) -> tuple[dict[str, str], list[str], int]:
    """Return role assignment, quality errors, and substantive test count."""
    evidence: list[TestEvidence] = []
    errors: list[str] = []
    for test_path in candidate_test_files(gate_path):
        parsed, parse_errors = parse_test_evidence(test_path)
        evidence.extend(parsed)
        errors.extend(parse_errors)
    substantive_count = sum(item.substantive for item in evidence)
    superficial = [item.node_id for item in evidence if not item.substantive]
    if substantive_count < MIN_TEST_FUNCTIONS:
        errors.append(
            f"only {substantive_count}/{MIN_TEST_FUNCTIONS} tests contain "
            "an executable non-trivial oracle"
        )
        if superficial:
            errors.append(
                "superficial tests: " + ", ".join(superficial[:5])
            )
    required_roles = _required_roles_for_gate(gate_path)
    roles, role_errors = _assign_distinct_roles(
        evidence, required_roles, explicit_roles
    )
    errors.extend(role_errors)
    return roles, errors, substantive_count


def audit() -> dict:
    """Run the full audit and return a structured result."""
    exemptions = load_exemptions()
    role_overrides, configuration_errors = load_role_overrides()
    backfill_tracked = load_mock_debt_backfill_entries()
    gates = list_check_gates()
    live_gate_names = {gate.name for gate in gates}
    for gate_name in sorted(set(role_overrides) - live_gate_names):
        configuration_errors.append(
            f"role override references missing gate {gate_name}"
        )
    rows = []
    for gate in gates:
        gate_name = gate.name
        if gate_name in exemptions:
            rows.append({
                "gate": gate_name,
                "status": "exempt",
                "test_count": 0,
            })
            continue
        test_path = matching_test_file(gate)
        n = count_tests_for_gate(gate)  # tools/tests/ + py_glue/tests/
        roles, quality_errors, substantive_count = audit_gate_test_quality(
            gate, role_overrides.get(gate_name, {})
        )
        if n >= MIN_TEST_FUNCTIONS and not quality_errors:
            rows.append({
                "gate": gate_name,
                "status": "ok",
                "test_count": n,
                "substantive_test_count": substantive_count,
                "required_roles": list(_required_roles_for_gate(gate)),
                "role_evidence": roles,
            })
        elif n < MIN_TEST_FUNCTIONS and gate_name in backfill_tracked:
            rows.append({
                "gate": gate_name,
                "status": "tracked_legacy",
                "test_count": n,
                "required": MIN_TEST_FUNCTIONS,
                "mock_debt": "gate_test_backfill_debt",
            })
        elif n >= MIN_TEST_FUNCTIONS:
            rows.append({
                "gate": gate_name,
                "status": "quality_gap",
                "test_count": n,
                "substantive_test_count": substantive_count,
                "required": MIN_TEST_FUNCTIONS,
                "required_roles": list(_required_roles_for_gate(gate)),
                "role_evidence": roles,
                "quality_issues": quality_errors,
            })
        else:
            rows.append({
                "gate": gate_name,
                "status": "orphan",
                "test_count": n,
                "required": MIN_TEST_FUNCTIONS,
                "missing_test_file": str(test_path.relative_to(REPO_ROOT)),
            })
    counts = {
        "total_gates": len(gates),
        "ok": sum(1 for r in rows if r["status"] == "ok"),
        "tracked_legacy": sum(1 for r in rows if r["status"] == "tracked_legacy"),
        "exempt": sum(1 for r in rows if r["status"] == "exempt"),
        "orphan": sum(1 for r in rows if r["status"] == "orphan"),
        "quality_gap": sum(1 for r in rows if r["status"] == "quality_gap"),
        "configuration_errors": len(configuration_errors),
    }
    return {
        "counts": counts,
        "configuration_errors": configuration_errors,
        "rows": rows,
    }


def render_summary(result: dict, mode: str) -> str:
    """Human-readable summary (markdown-flavored stderr text)."""
    c = result["counts"]
    lines = [
        "Rule #59 — Gate Test Coverage Audit",
        "=" * 40,
        f"Total CI gates           : {c['total_gates']}",
        f"With ≥ {MIN_TEST_FUNCTIONS} unit tests       : {c['ok']}",
        f"Tracked legacy orphans   : {c['tracked_legacy']} (MOCK_DEBT::gate_test_backfill_debt)",
        f"Exempt (thin wrappers)   : {c['exempt']}",
        f"Untracked orphans (NEW)  : {c['orphan']}",
        f"Semantic quality gaps    : {c['quality_gap']}",
        f"Contract config errors   : {c['configuration_errors']}",
        "",
    ]
    orphans = [r for r in result["rows"] if r["status"] == "orphan"]
    if orphans:
        lines.append("New orphans (need a complete semantic test suite):")
        for r in orphans:
            lines.append(f"  - {r['gate']} (found {r['test_count']}/{r['required']} tests)")
        lines.append("")
    quality_gaps = [r for r in result["rows"] if r["status"] == "quality_gap"]
    if quality_gaps:
        lines.append("Semantic quality gaps:")
        for row in quality_gaps:
            lines.append(
                f"  - {row['gate']} "
                f"({row['substantive_test_count']}/{row['test_count']} substantive)"
            )
            for issue in row["quality_issues"]:
                lines.append(f"      * {issue}")
        lines.append("")
    if result["configuration_errors"]:
        lines.append("Contract configuration errors:")
        lines.extend(f"  - {item}" for item in result["configuration_errors"])
        lines.append("")
    tracked = [
        row for row in result["rows"] if row["status"] == "tracked_legacy"
    ]
    if tracked:
        lines.append("Tracked legacy gaps (blocking; debt grants no waiver):")
        for row in tracked:
            lines.append(
                f"  - {row['gate']} "
                f"(found {row['test_count']}/{row['required']} tests)"
            )
        lines.append("")
    if mode == "check" and (
        orphans or tracked or quality_gaps or result["configuration_errors"]
    ):
        lines.append(
            "BLOCKING: every gate needs ≥5 substantive tests and distinct "
            "negative/positive/edge/smoke evidence; exemption evidence is "
            "also required when the gate implements an exemption surface."
        )
    return "\n".join(lines)


def run_all_gate_test_files() -> int:
    """Execute every concrete Rule #59 test module in both allowed roots."""
    groups: list[list[Path]] = []
    for root in (TESTS_DIR, PY_GLUE_TESTS_DIR):
        paths = sorted(
            {
                candidate
                for gate in list_check_gates()
                for candidate in candidate_test_files(gate)
                if candidate.parent == root and candidate.is_file()
            }
        )
        if paths:
            groups.append(paths)
    for paths in groups:
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            *(str(path) for path in paths),
            "-q",
            "--tb=short",
        ]
        completed = subprocess.run(cmd, cwd=REPO_ROOT, check=False)
        if completed.returncode != 0:
            return completed.returncode
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="blocking semantic-contract audit")
    parser.add_argument("--report", action="store_true",
                        help="advisory: always exit 0")
    parser.add_argument("--json", action="store_true",
                        help="emit JSON to stdout (machine-readable)")
    parser.add_argument("--orphans", action="store_true",
                        help="emit orphan gate paths one per line")
    parser.add_argument(
        "--run-tests",
        action="store_true",
        help="after contract validation, execute every gate evidence module",
    )
    args = parser.parse_args(argv)

    if not any((
        args.check, args.report, args.json, args.orphans, args.run_tests,
    )):
        # Default behaviour: advisory + human summary on stderr
        args.report = True

    result = audit()

    if args.json:
        print(json.dumps(result, indent=2))
    if args.orphans:
        for r in result["rows"]:
            if r["status"] == "orphan":
                print(r["gate"])
    if not args.json and not args.orphans:
        mode = "check" if args.check or args.run_tests else "report"
        print(render_summary(result, mode),
              file=sys.stderr)

    blocking_findings = (
        result["counts"]["orphan"]
        + result["counts"]["tracked_legacy"]
        + result["counts"]["quality_gap"]
        + result["counts"]["configuration_errors"]
    )
    if (args.check or args.run_tests) and blocking_findings > 0:
        return 1
    if args.run_tests:
        return run_all_gate_test_files()
    return 0


if __name__ == "__main__":
    sys.exit(main())
