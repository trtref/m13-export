#!/usr/bin/env python3
"""Discover the legacy portable diagnostic's active C stdio callsites."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PureWindowsPath
from typing import Any


class RuntimeIoClosureError(ValueError):
    """The source closure contains an unreadable or unparseable I/O surface."""


_CODE_SUFFIXES = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}
_FOPEN_PATTERN = re.compile(r"\bfopen\s*\(")
_STRING_LITERAL_PATTERN = re.compile(r'\s*(?:(?:u8|u|U|L)?"(?:\\.|[^"\\])*")\s*')
_STRING_CONTENT_PATTERN = re.compile(r'(?:u8|u|U|L)?"((?:\\.|[^"\\])*)"')


def _lexical_views(source: str) -> tuple[str, str]:
    """Return comment-free source and a same-length code-only search mask."""
    stripped = list(source)
    mask = list(source)
    state = "code"
    index = 0
    while index < len(source):
        char = source[index]
        following = source[index + 1] if index + 1 < len(source) else ""
        if state == "code":
            if char == "/" and following == "/":
                stripped[index] = stripped[index + 1] = " "
                mask[index] = mask[index + 1] = " "
                state = "line_comment"
                index += 2
                continue
            if char == "/" and following == "*":
                stripped[index] = stripped[index + 1] = " "
                mask[index] = mask[index + 1] = " "
                state = "block_comment"
                index += 2
                continue
            if char in {'"', "'"}:
                mask[index] = " "
                state = "string" if char == '"' else "character"
            elif char != "\n":
                mask[index] = char
            index += 1
            continue
        if state == "line_comment":
            if char == "\n":
                state = "code"
            else:
                stripped[index] = mask[index] = " "
            index += 1
            continue
        if state == "block_comment":
            if char == "*" and following == "/":
                stripped[index] = stripped[index + 1] = " "
                mask[index] = mask[index + 1] = " "
                state = "code"
                index += 2
            else:
                if char != "\n":
                    stripped[index] = mask[index] = " "
                index += 1
            continue
        mask[index] = "\n" if char == "\n" else " "
        if char == "\\" and following:
            mask[index + 1] = "\n" if following == "\n" else " "
            index += 2
            continue
        if (state == "string" and char == '"') or (state == "character" and char == "'"):
            state = "code"
        index += 1
    if state == "block_comment":
        raise RuntimeIoClosureError("unterminated block comment while scanning runtime I/O")
    return "".join(stripped), "".join(mask)


def _matching_parenthesis(mask: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(mask)):
        if mask[index] == "(":
            depth += 1
        elif mask[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    raise RuntimeIoClosureError("unterminated fopen call")


def _argument_spans(mask: str, start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    depth = 0
    argument_start = start
    for index in range(start, end):
        char = mask[index]
        if char in "([{":
            depth += 1
        elif char in ")]}" and depth > 0:
            depth -= 1
        elif char == "," and depth == 0:
            spans.append((argument_start, index))
            argument_start = index + 1
    spans.append((argument_start, end))
    return spans


def _normalise_expression(expression: str) -> str:
    return re.sub(r"\s+", " ", expression).strip()


def _literal_string(expression: str) -> str | None:
    if _STRING_LITERAL_PATTERN.fullmatch(expression) is None:
        return None
    parts = _STRING_CONTENT_PATTERN.findall(expression)
    if not parts or any("\\" in part for part in parts):
        return None
    return "".join(parts)


def _access_from_mode(mode: str | None) -> str:
    if not mode:
        return "dynamic"
    if mode[0] == "r":
        return "read_write" if "+" in mode else "read"
    if mode[0] in {"w", "a"}:
        return "read_write" if "+" in mode else "write"
    return "dynamic"


def scan_fopen_calls(source: str, location: str) -> list[dict[str, Any]]:
    stripped, mask = _lexical_views(source)
    calls: list[dict[str, Any]] = []
    for match in _FOPEN_PATTERN.finditer(mask):
        opening = mask.find("(", match.start(), match.end())
        closing = _matching_parenthesis(mask, opening)
        spans = _argument_spans(mask, opening + 1, closing)
        if len(spans) < 2:
            line = source.count("\n", 0, match.start()) + 1
            raise RuntimeIoClosureError(f"{location}:{line}: fopen requires path and mode arguments")
        path_expression = _normalise_expression(stripped[slice(*spans[0])])
        mode_expression = _normalise_expression(stripped[slice(*spans[1])])
        literal_path = _literal_string(path_expression)
        literal_mode = _literal_string(mode_expression)
        calls.append(
            {
                "source": location,
                "line": source.count("\n", 0, match.start()) + 1,
                "path_expression": path_expression,
                "mode_expression": mode_expression,
                "path_kind": "literal" if literal_path is not None else "dynamic",
                "literal_path": literal_path,
                "access": _access_from_mode(literal_mode),
            }
        )
    return calls


def _resolve_location(root: Path, legacy_root: Path, location: str) -> Path:
    if location.startswith("legacy:"):
        base = legacy_root.resolve()
        candidate = (base / location.removeprefix("legacy:")).resolve()
    elif location.startswith("repo:"):
        base = root.resolve()
        candidate = (base / location.removeprefix("repo:")).resolve()
    else:
        raise RuntimeIoClosureError(f"unsupported source location {location!r}")
    if not candidate.is_relative_to(base):
        raise RuntimeIoClosureError(f"source location escapes its declared root: {location}")
    return candidate


def capture_runtime_io_closure(
    root: Path,
    legacy_root: Path,
    source_closure: dict[str, Any],
    case_aliases: dict[str, str],
) -> dict[str, Any]:
    files = source_closure.get("files")
    if not isinstance(files, list):
        raise RuntimeIoClosureError("source closure files are required for runtime I/O discovery")
    calls: list[dict[str, Any]] = []
    for entry in files:
        if not isinstance(entry, dict) or "compile_dependency" not in entry.get("roles", []):
            continue
        location = entry.get("location")
        if not isinstance(location, str):
            raise RuntimeIoClosureError("compile dependency has no canonical location")
        if not location.startswith("legacy:"):
            continue
        path = _resolve_location(root, legacy_root, location)
        if path.suffix.lower() not in _CODE_SUFFIXES:
            continue
        try:
            source = path.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeError) as exc:
            raise RuntimeIoClosureError(
                f"cannot read {location}: {type(exc).__name__}: {exc}"
            ) from exc
        calls.extend(scan_fopen_calls(source, location))
    calls.sort(key=lambda call: (call["source"], call["line"], call["path_expression"]))
    literal_inputs = sorted(
        {
            str(call["literal_path"])
            for call in calls
            if call["literal_path"] is not None and call["access"] in {"read", "read_write"}
        }
    )
    missing_literal_inputs = []
    escaping_literal_paths = sorted(
        {
            str(call["literal_path"])
            for call in calls
            if call["literal_path"] is not None
            and (
                Path(str(call["literal_path"])).is_absolute()
                or PureWindowsPath(str(call["literal_path"])).is_absolute()
                or ".." in Path(str(call["literal_path"])).parts
                or ".." in PureWindowsPath(str(call["literal_path"])).parts
            )
        }
    )
    for name in literal_inputs:
        if name in escaping_literal_paths:
            continue
        target_name = case_aliases.get(name, name)
        if not (legacy_root / target_name).is_file():
            missing_literal_inputs.append(name)
    dynamic_count = sum(call["path_kind"] == "dynamic" for call in calls)
    canonical = {"calls": calls}
    aggregate = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "captured": True,
        "aggregate_sha256": aggregate,
        "callsite_count": len(calls),
        "literal_path_count": sum(call["path_kind"] == "literal" for call in calls),
        "dynamic_path_count": dynamic_count,
        "literal_inputs": literal_inputs,
        "missing_literal_inputs": missing_literal_inputs,
        "escaping_literal_paths": escaping_literal_paths,
        "execution_safe": (
            dynamic_count == 0 and not missing_literal_inputs and not escaping_literal_paths
        ),
        **canonical,
    }


def runtime_io_summary(closure: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "captured",
        "aggregate_sha256",
        "callsite_count",
        "literal_path_count",
        "dynamic_path_count",
        "missing_literal_inputs",
        "escaping_literal_paths",
        "execution_safe",
    )
    return {field: closure[field] for field in fields}
