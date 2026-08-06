#!/usr/bin/env python3
"""Fissure H — Mock Debt scanner (drift gate vs MOCK_DEBT.yaml).

Walks the Python source tree looking for mock / stub / fake /
`_MOCK_MODE` patterns and verifies every hit is registered in
`docs/system/MOCK_DEBT.yaml` with the canonical metadata (owner,
remove_by_session, blocker, rationale, dal). Enforces AGENTS.md §1
Rule #7.

Three modes:
  * ``--check``  — CI-friendly. Exits non-zero on:
                     - a live mock without a register entry
                     - a register entry whose `location` no longer
                       contains its `pattern`
                     - a register entry pointing at a missing file
  * ``--write``  — currently a placeholder (the register is
                   hand-authored, not generated). Reports what would
                   need to change and exits 0.
  * ``--report`` — read-only diff: open mocks vs register.

Scope
-----

Scanned root: ``py_glue/m13_py/`` (the FastAPI server tree).
Out of scope by design:
  * ``py_glue/tests/`` — test fixtures may legitimately call their
    mocks anything; the scanner skips them to avoid false positives.
  * ``embedded/`` — C++ HAL stubs live in ``stm32_hal_stubs.hpp``
    and are governed by Rule #2 / Rule #6 (Source-Set Categories,
    Fissure I), not Rule #7.
  * generated artefacts (``__pycache__/``, ``.so``, ``build/``).

The scanner is intentionally narrow: it does not try to be a generic
MOCK_DEBT.yaml linter. The register now contains many non-mock debt kinds
(catalog provenance, UI orphans, calibration gaps, etc.), so this gate only
loads active Rule #7 entries: open entries under ``py_glue/m13_py`` whose
``pattern`` is itself a mock/stub/fake marker. Its single job is "every live
server mock pattern has a Rule #7 register entry, every active Rule #7 entry
still points at a live mock".

@req SR-DOC-MOCKDEBT-001
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt

ROOT = Path(__file__).resolve().parents[1]
REGISTER_PATH = ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
SCAN_ROOT = ROOT / "py_glue" / "m13_py"

# Patterns we treat as "this is a mock that needs a register entry".
# Conservative on purpose — anything matching one of these in the
# scanned tree must have an entry.
_MOCK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b_MOCK_MODE\b"),
    re.compile(r"\bdef\s+_mock_"),
    re.compile(r"\bdef\s+_stub_"),
    re.compile(r"\bdef\s+_fake_"),
    re.compile(r"\bdef\s+_produce_firmware_stub\b"),
    re.compile(r"make_daemon_with_mock_hal\b"),
    re.compile(r'"stub":\s*True'),
    re.compile(r"\bJIHAD_FIRMWARE_BUILD_MODE\b"),
    # Module-level docstring acknowledging RNG-driven mocks
    # (server modules declare this in their module-level contract).
    re.compile(r"every probe is mock-driven"),
)


@dataclass(frozen=True)
class MockHit:
    """One concrete grep result in the scanned tree."""

    file: Path                 # relative to ROOT
    line: int                  # 1-indexed
    text: str                  # the matched line, stripped

    @property
    def location(self) -> str:
        return f"{self.file.as_posix()}:{self.line}"


# A code-line mock locates a grep-able symbol at `path:<int>`. ONLY those carry
# a `pattern` that is verified to still be at that line (the real anti-drift
# check). Every other locator (path::symbol, path (desc), multi-file `a + b`,
# `algorithm:` for baseline_missing) is line-robust by design, so only
# first-token file existence is checked.
_LINE_LOC_RE = re.compile(r"^(?P<file>[^:]+):(?P<line>\d+)\s*$")
# A *real* source-file token: has a directory slash + a known extension + no
# glob. This avoids false matches on dotted prose ("logger.exception"), glob
# locators ("server/*.py"), or placeholder paths (".gitkeep") inside a
# descriptive `location:` / `algorithm:` string.
_FIRST_PATH_RE = re.compile(
    r"[\w.\-]+(?:/[\w.\-]+)+\.(?:py|ts|tsx|vue|js|cpp|hpp|h|cc|cmake|ld|S)\b"
)


@dataclass(frozen=True)
class RegisterEntry:
    """One row from MOCK_DEBT.yaml::entries[] (kind-aware)."""

    id: str
    kind: str | None
    location: str | None
    pattern: str | None
    algorithm: str | None
    remove_by_session: str
    status: str | None

    @property
    def _line_match(self) -> re.Match[str] | None:
        return _LINE_LOC_RE.match(self.location.strip()) if self.location else None

    @property
    def is_code_line(self) -> bool:
        """True iff location is the strict `path:<int>` mock-locator form."""
        return self._line_match is not None

    @property
    def file_path(self) -> Path:
        m = self._line_match
        return ROOT / (m.group("file") if m else (self.location or "").split(":", 1)[0])

    @property
    def line(self) -> int:
        m = self._line_match
        return int(m.group("line")) if m else 0

    def first_path(self) -> Path | None:
        """First real file token in location/algorithm (for existence checks)."""
        for field in (self.location, self.algorithm):
            if not field:
                continue
            m = _FIRST_PATH_RE.search(field)
            if m:
                return ROOT / m.group(0)
        return None


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------
def _walk_python_files() -> Iterable[Path]:
    """Yield every .py file under SCAN_ROOT minus tests + bytecode."""
    for path in sorted(SCAN_ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT)
        parts = rel.parts
        if any(p in {"__pycache__", "tests", "build"} for p in parts):
            continue
        yield path


def _strip_strings_and_comments(text: str) -> list[str]:
    # Lightweight tokenizer (no AST needed): tracks block strings
    # (triple-quoted, both flavours) and single-line strings,
    # replacing their interior bytes with spaces so the per-line
    # regex scanner sees nothing. Truncates `# comment` tails.
    # Output lines preserve length so line numbers stay accurate.
    out_lines: list[str] = []
    in_block: str | None = None  # `"""`, `'''`, or None
    for line in text.splitlines():
        buf = list(line)
        i = 0
        n = len(buf)
        while i < n:
            ch = buf[i]
            # Inside a `"""` / `'''` block — look for the terminator.
            if in_block is not None:
                if buf[i:i + 3] == list(in_block):
                    # Blank out the terminator AND step over.
                    for k in range(i, min(i + 3, n)):
                        buf[k] = " "
                    i += 3
                    in_block = None
                    continue
                buf[i] = " "
                i += 1
                continue
            # Not inside a block — check for `"""` / `'''` opener.
            if buf[i:i + 3] == ['"', '"', '"']:
                for k in range(i, min(i + 3, n)):
                    buf[k] = " "
                i += 3
                in_block = '"""'
                continue
            if buf[i:i + 3] == ["'", "'", "'"]:
                for k in range(i, min(i + 3, n)):
                    buf[k] = " "
                i += 3
                in_block = "'''"
                continue
            # Single-line `"..."` / `'...'` string.
            if ch in {'"', "'"}:
                quote = ch
                buf[i] = " "
                i += 1
                while i < n and buf[i] != quote:
                    if buf[i] == "\\" and i + 1 < n:
                        buf[i] = " "
                        buf[i + 1] = " "
                        i += 2
                        continue
                    buf[i] = " "
                    i += 1
                if i < n:
                    buf[i] = " "
                    i += 1
                continue
            # `# comment` — blank the rest of the line.
            if ch == "#":
                for k in range(i, n):
                    buf[k] = " "
                break
            i += 1
        out_lines.append("".join(buf))
    return out_lines


def _scan_for_mocks() -> list[MockHit]:
    """Walk the tree and collect every mock-pattern hit.

    String content + `#` comments are blanked before grepping (see
    `_strip_strings_and_comments`) so narrative references inside
    docstrings + line comments don't masquerade as live symbols.
    """
    out: list[MockHit] = []
    for path in _walk_python_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        cleaned = _strip_strings_and_comments(text)
        for lineno, cleaned_line in enumerate(cleaned, start=1):
            stripped = cleaned_line.strip()
            if not stripped:
                continue
            for pat in _MOCK_PATTERNS:
                if pat.search(cleaned_line):
                    raw_line = text.splitlines()[lineno - 1]
                    out.append(
                        MockHit(
                            file=path.relative_to(ROOT),
                            line=lineno,
                            text=raw_line.strip(),
                        )
                    )
                    break  # one hit per line is enough
    return out


# ---------------------------------------------------------------------------
# Register loader
# ---------------------------------------------------------------------------
# Every active Rule #7 mock entry must say WHAT it is, WHY, how it is removed,
# and how critical it is. Non-mock debt kinds are governed by their own gates;
# this scanner only enforces live server-side mock/stub/fake symbols.
_RULE7_REQUIRED = (
    "id",
    "location",
    "pattern",
    "owner",
    "remove_by_session",
    "blocker",
    "rationale",
    "added_in",
    "dal",
)


def _is_under_scan_root(path: Path) -> bool:
    try:
        path.resolve().relative_to(SCAN_ROOT.resolve())
        return True
    except ValueError:
        return False


def _pattern_is_mock_marker(pattern: object) -> bool:
    if not isinstance(pattern, str):
        return False
    return any(p.search(pattern) for p in _MOCK_PATTERNS)


def _is_active_rule7_entry(raw: dict) -> bool:
    """Return true for MOCK_DEBT rows governed by this scanner.

    `MOCK_DEBT.yaml` is now a broad debt register. This tool's jurisdiction is
    intentionally narrower: active server-side mock/stub/fake symbols in the
    scanned Python tree.
    """
    if str(raw.get("status", "open")).lower() == "closed":
        return False
    loc = raw.get("location")
    if not isinstance(loc, str):
        return False
    m = _LINE_LOC_RE.match(loc.strip())
    if not m:
        return False
    if not _is_under_scan_root(ROOT / m.group("file")):
        return False
    return _pattern_is_mock_marker(raw.get("pattern"))


def _load_register() -> tuple[list[RegisterEntry], list[str]]:
    """Parse MOCK_DEBT.yaml (kind-aware). Returns (entries, errors)."""
    errors: list[str] = []
    if not REGISTER_PATH.is_file():
        errors.append(f"register missing at {REGISTER_PATH.relative_to(ROOT)}")
        return [], errors
    try:
        payload = load_mock_debt(REGISTER_PATH, include_archive=True)
    except (OSError, ValueError) as exc:
        errors.append(f"register YAML parse error: {exc}")
        return [], errors

    raw_entries = payload.get("entries", []) or []
    entries: list[RegisterEntry] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            # Non-mapping rows are malformed YAML, but outside this gate's
            # Rule #7 scope; registry-wide schema hygiene is handled by the
            # dedicated taxonomy gates.
            continue
        if not _is_active_rule7_entry(raw):
            continue
        eid = raw.get("id", f"#{idx}")
        missing = [f for f in _RULE7_REQUIRED if not raw.get(f)]

        loc = raw.get("location")
        algo = raw.get("algorithm")
        kind = raw.get("kind")
        is_line = bool(loc and _LINE_LOC_RE.match(str(loc).strip()))
        # A code-line mock (path:<int>) must carry a verifiable pattern.
        if is_line and not raw.get("pattern"):
            missing.append("pattern")
        # An entry with no locator at all (no location, no algorithm, no kind)
        # cannot be tracked — that IS malformed.
        if not loc and not algo and not kind:
            missing.append("location|algorithm|kind")

        if missing:
            errors.append(
                f"entry #{idx} ({eid!r}) missing required: {sorted(set(missing))}"
            )
            continue
        entry = RegisterEntry(
            id=str(eid),
            kind=(str(kind) if kind else None),
            location=(str(loc) if loc else None),
            pattern=(str(raw["pattern"]) if raw.get("pattern") else None),
            algorithm=(str(algo) if algo else None),
            remove_by_session=str(raw["remove_by_session"]),
            status=(str(raw["status"]) if raw.get("status") else None),
        )
        if entry.id in seen_ids:
            errors.append(f"duplicate entry id: {entry.id!r}")
            continue
        seen_ids.add(entry.id)
        entries.append(entry)
    return entries, errors


# ---------------------------------------------------------------------------
# Diff logic
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _DiffReport:
    unregistered: list[MockHit]      # live mocks not in the register
    stale_entries: list[RegisterEntry]  # register rows whose pattern no longer matches the file
    missing_files: list[RegisterEntry]  # register rows pointing at a deleted file
    register_errors: list[str]       # YAML / schema parse errors

    @property
    def clean(self) -> bool:
        return not (
            self.unregistered
            or self.stale_entries
            or self.missing_files
            or self.register_errors
        )


def _compute_diff(hits: list[MockHit], entries: list[RegisterEntry]) -> _DiffReport:
    register_locations = {e.location for e in entries if e.location}
    unregistered = [h for h in hits if h.location not in register_locations]

    stale_entries: list[RegisterEntry] = []
    missing_files: list[RegisterEntry] = []
    for e in entries:
        if e.is_code_line:
            # Original Rule #7 mock-locator: enforce pattern-at-line (anti-drift).
            if not e.file_path.is_file():
                missing_files.append(e)
                continue
            try:
                file_lines = e.file_path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                missing_files.append(e)
                continue
            idx = e.line - 1
            if idx < 0 or idx >= len(file_lines) or (
                e.pattern and e.pattern not in file_lines[idx]
            ):
                stale_entries.append(e)
        else:
            # Narrative locator (algorithm: / path::symbol / path (desc) /
            # multi-file) — line-robust by design; only verify the first real
            # file token still exists (catches a deleted/renamed source).
            fp = e.first_path()
            if fp is not None and not fp.exists():
                missing_files.append(e)
    return _DiffReport(
        unregistered=unregistered,
        stale_entries=stale_entries,
        missing_files=missing_files,
        register_errors=[],
    )


# ---------------------------------------------------------------------------
# CLI modes
# ---------------------------------------------------------------------------
def _print_diff(diff: _DiffReport, hits: list[MockHit],
                entries: list[RegisterEntry]) -> None:
    print(f"Scanned: {SCAN_ROOT.relative_to(ROOT)}")
    print(f"Live mock hits:   {len(hits)}")
    print(f"Register entries: {len(entries)}")
    print()

    if diff.register_errors:
        print("Register errors:")
        for e in diff.register_errors:
            print(f"  - {e}")
        print()

    if diff.unregistered:
        print(f"Unregistered mocks ({len(diff.unregistered)}):")
        for h in diff.unregistered:
            print(f"  + {h.location}  {h.text[:80]}")
        print()

    if diff.stale_entries:
        print(f"Stale register entries ({len(diff.stale_entries)}):")
        for e in diff.stale_entries:
            print(
                f"  ~ {e.id}  ({e.location}) — pattern {e.pattern!r} no "
                "longer at that line"
            )
        print()

    if diff.missing_files:
        print(f"Register entries pointing at missing files ({len(diff.missing_files)}):")
        for e in diff.missing_files:
            print(f"  ! {e.id}  ({e.location})")
        print()

    if diff.clean:
        print("clean — every mock has a register entry, every entry still tracks a live symbol.")


def _do_check() -> int:
    hits = _scan_for_mocks()
    entries, register_errors = _load_register()
    diff = _compute_diff(hits, entries)
    diff = _DiffReport(
        unregistered=diff.unregistered,
        stale_entries=diff.stale_entries,
        missing_files=diff.missing_files,
        register_errors=register_errors,
    )

    if diff.clean:
        print(
            f"mock debt register clean ({len(hits)} mocks, "
            f"{len(entries)} register entries)."
        )
        return 0

    print(
        "MOCK DEBT DRIFT: docs/system/MOCK_DEBT.yaml is out of sync with "
        "the live code.\n"
        "Update the register (add/remove/relocate entries) and commit.",
        file=sys.stderr,
    )
    print(file=sys.stderr)
    _print_diff(diff, hits, entries)
    return 1


def _do_report() -> int:
    hits = _scan_for_mocks()
    entries, register_errors = _load_register()
    diff = _compute_diff(hits, entries)
    diff = _DiffReport(
        unregistered=diff.unregistered,
        stale_entries=diff.stale_entries,
        missing_files=diff.missing_files,
        register_errors=register_errors,
    )
    _print_diff(diff, hits, entries)
    return 0


def _do_write() -> int:
    """Placeholder — the register is hand-authored (rich text).

    Surfaces the drift instead so the developer knows exactly what
    to add/remove from MOCK_DEBT.yaml.
    """
    print(
        "`--write` is not implemented. The register is hand-authored "
        "to preserve rationale + ownership context (these cannot be "
        "auto-discovered from a grep)."
    )
    print()
    print("Drift report follows:")
    print()
    _do_report()
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    grp = parser.add_mutually_exclusive_group(required=True)
    grp.add_argument("--check", action="store_true",
                     help="CI-friendly drift gate; exit 1 on any mismatch")
    grp.add_argument("--report", action="store_true",
                     help="read-only diff (always exits 0)")
    grp.add_argument("--write", action="store_true",
                     help="placeholder; reports drift only")
    args = parser.parse_args(argv)

    if not SCAN_ROOT.is_dir():
        print(f"scan root missing at {SCAN_ROOT.relative_to(ROOT)}", file=sys.stderr)
        return 2

    if args.check:
        return _do_check()
    if args.report:
        return _do_report()
    return _do_write()


if __name__ == "__main__":
    raise SystemExit(main())
