#!/usr/bin/env python3
"""check_visual_physics_identity.py — Rule #85 / J-R7.RULE85.INFRA.1 CI gate.

Founded after F-EXPERT-1 (Visual-Physics Identity Decoupling) in the
Cinema Live mode catastrophic audit: the operator sees their AIM-9
authored vehicle flying on Page 4.4, but the WASM-driven physics use
``createDefaultSimulator()`` — an 80 kg dry / 50 kg propellant default
rocket. A screenshot of the Cinema window is structurally misleading
for the certification reviewer (matches the AIM-9 mesh but encodes
default-factory physics).

This gate is the machine-checked half of Rule #85. It scans every
Vue/TS file in ``web/src/{views,components}/`` for the co-occurrence
of:

  (a) an in-browser physics simulator import:
      ``import { useSimLoop } from '@/lib/wasm/useSimLoop'``
      (extends naturally as new in-browser simulators land, via the
      ``PHYSICS_IMPORTS`` set below)

  (b) a 3D vehicle mesh builder import:
      ``import { buildRocket } from '@/composers/buildRocket'``
      ``import { vehicleDraftToSpec } from '@/composers/draftToSpec'``
      ``import { fetchRocketSpec } from '@/api/rockets'``

For every file that imports BOTH categories, the gate requires:

  1. A registry entry in ``docs/system/VISUAL_PHYSICS_BINDINGS.yaml``
     pointing back to the surface file.
  2. The registered ``coupling_mechanism`` matches a verifiable
     pattern in the surface file (grep contract):

      * ``spec_in_constructor``      ⇒ ``useSimLoop({.*spec.*})`` OR
                                       ``live.restart({.*spec.*})``
      * ``reactive_restart_watcher`` ⇒ ``watch(.*draft.*restart.*spec``
      * ``advisory_banner``          ⇒ ``data-rule-85-banner`` attribute

  3. ``status: decoupled`` + ``coupling_mechanism: advisory_banner``
     requires ``tracker`` (MOCK_DEBT id) + ``remove_by_session``
     (Rule #11 closure discipline).

  4. ``coupling_mechanism: null`` is illegal — every entry MUST
     declare one of the three valid mechanisms.

The gate cannot statically prove END-TO-END that the simulator built
in (a) actually receives the spec that built the mesh in (b) — that
is a runtime property the wireup tests pin. What it proves is the
CONTRACT: every surface that pairs the two has registered the binding
+ named a valid coupling mechanism + (if decoupled) shipped a visible
advisory banner with the canonical attribute.

Exit codes:
    0 — registry valid, no violations, or --report
    1 — violations (default blocking)

Usage:
    python3 tools/check_visual_physics_identity.py            # blocking (CI)
    python3 tools/check_visual_physics_identity.py --report   # advisory
    python3 tools/check_visual_physics_identity.py --json

@req SR-RULE85-GATE-001 (J-R7.RULE85.INFRA.1 — Rule #85 advisory banner)
@req Rule #59 — gate-tests at tools/tests/test_check_visual_physics_identity.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

REGISTRY_REL = "docs/system/VISUAL_PHYSICS_BINDINGS.yaml"
COMPONENT_REL = "web/src/components/verify/VisualPhysicsDecouplingBanner.vue"
SCAN_ROOTS = ("web/src/views", "web/src/components")

# Imports that mark a file as containing an in-browser physics simulator.
# Adding a new in-browser simulator (e.g. a Web Worker-based one)
# requires extending this set — the gate then detects the new
# co-occurrence pattern automatically.
PHYSICS_IMPORTS = (
    "from '@/lib/wasm/useSimLoop'",
    'from "@/lib/wasm/useSimLoop"',
)

# Imports that mark a file as building a 3D vehicle mesh from a spec.
MESH_IMPORTS = (
    "from '@/composers/buildRocket'",
    'from "@/composers/buildRocket"',
    "from '@/composers/draftToSpec'",
    'from "@/composers/draftToSpec"',
    "from '@/api/rockets'",
    'from "@/api/rockets"',
)

# Valid status / mechanism values mirror the registry's taxonomy block.
VALID_STATUS = ("coupled", "decoupled", "advisory_only")
VALID_MECHANISM = (
    "spec_in_constructor",
    "reactive_restart_watcher",
    "advisory_banner",
    None,  # gate rejects null; listed so the schema parser doesn't crash
)

# Greppable patterns that prove the declared coupling mechanism is
# actually present in the surface file.
COUPLING_PATTERNS = {
    "spec_in_constructor": re.compile(
        r"useSimLoop\s*\([^)]*\bspec\b|live\.restart\s*\([^)]*\bspec\b",
        re.DOTALL,
    ),
    "reactive_restart_watcher": re.compile(
        r"watch\s*\([^)]*draft[\s\S]*?restart[\s\S]*?spec",
        re.DOTALL,
    ),
    # The CI contract: the surface mounts the canonical Rule #85 banner.
    # Accept EITHER the raw `data-rule-85-banner` attribute (when the
    # surface inlines the banner markup directly) OR the canonical
    # `<VisualPhysicsDecouplingBanner` component usage (when the
    # surface imports + mounts the shared component, which carries the
    # attribute internally). Both forms are equally valid — what
    # matters is that the operator sees the banner before any HUD/KPI
    # lands. Stable across component rename (the attribute is the
    # canonical greppable token), and across attribute rename (the
    # component name is the canonical greppable token).
    "advisory_banner": re.compile(
        r"data-rule-85-banner|<VisualPhysicsDecouplingBanner\b",
    ),
}


def load_registry(repo_root: Path) -> tuple[list[dict] | None, str | None]:
    """Load the registry file. Returns (entries, error_message_or_None)."""
    path = repo_root / REGISTRY_REL
    if not path.exists():
        return None, f"registry file missing: {REGISTRY_REL}"
    if yaml is None:
        return None, "PyYAML not installed — install with `pip install pyyaml`"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return None, f"registry YAML parse error: {exc}"
    if not isinstance(data, dict):
        return None, "registry top level must be a mapping"
    entries = data.get("entries")
    if entries is None:
        # Empty registry is legal — gate returns OK if no surfaces
        # need registration yet (a fresh repo scope state).
        return [], None
    if not isinstance(entries, list):
        return None, "registry 'entries' must be a list"
    return entries, None


def find_decoupled_surfaces(repo_root: Path) -> list[Path]:
    """Walk SCAN_ROOTS and return files that import BOTH physics + mesh."""
    out: list[Path] = []
    for rel_root in SCAN_ROOTS:
        root = repo_root / rel_root
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix not in (".vue", ".ts"):
                continue
            # Skip generated code + test fixtures.
            if "/__tests__/" in path.as_posix():
                continue
            if path.name.endswith(".generated.ts"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            has_physics = any(needle in text for needle in PHYSICS_IMPORTS)
            has_mesh = any(needle in text for needle in MESH_IMPORTS)
            if has_physics and has_mesh:
                out.append(path)
    return out


def verify_entry(
    entry: dict, repo_root: Path
) -> tuple[bool, list[str]]:
    """Validate a single registry entry. Returns (ok, list_of_errors)."""
    errors: list[str] = []
    entry_id = entry.get("id", "<missing id>")

    # 1. Schema completeness.
    required = ("id", "surface", "mesh_source", "physics_source",
                "status", "coupling_mechanism")
    for key in required:
        if key not in entry:
            errors.append(f"entry '{entry_id}': missing required key '{key}'")
    if errors:
        return False, errors

    # 2. Surface file exists.
    surface_rel = entry["surface"]
    surface_path = repo_root / surface_rel
    if not surface_path.exists():
        errors.append(
            f"entry '{entry_id}': surface file does not exist on disk: "
            f"{surface_rel}"
        )
        return False, errors

    # 3. Status in canonical taxonomy.
    status = entry["status"]
    if status not in VALID_STATUS:
        errors.append(
            f"entry '{entry_id}': status '{status}' not in "
            f"{list(VALID_STATUS)}"
        )

    # 4. Coupling mechanism in canonical taxonomy + non-null.
    mech = entry["coupling_mechanism"]
    if mech not in VALID_MECHANISM:
        errors.append(
            f"entry '{entry_id}': coupling_mechanism '{mech}' not in "
            f"{[m for m in VALID_MECHANISM if m is not None]}"
        )
        return False, errors
    if mech is None:
        errors.append(
            f"entry '{entry_id}': coupling_mechanism is null — every "
            f"entry MUST declare one of {[m for m in VALID_MECHANISM if m is not None]}"
        )
        return False, errors

    # 5. Surface file actually mounts the declared coupling mechanism.
    pattern = COUPLING_PATTERNS[mech]
    text = surface_path.read_text(encoding="utf-8", errors="replace")
    if not pattern.search(text):
        errors.append(
            f"entry '{entry_id}': declared coupling_mechanism "
            f"'{mech}' but no matching pattern found in surface "
            f"{surface_rel}. The gate expected to grep "
            f"{pattern.pattern!r} but found nothing."
        )

    # 6. status=decoupled + advisory_banner ⇒ tracker + remove_by_session
    #    required (Rule #11 closure discipline). status=coupled needs
    #    neither (the structural fix already landed).
    if status in ("decoupled", "advisory_only"):
        if not entry.get("tracker"):
            errors.append(
                f"entry '{entry_id}': status='{status}' requires "
                f"'tracker' (MOCK_DEBT id naming the structural fix)"
            )
        if not entry.get("remove_by_session"):
            errors.append(
                f"entry '{entry_id}': status='{status}' requires "
                f"'remove_by_session' (J-RX.Y.Z session that lands the "
                f"structural fix — Rule #11)"
            )

    return not errors, errors


def check(repo_root: Path) -> tuple[bool, list[str]]:
    """Run the full gate. Returns (ok, list_of_violations)."""
    violations: list[str] = []

    # ── Registry schema + per-entry validation ──────────────────────────
    entries, err = load_registry(repo_root)
    if err is not None:
        return False, [err]
    assert entries is not None  # for type checker

    registered_surfaces: set[str] = set()
    for entry in entries:
        ok, errs = verify_entry(entry, repo_root)
        if not ok:
            violations.extend(errs)
        if "surface" in entry:
            registered_surfaces.add(entry["surface"])

    # ── Anti-orphan scan: every file that pairs physics + mesh MUST
    #    have a registry entry. A surface that imports both but is
    #    not registered = silent decoupling = the F-EXPERT-1 catastrophic
    #    failure mode. ─────────────────────────────────────────────────
    found_surfaces = find_decoupled_surfaces(repo_root)
    for path in found_surfaces:
        rel = path.relative_to(repo_root).as_posix()
        if rel not in registered_surfaces:
            violations.append(
                f"unregistered visual-physics surface: {rel}. "
                f"This file imports both an in-browser physics simulator "
                f"AND a 3D mesh builder. Add an entry to "
                f"docs/system/VISUAL_PHYSICS_BINDINGS.yaml with a valid "
                f"coupling_mechanism (spec_in_constructor / "
                f"reactive_restart_watcher / advisory_banner). "
                f"Rule #85 founding spec."
            )

    # ── Optional: verify the canonical Vue banner component exists ─────
    component_path = repo_root / COMPONENT_REL
    if not component_path.exists():
        violations.append(
            f"VisualPhysicsDecouplingBanner component missing at "
            f"{COMPONENT_REL}. The Rule #85 advisory_banner mechanism "
            f"depends on it."
        )

    return not violations, violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #85 visual-physics identity gate"
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="advisory mode: always exit 0",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="blocking mode (default): exit 1 on violations",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="machine-readable JSON output",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repo root (defaults to the parent of tools/)",
    )
    args = parser.parse_args(argv)

    ok, violations = check(args.repo_root)

    if args.json:
        print(json.dumps({"ok": ok, "violations": violations}, indent=2))
    else:
        if violations:
            print("Rule #85 (Visual-Physics Identity Coupling) — violations:")
            for v in violations:
                print(f"  ✗ {v}")
        else:
            print("Rule #85 — all visual-physics surfaces validated ✓")

    if args.report:
        return 0
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
