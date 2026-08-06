#!/usr/bin/env python3
"""Rule #103 gate: a domain fact-surface must be mode-invariant in the UI.

Founding bug (J-RULE103.CATALOG-SURFACE, 2026-07-23): ``CatalogDataStatusPanel``
(catalog aero / propulsion provenance chips — units, references, interpolation
policies, load state, source) was gated ``v-if="showCatalogDataPanel"`` where
``showCatalogDataPanel = computed(() => scenario.currentScenarioMode ===
"catalog-reference")``. The provenance FACTS were therefore hidden in fork /
edit mode. Per the operator's system-wide directive + Rule #103, a domain fact
must appear in EVERY mode; scenario mode may change the available ACTIONS
(edit vs read-only, via ``:editable``), never the VISIBILITY of the fact.

This gate forbids any registered fact-surface component from sitting behind a
visibility guard (``v-if`` / ``v-show`` / ``v-else-if``) that transitively
depends on the scenario-mode discriminator (``currentScenarioMode``).
Visibility must gate on DATA availability (``physicsLineage`` / ``cloneSource``)
only.

Honest scope (Rule #38): this static pass resolves guards declared *directly on
the component tag*, following same-file ``const`` / ``computed`` definitions
transitively. Hiding the component behind a mode-gated *ancestor* wrapper is
deliberately out of this pass's scope — it is caught by the behavioural
mode-invariant mount contract tests (each registered surface must assert it
renders in fork mode), which see the rendered DOM regardless of the hiding
mechanism. The two layers together are the Rule #103 guard.

Registry: ``docs/system/MODE_INVARIANT_SURFACES.yaml``.
Self-tests (Rule #59): ``tools/tests/test_check_mode_invariant_surface.py``.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import yaml


ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "MODE_INVARIANT_SURFACES.yaml"

# Visibility guards a Vue template applies to a component tag.
_VISIBILITY_ATTRS = ("v-if", "v-else-if", "v-show")

# JS reserved words / literals that are never a same-file symbol definition.
_JS_STOPWORDS = frozenset(
    {
        "true",
        "false",
        "null",
        "undefined",
        "return",
        "const",
        "let",
        "var",
        "computed",
        "value",
        "props",
        "typeof",
        "new",
        "this",
    }
)

_IDENT_RE = re.compile(r"[A-Za-z_$][\w$]*")


# ── Vue SFC slicing ───────────────────────────────────────────────────────
def _slice_block(text: str, tag: str) -> str:
    """Return the concatenated inner text of every ``<tag ...>...</tag>`` block."""
    pattern = re.compile(rf"<{tag}\b[^>]*>(.*?)</{tag}>", re.DOTALL | re.IGNORECASE)
    return "\n".join(m.group(1) for m in pattern.finditer(text))


def _scan_balanced_rhs(text: str, eq_index: int) -> str:
    """Return the RHS of an assignment: from just after ``=`` to the ``;`` at
    bracket-depth 0 (quote-aware). Falls back to end-of-text when unterminated."""
    i = eq_index + 1
    depth = 0
    quote: str | None = None
    start = i
    out: List[str] = []
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            out.append(ch)
            if ch == quote and text[i - 1] != "\\":
                quote = None
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ";" and depth == 0:
            break
        out.append(ch)
        i += 1
    _ = start
    return "".join(out)


def build_symbol_bodies(script_text: str) -> Dict[str, str]:
    """Map every ``const NAME = <rhs>`` to its RHS text (quote/bracket aware)."""
    bodies: Dict[str, str] = {}
    for m in re.finditer(r"\bconst\s+([A-Za-z_$][\w$]*)\s*=", script_text):
        name = m.group(1)
        eq_index = m.end() - 1
        bodies[name] = _scan_balanced_rhs(script_text, eq_index)
    return bodies


# ── Component tag + guard extraction ──────────────────────────────────────
def _iter_open_tags(template: str, comp: str) -> List[str]:
    """Return the raw attribute text of every ``<comp ...>`` opening tag."""
    attrs: List[str] = []
    tag_start = re.compile(rf"<{re.escape(comp)}(?=[\s/>])")
    for m in tag_start.finditer(template):
        i = m.end()
        quote: str | None = None
        buf: List[str] = []
        n = len(template)
        while i < n:
            ch = template[i]
            if quote is not None:
                buf.append(ch)
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
                buf.append(ch)
            elif ch == ">":
                break
            else:
                buf.append(ch)
            i += 1
        attrs.append("".join(buf))
    return attrs


def _guard_expressions(attr_text: str) -> List[str]:
    """Extract every visibility-guard expression from a tag's attribute text."""
    guards: List[str] = []
    for attr in _VISIBILITY_ATTRS:
        for q in ('"', "'"):
            pattern = re.compile(rf"{re.escape(attr)}\s*=\s*{q}([^{q}]*){q}")
            guards.extend(m.group(1) for m in pattern.finditer(attr_text))
    return guards


def _identifiers(expr: str) -> List[str]:
    return [
        tok
        for tok in _IDENT_RE.findall(expr)
        if tok not in _JS_STOPWORDS
    ]


def _guard_transitive_text(
    guards: Sequence[str], symbol_bodies: Dict[str, str]
) -> str:
    """Accumulate the guard text plus the bodies of every same-file symbol it
    references, transitively (a small fixpoint over ``const`` definitions)."""
    texts: List[str] = list(guards)
    worklist: List[str] = []
    for g in guards:
        worklist.extend(_identifiers(g))
    seen: set[str] = set()
    while worklist:
        ident = worklist.pop()
        if ident in seen:
            continue
        seen.add(ident)
        body = symbol_bodies.get(ident)
        if body is None:
            continue
        texts.append(body)
        worklist.extend(_identifiers(body))
    return "\n".join(texts)


# ── Registry ──────────────────────────────────────────────────────────────
def load_registry(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"registry not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: registry root must be a mapping")
    return data


def _forbidden_tokens(registry: Dict[str, Any]) -> List[str]:
    tokens = registry.get("forbidden_visibility_tokens")
    if not isinstance(tokens, list) or not tokens:
        raise ValueError(
            "registry: 'forbidden_visibility_tokens' must be a non-empty list"
        )
    return [str(t) for t in tokens]


def _fact_components(registry: Dict[str, Any]) -> List[Dict[str, Any]]:
    comps = registry.get("fact_surface_components")
    if not isinstance(comps, list) or not comps:
        raise ValueError(
            "registry: 'fact_surface_components' must be a non-empty list"
        )
    return comps


# ── Audit ─────────────────────────────────────────────────────────────────
def run_audit(registry_path: Path | None = None) -> Dict[str, Any]:
    reg_path = registry_path or REGISTRY_PATH
    registry = load_registry(reg_path)
    forbidden = _forbidden_tokens(registry)
    comps = _fact_components(registry)
    scan_root = ROOT / str(registry.get("scan_root", "web/src"))

    issues: List[str] = []
    checked_mounts = 0

    # Validate registry component paths + collect names.
    names: List[str] = []
    for entry in comps:
        if not isinstance(entry, dict) or "name" not in entry or "path" not in entry:
            issues.append(
                f"registry: each fact_surface_components entry needs 'name' + 'path': {entry!r}"
            )
            continue
        names.append(str(entry["name"]))
        comp_path = ROOT / str(entry["path"])
        if not comp_path.is_file():
            issues.append(
                f"registry: fact-surface component path does not exist: {entry['path']}"
            )

    vue_files = sorted(scan_root.rglob("*.vue"))
    forbidden_re = {
        tok: re.compile(rf"\b{re.escape(tok)}\b") for tok in forbidden
    }

    for vue in vue_files:
        text = vue.read_text(encoding="utf-8")
        # Cheap prefilter: only parse files that mount a registered component.
        if not any(f"<{name}" in text for name in names):
            continue
        script = _slice_block(text, "script")
        template = _slice_block(text, "template")
        symbol_bodies = build_symbol_bodies(script)
        try:
            rel = vue.relative_to(ROOT).as_posix()
        except ValueError:
            # Scan root outside the repo (Rule #59 self-tests redirect it).
            rel = vue.as_posix()
        for name in names:
            attrs_list = _iter_open_tags(template, name)
            for attr_text in attrs_list:
                checked_mounts += 1
                guards = _guard_expressions(attr_text)
                if not guards:
                    continue
                transitive = _guard_transitive_text(guards, symbol_bodies)
                for tok, rx in forbidden_re.items():
                    if rx.search(transitive):
                        issues.append(
                            f"{rel}: fact-surface <{name}> is gated on scenario "
                            f"mode (guard depends on '{tok}'): {guards!r}. A domain "
                            f"fact must be mode-invariant (Rule #103) — gate "
                            f"visibility on data availability (physicsLineage / "
                            f"cloneSource), and drive editability (not visibility) "
                            f"via ':editable'."
                        )

    return {
        "issues": issues,
        "summary": {
            "fact_surface_components": len(names),
            "forbidden_tokens": forbidden,
            "vue_files_scanned": len(vue_files),
            "guarded_mounts_checked": checked_mounts,
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero when any fact-surface is mode-gated.",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=None,
        help="Override registry path (used by the Rule #59 self-tests).",
    )
    args = parser.parse_args(argv)

    try:
        result = run_audit(args.registry)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Rule #103 mode-invariant-surface gate: ERROR — {exc}", file=sys.stderr)
        return 2

    s = result["summary"]
    issues = result["issues"]
    print(
        f"Rule #103 mode-invariant-surface: {s['fact_surface_components']} "
        f"fact surface(s), {s['guarded_mounts_checked']} guarded mount(s) "
        f"across {s['vue_files_scanned']} .vue file(s), {len(issues)} issue(s)"
    )
    for issue in issues:
        print(f"  ✗ {issue}")
    if issues and args.check:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
