#!/usr/bin/env python3
"""tools/check_comment_constraint_semantic_match.py — Rule #93 CI gate.

For every Pydantic ``Field(...)`` in DAL ≥ B Python server modules,
verify that the math symbols cited in the surrounding documentation
(preceding comment block + ``description=`` keyword) match the
strictness of the constraint operators (``ge``, ``gt``, ``le``, ``lt``)
on the field.

The founding instance (D5, J-D5.PN-GAIN.1, 2026-06-05):

    # Floor 2.0: PN convergence requires N′ > 2 ...
    pn_gain: float = Field(default=4.0, ge=2.0, le=10.0)
                                        ^^^^^^^
                                        comment says STRICT > 2,
                                        operator is INCLUSIVE ge=2.0

The pre-fix bound accepted ``N = 2.0`` exactly — a value the math
forbids (Zarchan Ch.6: the homing-loop characteristic polynomial
gains a positive real root at N = 2 exactly, so PN does NOT
converge). The operator could set N = 2.0 via curl/notebook
bypassing the wizard slider, the schema accepted, and the run
silently produced an oscillatory homing loop with huge miss
distance. D5 tightened 4 Python places + 2 frontend places.

This gate (Rule #93, founded J-R7.RULE93.SWEEP 2026-06-05) is the
sibling sweeper: it catches the SAME class of mismatch on every
other ``Field(...)`` in DAL ≥ B before it reaches production.

The check matrix:

    Comment math   | Operator strictness  | Verdict
    ---------------+----------------------+---------
    >  X (strict)  | gt=X (strict)        | OK
    >  X (strict)  | ge=X (inclusive)     | MISMATCH ← D5 founding
    >= X (inclus.) | ge=X (inclusive)     | OK
    >= X (inclus.) | gt=X (strict)        | MISMATCH (opposite drift)
    <  X (strict)  | lt=X (strict)        | OK
    <  X (strict)  | le=X (inclusive)     | MISMATCH
    <= X (inclus.) | le=X (inclusive)     | OK
    <= X (inclus.) | lt=X (strict)        | MISMATCH

The math symbols recognized:

    >  <       — ASCII strict
    >= <=      — ASCII inclusive
    ≥ ≤        — Unicode inclusive (U+2265, U+2264)

The comment window extends ~12 lines back from the field assignment
(covers the multi-line ``# Floor 2.0: ...`` block + the immediately
preceding ``# ...`` lines a Pydantic Field typically carries). The
gate also scans the field's ``description=`` keyword argument for
the same math symbols (D5 founding instance puts the math
explanation IN the description, not above the field).

Allow-list mechanism: ``docs/system/COMMENT_CONSTRAINT_SEMANTIC_ALLOW_LIST.yaml``
records legitimate exceptions (e.g., the comment cites a paper's
inequality but the project intentionally relaxes the bound for
operator practicality, or the math symbol is part of a different
context like a range bracket ``[X, Y]``).

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on any unallowed mismatch (the default in CI
             once the wider sweep has classified the legacy hits).
  --json     Machine-readable manifest of every finding.

@req SR-RULE93-001 Rule #93 — Comment-Constraint Semantic Match.
@req SR-RULE59-001 Test-the-tester compliance — see
                   tools/tests/test_check_comment_constraint_semantic_match.py
@req Rule #14      Cross-language / cross-schema parity sibling.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
ALLOW_LIST_PATH = REPO_ROOT / "docs" / "system" / "COMMENT_CONSTRAINT_SEMANTIC_ALLOW_LIST.yaml"

# DAL ≥ B server modules — the scope where Pydantic-driven schemas
# bound physical quantities that feed the run pipeline. Test fixtures
# + generated code are intentionally OUT of scope (intentional
# adversarial values + codegen-driven shapes).
DEFAULT_SCOPE: Tuple[Path, ...] = (
    REPO_ROOT / "py_glue" / "m13_py" / "server",
)

# Files inside scope that the gate skips entirely (catalog-only, codegen
# output, generated mirrors, etc).
SCOPE_EXCLUDED_PATTERNS: Tuple[str, ...] = (
    "_generated.py",        # codegen output
    "generated.py",         # codegen output (alt naming)
)

# Comment / description scanning regex.
# Order matters: the multi-char operators (``>=``, ``<=``, ``≥``, ``≤``)
# must be matched BEFORE the single-char ones (``>``, ``<``) so the
# alternation doesn't shadow them.
#
# Group 1: operator literal (``>=``, ``<=``, ``≥``, ``≤``, ``>``, ``<``)
# Group 2: numeric value (signed int or float)
#
# The leading negative lookbehind ``(?<![\w])`` keeps us from matching
# inside identifiers (``size_t < 100`` is fine, ``count<100>`` template
# arg is NOT matched — there's no leading ``<`` after a word boundary).
MATH_INEQUALITY_RE = re.compile(
    r"(?:(?<=[\s\(\[\{\,\:\=`])|^)"           # leading boundary
    r"(?:N(?:[′']?)\s*)?"                      # optional "N" / "N'" / "N′" subject
    r"(>=|<=|\u2265|\u2264|>|<)"               # operator (greedy alts first)
    r"\s*(-?\d+(?:\.\d+)?)",                   # numeric value
    re.UNICODE,
)

# DECLARATIVE KEYWORDS — must appear near a math symbol for the
# mismatch to count as a bound-declaration violation (vs. a
# behaviour description). The D5 founding pattern explicitly said
# "convergence requires N > 2" — `requires` is the keyword that
# turns the math from "describing what >X means" into "declaring
# that X must be above 2". Without one of these keywords nearby,
# the math symbol is most likely DESCRIBING THE BEHAVIOUR ("> 0
# makes the integrator leaky") rather than DECLARING THE BOUND
# ("must be > 0"). To keep the gate signal-rich, we require at
# least one of these tokens within ~80 chars of the math symbol's
# match position.
#
# Ordering within the set is alphabetic for grep-ability; the set
# semantics don't care about order.
DECLARATIVE_KEYWORDS: Tuple[str, ...] = (
    "allowed", "ceiling", "convergence", "convergent", "converges",
    "degenerate", "diverge", "diverges", "divergent",
    "floor", "forbidden", "instability", "instable",
    "invalid", "must", "needs", "rejected", "requires",
    "stability", "stable", "strict", "tighter", "unstable",
    "valid", "violated", "violates",
)

# Inverse keywords — when they appear NEAR the math symbol, the
# context is strongly behavioural / conditional and we should
# suppress the mismatch even if a declarative keyword also
# happens to appear (e.g. "Required when X" — "Required" alone
# would trip; "when" downgrades it back to conditional).
BEHAVIOURAL_KEYWORDS: Tuple[str, ...] = (
    "active only when", "applies when", "behaves as", "behaviour when",
    "behavior when", "defaults to", "describes", "downgrades",
    "feeds", "implies", "indicates", "interprets",
    "makes", "means", "overrides", "passes", "responds when",
    "shortens", "signal", "states that", "treats",
    " when ", "⇒", " => ", " then ",
)

INCLUSIVE_OPERATORS = {">=", "<=", "\u2265", "\u2264"}
STRICT_OPERATORS = {">", "<"}
GT_OPERATORS = {">=", ">", "\u2265"}
LT_OPERATORS = {"<=", "<", "\u2264"}

# Pydantic constraint operators.
CONSTRAINT_GT = {"gt"}       # strict upper-bound (value > X)
CONSTRAINT_GE = {"ge"}       # inclusive upper-bound (value >= X)
CONSTRAINT_LT = {"lt"}       # strict lower-bound (value < X)
CONSTRAINT_LE = {"le"}       # inclusive lower-bound (value <= X)
ALL_CONSTRAINTS = CONSTRAINT_GT | CONSTRAINT_GE | CONSTRAINT_LT | CONSTRAINT_LE

# How many lines back from a Field() call to scan for comments.
# 12 covers the canonical D5 founding block (~5 lines) + safety
# margin for longer rationale headers (sometimes 8-10 line comments).
COMMENT_WINDOW_LINES = 12


@dataclass(frozen=True)
class ConstraintBound:
    """One ``ge=2.0`` / ``gt=2.0`` / ``le=10.0`` / ``lt=0.0`` keyword."""

    kind: str        # "ge" | "gt" | "le" | "lt"
    value: float     # the bound value

    @property
    def is_inclusive(self) -> bool:
        return self.kind in (CONSTRAINT_GE | CONSTRAINT_LE)

    @property
    def is_strict(self) -> bool:
        return self.kind in (CONSTRAINT_GT | CONSTRAINT_LT)

    @property
    def is_upper(self) -> bool:
        """Is this a lower-bound (value > X) — i.e., constrains value FROM BELOW.
        Yes for ``ge`` / ``gt``.
        """
        return self.kind in (CONSTRAINT_GE | CONSTRAINT_GT)

    @property
    def is_lower(self) -> bool:
        """Is this an upper-bound (value < X) — i.e., constrains value FROM ABOVE.
        Yes for ``le`` / ``lt``.
        """
        return self.kind in (CONSTRAINT_LE | CONSTRAINT_LT)


@dataclass(frozen=True)
class MathSymbol:
    """One ``> 2.0`` / ``≥ 2`` / ``<= 10`` token found in a comment or
    description string."""

    operator: str    # ">" | "<" | ">=" | "<=" | "≥" | "≤"
    value: float
    context: str     # the surrounding ~80 chars of comment/description

    @property
    def is_strict(self) -> bool:
        return self.operator in STRICT_OPERATORS

    @property
    def is_inclusive(self) -> bool:
        return self.operator in INCLUSIVE_OPERATORS

    @property
    def is_upper(self) -> bool:
        """The math says ``X > value`` (lower-bound) — equivalent to
        Pydantic ``gt=value`` / ``ge=value``.
        """
        return self.operator in GT_OPERATORS

    @property
    def is_lower(self) -> bool:
        """The math says ``X < value`` (upper-bound) — equivalent to
        Pydantic ``lt=value`` / ``le=value``.
        """
        return self.operator in LT_OPERATORS


@dataclass(frozen=True)
class FieldFinding:
    """One Pydantic Field that has a semantic mismatch between its
    documentation math and its constraint operators (or that the gate
    has cleared as OK)."""

    file: str                        # repo-relative
    line: int                        # field's first line
    field_name: str                  # the Python attribute name
    constraints: Tuple[ConstraintBound, ...]
    comment_math: Tuple[MathSymbol, ...]
    mismatches: Tuple[str, ...]      # human-readable mismatch messages


def _load_allow_list(path: Path = ALLOW_LIST_PATH) -> Dict[str, Any]:
    """Load the allow-list registry. Returns ``{}`` on missing (fresh
    checkout) — never crashes the gate on a missing optional file."""
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw) or {}
    if not isinstance(data, dict):
        raise ValueError(
            f"{path.name}: top-level must be a mapping, got "
            f"{type(data).__name__}"
        )
    return data


def _allow_list_key(file: str, field_name: str, line_hint: Optional[int]) -> str:
    """Canonical key for an allow-list entry: ``<file>::<field>[:line]``.
    The line hint is OPTIONAL — useful when the same field name appears
    in two different classes in the same module (e.g., ``pn_gain`` in
    both ``GuidanceConfig`` and ``TuningConfig``)."""
    if line_hint is None:
        return f"{file}::{field_name}"
    return f"{file}::{field_name}:{line_hint}"


def _is_in_allow_list(
    file: str,
    field_name: str,
    line: int,
    allow_list: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Return the matching allow-list entry, or ``None``. Matches by
    ``<file>::<field>`` (line-agnostic) OR ``<file>::<field>:<line>``
    (line-pinned). Line-pinned wins when both exist."""
    entries = allow_list.get("entries") or []
    pinned_key = _allow_list_key(file, field_name, line)
    loose_key = _allow_list_key(file, field_name, None)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        ek_file = entry.get("file", "")
        ek_field = entry.get("field", "")
        ek_line = entry.get("line_hint")
        if ek_file != file or ek_field != field_name:
            continue
        # Line-pinned: must match exactly.
        if ek_line is not None:
            if int(ek_line) == line:
                return entry
            continue
        # Line-loose: any line in this file/field is allowed.
        return entry
    return None


def _python_files_in_scope(scope: Iterable[Path]) -> List[Path]:
    """Resolve the scope directories into a flat list of .py files,
    skipping excluded patterns (codegen output, generated mirrors)."""
    out: List[Path] = []
    for root in scope:
        if root.is_file():
            if root.suffix == ".py":
                out.append(root)
            continue
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.py")):
            name = p.name
            if any(name.endswith(suffix) for suffix in SCOPE_EXCLUDED_PATTERNS):
                continue
            out.append(p)
    return out


def _extract_constraints_from_field_call(
    call: ast.Call,
) -> List[ConstraintBound]:
    """Pull every ``ge=`` / ``gt=`` / ``le=`` / ``lt=`` keyword arg out
    of a ``Field(...)`` call, with numeric values. Skips keywords with
    non-numeric values (e.g. computed expressions — we can't reason
    about them statically)."""
    bounds: List[ConstraintBound] = []
    for kw in call.keywords:
        if kw.arg is None or kw.arg not in ALL_CONSTRAINTS:
            continue
        v = kw.value
        # Numeric literal:
        if isinstance(v, ast.Constant) and isinstance(v.value, (int, float)) \
                and not isinstance(v.value, bool):
            bounds.append(ConstraintBound(kind=kw.arg, value=float(v.value)))
            continue
        # Negative numeric literal: parsed as UnaryOp(USub, Constant).
        if isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.USub) \
                and isinstance(v.operand, ast.Constant) \
                and isinstance(v.operand.value, (int, float)) \
                and not isinstance(v.operand.value, bool):
            bounds.append(
                ConstraintBound(kind=kw.arg, value=-float(v.operand.value))
            )
    return bounds


def _extract_description(call: ast.Call) -> str:
    """Concatenate the ``description=`` argument into a single string.

    Pydantic Field descriptions are commonly written as either:
      description="..."                               (simple str)
      description=(\n    "..."\n    "..."\n)         (parenthesized concat)
      description=\\\n    "..."                       (line-continued)

    All three reduce to a ``Constant`` (or ``JoinedStr`` for f-strings)
    after Python parses the file — we handle the common forms and
    return empty for anything we can't statically resolve.
    """
    for kw in call.keywords:
        if kw.arg != "description":
            continue
        v = kw.value
        if isinstance(v, ast.Constant) and isinstance(v.value, str):
            return v.value
        # Implicit string concatenation inside parens parses to a single
        # ast.Constant in py3.8+ — the above branch covers it. But a
        # JoinedStr (f-string) won't; for an f-string we approximate by
        # concatenating constant pieces only.
        if isinstance(v, ast.JoinedStr):
            parts: List[str] = []
            for piece in v.values:
                if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
                    parts.append(piece.value)
            return "".join(parts)
    return ""


def _is_field_call(call: ast.Call) -> bool:
    """Is this AST Call a ``Field(...)`` invocation? Matches both bare
    ``Field(...)`` and qualified ``pydantic.Field(...)`` / ``fields.Field(...)``."""
    f = call.func
    if isinstance(f, ast.Name) and f.id == "Field":
        return True
    if isinstance(f, ast.Attribute) and f.attr == "Field":
        return True
    return False


def _collect_preceding_comments(
    source_lines: Sequence[str], field_start_line: int,
) -> str:
    """Return the contiguous block of ``# ...`` comment lines immediately
    above ``field_start_line`` (1-indexed). Blank lines + non-comment
    lines terminate the block."""
    if field_start_line <= 1:
        return ""
    start = max(1, field_start_line - COMMENT_WINDOW_LINES)
    collected: List[str] = []
    for idx in range(field_start_line - 1, start - 1, -1):
        # idx is 1-indexed line number; source_lines is 0-indexed.
        if idx <= 0 or idx > len(source_lines):
            break
        line = source_lines[idx - 1]
        stripped = line.strip()
        if not stripped:
            # Blank line — stop the block.
            break
        if not stripped.startswith("#"):
            # Code line — stop.
            break
        # Strip the leading ``#`` and one optional space.
        text = stripped[1:]
        if text.startswith(" "):
            text = text[1:]
        collected.append(text)
    # Comments were collected bottom-up; reverse to original order.
    return "\n".join(reversed(collected))


# How many chars to the LEFT of a math symbol to scan for a
# declarative keyword. The D5 founding pattern ("convergence
# requires N′ > 2") has "requires" 4 chars before "N′ > 2" — so
# 30 chars is generous. Larger windows pick up unrelated
# declarative words elsewhere in the comment block.
DECLARATIVE_LEFT_WINDOW_CHARS = 30


def _is_declarative_context(
    full_text: str, match_start: int, match_end: int,
) -> bool:
    """Heuristic: is this math symbol DECLARING a bound (D5 founding
    pattern) or DESCRIBING a behaviour (false-positive pattern)?

    Decision matrix:

      1. Scan the ~30 chars IMMEDIATELY LEFT of the math symbol for
         a declarative keyword (``requires``, ``must``, ``needs``,
         ``convergence``, ``floor``, ...). The D5 pre-fix comment
         "convergence requires N′ > 2" puts "requires" 4 chars
         before the math — well within the window. False positives
         like "(pole at origin). > 0 makes the integrator leaky"
         have no declarative trigger in this window.

      2. If a declarative trigger is found, also check the ~30
         chars IMMEDIATELY RIGHT for a behavioural override (``when``,
         ``⇒``, ``makes``, ``defaults to``). "Required > 0 when X is
         periodic" puts "when" 3 chars after the math — still a
         conditional, not a bound declaration.

    Returns True iff (declarative trigger present LEFT) AND (no
    behavioural override RIGHT).
    """
    if not full_text:
        return False
    left_start = max(0, match_start - DECLARATIVE_LEFT_WINDOW_CHARS)
    left = full_text[left_start:match_start].lower()
    right_end = min(len(full_text), match_end + DECLARATIVE_LEFT_WINDOW_CHARS)
    right = full_text[match_end:right_end].lower()
    has_declarative = any(kw in left for kw in DECLARATIVE_KEYWORDS)
    if not has_declarative:
        return False
    # Behavioural override scans the SAME left window + the right
    # window — a "when" anywhere immediately around the math symbol
    # downgrades the match to conditional.
    around = left + " " + right
    has_behavioural = any(kw in around for kw in BEHAVIOURAL_KEYWORDS)
    return not has_behavioural


def _find_math_symbols(text: str) -> List[MathSymbol]:
    """Scan a comment block (or description) for math inequality tokens.

    De-duplicates identical (operator, value) pairs — the comment may
    cite the same bound twice, but the gate only flags one mismatch
    per pair.

    Only symbols whose surrounding context is *declarative* (a bound
    declaration, NOT a behaviour description) are returned. The
    declarative gate is what keeps the noise rate down — without it
    the D5 sweep produces ~15 false positives per pass on the
    current server/ scope (e.g. ``# 0 ⇒ pure integrator. > 0 makes
    the integrator leaky.`` is a behaviour annotation, not a
    bound declaration).
    """
    if not text:
        return []
    seen: Dict[Tuple[str, float], MathSymbol] = {}
    for match in MATH_INEQUALITY_RE.finditer(text):
        op = match.group(1)
        try:
            val = float(match.group(2))
        except ValueError:
            continue
        if not _is_declarative_context(text, match.start(), match.end()):
            continue
        # Context for the human-readable finding: ~40 chars on each
        # side of the match, single-line.
        start = max(0, match.start() - 40)
        end = min(len(text), match.end() + 40)
        ctx = text[start:end].replace("\n", " ").strip()
        key = (op, val)
        if key not in seen:
            seen[key] = MathSymbol(operator=op, value=val, context=ctx)
    return list(seen.values())


def _compare_math_to_constraints(
    math_symbols: Sequence[MathSymbol],
    constraints: Sequence[ConstraintBound],
) -> List[str]:
    """For each (math, constraint) pair that share a numeric value AND
    a direction (both lower-bound or both upper-bound), check the
    strictness agreement. Return the list of human-readable mismatch
    descriptions (empty when everything aligns).
    """
    mismatches: List[str] = []
    for sym in math_symbols:
        for bound in constraints:
            # Numeric values must match exactly. (We accept small
            # rounding via abs(diff) < 1e-9 to handle 2.0 vs 2.)
            if abs(sym.value - bound.value) > 1e-9:
                continue
            # Direction must match: comment math `> X` is a lower-bound,
            # ge/gt constrain a lower-bound (value >= X) — they pair.
            # Comment `< X` pairs with le/lt.
            if sym.is_upper != bound.is_upper:
                continue
            # Strictness check.
            if sym.is_strict and bound.is_inclusive:
                mismatches.append(
                    f"comment cites strict `{sym.operator} {sym.value:g}` but "
                    f"constraint is INCLUSIVE `{bound.kind}={bound.value:g}`. "
                    f"The bound admits the boundary value the math forbids. "
                    f"Tighten `{bound.kind}` → `"
                    f"{'gt' if bound.is_upper else 'lt'}` "
                    f"or revise the comment if the math is actually "
                    f"inclusive. Context: «{sym.context}»."
                )
            elif sym.is_inclusive and bound.is_strict:
                mismatches.append(
                    f"comment cites inclusive `{sym.operator} {sym.value:g}` but "
                    f"constraint is STRICT `{bound.kind}={bound.value:g}`. "
                    f"The math admits the boundary the bound rejects. "
                    f"Relax `{bound.kind}` → `"
                    f"{'ge' if bound.is_upper else 'le'}` "
                    f"or revise the comment if the math is actually "
                    f"strict. Context: «{sym.context}»."
                )
    return mismatches


def _field_name_from_assign(node: ast.AST) -> Optional[str]:
    """Recover the field name from the Pydantic-style assignment that
    contains a ``Field(...)`` call. We support both ``AnnAssign``
    (``foo: int = Field(...)``) and ``Assign`` (``foo = Field(...)``)."""
    if isinstance(node, ast.AnnAssign):
        if isinstance(node.target, ast.Name):
            return node.target.id
        return None
    if isinstance(node, ast.Assign):
        # Pydantic conventionally uses a single target.
        if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            return node.targets[0].id
        return None
    return None


def _walk_pydantic_fields(
    tree: ast.AST,
) -> List[Tuple[str, int, ast.Call]]:
    """Yield ``(field_name, lineno, Field_call_node)`` for every Pydantic
    Field assignment in the module. Includes fields inside nested
    classes."""
    out: List[Tuple[str, int, ast.Call]] = []
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            if not isinstance(child, (ast.AnnAssign, ast.Assign)):
                continue
            name = _field_name_from_assign(child)
            if name is None:
                continue
            call = child.value
            if not isinstance(call, ast.Call):
                continue
            if not _is_field_call(call):
                continue
            out.append((name, child.lineno, call))
    return out


def scan_file(
    path: Path,
    *,
    repo_root: Path = REPO_ROOT,
    allow_list: Optional[Dict[str, Any]] = None,
) -> List[FieldFinding]:
    """Scan a single Python file for Field() definitions and return one
    finding per field (only mismatches are flagged; OK fields are
    omitted from the returned list).
    """
    if allow_list is None:
        allow_list = {}
    # Compute the relative path up front so both the happy + error
    # branches name the file the same way.
    try:
        rel = str(path.relative_to(repo_root))
    except ValueError:
        # Path lives outside the repo (e.g. a tmp test fixture).
        # Fall back to the absolute path so the finding is still
        # unambiguous in --report / --json output.
        rel = str(path)
    text = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        # A parse error here is a real problem — surface it as a
        # finding rather than silently skipping (Rule #13).
        return [
            FieldFinding(
                file=rel,
                line=getattr(exc, "lineno", 1) or 1,
                field_name="<parse-error>",
                constraints=(),
                comment_math=(),
                mismatches=(
                    f"SyntaxError parsing file: {exc}",
                ),
            )
        ]
    source_lines = text.splitlines()
    out: List[FieldFinding] = []
    for name, line, call in _walk_pydantic_fields(tree):
        constraints = _extract_constraints_from_field_call(call)
        if not constraints:
            continue
        description = _extract_description(call)
        comments = _collect_preceding_comments(source_lines, line)
        # Comment + description form the documentation surface we
        # cross-check the constraint against.
        combined_doc = "\n".join(filter(None, (comments, description)))
        symbols = _find_math_symbols(combined_doc)
        if not symbols:
            continue
        mismatches = _compare_math_to_constraints(symbols, constraints)
        if not mismatches:
            continue
        # Allow-list check.
        entry = _is_in_allow_list(rel, name, line, allow_list)
        if entry is not None:
            # Still record the finding but mark it as allow-listed.
            allowed_msg = entry.get("rationale") or "(allow-listed, no rationale)"
            mismatches = (
                f"ALLOW-LISTED: {allowed_msg}",
            ) + tuple(mismatches)
        out.append(
            FieldFinding(
                file=rel,
                line=line,
                field_name=name,
                constraints=tuple(constraints),
                comment_math=tuple(symbols),
                mismatches=tuple(mismatches),
            )
        )
    return out


def scan(
    *,
    scope: Iterable[Path] = DEFAULT_SCOPE,
    allow_list_path: Path = ALLOW_LIST_PATH,
    repo_root: Path = REPO_ROOT,
) -> List[FieldFinding]:
    """Run the gate across the whole scope. Returns every field with
    at least one mismatch (allow-listed mismatches are included with
    a leading ``ALLOW-LISTED:`` marker so reviewers can audit them)."""
    allow = _load_allow_list(allow_list_path)
    out: List[FieldFinding] = []
    for f in _python_files_in_scope(scope):
        out.extend(scan_file(f, repo_root=repo_root, allow_list=allow))
    return out


def _finding_is_blocking(finding: FieldFinding) -> bool:
    """Is this finding a blocker (real mismatch) or just an allow-listed
    record?

    When the allow-list matches, ``scan_file`` prepends an
    ``ALLOW-LISTED: <rationale>`` message at index 0 of ``mismatches``
    and keeps the original violation messages after it (so reviewers
    can audit the suppressed content). So: if ``mismatches[0]`` starts
    with ``ALLOW-LISTED:``, the finding is recorded but NOT blocking.
    """
    if not finding.mismatches:
        return False
    if finding.mismatches[0].startswith("ALLOW-LISTED:"):
        return False
    return True


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #93 — Comment-Constraint Semantic Match CI gate."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true",
                      help="advisory mode (always exit 0)")
    mode.add_argument("--check", action="store_true",
                      help="blocking mode (exit 1 on any blocking finding)")
    mode.add_argument("--json", action="store_true",
                      help="machine-readable JSON output")
    parser.add_argument(
        "--scope", type=Path, action="append", default=None,
        help="override scope (may be repeated). Default: server/.",
    )
    parser.add_argument(
        "--allow-list", type=Path, default=ALLOW_LIST_PATH,
        help=f"allow-list path (default: {ALLOW_LIST_PATH})",
    )
    args = parser.parse_args(argv)

    scope = tuple(args.scope) if args.scope else DEFAULT_SCOPE
    try:
        findings = scan(
            scope=scope, allow_list_path=args.allow_list, repo_root=REPO_ROOT
        )
    except (ValueError, yaml.YAMLError) as exc:
        print(f"ERROR: gate setup failed: {exc}", file=sys.stderr)
        return 2

    blockers = [f for f in findings if _finding_is_blocking(f)]
    allowed = [f for f in findings if not _finding_is_blocking(f)]

    if args.json:
        scope_display: List[str] = []
        for p in scope:
            try:
                scope_display.append(str(p.relative_to(REPO_ROOT)))
            except ValueError:
                scope_display.append(str(p))
        json.dump(
            {
                "scope": scope_display,
                "total_findings": len(findings),
                "blocking": len(blockers),
                "allow_listed": len(allowed),
                "findings": [
                    {
                        "file": f.file,
                        "line": f.line,
                        "field": f.field_name,
                        "constraints": [
                            {"kind": b.kind, "value": b.value}
                            for b in f.constraints
                        ],
                        "comment_math": [
                            {"operator": s.operator, "value": s.value,
                             "context": s.context}
                            for s in f.comment_math
                        ],
                        "mismatches": list(f.mismatches),
                        "blocking": _finding_is_blocking(f),
                    }
                    for f in findings
                ],
            },
            sys.stdout, indent=2, sort_keys=True,
        )
        sys.stdout.write("\n")
        return 0

    # Human-readable.
    print(
        f"Rule #93 comment-constraint semantic match: "
        f"{len(findings)} finding(s) — "
        f"{len(blockers)} blocking, {len(allowed)} allow-listed"
    )
    for f in findings:
        marker = "FAIL" if _finding_is_blocking(f) else "OK  "
        constraints_str = ", ".join(
            f"{b.kind}={b.value:g}" for b in f.constraints
        )
        math_str = ", ".join(
            f"{s.operator}{s.value:g}" for s in f.comment_math
        )
        print(
            f"  [{marker}] {f.file}:{f.line} {f.field_name} "
            f"  constraints=[{constraints_str}]  comment_math=[{math_str}]"
        )
        for m in f.mismatches:
            print(f"     - {m}")

    if blockers and args.check:
        print(
            f"\n✗ {len(blockers)} blocking mismatch(es) — see above. "
            f"Either tighten/relax the constraint operator, revise the "
            f"comment, or add an entry to "
            f"{ALLOW_LIST_PATH.relative_to(REPO_ROOT)}.",
            file=sys.stderr,
        )
        return 1
    if not blockers:
        print(
            "\n✓ All Pydantic Field constraint operators agree with "
            "their cited math symbols."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
