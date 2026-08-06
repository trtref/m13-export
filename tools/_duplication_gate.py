#!/usr/bin/env python3
"""Shared exact-duplication scanner for Rule #23 gates.

The old language-specific gates each implemented the same quadratic
line-pair algorithm.  This module is the single, linear-time scanner used by
the TypeScript/Vue, Python, C/C++, and repository-wide Rule #23 entry points.

The mechanically enforceable contract is deliberately narrow and honest:
an exact normalized block is a finding when it contains at least six
consecutive non-empty physical lines and thirty lexical tokens and appears
in at least three distinct files.  Semantic similarity and the engineering
judgement that a future abstraction will be useful remain guidance.

@req SR-MAINTAINABILITY-DUP-001
@req SR-MAINTAINABILITY-DUP-002
@req SR-MAINTAINABILITY-DUP-003
"""

from __future__ import annotations

import argparse
import hashlib
import io
import re
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALGORITHM_ID = "exact-normalized-six-line-block-v1"
DEFAULT_MIN_LINES = 6
DEFAULT_MIN_TOKENS = 30
DEFAULT_MIN_FILES = 3

_COMMON_SKIP_PARTS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "6DOF_v4_pure",
        "__pycache__",
        "_deps",
        "build",
        "dist",
        "node_modules",
        "venv",
    }
)
_GENERATED_NAME_MARKERS = (
    ".generated.",
    "_generated.",
    "_generated_",
)
_C_LIKE_TOKEN_RE = re.compile(
    r"""
    [A-Za-z_$][A-Za-z0-9_$]*
    |(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?
    |"(?:\\.|[^"\\])*"
    |'(?:\\.|[^'\\])*'
    |`(?:\\.|[^`\\])*`
    |===|!==|==|!=|<=|>=|=>|::|&&|\|\||\+\+|--|<<|>>|\+=|-=|\*=|/=
    |[^\s]
    """,
    re.VERBOSE,
)
_STYLE_BLOCK_RE = re.compile(
    r"<style\b[^>]*>.*?</style>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


@dataclass(frozen=True)
class DomainConfig:
    """Language-domain scope for the shared scanner."""

    key: str
    label: str
    roots: tuple[str, ...]
    suffixes: frozenset[str]
    tokenizer: str


DOMAIN_CONFIGS: dict[str, DomainConfig] = {
    "ts_vue": DomainConfig(
        key="ts_vue",
        label="TypeScript/Vue",
        roots=("web/src",),
        suffixes=frozenset({".ts", ".vue"}),
        tokenizer="c_like",
    ),
    "python": DomainConfig(
        key="python",
        label="Python",
        roots=("py_glue/m13_py/server", "py_glue/m13_py/mdb", "tools"),
        suffixes=frozenset({".py"}),
        tokenizer="python",
    ),
    "cpp": DomainConfig(
        key="cpp",
        label="C/C++",
        roots=("core_cpp/src", "core_cpp/include", "embedded"),
        suffixes=frozenset({".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"}),
        tokenizer="c_like",
    ),
}


@dataclass(frozen=True)
class SourceLine:
    line_number: int
    tokens: tuple[str, ...]


@dataclass(frozen=True)
class Finding:
    domain: str
    block_sha256: str
    fingerprint: str
    token_count: int
    paths: tuple[str, ...]
    lines: tuple[int, ...]
    preview: tuple[str, ...]

    def diagnostic(self) -> str:
        locations = ", ".join(
            f"{path}:{line}" for path, line in zip(self.paths, self.lines)
        )
        return (
            f"{self.domain}:{self.fingerprint[:12]} "
            f"({self.token_count} tokens; {len(self.paths)} files) {locations}"
        )


@dataclass(frozen=True)
class ScanSummary:
    domain: str
    scanned_file_count: int
    findings: tuple[Finding, ...]
    fingerprint_root_sha256: str
    errors: tuple[str, ...]


def _is_generated_or_excluded(path: Path) -> bool:
    if any(part in _COMMON_SKIP_PARTS for part in path.parts):
        return True
    lowered = path.name.lower()
    if any(marker in lowered for marker in _GENERATED_NAME_MARKERS):
        return True
    if lowered.startswith("migrate_"):
        return True
    if lowered.endswith(("_fixture.cpp", "_fixture.hpp", "_anchor.json")):
        return True
    return False


def collect_files(
    project_root: Path,
    config: DomainConfig,
    paths: Sequence[str | Path] | None = None,
) -> list[Path]:
    """Collect deterministic, de-duplicated files for one language domain."""

    requested: Sequence[str | Path] = paths if paths is not None else config.roots
    found: set[Path] = set()
    for raw_path in requested:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = project_root / candidate
        if candidate.is_file():
            if (
                candidate.suffix in config.suffixes
                and not _is_generated_or_excluded(candidate)
            ):
                found.add(candidate)
            continue
        if not candidate.is_dir():
            continue
        for path in candidate.rglob("*"):
            if (
                path.is_file()
                and path.suffix in config.suffixes
                and not _is_generated_or_excluded(path)
            ):
                found.add(path)
    return sorted(found)


def _strip_c_like_comments(source: str) -> str:
    """Remove // and /* */ comments while preserving strings and newlines."""

    output: list[str] = []
    index = 0
    state = "code"
    quote = ""
    while index < len(source):
        char = source[index]
        nxt = source[index + 1] if index + 1 < len(source) else ""

        if state == "line_comment":
            if char == "\n":
                output.append(char)
                state = "code"
            else:
                output.append(" ")
            index += 1
            continue

        if state == "block_comment":
            if char == "*" and nxt == "/":
                output.extend((" ", " "))
                index += 2
                state = "code"
            else:
                output.append("\n" if char == "\n" else " ")
                index += 1
            continue

        if state == "string":
            output.append(char)
            if char == "\\" and index + 1 < len(source):
                output.append(source[index + 1])
                index += 2
                continue
            if char == quote:
                state = "code"
            index += 1
            continue

        if char == "/" and nxt == "/":
            output.extend((" ", " "))
            index += 2
            state = "line_comment"
            continue
        if char == "/" and nxt == "*":
            output.extend((" ", " "))
            index += 2
            state = "block_comment"
            continue
        if char in {'"', "'", "`"}:
            quote = char
            state = "string"
        output.append(char)
        index += 1

    return "".join(output)


def _c_like_lines(source: str, suffix: str) -> list[SourceLine]:
    if suffix == ".vue":
        source = _STYLE_BLOCK_RE.sub("", source)
        source = _HTML_COMMENT_RE.sub("", source)
    uncommented = _strip_c_like_comments(source)
    return [
        SourceLine(number, tuple(_C_LIKE_TOKEN_RE.findall(line)))
        for number, line in enumerate(uncommented.splitlines(), start=1)
    ]


def _python_lines(source: str) -> list[SourceLine]:
    physical_line_count = len(source.splitlines())
    tokens_by_line: dict[int, list[str]] = {
        line: [] for line in range(1, physical_line_count + 1)
    }
    ignored = {
        tokenize.COMMENT,
        tokenize.DEDENT,
        tokenize.ENCODING,
        tokenize.ENDMARKER,
        tokenize.INDENT,
        tokenize.NEWLINE,
        tokenize.NL,
    }
    stream = tokenize.generate_tokens(io.StringIO(source).readline)
    for token in stream:
        if token.type not in ignored:
            tokens_by_line.setdefault(token.start[0], []).append(token.string)
    return [
        SourceLine(line, tuple(tokens_by_line.get(line, ())))
        for line in range(1, physical_line_count + 1)
    ]


def normalized_lines(path: Path, config: DomainConfig) -> list[SourceLine]:
    source = path.read_text(encoding="utf-8", errors="replace")
    if config.tokenizer == "python":
        return _python_lines(source)
    return _c_like_lines(source, path.suffix)


def _relative_path(path: Path, project_root: Path) -> str:
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _fingerprint_root(fingerprints: Iterable[str]) -> str:
    payload = "\n".join(sorted(fingerprints)).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def scan_domain(
    config: DomainConfig,
    *,
    project_root: Path = PROJECT_ROOT,
    paths: Sequence[str | Path] | None = None,
    min_lines: int = DEFAULT_MIN_LINES,
    min_tokens: int = DEFAULT_MIN_TOKENS,
    min_files: int = DEFAULT_MIN_FILES,
) -> ScanSummary:
    """Scan one domain in linear time and return stable, line-shift-safe findings."""

    if min_lines < 1 or min_tokens < 1 or min_files < 2:
        raise ValueError("min_lines/min_tokens must be positive and min_files >= 2")

    files = collect_files(project_root, config, paths)
    locations: dict[str, dict[str, int]] = {}
    block_tokens: dict[str, int] = {}
    block_preview: dict[str, tuple[str, ...]] = {}
    errors: list[str] = []

    for path in files:
        try:
            lines = normalized_lines(path, config)
        except (OSError, SyntaxError, tokenize.TokenError) as exc:
            errors.append(f"{_relative_path(path, project_root)}: {exc}")
            continue

        relative = _relative_path(path, project_root)
        last_start = len(lines) - min_lines
        for start in range(last_start + 1):
            block = lines[start : start + min_lines]
            if any(not line.tokens for line in block):
                continue
            flattened = tuple(token for line in block for token in line.tokens)
            if len(flattened) < min_tokens:
                continue
            canonical = "\x1f".join(
                " ".join(line.tokens) for line in block
            ).encode("utf-8")
            block_sha256 = hashlib.sha256(canonical).hexdigest()
            locations.setdefault(block_sha256, {}).setdefault(
                relative, block[0].line_number
            )
            block_tokens.setdefault(block_sha256, len(flattened))
            block_preview.setdefault(
                block_sha256,
                tuple(" ".join(line.tokens) for line in block[:3]),
            )

    findings: list[Finding] = []
    for block_sha256, path_lines in locations.items():
        if len(path_lines) < min_files:
            continue
        ordered = sorted(path_lines.items())
        paths_tuple = tuple(path for path, _ in ordered)
        lines_tuple = tuple(line for _, line in ordered)
        identity = "\0".join(
            (config.key, block_sha256, *paths_tuple)
        ).encode("utf-8")
        fingerprint = hashlib.sha256(identity).hexdigest()
        findings.append(
            Finding(
                domain=config.key,
                block_sha256=block_sha256,
                fingerprint=fingerprint,
                token_count=block_tokens[block_sha256],
                paths=paths_tuple,
                lines=lines_tuple,
                preview=block_preview[block_sha256],
            )
        )

    findings.sort(key=lambda finding: finding.fingerprint)
    return ScanSummary(
        domain=config.key,
        scanned_file_count=len(files),
        findings=tuple(findings),
        fingerprint_root_sha256=_fingerprint_root(
            finding.fingerprint for finding in findings
        ),
        errors=tuple(sorted(errors)),
    )


def render_summary(summary: ScanSummary, *, top: int = 20) -> None:
    print(
        f"{summary.domain}: {len(summary.findings)} exact duplicate block(s) "
        f"in {summary.scanned_file_count} files; "
        f"root={summary.fingerprint_root_sha256[:16]}…"
    )
    for finding in summary.findings[:top]:
        print(f"  - {finding.diagnostic()}")
        for line in finding.preview:
            print(f"      | {line}")
    if len(summary.findings) > top:
        print(f"  ... and {len(summary.findings) - top} more")
    for error in summary.errors:
        print(f"  ERROR: {error}", file=sys.stderr)


def run_domain_cli(
    config: DomainConfig,
    argv: Sequence[str] | None = None,
) -> int:
    """CLI shared by the three language-specific diagnostic scanners."""

    parser = argparse.ArgumentParser(
        description=f"Rule #23 {config.label} exact-duplication scanner"
    )
    parser.add_argument("paths", nargs="*", help="Optional paths overriding scope")
    parser.add_argument("--min-lines", type=int, default=DEFAULT_MIN_LINES)
    parser.add_argument("--min-tokens", type=int, default=DEFAULT_MIN_TOKENS)
    parser.add_argument("--min-files", type=int, default=DEFAULT_MIN_FILES)
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument(
        "--report",
        action="store_true",
        help="Report findings without failing; scanner errors still fail loud",
    )
    args = parser.parse_args(argv)

    try:
        summary = scan_domain(
            config,
            paths=args.paths or None,
            min_lines=args.min_lines,
            min_tokens=args.min_tokens,
            min_files=args.min_files,
        )
    except ValueError as exc:
        parser.error(str(exc))

    render_summary(summary, top=args.top)
    if summary.errors:
        return 2
    if summary.findings and not args.report:
        return 1
    return 0
