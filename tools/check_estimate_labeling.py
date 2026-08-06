#!/usr/bin/env python3
"""Rule #34 (Approximation Fidelity Contract) — UI estimate-labeling gate.

Companion of ``check_approximation_contract.py``. The contract gate proves the
registry SHAPE is sound; this gate proves an ``advisory_only`` approximation
whose output reaches an operator-facing UI surface (``web/src/...``) is
VISIBLY LABELLED as an estimate — so the operator never reads a design-time
approximation as the realized flight result (Rule #34 / Rule #36).

For every ``decision_class: advisory_only`` entry that has at least one
``web/src/...`` consumer, at least ONE of those (existing) consumer files must
contain an estimate-label marker:
    estimate | advisory | design-time | lower bound | approx | EstimateBadge | ≈

Exit 0 = clean, 1 = an advisory estimate reaches the UI with no label anywhere.

Waiver: add ``estimate_label_waiver: <reason>`` to an entry to skip it.
Founded J-R7.36.3 (closes the Rule #34 enforcement gap).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

REGISTRY = Path("docs/system/APPROXIMATION_REGISTRY.yaml")

# case-insensitive markers that signal "this number is an estimate, not truth"
MARKERS = (
    "estimate",
    "advisory",
    "design-time",
    "lower bound",
    "lower-bound",
    "approx",
    "estimatebadge",
    "\u2248",  # ≈
)

# a web/src UI source path inside a consumer string
_WEB_PATH_RE = re.compile(r"web/src/[\w./\-]+\.(?:vue|ts|js)")


def _web_consumers(consumers) -> list[str]:
    out: list[str] = []
    for c in consumers or []:
        m = _WEB_PATH_RE.search(str(c))
        if m:
            out.append(m.group(0))
    return out


def _has_marker(text: str) -> bool:
    low = text.lower()
    return any(mk in low for mk in MARKERS)


def scan(root: Path) -> list[str]:
    errs: list[str] = []
    path = root / REGISTRY
    if yaml is None:
        return [f"PyYAML unavailable — cannot validate {REGISTRY}"]
    if not path.exists():
        return [f"missing registry: {REGISTRY}"]

    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for e in doc.get("approximations", []) or []:
        if not isinstance(e, dict):
            continue
        eid = e.get("id", "<unknown>")
        if e.get("estimate_label_waiver"):
            continue
        if e.get("decision_class") != "advisory_only":
            continue  # decision_ok_after_parity is governed by the parity test

        web = _web_consumers(e.get("consumers"))
        if not web:
            continue  # no operator-facing UI surface — nothing to label

        existing = [p for p in web if (root / p).exists()]
        if not existing:
            # files all missing — a reachability concern, not this gate's job
            continue
        if not any(_has_marker((root / p).read_text(encoding="utf-8", errors="replace"))
                   for p in existing):
            errs.append(
                f"[{eid}] advisory_only estimate reaches the UI but NO consumer "
                f"carries an estimate label: {existing}"
            )
    return errs


def main() -> int:
    root = Path.cwd()
    errs = scan(root)
    if errs:
        print("FAIL: Rule #34 estimate-labeling violations:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        print(
            f"\n  {len(errs)} unlabelled advisory estimate(s). Add a visible "
            "estimate label\n  (EstimateBadge / 'design-time estimate' / "
            "'advisory' / 'lower bound') to a\n  consumer, or "
            "`estimate_label_waiver: <reason>` to the registry entry.",
            file=sys.stderr,
        )
        return 1
    print("OK: Rule #34 estimate-labeling — every advisory UI estimate is labelled.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
