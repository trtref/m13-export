#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #35 — Domain-Named Identifiers gate.

Flags code identifiers that embed an author surname or book/chapter token
instead of the engineering concept. References belong in *citations*
(comments, SR `text`, `meta.yaml::source`, `BASELINE_REGISTRY::source`) — never
in the *identity* (file names, registry ids, scenario ids, symbols).

Identifier surfaces scanned:
  1. Source/test/baseline file basenames under core_cpp/, embedded/,
     py_glue/m13_py/, web/src/.
  2. `- id:` entries in BASELINE_REGISTRY.yaml + APPROXIMATION_REGISTRY.yaml.
  3. `scenario:` fields in baseline `*.meta.yaml`.

Canonical standards / agencies / models whose proper name IS the domain term
are allow-listed (US Standard Atmosphere 1976, WMM, WGS84, NACA, NOAA, NIMA,
ISO, MIL-STD, DO-178C, IEEE, RFC, AGARD, ICAO, RTCA). These are NOT author
surnames.

Exceptions (out of scope): docs/references/ (the citations themselves),
6DOF_v4_pure/ (frozen), build dirs, and any entry registered in
docs/system/MOCK_DEBT.yaml::reference_naming_debt with a remove_by_session.

Tokenisation splits on [ _ - . / ] and matches whole tokens, so a substring
like "sola" inside "isolate" or "console" never false-positives.

Usage:  python3 tools/check_reference_naming.py [--check]
Exit 0 = clean, 1 = violations.

@req Rule #35
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt

REPO = Path(__file__).resolve().parents[1]

# Author surnames that have appeared (or could appear) as code identifiers.
# These belong in `source.citation` / `// Reference:` only.
AUTHOR_TOKENS = {
    "zarchan", "bryson", "ho", "jackson", "markley", "sola", "crassidis",
    "arasaratnam", "haykin", "shoemake", "stengel", "stevens", "klein",
    "ryoo", "shtessel", "sieberling", "yanushevsky", "garnell", "wertz",
    "bodson", "becker",
}

# Chapter / listing / book tokens (a code identifier must not be named after a
# chapter number). `ch` followed by digits, or a bare `listing`.
CHAPTER_RE = re.compile(r"^(ch\d+|chapter\d+|listing\d*)$")

# Canonical standards / agencies / models — allowed (NOT author names).
STANDARD_TOKENS = {
    "us", "standard", "atmosphere", "1976", "wmm", "wgs84", "wgs", "naca",
    "noaa", "nima", "iso", "mil", "std", "do", "178c", "254", "160", "ieee",
    "754", "rfc", "agard", "icao", "rtca", "nasa", "jpl", "apl",  # APL = lab, kept
}

CODE_DIRS = [
    "core_cpp/src", "core_cpp/include", "core_cpp/tests",
    "embedded", "py_glue/m13_py", "py_glue/tests", "py_glue/bindings",
    "web/src",
]
EXCLUDE_DIR_PARTS = {
    "build", "build-wasm", "build-micoair-host", "_deps", "node_modules",
    "dist", ".vite", "references", "6DOF_v4_pure",
}
CODE_EXT = {".hpp", ".cpp", ".h", ".cc", ".py", ".ts", ".tsx", ".vue", ".csv", ".yaml", ".yml"}


# Declaration patterns: capture the *declared identifier* (group 1) so we scan
# symbol identity, not comment prose. Run only on code files in CODE_DIRS.
DECL_RES = [
    re.compile(r"\bdef\s+([A-Za-z_]\w*)"),                       # py def
    re.compile(r"\b(?:struct|class|namespace)\s+([A-Za-z_]\w*)"),  # C++/py type
    re.compile(r"\bTEST(?:_[FP])?\(\s*([A-Za-z_]\w*)"),          # gtest suite
    re.compile(r"\busing\s+([A-Za-z_]\w*)\s*="),                 # type alias
]


def _tokens(name: str) -> list[str]:
    """Split a file/id/scenario name on separators (snake/kebab/dotted)."""
    return [t for t in re.split(r"[ _\-./]+", name.lower()) if t]


def _split_identifier(ident: str) -> list[str]:
    """Split a symbol into tokens across snake_case AND camelCase + digits."""
    out: list[str] = []
    for part in re.split(r"_+", ident):
        out += re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", part)
    return [t.lower() for t in out if t]


def _offending(toklist: list[str]) -> str | None:
    for tok in toklist:
        if tok in STANDARD_TOKENS:
            continue
        if tok in AUTHOR_TOKENS or CHAPTER_RE.match(tok):
            return tok
    return None


def _offending_token(name: str) -> str | None:
    return _offending(_tokens(name))


def _load_debt() -> set[str]:
    """Identifiers explicitly waived in MOCK_DEBT::reference_naming_debt."""
    path = REPO / "docs/system/MOCK_DEBT.yaml"
    if not path.is_file():
        return set()
    return {
        str(entry["identifier"])
        for entry in load_mock_debt(path, include_archive=True).get("entries", [])
        if isinstance(entry, dict)
        and entry.get("kind") == "reference_naming_debt"
        and entry.get("identifier")
    }


def _iter_code_files():
    for d in CODE_DIRS:
        root = REPO / d
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix not in CODE_EXT:
                continue
            if EXCLUDE_DIR_PARTS & set(p.relative_to(REPO).parts):
                continue
            yield p


def _scan_registry_ids(rel: str) -> list[tuple[str, str]]:
    path = REPO / rel
    out: list[tuple[str, str]] = []
    if not path.is_file():
        return out
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        m = re.match(r"\s*-\s*id:\s*([^\s#]+)", line)
        if m:
            out.append((f"{rel}:{n}", m.group(1).strip()))
    return out


def _scan_meta_scenarios() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    root = REPO / "core_cpp/tests/baselines"
    if not root.is_dir():
        return out
    for p in root.rglob("*.meta.yaml"):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            m = re.match(r"\s*scenario:\s*([^\s#]+)", line)
            if m:
                out.append((f"{p.relative_to(REPO)}:{n}", m.group(1).strip()))
    return out


def main() -> int:
    waived = _load_debt()
    violations: list[str] = []

    for p in _iter_code_files():
        tok = _offending_token(p.stem)
        if tok and str(p.relative_to(REPO)) not in waived:
            violations.append(
                f"{p.relative_to(REPO)} — file basename embeds author/chapter "
                f"token '{tok}' (Rule #35: name by concept, cite source in a "
                f"comment / meta.source)")

    for rel in ("docs/system/BASELINE_REGISTRY.yaml",
                "docs/system/APPROXIMATION_REGISTRY.yaml"):
        for loc, ident in _scan_registry_ids(rel):
            tok = _offending_token(ident)
            if tok and ident not in waived:
                violations.append(
                    f"{loc} — registry id '{ident}' embeds author/chapter token "
                    f"'{tok}' (Rule #35: id by concept, source in `source:`)")

    for loc, scen in _scan_meta_scenarios():
        tok = _offending_token(scen)
        if tok and scen not in waived:
            violations.append(
                f"{loc} — scenario '{scen}' embeds author/chapter token "
                f"'{tok}' (Rule #35: scenario by concept, source in `source:`)")

    # Symbol-level: declared identifiers (functions / types / test suites).
    for p in _iter_code_files():
        if p.suffix not in {".hpp", ".cpp", ".h", ".cc", ".py", ".ts", ".tsx", ".vue"}:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8",
                                             errors="ignore").splitlines(), 1):
            for rx in DECL_RES:
                for ident in rx.findall(line):
                    tok = _offending(_split_identifier(ident))
                    if tok and ident not in waived:
                        violations.append(
                            f"{p.relative_to(REPO)}:{n} — declared identifier "
                            f"'{ident}' embeds author/chapter token '{tok}' "
                            f"(Rule #35: name by concept; cite in a comment)")

    if violations:
        print("Rule #35 Domain-Named Identifiers — VIOLATIONS:")
        for v in violations:
            print(f"  ✗ {v}")
        print(f"\n{len(violations)} violation(s). Rename to the engineering "
              f"concept; cite the author/book/chapter in a comment / SR text / "
              f"meta.source / registry.source. Standards (US Standard/WMM/WGS84/"
              f"NACA/ISO/MIL-STD/DO/IEEE/RFC) are allow-listed.")
        return 1

    print("Rule #35 Domain-Named Identifiers ✅ — no author/chapter tokens in "
          "code identifiers (file names, registry ids, scenarios).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
