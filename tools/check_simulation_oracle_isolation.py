#!/usr/bin/env python3
"""Rule #112 — block simulation-oracle leakage into flight navigation."""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    sys.stderr.write("ERROR: PyYAML is required for Rule #112 gate.\n")
    raise SystemExit(2)


ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs/system/ORACLE_ISOLATION_CONTRACTS.yaml"
ALLOW_LIST = ROOT / "docs/system/ORACLE_ISOLATION_ALLOW_LIST.yaml"


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"missing YAML: {path}")
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"malformed YAML {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path}: top-level value must be a mapping")
    return value


def strip_cpp_comments(text: str) -> str:
    """Remove comments while preserving strings and newlines."""
    pattern = re.compile(r'("(?:\\.|[^"\\])*")|(//[^\n]*|/\*[\s\S]*?\*/)')
    return pattern.sub(lambda m: m.group(1) or "\n" * m.group(2).count("\n"), text)


def extract_braced_block(text: str, marker: str) -> str:
    start = text.find(marker)
    if start < 0:
        raise ValueError(f"marker not found: {marker}")
    brace = text.find("{", start)
    if brace < 0:
        raise ValueError(f"opening brace not found after: {marker}")
    depth = 0
    for index in range(brace, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[brace + 1:index]
    raise ValueError(f"unterminated block: {marker}")


def extract_parenthesized_call(text: str, marker: str) -> str:
    start = text.find(marker)
    if start < 0:
        raise ValueError(f"call not found: {marker}")
    opening = text.find("(", start)
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return text[opening + 1:index]
    raise ValueError(f"unterminated call: {marker}")


def declared_field_names(struct_body: str) -> set[str]:
    names: set[str] = set()
    for statement in struct_body.split(";"):
        clean = statement.split("=")[0].strip()
        match = re.search(r"\b([A-Za-z_]\w*)\s*$", clean)
        if match:
            names.add(match.group(1))
    return names


def validate_allow_list(raw: dict[str, Any], root: Path) -> tuple[set[tuple[str, str]], list[str]]:
    issues: list[str] = []
    if raw.get("schema_version") != 1 or raw.get("rule_number") != 112:
        issues.append("allow-list must declare schema_version=1 and rule_number=112")
    allowed: set[tuple[str, str]] = set()
    entries = raw.get("entries")
    if not isinstance(entries, list):
        return allowed, issues + ["allow-list entries must be a list"]
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            issues.append(f"allow-list entry {index} must be a mapping")
            continue
        path = str(entry.get("path", ""))
        identifier = str(entry.get("identifier", ""))
        reason = str(entry.get("reason", "")).strip()
        owner = str(entry.get("owner", "")).strip()
        sunset = str(entry.get("remove_by_session", "")).strip()
        key = (path, identifier)
        if not path or not identifier or len(reason) < 40 or not owner or not sunset:
            issues.append(f"allow-list entry {index} lacks exact key/reason/owner/sunset")
            continue
        if key in allowed:
            issues.append(f"duplicate allow-list entry: {path}:{identifier}")
            continue
        source = root / path
        if not source.is_file():
            issues.append(f"stale allow-list path: {path}")
        elif not re.search(rf"\b{re.escape(identifier)}\b", strip_cpp_comments(source.read_text(encoding='utf-8'))):
            issues.append(f"stale allow-list identifier: {path}:{identifier}")
        allowed.add(key)
    return allowed, issues


def check_flight_input(config: dict[str, Any], root: Path) -> list[str]:
    issues: list[str] = []
    path = root / str(config.get("path", ""))
    if not path.is_file():
        return [f"flight-input header missing: {path}"]
    try:
        body = extract_braced_block(strip_cpp_comments(path.read_text(encoding="utf-8")),
                                    f"struct {config.get('struct', '')}")
    except ValueError as exc:
        return [str(exc)]
    fields = declared_field_names(body)
    for field in config.get("required_fields", []):
        if field not in fields:
            issues.append(f"FlightNavInput required field missing: {field}")
    for field in config.get("forbidden_fields", []):
        if field in fields:
            issues.append(f"FlightNavInput represents forbidden oracle field: {field}")
    for fragment in config.get("forbidden_field_fragments", []):
        for field in sorted(fields):
            if fragment.lower() in field.lower():
                issues.append(f"FlightNavInput field {field} contains forbidden fragment {fragment}")
    return issues


def check_source_set(config: dict[str, Any], root: Path) -> list[str]:
    path = root / str(config.get("path", ""))
    if not path.is_file():
        return [f"source-set file missing: {path}"]
    text = strip_cpp_comments(path.read_text(encoding="utf-8"))
    try:
        block = extract_parenthesized_call(text, f"add_library({config.get('target', '')} STATIC")
    except ValueError as exc:
        return [str(exc)]
    issues = [f"flight target contains design/simulation source: {source}"
              for source in config.get("forbidden_sources", []) if source in block]
    for source in config.get("design_only_required_sources", []):
        if source not in text or source in block:
            issues.append(f"design-only source placement invalid: {source}")
    return issues


def check_dispatch(config: dict[str, Any], root: Path) -> list[str]:
    path = root / str(config.get("path", ""))
    if not path.is_file():
        return [f"board dispatch file missing: {path}"]
    text = strip_cpp_comments(path.read_text(encoding="utf-8"))
    literals = set(re.findall(r'"([A-Za-z0-9_-]+)"', text))
    issues = [f"board dispatch exposes forbidden backend id: {item}"
              for item in config.get("forbidden_backend_ids", []) if item in literals]
    for item in config.get("required_backend_ids", []):
        if item not in literals:
            issues.append(f"board dispatch missing flight backend id: {item}")
    return issues


def check_srs(config: dict[str, Any], root: Path) -> list[str]:
    path = root / str(config.get("path", ""))
    if not path.is_file():
        return [f"SRS file missing: {path}"]
    text = path.read_text(encoding="utf-8")
    issues = [f"SRS missing Rule #112 requirement: {req}"
              for req in config.get("required_requirement_ids", []) if req not in text]
    # YAML prose commonly wraps a sentence and may put identifiers in
    # backticks. Normalize both so line wrapping cannot evade the gate.
    lowered = re.sub(r"\s+", " ", text.replace("`", "").lower())
    for phrase in config.get("forbidden_phrases", []):
        normalized_phrase = re.sub(r"\s+", " ", str(phrase).replace("`", "").lower())
        if normalized_phrase in lowered:
            issues.append(f"SRS still commands simulation-oracle use: {phrase}")
    return issues


def check_protected_sources(registry: dict[str, Any], allowed: set[tuple[str, str]], root: Path) -> list[str]:
    issues: list[str] = []
    excluded = list(registry.get("excluded_globs", []))
    seen: set[Path] = set()
    for pattern in registry.get("protected_globs", []):
        for path in root.glob(pattern):
            if not path.is_file() or path in seen:
                continue
            seen.add(path)
            rel = path.relative_to(root).as_posix()
            if any(fnmatch.fnmatch(rel, item) for item in excluded):
                continue
            text = strip_cpp_comments(path.read_text(encoding="utf-8", errors="replace"))
            for identifier in registry.get("oracle_identifiers", []):
                if re.search(rf"\b{re.escape(identifier)}\b", text) and (rel, identifier) not in allowed:
                    issues.append(f"unapproved oracle identifier in protected source: {rel}:{identifier}")
    return issues


def check_truth_scalar_consumers(config: dict[str, Any], root: Path) -> list[str]:
    """Rule #112 F2: every flight-reachable read of an oracle scalar
    (`nav.thrust` / `nav.mass`) must be an acknowledged consumer, and the
    thrust-vectored allocator path must fail closed at arm time."""
    issues: list[str] = []
    if not config:
        return issues
    fields = [str(f) for f in config.get("scalar_fields", [])]
    if not fields:
        return issues
    excluded = list(config.get("excluded_globs", []))
    acknowledged: dict[str, set[str]] = {}
    for entry in config.get("acknowledged_consumers", []):
        acknowledged[str(entry.get("path", ""))] = {str(f) for f in entry.get("fields", [])}
    pattern = re.compile(r"\bnav\.(" + "|".join(re.escape(f) for f in fields) + r")\b")
    seen: set[Path] = set()
    for glob in config.get("scanned_globs", []):
        for path in sorted(root.glob(glob)):
            if not path.is_file() or path in seen:
                continue
            seen.add(path)
            rel = path.relative_to(root).as_posix()
            if any(fnmatch.fnmatch(rel, item) for item in excluded):
                continue
            text = strip_cpp_comments(path.read_text(encoding="utf-8", errors="replace"))
            hits = {m.group(1) for m in pattern.finditer(text)}
            if not hits:
                continue
            if rel not in acknowledged:
                for field in sorted(hits):
                    issues.append(
                        f"unregistered flight-reachable oracle-scalar consumer: {rel} reads nav.{field}")
                continue
            for field in sorted(hits - acknowledged[rel]):
                issues.append(
                    f"oracle scalar nav.{field} read in {rel} not acknowledged in truth_scalar_guards")
    issues.extend(check_required_tokens(config.get("guard_tokens", []), root, "truth-scalar guard"))
    return issues


def check_required_tokens(entries: list[dict[str, Any]], root: Path, label: str) -> list[str]:
    issues: list[str] = []
    for entry in entries:
        path = root / str(entry.get("path", ""))
        if not path.is_file():
            issues.append(f"{label} file missing: {path}")
            continue
        text = path.read_text(encoding="utf-8")
        tokens = entry.get("required_tokens", [entry.get("required_token")])
        for token in tokens:
            if token and str(token) not in text:
                issues.append(f"{label} token missing in {path.relative_to(root)}: {token}")
    return issues


def run_checks(registry_path: Path = REGISTRY, allow_path: Path = ALLOW_LIST,
               root: Path = ROOT) -> list[str]:
    try:
        registry = load_yaml(registry_path)
        allow_raw = load_yaml(allow_path)
    except ValueError as exc:
        return [str(exc)]
    issues: list[str] = []
    if registry.get("schema_version") != 1 or registry.get("rule_number") != 112:
        issues.append("registry must declare schema_version=1 and rule_number=112")
        return issues
    allowed, allow_issues = validate_allow_list(allow_raw, root)
    issues.extend(allow_issues)
    issues.extend(check_flight_input(registry.get("flight_input", {}), root))
    issues.extend(check_source_set(registry.get("flight_source_set", {}), root))
    issues.extend(check_dispatch(registry.get("board_dispatch", {}), root))
    issues.extend(check_srs(registry.get("srs_contract", {}), root))
    issues.extend(check_truth_scalar_consumers(registry.get("truth_scalar_guards", {}), root))
    issues.extend(check_protected_sources(registry, allowed, root))
    issues.extend(check_required_tokens(registry.get("runtime_guards", []), root, "runtime guard"))
    issues.extend(check_required_tokens(registry.get("behavioral_proofs", []), root, "behavioral proof"))
    surfaces = registry.get("surfaces", [])
    if not isinstance(surfaces, list) or len(surfaces) < 5 or any(
            not isinstance(item, dict) or item.get("status") != "wired" for item in surfaces):
        issues.append("Rule #112 scope registry must contain at least five wired surfaces")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args()
    issues = run_checks()
    if args.json:
        print(json.dumps({"rule": 112, "issues": issues, "ok": not issues}, indent=2))
    else:
        for issue in issues:
            print(f"[F112] {issue}")
        print(f"Rule #112 simulation-oracle isolation: {'PASS' if not issues else 'FAIL'} ({len(issues)} issue(s))")
    return 0 if not issues or args.report else 1


if __name__ == "__main__":
    raise SystemExit(main())
