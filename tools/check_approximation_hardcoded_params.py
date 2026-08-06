#!/usr/bin/env python3
"""Rule #72 (Approximation Regime Coverage Discipline) — converse of Rule #34.

Where ``check_approximation_contract.py`` enforces SHAPE on every entry in
``APPROXIMATION_REGISTRY.yaml`` (every registered entry has truth_source,
parity_test, applicable_regimes, etc.), THIS gate enforces the CONVERSE:

  * Every hardcoded physical literal inside a ``core_cpp/src/design/`` solver
    (anything matching ``/*<param_name>=*/<numeric_literal>`` in a function
    call) MUST be DECLARED in the matching registry entry's
    ``hardcoded_design_params`` block — naming the param, its valid regime,
    what happens outside the regime, and the escape hatch (overload /
    envelope / wider sweep ticket).

The SG-8 finding (2026-06-04) was a single ``/*mach=*/0.3`` literal inside
``static_margin.cpp:127-130`` that silently froze the wing branch's CN_α at
the incompressible-Barrowman baseline regardless of the operator's actual
operational Mach. Rule #34 didn't catch it because the entry existed and
was schema-complete; the GAP was that the entry didn't list the hardcoded
internal regime. This gate closes that converse: any new hardcoded design
literal forces the developer to either justify it in the registry or add
an escape (overload / envelope variant).

Checks (exit 1 on any violation):

  1. EVERY ``/*<param>=*/<literal>`` in ``core_cpp/src/design/*.cpp`` is
     accompanied by a registry entry whose ``approx_source`` points to that
     file AND whose ``hardcoded_design_params`` block contains an item
     mentioning the param name (case-insensitive substring match) OR the
     literal value.

  2. EVERY item in any registry entry's ``hardcoded_design_params`` block
     has the required fields: ``param``, ``location``, ``valid_regime``,
     ``outside_regime_behavior``. (Schema completeness.)

  3. Files in ``core_cpp/src/design/`` exempted from check #1 must be listed
     in ``HELPER_ONLY_FILES`` below (helpers consumed only by other design
     solvers, not standalone approximations exposed to operators).

Waivers:

  * ``hardcoded_design_params_waiver: <reason>`` on a registry entry skips
    the per-entry param requirement (use for solvers where the only
    hardcoded literal is a documented dimensional constant, not a regime
    knob).

Founded J-R7.RULE72.1 (closes the SG-8 root-cause + the Rule #34 converse
blind spot for design solvers). Companion of ``check_approximation_contract.py``
(same exit-code contract).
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
DESIGN_DIR = Path("core_cpp/src/design")

# Matches `/*<param_name>=*/<literal_number>` (the canonical JIHAD comment
# style for hardcoded design parameters). Captures the param name and the
# literal value.
_HARDCODED_PARAM_RE = re.compile(
    r"/\*\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\*/\s*(-?[\d.]+)"
)

# Helper-only files that don't host top-level operator-facing approximations.
# These are consumed by other design solvers via #include + the parent
# solver's registry entry covers them transitively.
HELPER_ONLY_FILES: set[str] = {
    # Add helper-only paths here when needed. Empty by default — every
    # design/*.cpp is treated as a solver until proven otherwise.
}

# Mandatory fields for each `hardcoded_design_params` item.
PARAM_REQUIRED_FIELDS = ("param", "location", "valid_regime",
                         "outside_regime_behavior")


def _load_registry() -> dict:
    if yaml is None:
        print(
            "[check_approximation_hardcoded_params.py] FAIL: PyYAML not "
            "installed.",
            file=sys.stderr,
        )
        sys.exit(2)
    if not REGISTRY.exists():
        print(
            f"[check_approximation_hardcoded_params.py] FAIL: registry not "
            f"found at {REGISTRY}",
            file=sys.stderr,
        )
        sys.exit(2)
    with REGISTRY.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data


def _entries_by_source(data: dict) -> dict[str, list[dict]]:
    """Group registry entries by the file part of ``approx_source``."""
    out: dict[str, list[dict]] = {}
    for entry in data.get("approximations", []) or []:
        src = entry.get("approx_source", "") or ""
        # Take the first path-like token (file::function → file).
        m = re.match(r"([\w./\-]+\.cpp)", src)
        if m:
            out.setdefault(m.group(1), []).append(entry)
    return out


def _scan_design_files() -> dict[str, list[tuple[int, str, str]]]:
    """Return {relative_path: [(line_no, param_name, literal), ...]}."""
    hits: dict[str, list[tuple[int, str, str]]] = {}
    for cpp in sorted(DESIGN_DIR.glob("*.cpp")):
        rel = str(cpp).replace("\\", "/")
        try:
            text = cpp.read_text(encoding="utf-8")
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), start=1):
            for m in _HARDCODED_PARAM_RE.finditer(line):
                hits.setdefault(rel, []).append((i, m.group(1), m.group(2)))
    return hits


def _entry_param_block(entry: dict) -> list[dict]:
    items = entry.get("hardcoded_design_params") or []
    return [it for it in items if isinstance(it, dict)]


def _param_block_mentions(items: list[dict], name: str, value: str) -> bool:
    """True if any item's `param` or `location` mentions the param name OR
    the literal value (case-insensitive substring)."""
    needle_name = name.lower()
    needle_value = value
    for it in items:
        fields = " ".join(
            str(it.get(k, ""))
            for k in ("param", "location", "valid_regime",
                      "outside_regime_behavior", "escape_overload",
                      "escape_envelope")
        ).lower()
        if needle_name in fields or needle_value in fields:
            return True
    return False


def main(argv: list[str]) -> int:
    data = _load_registry()
    entries_by_src = _entries_by_source(data)
    hits = _scan_design_files()

    errors: list[str] = []

    # Check 1 + 3: every hardcoded param has a matching registry entry.
    for path, params in hits.items():
        if path in HELPER_ONLY_FILES:
            continue
        entries = entries_by_src.get(path, [])
        if not entries:
            for ln, name, val in params:
                errors.append(
                    f"{path}:{ln} — hardcoded /*{name}=*/{val} in design "
                    f"solver but NO APPROXIMATION_REGISTRY entry has "
                    f"`approx_source: {path}::...`. Either add a registry "
                    f"entry (Rule #34) or list this file in "
                    f"`HELPER_ONLY_FILES` in this gate."
                )
            continue

        for ln, name, val in params:
            # Skip if any matching entry waives the requirement.
            if any(
                e.get("hardcoded_design_params_waiver") for e in entries
            ):
                continue
            # At least one matching entry must mention this param.
            if not any(
                _param_block_mentions(_entry_param_block(e), name, val)
                for e in entries
            ):
                ids = ", ".join(e.get("id", "?") for e in entries)
                errors.append(
                    f"{path}:{ln} — hardcoded /*{name}=*/{val} is NOT "
                    f"declared in any matching registry entry's "
                    f"`hardcoded_design_params` block (entries: {ids}). "
                    f"Add an item naming `{name}` (or the literal `{val}`) "
                    f"with `param`, `location`, `valid_regime`, "
                    f"`outside_regime_behavior` per Rule #72."
                )

    # Check 2: every `hardcoded_design_params` item is schema-complete.
    for entry in data.get("approximations", []) or []:
        items = _entry_param_block(entry)
        for it_idx, it in enumerate(items):
            missing = [k for k in PARAM_REQUIRED_FIELDS if not it.get(k)]
            if missing:
                errors.append(
                    f"registry entry `{entry.get('id', '?')}` "
                    f"hardcoded_design_params[{it_idx}] missing fields: "
                    f"{', '.join(missing)} (Rule #72 schema)."
                )

    if errors:
        print(
            "[check_approximation_hardcoded_params.py] FAIL: "
            f"{len(errors)} violation(s)",
            file=sys.stderr,
        )
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    n_files = sum(1 for _ in DESIGN_DIR.glob("*.cpp"))
    n_hits = sum(len(v) for v in hits.values())
    print(
        f"OK: Rule #72 hardcoded design params — scanned {n_files} files, "
        f"{n_hits} hardcoded literal(s) all declared."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
