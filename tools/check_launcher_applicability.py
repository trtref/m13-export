#!/usr/bin/env python3
"""J-R7.63 — Rule #18 launcher-applicability CI gate.

Closes ``MOCK_DEBT::launcher-applicable-types-per-vehicle-missing``: every
rocket in the catalog must resolve to a NON-EMPTY launcher-compatibility set,
so the Stage 2.3 picker grey-out + the validate-endpoint guard + the run-path
sandbox warning are never silently permissive.

Two layers (both must pass):

  1. **Taxonomy integrity** — every canonical family in
     ``shared/schemas/vehicle_taxonomy.yaml`` declares a non-empty
     ``applicable_launchers`` whose entries are all canonical archetypes and
     which includes ``free_body`` (Rule #34 — unconstrained sandbox run is
     always allowed). This mirrors the codegen validation; a dedicated gate
     keeps the Rule #18 contract visible in CI.

  2. **Rocket coverage (the Rule #18 closure)** — every
     ``web/public/data/rocket_models/**/rocket_properties.yaml`` has a
     ``meta.family`` that is a known canonical family (so it derives a
     non-empty applicable set). A rocket MAY override with an explicit
     ``meta.applicable_launcher_types`` (validated ⊆ canonical, non-empty). If
     a rocket ships a default ``launch.launcher_type``, it must be in the
     rocket's resolved applicable set (no catalog rocket ships an incompatible
     default).

Usage::

    python3 tools/check_launcher_applicability.py          # report + exit 1 on fail
    python3 tools/check_launcher_applicability.py --quiet   # only print on failure

@req SR-LAUNCH-TAX-001 SR-LAUNCH-UI-001 Rule #18 Rule #34
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
TAXONOMY_YAML = REPO_ROOT / "shared/schemas/vehicle_taxonomy.yaml"
ROCKET_GLOB = "web/public/data/rocket_models/**/rocket_properties.yaml"

# Mirror of LAUNCHER_ARCHETYPES (web/src/types/rocket.ts) +
# launcher_registrations.cpp + rockets._CANONICAL_LAUNCHER_ARCHETYPES.
CANONICAL_LAUNCHER_ARCHETYPES = frozenset({
    "free_body", "rail", "tube", "soft_tube", "canister_vls",
    "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
})


def _load_family_launchers() -> dict[str, list[str]]:
    """Read family → applicable_launchers from the taxonomy SSOT."""
    data = yaml.safe_load(TAXONOMY_YAML.read_text(encoding="utf-8"))
    out: dict[str, list[str]] = {}
    for fam in data["canonical_families"]:
        out[fam["id"]] = list(fam.get("applicable_launchers") or [])
    return out


def _check_taxonomy(family_launchers: dict[str, list[str]]) -> list[str]:
    """Layer 1 — every family has a valid, non-empty, free_body-inclusive set."""
    errors: list[str] = []
    for family, launchers in family_launchers.items():
        if not launchers:
            errors.append(f"family {family!r}: applicable_launchers is empty")
            continue
        unknown = [lt for lt in launchers if lt not in CANONICAL_LAUNCHER_ARCHETYPES]
        if unknown:
            errors.append(
                f"family {family!r}: unknown launcher archetype(s) {unknown}"
            )
        if "free_body" not in launchers:
            errors.append(
                f"family {family!r}: must include 'free_body' (Rule #34 sandbox)"
            )
    return errors


def _resolve_applicable(
    meta: dict[str, Any], family_launchers: dict[str, list[str]]
) -> tuple[list[str], str | None]:
    """Resolve a rocket's applicable set (explicit override → family-derived).

    Returns (applicable, family). Mirrors
    ``rockets._build_applicable_launcher_types``.
    """
    family = meta.get("family") if isinstance(meta.get("family"), str) else None
    explicit = meta.get("applicable_launcher_types")
    if isinstance(explicit, list) and explicit:
        canon = [e for e in explicit if e in CANONICAL_LAUNCHER_ARCHETYPES]
        if canon:
            return canon, family
    if family is not None:
        return list(family_launchers.get(family, [])), family
    return [], family


@dataclass(frozen=True)
class Violation:
    """A single Rule #18 launcher-applicability violation."""
    kind: str
    path: str
    detail: str = ""


def _is_stage_yaml(path: Path) -> bool:
    """Return True if *path* is a stage-level rocket_properties.yaml
    (inside a ``stages/`` subdirectory), not a top-level rocket spec."""
    return "stages" in path.parts


def check_rocket(path: Path, family_launchers: dict[str, list[str]] | None = None) -> list[Violation]:
    """Check a single rocket_properties.yaml for Rule #18 violations.

    Returns a list of :class:`Violation` objects (empty = clean).
    """
    if family_launchers is None:
        family_launchers = _load_family_launchers()
    if _is_stage_yaml(path):
        return []
    try:
        spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return [Violation("yaml_error", str(path), str(exc))]
    meta = spec.get("meta") or {}
    family = meta.get("family")
    known_families = set(family_launchers)
    if not isinstance(family, str) or family not in known_families:
        return [Violation("unknown_family", str(path), f"family={family!r}")]
    explicit = meta.get("applicable_launcher_types")
    if explicit is None:
        return [Violation("missing_applicable", str(path), f"family={family!r}")]
    if not isinstance(explicit, list):
        return [Violation("missing_applicable", str(path), f"family={family!r}")]
    if len(explicit) == 0:
        return [Violation("empty_applicable", str(path), f"family={family!r}")]
    unknown = [e for e in explicit if e not in CANONICAL_LAUNCHER_ARCHETYPES]
    if unknown:
        return [Violation("non_canonical", str(path), f"unknown={unknown}")]
    applicable, _ = _resolve_applicable(meta, family_launchers)
    launch = spec.get("launch") or {}
    chosen = launch.get("launcher_type")
    if isinstance(chosen, str) and chosen not in applicable:
        return [Violation("rule18_cross_field", str(path),
                          f"launcher_type={chosen!r} not in {applicable}")]
    return []


def _check_rockets(family_launchers: dict[str, list[str]], rockets_dir: Path | None = None) -> list[str]:
    """Layer 2 — every rocket resolves to a non-empty applicable set."""
    errors: list[str] = []
    known_families = set(family_launchers)
    base = rockets_dir if rockets_dir is not None else REPO_ROOT
    glob_pattern = "**/rocket_properties.yaml" if rockets_dir is not None else ROCKET_GLOB
    for path in sorted(base.glob(glob_pattern)):
        if _is_stage_yaml(path):
            continue
        rel = path.relative_to(REPO_ROOT) if rockets_dir is None else path
        try:
            spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:  # pragma: no cover — corrupt catalog file
            errors.append(f"{rel}: YAML parse error: {exc}")
            continue
        meta = spec.get("meta") or {}
        family = meta.get("family")
        if not isinstance(family, str) or family not in known_families:
            errors.append(
                f"{rel}: meta.family={family!r} is not a canonical family "
                f"(cannot derive launcher compatibility)"
            )
            continue
        explicit = meta.get("applicable_launcher_types")
        if not isinstance(explicit, list) or not explicit:
            errors.append(
                f"{rel}: missing_applicable — meta.applicable_launcher_types "
                f"is absent or empty (family={family!r})"
            )
            continue
        applicable, _ = _resolve_applicable(meta, family_launchers)
        if not applicable:
            errors.append(
                f"{rel}: family {family!r} resolves to an EMPTY applicable "
                "launcher set (Rule #18 would be silently permissive)"
            )
            continue
        # If the rocket ships a default launcher_type, it must be compatible.
        launch = spec.get("launch") or {}
        chosen = launch.get("launcher_type")
        if isinstance(chosen, str) and chosen not in applicable:
            errors.append(
                f"{rel}: launch.launcher_type={chosen!r} is not in the "
                f"rocket's applicable set {applicable} (incompatible default)"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--quiet", action="store_true", help="only print on failure"
    )
    parser.add_argument(
        "--rockets-dir", type=Path, default=None,
        help="override the rocket models directory (for testing)"
    )
    args = parser.parse_args(argv)

    family_launchers = _load_family_launchers()
    errors = _check_taxonomy(family_launchers)
    errors.extend(_check_rockets(family_launchers, args.rockets_dir))

    if errors:
        sys.stderr.write("Rule #18 launcher-applicability gate FAILED:\n")
        for err in errors:
            sys.stderr.write(f"  - {err}\n")
        sys.stderr.write(
            f"\n{len(errors)} violation(s). Fix the family's applicable_launchers "
            "in shared/schemas/vehicle_taxonomy.yaml (then re-run "
            "tools/taxonomy_codegen.py) or the rocket's meta.family.\n"
        )
        return 1

    n_families = len(family_launchers)
    n_rockets = len(list(REPO_ROOT.glob(ROCKET_GLOB)))
    if not args.quiet:
        print(
            f"Rule #18 launcher-applicability gate ✅ — {n_families} families, "
            f"{n_rockets} rocket specs, every rocket resolves a non-empty set."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
