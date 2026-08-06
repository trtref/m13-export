#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the structural-reach layer for every generated Vue control.

This tool deliberately proves less than behavioral correctness.  It follows
the compiler-generated control trigger into local handlers/imported frontend
modules and joins only *exact* UI_RUNTIME_REACH evidence.  Board and pipeline
registries are then joined by reviewed wire/consumer vocabulary.  Missing
links remain ``partial`` or ``orphan``; a filename or coincidental token is
never promoted to a complete runtime chain.

The generated artifact is definition-centric and expands the verdict to every
route instance, preserving the distinction between a reusable control and the
places where an operator can reach it.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML is required (`pip install pyyaml`).", file=sys.stderr)
    raise SystemExit(2)


REPO_ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = REPO_ROOT / "docs/system/UI_CONTROL_INVENTORY.generated.yaml"
CLASSIFICATION_PATH = REPO_ROOT / "docs/system/UI_CONTROL_CLASSIFICATION.generated.yaml"
RUNTIME_REACH_PATH = REPO_ROOT / "docs/system/UI_RUNTIME_REACH.yaml"
INFLUENCE_PATH = REPO_ROOT / "docs/system/INPUT_INFLUENCE_REGISTRY.yaml"
BOARD_PAYLOAD_PATH = REPO_ROOT / "docs/system/BOARD_PAYLOAD_INVENTORY.yaml"
PIPELINE_PATH = REPO_ROOT / "docs/system/PIPELINE_EQUIVALENCE_REGISTRY.yaml"
OUTPUT_PATH = REPO_ROOT / "docs/system/UI_CONTROL_STRUCTURAL_REACH.generated.yaml"

STATUS_VALUES = frozenset(
    {"wired", "partial", "orphan", "wrong_consumer", "non_interference_proven"}
)
COMPLETE_STATUSES = frozenset({"wired", "non_interference_proven"})
RUNTIME_SCOPES = frozenset({"simulation", "flight", "simulation_and_flight"})
INTRINSIC_KINDS = frozenset({"disclosure_toggle", "link"})
GENERIC_TERMS = frozenset(
    {
        "action",
        "button",
        "change",
        "click",
        "component",
        "config",
        "control",
        "data",
        "draft",
        "event",
        "field",
        "handler",
        "input",
        "model",
        "modelvalue",
        "onchange",
        "onclick",
        "oninput",
        "option",
        "page",
        "panel",
        "runtime",
        "select",
        "set",
        "settings",
        "stage",
        "surface",
        "toggle",
        "update",
        "value",
        "view",
        "wizard",
    }
)
JS_KEYWORDS = frozenset(
    {
        "as",
        "async",
        "await",
        "const",
        "else",
        "false",
        "function",
        "if",
        "let",
        "new",
        "null",
        "return",
        "true",
        "undefined",
        "var",
    }
)
KNOWN_GLOBALS = frozenset(
    {
        "Array",
        "Boolean",
        "Date",
        "Error",
        "Event",
        "FormData",
        "JSON",
        "Math",
        "Number",
        "Object",
        "Promise",
        "String",
        "URL",
        "URLSearchParams",
        "console",
        "document",
        "emit",
        "fetch",
        "localStorage",
        "navigator",
        "sessionStorage",
        "window",
    }
)
_ENTRY_TERM_CACHE: dict[tuple[int, tuple[str, ...]], tuple[Mapping[str, Any], set[str]]] = {}


def _load_yaml(path: Path) -> Any:
    try:
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        return yaml.load(path.read_text(encoding="utf-8"), Loader=loader)
    except FileNotFoundError as exc:
        raise ValueError(f"required registry missing: {path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML in {path}: {exc}") from exc


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _stable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _stable(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_stable(item) for item in value]
    return value


def _semantic_sha(document: Mapping[str, Any], omitted: Iterable[str] = ()) -> str:
    omitted_set = set(omitted)
    payload = {key: value for key, value in document.items() if key not in omitted_set}
    encoded = json.dumps(_stable(payload), ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return _sha256_bytes(encoded)


def _split_terms(value: Any) -> set[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(value or ""))
    terms = {part.lower() for part in re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", text)}
    return {term for term in terms if term not in GENERIC_TERMS}


def _identifiers(value: str) -> set[str]:
    return {
        token
        for token in re.findall(r"(?<![$.])\b[A-Za-z_$][A-Za-z0-9_$]*\b", value)
        if token not in JS_KEYWORDS and token not in KNOWN_GLOBALS and not token.startswith("$")
    }


def _property_pairs(value: str) -> list[tuple[str, str]]:
    return re.findall(r"\b([A-Za-z_$][\w$]*)\.([A-Za-z_$][\w$]*)\b", value)


def _script_text(source: str) -> str:
    blocks = re.findall(r"<script\b[^>]*>(.*?)</script\s*>", source, re.DOTALL | re.IGNORECASE)
    return "\n".join(blocks)


def _balanced_block(text: str, start: int) -> str:
    brace = text.find("{", start)
    if brace < 0:
        end = text.find("\n", start)
        return text[start : len(text) if end < 0 else end]
    depth = 0
    quote: str | None = None
    escaped = False
    for index in range(brace, len(text)):
        char = text[index]
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in {"'", '"', "`"}:
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return text[start:]


def _declarations(script: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = defaultdict(list)
    pattern = re.compile(
        r"\b(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\b"
        r"|\b(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*="
    )
    for match in pattern.finditer(script):
        name = match.group(1) or match.group(2)
        result[name].append(_balanced_block(script, match.start()))
    return dict(result)


def _imports(script: str) -> dict[str, tuple[str, str]]:
    result: dict[str, tuple[str, str]] = {}
    pattern = re.compile(r"\bimport\s+(.+?)\s+from\s+['\"]([^'\"]+)['\"]", re.DOTALL)
    for match in pattern.finditer(script):
        clause = " ".join(match.group(1).split())
        module = match.group(2)
        if clause.startswith("type "):
            continue
        default_part = clause.split(",", 1)[0].strip()
        if re.fullmatch(r"[A-Za-z_$][\w$]*", default_part):
            result[default_part] = (module, "default")
        named = re.search(r"\{(.*?)\}", clause)
        if named:
            for part in named.group(1).split(","):
                item = part.strip()
                if not item or item.startswith("type "):
                    continue
                pieces = re.split(r"\s+as\s+", item)
                imported = pieces[0].strip()
                local = pieces[-1].strip()
                if re.fullmatch(r"[A-Za-z_$][\w$]*", local):
                    result[local] = (module, imported)
        namespace = re.search(r"\*\s+as\s+([A-Za-z_$][\w$]*)", clause)
        if namespace:
            result[namespace.group(1)] = (module, "*")
    return result


@functools.lru_cache(maxsize=None)
def _resolve_module(importer: Path, module: str, repo_root: Path) -> Path | None:
    if module.startswith("@/"):
        base = repo_root / "web/src" / module[2:]
    elif module.startswith("."):
        base = importer.parent / module
    else:
        return None
    candidates = [base]
    if not base.suffix:
        candidates.extend(
            [
                base.with_suffix(".ts"),
                base.with_suffix(".vue"),
                base.with_suffix(".js"),
                base / "index.ts",
                base / "index.js",
            ]
        )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


class FrontendTracer:
    """Conservative symbol tracer for Vue/TS handlers.

    It follows named local declarations and imported functions.  Ambiguous
    declarations remain reported instead of selecting one arbitrarily.
    """

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self._cache: dict[Path, tuple[str, dict[str, list[str]], dict[str, tuple[str, str]]]] = {}
        self._trace_cache: dict[tuple[Any, ...], dict[str, Any]] = {}

    def parse(self, path: Path) -> tuple[str, dict[str, list[str]], dict[str, tuple[str, str]]]:
        path = path.resolve()
        if path not in self._cache:
            source = path.read_text(encoding="utf-8")
            script = _script_text(source) if path.suffix == ".vue" else source
            self._cache[path] = (script, _declarations(script), _imports(script))
        return self._cache[path]

    def trace(self, source_path: Path, expressions: Sequence[str]) -> dict[str, Any]:
        seed_endpoints = sorted(
            {
                endpoint
                for expression in expressions
                for endpoint in re.findall(r"['\"](/[^'\"]+)['\"]", expression)
            }
        )
        seed_identifiers = sorted(
            set().union(*(_identifiers(expression) for expression in expressions))
            if expressions
            else set()
        )
        seed_pairs = sorted(
            {pair for expression in expressions for pair in _property_pairs(expression)}
        )
        seed_emitted = any(re.search(r"\bemit\s*\(", expression) for expression in expressions)
        cache_key = (
            source_path.resolve(),
            tuple(seed_identifiers),
            tuple(seed_pairs),
            tuple(seed_endpoints),
            seed_emitted,
        )
        cached = self._trace_cache.get(cache_key)
        if cached is not None:
            return cached

        references: set[str] = set()
        endpoints: set[str] = set(seed_endpoints)
        browser_effects: set[str] = set()
        unresolved: set[str] = set()
        ambiguous: set[str] = set()
        emitted = seed_emitted
        queue: deque[tuple[Path, str, str | None]] = deque()
        seen: set[tuple[Path, str]] = set()

        for root, prop in seed_pairs:
            queue.append((source_path, root, prop))
        for identifier in seed_identifiers:
            queue.append((source_path, identifier, None))

        steps = 0
        # A bounded graph walk is part of the evidence contract: large view
        # modules can contain thousands of mutually-referencing presentation
        # helpers.  Thirty-two symbol expansions are enough to cross the
        # normal handler -> store/API seam; anything deeper is reported as a
        # truncated (therefore incomplete) proof instead of consuming
        # unbounded audit time or guessing a terminal consumer.
        while queue and steps < 32:
            path, symbol, requested_property = queue.popleft()
            key = (path.resolve(), f"{symbol}.{requested_property or ''}")
            if key in seen:
                continue
            seen.add(key)
            steps += 1
            try:
                script, declarations, imports = self.parse(path)
            except (OSError, UnicodeError):
                unresolved.add(f"{self._label(path)}::{symbol}")
                continue

            if symbol in imports:
                module, imported = imports[symbol]
                target = _resolve_module(path, module, self.repo_root)
                if target is None:
                    references.add(f"package:{module}::{imported}")
                    continue
                target_symbol = requested_property or (
                    symbol if imported == "default" else imported
                )
                references.add(f"{self._label(target)}::{target_symbol}")
                queue.append((target, target_symbol, None))
                continue

            candidates = declarations.get(symbol, [])
            if not candidates:
                if symbol not in KNOWN_GLOBALS:
                    unresolved.add(f"{self._label(path)}::{symbol}")
                continue
            if len(candidates) > 1:
                ambiguous.add(f"{self._label(path)}::{symbol}")
                continue
            snippet = candidates[0]
            references.add(f"{self._label(path)}::{symbol}")
            endpoints.update(re.findall(r"['\"](/[^'\"]+)['\"]", snippet))
            emitted = emitted or bool(re.search(r"\bemit\s*\(", snippet))
            for token in (
                "localStorage",
                "sessionStorage",
                "navigator.clipboard",
                "URL.createObjectURL",
                "fetch",
            ):
                if token in snippet:
                    browser_effects.add(token)

            # Resolve object.method where object was created by a composable or
            # Pinia hook without expanding the entire store declaration.
            for root, prop in _property_pairs(snippet):
                root_candidates = declarations.get(root, [])
                bridged = False
                if len(root_candidates) == 1:
                    initializer = root_candidates[0]
                    hook = re.search(r"\b(use[A-Z][A-Za-z0-9_$]*)\s*\(", initializer)
                    if hook and hook.group(1) in imports:
                        module, _imported = imports[hook.group(1)]
                        target = _resolve_module(path, module, self.repo_root)
                        if target is not None:
                            references.add(f"{self._label(target)}::{prop}")
                            queue.append((target, prop, None))
                            bridged = True
                if not bridged:
                    queue.append((path, root, prop))

            for identifier in sorted(_identifiers(snippet)):
                if identifier == symbol:
                    continue
                if identifier in declarations or identifier in imports:
                    queue.append((path, identifier, None))

        domains = _domains_from_trace(references, endpoints, browser_effects)
        result = {
            "references": sorted(references),
            "endpoints": sorted(endpoints),
            "browser_effects": sorted(browser_effects),
            "sink_domains": sorted(domains),
            "emits_to_parent": emitted,
            "unresolved_symbols": sorted(unresolved),
            "ambiguous_symbols": sorted(ambiguous),
            "trace_truncated": bool(queue),
        }
        self._trace_cache[cache_key] = result
        return result

    def _label(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.repo_root).as_posix()
        except ValueError:
            return str(path)


def _domains_from_trace(
    references: Iterable[str], endpoints: Iterable[str], browser_effects: Iterable[str]
) -> set[str]:
    joined = "\n".join([*references, *endpoints]).lower()
    domains: set[str] = set()
    if references:
        domains.add("ui")
    if any(
        token in joined
        for token in (
            "web/src/api/sim",
            "web/src/stores/usesimstore",
            "/runs",
            "/simulate",
            "monte-carlo",
            "compile-to-sim",
            "wasm",
        )
    ):
        domains.add("simulation")
    if any(
        token in joined
        for token in (
            "web/src/api/burn",
            "web/src/api/hardware",
            "web/src/api/gcs",
            "web/src/api/calibration",
            "/burn",
            "/flash",
            "/firmware",
            "/upload",
            "/commands",
            "/preflight",
            "/calibration",
        )
    ):
        domains.add("flight")
    if any(
        token in joined
        for token in (
            "web/src/api/vehicles",
            "web/src/api/simulationScenarios",
            "web/src/api/scenarios",
            "web/src/api/landmarks",
            "/vehicles",
            "/missions",
            "/scenarios",
            "/landmarks",
        )
    ):
        domains.add("authoring")
    if endpoints or browser_effects:
        domains.add("external")
    return domains


def _registry_entries(document: Any, name: str) -> list[Mapping[str, Any]]:
    if not isinstance(document, Mapping) or not isinstance(document.get("entries"), list):
        raise ValueError(f"{name} must contain an entries list")
    entries = document["entries"]
    if any(not isinstance(entry, Mapping) for entry in entries):
        raise ValueError(f"{name} entries must be mappings")
    return list(entries)


def _ui_ref_parts(value: Any) -> tuple[str, str]:
    first = next((line.strip() for line in str(value or "").splitlines() if line.strip()), "")
    match = re.match(r"^(.*?\.(?:vue|ts|js))(?:\s*(?:::|:)\s*(.*))?$", first)
    if not match:
        return first, ""
    return match.group(1), (match.group(2) or "").strip()


def _control_terms(definition: Mapping[str, Any], classification: Mapping[str, Any]) -> set[str]:
    selector = definition.get("selector") if isinstance(definition.get("selector"), Mapping) else {}
    values: list[Any] = [
        classification.get("semantic_key"),
        selector.get("value"),
        selector.get("name"),
    ]
    values.extend(
        event.get("expression")
        for event in definition.get("events", [])
        if isinstance(event, Mapping)
    )
    values.extend(
        model.get("expression")
        for model in definition.get("models", [])
        if isinstance(model, Mapping)
    )
    return set().union(*(_split_terms(value) for value in values))


def _control_identifiers(definition: Mapping[str, Any]) -> set[str]:
    expressions = [
        str(event.get("expression", ""))
        for event in definition.get("events", [])
        if isinstance(event, Mapping)
    ]
    expressions.extend(
        str(model.get("expression", ""))
        for model in definition.get("models", [])
        if isinstance(model, Mapping)
    )
    return (
        set().union(*(_identifiers(expression) for expression in expressions))
        if expressions
        else set()
    )


def _entry_terms(entry: Mapping[str, Any], fields: Sequence[str]) -> set[str]:
    field_key = tuple(fields)
    key = (id(entry), field_key)
    cached = _ENTRY_TERM_CACHE.get(key)
    if cached is not None and cached[0] is entry:
        return cached[1]
    terms = _split_terms(" ".join(str(entry.get(field, "")) for field in fields))
    _ENTRY_TERM_CACHE[key] = (entry, terms)
    return terms


def _match_runtime_entries(
    definition: Mapping[str, Any],
    classification: Mapping[str, Any],
    entries_by_source: Mapping[str, Sequence[Mapping[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    terms = _control_terms(definition, classification)
    identifiers = _control_identifiers(definition)
    selector = definition.get("selector") if isinstance(definition.get("selector"), Mapping) else {}
    selector_value = str(selector.get("value", ""))
    selector_norm = re.sub(r"[^a-z0-9]", "", selector_value.lower())
    field_keys: set[str] = set()
    for model in definition.get("models", []):
        if isinstance(model, Mapping):
            expression = str(model.get("expression", ""))
            leaf = re.findall(r"[A-Za-z_$][\w$]*", expression)
            if leaf:
                field_keys.add(leaf[-1].lower())
    for event in definition.get("events", []):
        if not isinstance(event, Mapping):
            continue
        expression = str(event.get("expression", ""))
        field_keys.update(
            token.lower()
            for token in re.findall(r"['\"]([A-Za-z][A-Za-z0-9_:-]{2,})['\"]", expression)
        )
        field_keys.update(
            token.lower() for token in re.findall(r"\b([A-Za-z][A-Za-z0-9_$]*)\s*:", expression)
        )
    field_keys -= {"name", "value", "enabled", "selected", "open", "close", "mode", "type", "index"}
    exact: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for entry in entries_by_source.get(str(definition.get("source")), []):
        _path, anchor = _ui_ref_parts(entry.get("ui_location"))
        entry_terms = _entry_terms(entry, ("id", "ui_location", "wire_field"))
        overlap = sorted(terms & entry_terms)
        anchor_identifiers = _identifiers(anchor)
        exact_anchor = bool(
            (anchor_identifiers & identifiers)
            - {"patch", "update", "set", "save", "onChange", "onInput", "emit"}
        )
        entry_id_norm = re.sub(r"[^a-z0-9]", "", str(entry.get("id", "")).lower())
        exact_selector = len(selector_norm) >= 8 and selector_norm in entry_id_norm
        wire_terms = _split_terms(entry.get("wire_field", ""))
        exact_field = bool(field_keys & wire_terms)
        record = {
            "id": str(entry.get("id", "")),
            "status": str(entry.get("status", "")),
            "wire_field": str(entry.get("wire_field", "")),
            "runtime_consumer": str(entry.get("runtime_consumer", "")),
            "match_terms": overlap,
            "match_reason": (
                "handler_or_model_anchor"
                if exact_anchor
                else "selector_matches_registry_id"
                if exact_selector
                else "model_or_emitted_field_matches_wire"
                if exact_field
                else "source_only_candidate"
            ),
        }
        if "board_payload_ids" in entry:
            record["board_payload_ids"] = entry.get("board_payload_ids")
        if exact_anchor or exact_selector or exact_field:
            exact.append(record)
        else:
            candidates.append(record)
    return sorted(exact, key=lambda item: item["id"]), sorted(
        candidates, key=lambda item: item["id"]
    )


def _join_registry(
    seed_text: str,
    entries: Sequence[Mapping[str, Any]],
    text_fields: Sequence[str],
    *,
    terminal_statuses: frozenset[str],
) -> list[dict[str, Any]]:
    seed_terms = _split_terms(seed_text)
    matches: list[dict[str, Any]] = []
    for entry in entries:
        overlap = sorted(seed_terms & _entry_terms(entry, text_fields))
        if len(overlap) < 2:
            continue
        status = str(entry.get("status", ""))
        matches.append(
            {
                "id": str(entry.get("id", "")),
                "status": status,
                "terminal": status in terminal_statuses,
                "match_terms": overlap,
            }
        )
    return sorted(matches, key=lambda item: item["id"])


def _reviewed_board_payload_matches(
    runtime_matches: Sequence[Mapping[str, Any]],
    board_entries: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]] | None, list[str]]:
    """Resolve explicit runtime→board pointers, falling back only when absent."""

    declared = [match for match in runtime_matches if "board_payload_ids" in match]
    if not declared:
        return None, []

    requested_ids: set[str] = set()
    issues: list[str] = []
    for match in declared:
        runtime_id = str(match.get("id", ""))
        raw_ids = match.get("board_payload_ids")
        if (
            not isinstance(raw_ids, list)
            or not raw_ids
            or any(not isinstance(value, str) or not value.strip() for value in raw_ids)
        ):
            issues.append(
                f"runtime_reach:{runtime_id}:board_payload_ids_must_be_nonempty_strings"
            )
            continue
        requested_ids.update(raw_ids)

    board_by_id = {str(entry.get("id", "")): entry for entry in board_entries}
    matches: list[dict[str, Any]] = []
    for board_id in sorted(requested_ids):
        entry = board_by_id.get(board_id)
        if entry is None:
            issues.append(f"board_payload_reference_missing:{board_id}")
            continue
        status = str(entry.get("status", ""))
        matches.append(
            {
                "id": board_id,
                "status": status,
                "terminal": status == "wired",
                "match_terms": ["reviewed_exact_reference"],
            }
        )
    return matches, sorted(set(issues))


def _digest_strings(values: Sequence[str]) -> str:
    return _sha256_bytes("\n".join(sorted(values)).encode("utf-8"))


def _bounded_strings(values: Sequence[str], limit: int = 6) -> dict[str, Any]:
    ordered = sorted(set(values))
    return {
        "count": len(ordered),
        "sample": ordered[:limit],
        "sha256": _digest_strings(ordered),
        "truncated": len(ordered) > limit,
    }


def _compact_trace(trace: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "references": _bounded_strings(list(trace.get("references", []))),
        "endpoints": sorted(set(trace.get("endpoints", []))),
        "browser_effects": sorted(set(trace.get("browser_effects", []))),
        "sink_domains": sorted(set(trace.get("sink_domains", []))),
        "emits_to_parent": trace.get("emits_to_parent") is True,
        "unresolved_symbols": _bounded_strings(list(trace.get("unresolved_symbols", [])), 8),
        "ambiguous_symbols": _bounded_strings(list(trace.get("ambiguous_symbols", [])), 8),
        "trace_truncated": trace.get("trace_truncated") is True,
    }


def _compact_runtime_matches(
    matches: Sequence[Mapping[str, Any]], limit: int = 6
) -> dict[str, Any]:
    compact = [
        {
            "id": str(match.get("id", "")),
            "status": str(match.get("status", "")),
            "match_reason": str(match.get("match_reason", "")),
        }
        for match in matches
    ]
    compact.sort(key=lambda item: item["id"])
    ids = [item["id"] for item in compact]
    return {
        "count": len(compact),
        "matches": compact[:limit],
        "ids_sha256": _digest_strings(ids),
        "truncated": len(compact) > limit,
    }


def _compact_candidates(matches: Sequence[Mapping[str, Any]], limit: int = 8) -> dict[str, Any]:
    ids = sorted({str(match.get("id", "")) for match in matches})
    return {
        "count": len(ids),
        "sample_ids": ids[:limit],
        "ids_sha256": _digest_strings(ids),
        "truncated": len(ids) > limit,
    }


def _compact_join_matches(matches: Sequence[Mapping[str, Any]], limit: int = 5) -> dict[str, Any]:
    ordered = sorted(matches, key=lambda item: str(item.get("id", "")))
    ids = [str(item.get("id", "")) for item in ordered]
    return {
        "count": len(ordered),
        "matches": [
            {
                "id": str(item.get("id", "")),
                "status": str(item.get("status", "")),
                "terminal": item.get("terminal") is True,
            }
            for item in ordered[:limit]
        ],
        "ids_sha256": _digest_strings(ids),
        "truncated": len(ordered) > limit,
    }


def _implicit_trigger(
    definition: Mapping[str, Any], source_text: str, child_counts: Mapping[str, int]
) -> tuple[str | None, str | None]:
    kind = str(definition.get("kind", ""))
    if kind == "disclosure_toggle":
        return "intrinsic_disclosure", "HTML details/summary state transition"
    if kind == "link":
        return "intrinsic_link", "href/router-link navigation"
    if kind == "component_binding" and child_counts.get(str(definition.get("tag", "")), 0) > 0:
        return (
            "child_component",
            f"{child_counts[str(definition.get('tag'))]} child control definition(s)",
        )
    try:
        line = int(definition.get("line", 0))
    except (TypeError, ValueError):
        line = 0
    before = "\n".join(source_text.splitlines()[: max(line, 0)])
    lines = source_text.splitlines()
    start_index = max(0, min(len(lines) - 1, line - 1)) if lines else 0
    opening_parts: list[str] = []
    for candidate in lines[start_index : start_index + 24]:
        opening_parts.append(candidate)
        if ">" in candidate:
            break
    opening_tag = "\n".join(opening_parts)
    if re.search(r"(?:^|\s)(?:readonly|aria-readonly\s*=\s*['\"]true['\"])", opening_tag):
        return "non_interactive_readonly", "readonly input is display, not an operator command"
    if re.search(
        r"\btabindex\s*=|\brole\s*=\s*['\"](?:tablist|application|region)['\"]", opening_tag
    ):
        return "intrinsic_focus_surface", "native focus/scroll surface"
    if kind in {"button", "numeric_field", "text_field"}:
        open_form = before.rfind("<form")
        close_form = before.rfind("</form")
        if open_form > close_form:
            tag_end = before.find(">", open_form)
            opening = before[open_form : tag_end + 1 if tag_end >= 0 else len(before)]
            submit = re.search(r"@submit(?:\.[\w-]+)*\s*=\s*['\"]([^'\"]+)", opening)
            if submit:
                return "form_submission", submit.group(1)
    selector = definition.get("selector") if isinstance(definition.get("selector"), Mapping) else {}
    selector_value = str(selector.get("value", ""))
    script = _script_text(source_text)
    if selector_value and selector_value in script:
        return "indirect_dom_reference", selector_value
    return None, None


def _trigger_and_expressions(
    definition: Mapping[str, Any], source_text: str, child_counts: Mapping[str, int]
) -> tuple[dict[str, Any], list[str]]:
    expressions: list[str] = []
    proofs: list[dict[str, str]] = []
    for event in definition.get("events", []):
        if not isinstance(event, Mapping):
            continue
        expression = str(event.get("expression", "")).strip()
        if expression:
            expressions.append(expression)
            proofs.append(
                {
                    "kind": "event_binding",
                    "name": str(event.get("name", "")),
                    "expression": expression,
                }
            )
    for model in definition.get("models", []):
        if not isinstance(model, Mapping):
            continue
        expression = str(model.get("expression", "")).strip()
        if expression:
            expressions.append(expression)
            proofs.append(
                {
                    "kind": "model_binding",
                    "name": str(model.get("argument", "modelValue")),
                    "expression": expression,
                }
            )
    if not proofs:
        kind, detail = _implicit_trigger(definition, source_text, child_counts)
        if kind:
            proofs.append(
                {
                    "kind": kind,
                    "name": str(definition.get("tag", "")),
                    "expression": str(detail or ""),
                }
            )
            if kind == "form_submission" and detail:
                expressions.append(detail)
    return {
        "status": "resolved" if proofs else "missing",
        "proofs": proofs,
    }, expressions


def _runtime_domains(matches: Sequence[Mapping[str, Any]]) -> set[str]:
    domains: set[str] = set()
    for match in matches:
        text = f"{match.get('wire_field', '')}\n{match.get('runtime_consumer', '')}".lower()
        if any(token in text for token in ("design_time", "design-only", "documentation only")):
            domains.add("authoring")
        if any(
            token in text
            for token in ("core_cpp/src/sim", "simulator", "run pipeline", "closed_loop", "wasm")
        ):
            domains.add("simulation")
        if any(
            token in text
            for token in ("embedded/", "flight_bindings", "board", "firmware", "flash")
        ):
            domains.add("flight")
        if any(token in text for token in ("persist", "signed", "draft", "workflow", "catalog")):
            domains.add("authoring")
        if any(token in text for token in ("endpoint", "api/", "download", "file", "clipboard")):
            domains.add("external")
    return domains


def _verdict(
    scope: str,
    trigger: Mapping[str, Any],
    trace: Mapping[str, Any],
    runtime_matches: Sequence[Mapping[str, Any]],
    board_matches: Sequence[Mapping[str, Any]],
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    if trigger.get("status") != "resolved":
        return "orphan", ["no_interaction_or_inherited_trigger"]

    trace_domains = set(trace.get("sink_domains", []))
    terminal_runtime = [match for match in runtime_matches if match.get("status") == "wired"]
    runtime_domains = _runtime_domains(terminal_runtime)
    domains = trace_domains | runtime_domains
    terminal_board = any(match.get("terminal") for match in board_matches)

    if trace.get("trace_truncated"):
        reasons.append("frontend_trace_truncated")
    if trace.get("ambiguous_symbols"):
        reasons.append("ambiguous_frontend_symbol")

    proof_kinds = {
        str(proof.get("kind", ""))
        for proof in trigger.get("proofs", [])
        if isinstance(proof, Mapping)
    }
    if "non_interactive_readonly" in proof_kinds:
        if scope in RUNTIME_SCOPES or scope in {"external_side_effect", "authoring_only"}:
            return "wrong_consumer", ["readonly_display_classified_as_operator_effect"]
        return "non_interference_proven", ["readonly_display_has_no_command_path"]

    if scope == "ui_only":
        terminal_forbidden = runtime_domains & {"simulation", "flight"}
        if terminal_forbidden:
            return "wrong_consumer", [
                f"ui_only_exact_runtime_reaches_{'+'.join(sorted(terminal_forbidden))}"
            ]
        if domains & {"simulation", "flight", "authoring"}:
            return "partial", ["ui_runtime_non_interference_requires_dataflow_review"]
        external_api = bool(trace.get("endpoints")) or any(
            str(ref).startswith("web/src/api/") for ref in trace.get("references", [])
        )
        if external_api:
            return "partial", ["ui_only_reaches_external_api_review_required"]
        if trace.get("emits_to_parent") or trace.get("unresolved_symbols"):
            return "partial", ["ui_transition_resolved_but_non_interference_open"]
        return "non_interference_proven", ["local_ui_transition_without_runtime_sink"]

    if scope == "authoring_only":
        if runtime_domains & {"simulation", "flight"}:
            return "wrong_consumer", ["authoring_only_reaches_runtime_domain"]
        if terminal_runtime and "authoring" in domains:
            return "non_interference_proven", ["authoring_consumer_and_runtime_non_interference"]
        if "authoring" in domains or "external" in domains:
            return "partial", ["authoring_frontend_reach_without_reviewed_terminal_contract"]
        return "partial", ["authoring_terminal_consumer_unproven"]

    if scope == "external_side_effect":
        if "external" in domains or terminal_runtime:
            return "wired", ["external_endpoint_or_durable_sink_reached_structurally"]
        return "partial", ["external_terminal_sink_unproven"]

    if scope == "simulation":
        if "flight" in runtime_domains and "simulation" not in runtime_domains:
            return "wrong_consumer", ["simulation_control_reaches_flight_only"]
        if "simulation" in domains and terminal_runtime:
            return "wired", ["simulation_hot_path_reached_structurally"]
        return "partial", ["simulation_hot_path_chain_incomplete"]

    if scope == "flight":
        if "simulation" in runtime_domains and "flight" not in runtime_domains:
            return "wrong_consumer", ["flight_control_reaches_simulation_only"]
        if "flight" in domains and terminal_runtime and terminal_board:
            return "wired", ["flight_consumer_and_board_payload_reached_structurally"]
        if "flight" in domains and terminal_runtime:
            return "partial", ["flight_frontend_consumer_reached_but_board_payload_unproven"]
        return "partial", ["flight_hot_path_chain_incomplete"]

    if scope == "simulation_and_flight":
        has_sim = "simulation" in domains
        has_flight = "flight" in domains and terminal_board
        if has_sim and has_flight and terminal_runtime:
            return "wired", ["simulation_and_board_paths_reached_structurally"]
        missing = []
        if not has_sim:
            missing.append("simulation")
        if not has_flight:
            missing.append("board")
        return "partial", [f"shared_configuration_missing_{'+'.join(missing)}_reach"]

    return "partial", ["unsupported_scope"]


def build_structural_reach(
    *,
    repo_root: Path = REPO_ROOT,
    inventory: Any | None = None,
    classification: Any | None = None,
    runtime_reach: Any | None = None,
    influence: Any | None = None,
    board_payload: Any | None = None,
    pipeline: Any | None = None,
) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    inventory = _load_yaml(INVENTORY_PATH) if inventory is None else inventory
    classification = _load_yaml(CLASSIFICATION_PATH) if classification is None else classification
    runtime_reach = _load_yaml(RUNTIME_REACH_PATH) if runtime_reach is None else runtime_reach
    influence = _load_yaml(INFLUENCE_PATH) if influence is None else influence
    board_payload = _load_yaml(BOARD_PAYLOAD_PATH) if board_payload is None else board_payload
    pipeline = _load_yaml(PIPELINE_PATH) if pipeline is None else pipeline

    if (
        not isinstance(inventory, Mapping)
        or inventory.get("registry_type") != "generated_ui_control_inventory"
    ):
        raise ValueError("inventory must be a generated_ui_control_inventory mapping")
    if (
        not isinstance(classification, Mapping)
        or classification.get("registry_type") != "generated_ui_control_classification"
    ):
        raise ValueError("classification must be a generated_ui_control_classification mapping")
    definitions = inventory.get("definitions")
    instances = inventory.get("instances")
    classifications = classification.get("definition_classifications")
    if (
        not isinstance(definitions, list)
        or not isinstance(instances, list)
        or not isinstance(classifications, list)
    ):
        raise ValueError("inventory/classification lists are missing")

    class_by_id = {
        str(item.get("definition_id")): item
        for item in classifications
        if isinstance(item, Mapping) and item.get("definition_id")
    }
    if len(class_by_id) != len(classifications):
        errors.append("classification contains a missing or duplicate definition_id")

    runtime_entries = _registry_entries(runtime_reach, "UI_RUNTIME_REACH")
    influence_entries = _registry_entries(influence, "INPUT_INFLUENCE_REGISTRY")
    board_entries = _registry_entries(board_payload, "BOARD_PAYLOAD_INVENTORY")
    pipeline_entries = _registry_entries(pipeline, "PIPELINE_EQUIVALENCE_REGISTRY")
    runtime_by_source: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for entry in runtime_entries:
        source, _anchor = _ui_ref_parts(entry.get("ui_location"))
        runtime_by_source[source].append(entry)

    child_counts: Counter[str] = Counter()
    for definition in definitions:
        if isinstance(definition, Mapping):
            child_counts[Path(str(definition.get("source", ""))).stem] += 1

    tracer = FrontendTracer(repo_root)
    definition_rows: list[dict[str, Any]] = []
    for definition in definitions:
        if not isinstance(definition, Mapping):
            errors.append("inventory definition is not a mapping")
            continue
        definition_id = str(definition.get("id", ""))
        semantic = class_by_id.get(definition_id)
        if semantic is None:
            errors.append(f"definition {definition_id} has no semantic classification")
            continue
        source_label = str(definition.get("source", ""))
        source_path = repo_root / source_label
        if not source_path.is_file():
            errors.append(f"definition {definition_id} source missing: {source_label}")
            continue
        source_text = source_path.read_text(encoding="utf-8")
        trigger, expressions = _trigger_and_expressions(definition, source_text, child_counts)
        trace = (
            tracer.trace(source_path, expressions)
            if expressions
            else {
                "references": [],
                "endpoints": [],
                "browser_effects": [],
                "sink_domains": ["ui"] if trigger.get("status") == "resolved" else [],
                "emits_to_parent": False,
                "unresolved_symbols": [],
                "ambiguous_symbols": [],
                "trace_truncated": False,
            }
        )
        exact_runtime, runtime_candidates = _match_runtime_entries(
            definition, semantic, runtime_by_source
        )
        scope = str(semantic.get("effect_scope", ""))
        # A board/behavior join is meaningful only after the UI control has an
        # exact runtime wire.  Feeding the whole frontend trace into this join
        # creates false matches through broad words such as vehicle/mission.
        if exact_runtime:
            seed_text = "\n".join(
                [
                    str(semantic.get("semantic_key", "")),
                    *(str(item.get("wire_field", "")) for item in exact_runtime),
                    *(str(item.get("runtime_consumer", "")) for item in exact_runtime),
                ]
            )
            if scope in {"flight", "simulation_and_flight"}:
                reviewed_board_matches, board_reference_issues = (
                    _reviewed_board_payload_matches(exact_runtime, board_entries)
                )
                errors.extend(board_reference_issues)
                board_matches = (
                    reviewed_board_matches
                    if reviewed_board_matches is not None
                    else _join_registry(
                        seed_text,
                        board_entries,
                        (
                            "id",
                            "item",
                            "server_source",
                            "wire_mechanism",
                            "on_board_parser",
                        ),
                        terminal_statuses=frozenset({"wired"}),
                    )
                )
                pipeline_matches = _join_registry(
                    seed_text,
                    pipeline_entries,
                    (
                        "id",
                        "audience_field",
                        "covered_fields",
                        "covered_prefixes",
                        "observable",
                        "notes",
                    ),
                    terminal_statuses=frozenset({"wired"}),
                )
            else:
                board_matches = []
                pipeline_matches = []
            if scope in RUNTIME_SCOPES:
                influence_matches = _join_registry(
                    seed_text,
                    influence_entries,
                    ("id", "field", "observable_kpi", "baseline_scenario"),
                    terminal_statuses=frozenset({"wired"}),
                )
            else:
                influence_matches = []
        else:
            board_matches = []
            pipeline_matches = []
            influence_matches = []
        status, reasons = _verdict(scope, trigger, trace, exact_runtime, board_matches)
        if status not in STATUS_VALUES:
            errors.append(f"definition {definition_id} produced invalid status {status}")
        definition_rows.append(
            {
                "definition_id": definition_id,
                "source": source_label,
                "line": int(definition.get("line", 0)),
                "kind": str(definition.get("kind", "")),
                "effect_scope": scope,
                "semantic_key": str(semantic.get("semantic_key", "")),
                "trigger": trigger,
                "frontend_trace": _compact_trace(trace),
                "runtime_reach": {
                    "exact_refs": _compact_runtime_matches(exact_runtime),
                    "source_only_candidates": _compact_candidates(runtime_candidates),
                },
                "board_payload_refs": _compact_join_matches(board_matches),
                "pipeline_equivalence_refs": _compact_join_matches(pipeline_matches),
                "future_correctness_refs": _compact_join_matches(influence_matches),
                "status": status,
                "reason_codes": reasons,
                "verification_boundary": "structural_only_not_behavioral_correctness",
            }
        )

    row_by_id = {row["definition_id"]: row for row in definition_rows}
    instance_rows: list[dict[str, Any]] = []
    for instance in instances:
        if not isinstance(instance, Mapping):
            errors.append("inventory instance is not a mapping")
            continue
        definition_id = str(instance.get("definition_id", ""))
        row = row_by_id.get(definition_id)
        if row is None:
            errors.append(
                f"instance {instance.get('id')} references unknown definition {definition_id}"
            )
            continue
        instance_rows.append(
            {
                "instance_id": str(instance.get("id", "")),
                "definition_id": definition_id,
                "route_context": str(instance.get("route_context", "")),
                "dynamic_family": instance.get("dynamic_family") is True,
                "status": row["status"],
                "effect_scope": row["effect_scope"],
            }
        )

    definition_status = Counter(row["status"] for row in definition_rows)
    instance_status = Counter(row["status"] for row in instance_rows)
    by_scope_status: dict[str, Counter[str]] = defaultdict(Counter)
    for row in instance_rows:
        by_scope_status[row["effect_scope"]][row["status"]] += 1
    summary = {
        "definitions": len(definition_rows),
        "instances": len(instance_rows),
        "definitions_by_status": dict(sorted(definition_status.items())),
        "instances_by_status": dict(sorted(instance_status.items())),
        "instances_by_scope_and_status": {
            scope: dict(sorted(counts.items())) for scope, counts in sorted(by_scope_status.items())
        },
        "complete_instances": sum(instance_status[status] for status in COMPLETE_STATUSES),
        "incomplete_instances": sum(
            count for status, count in instance_status.items() if status not in COMPLETE_STATUSES
        ),
        "errors": len(errors),
        "classification_is_not_correctness": True,
        "structural_reach_is_not_behavioral_correctness": True,
    }
    source_hashes = {
        "inventory_sha256": str(inventory.get("inventory_sha256", "")),
        "classification_sha256": str(classification.get("classification_sha256", "")),
        "runtime_reach_sha256": _semantic_sha(runtime_reach),
        "input_influence_sha256": _semantic_sha(influence),
        "board_payload_sha256": _semantic_sha(board_payload),
        "pipeline_equivalence_sha256": _semantic_sha(pipeline),
    }
    document: dict[str, Any] = {
        "schema_version": 1,
        "registry_type": "generated_ui_control_structural_reach",
        "generator": "tools/build_ui_control_structural_reach.py",
        "source_registries": source_hashes,
        "taxonomy": {
            "status": sorted(STATUS_VALUES),
            "complete_status": sorted(COMPLETE_STATUSES),
            "verification_boundary": ["structural_only_not_behavioral_correctness"],
        },
        "semantics": {
            "exact_runtime_join": "A UI_RUNTIME_REACH entry affects verdict only when source and handler/model semantics match; source-only joins are candidates.",
            "partial": "At least one structural link exists, but the expected terminal consumer is not fully proven.",
            "orphan": "No event/model/intrinsic/form/child trigger could be resolved for the inventoried surface.",
            "wrong_consumer": "The proven sink conflicts with the reviewed semantic scope.",
            "non_interference_proven": "The local UI/authoring transition resolves and the traced graph contains no runtime/external sink.",
            "correctness_deferred": "Magnitude, direction, units, regimes, HIL, and measured-flight correctness belong to later verification parts.",
        },
        "summary": summary,
        "errors": sorted(errors),
        "definition_reach": sorted(definition_rows, key=lambda row: row["definition_id"]),
        "instance_reach": sorted(instance_rows, key=lambda row: row["instance_id"]),
    }
    document["reach_sha256"] = _semantic_sha(document, {"reach_sha256"})
    return document, errors


def _dump_yaml(document: Mapping[str, Any]) -> str:
    dumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)
    return yaml.dump(
        document,
        Dumper=dumper,
        sort_keys=False,
        allow_unicode=True,
        width=120,
    )


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--write", action="store_true")
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--report", action="store_true")
    parser.add_argument("--json", action="store_true", help="emit the complete generated document")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    try:
        document, errors = build_structural_reach()
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    rendered = _dump_yaml(document)
    if args.json:
        print(json.dumps(document, ensure_ascii=False, indent=2))
    elif args.write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"wrote {args.output.relative_to(REPO_ROOT)}")
    elif args.check:
        if not args.output.is_file():
            print(f"ERROR: generated structural reach missing: {args.output}", file=sys.stderr)
            return 1
        if args.output.read_text(encoding="utf-8") != rendered:
            print(
                "ERROR: UI control structural reach is stale; run "
                "`python3 tools/build_ui_control_structural_reach.py --write`.",
                file=sys.stderr,
            )
            return 1
        print(
            "UI structural reach fresh: "
            f"{document['summary']['instances']} instances, "
            f"{document['summary']['complete_instances']} complete, "
            f"{document['summary']['incomplete_instances']} incomplete."
        )
    else:
        print(json.dumps(document["summary"], ensure_ascii=False, indent=2, sort_keys=True))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
