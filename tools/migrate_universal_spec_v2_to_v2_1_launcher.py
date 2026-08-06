#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/migrate_universal_spec_v2_to_v2_1_launcher.py — J-R7.21.13.

Idempotent in-place migrator that backfills the ``launcher_type`` selector
introduced by the v2.1 launcher minor revision on every rocket under
``web/public/data/rocket_models/``.

Schema delta (v2.0 → v2.1):

    launch:
      mode: air                  # legacy enum (5 values) — kept
      launcher_type: aircraft_rail   # NEW — canonical 10-archetype enum
      launcher_config: {...}     # NEW — per-archetype config bag (optional)
    schema_version:
      major: 2
      minor: 1                   # was 0

The 10 archetypes (registered in
``core_cpp/src/sim/launchers/launcher_registrations.cpp`` and surfaced via
``jihad_py.launchers.list()``):

    free_body, rail, tube, soft_tube, canister_vls, silo, tel, tower,
    aircraft_pylon, aircraft_rail

Inference table — ``(meta.family, launch.mode)`` → ``launcher_type``:

    (air_to_air_short_range,    air)    → aircraft_rail   (AIM-9 / LAU-7)
    (air_to_air_medium_range,   air)    → aircraft_rail   (AIM-120, Meteor)
    (air_to_ground_atgm,        air)    → aircraft_rail   (Spice)
    (anti_radiation_missile,    air)    → aircraft_pylon  (AGM-88)
    (anti_ship_missile,         air)    → aircraft_pylon  (LRASM, heavy)
    (anti_ship_missile,         ship)   → canister_vls    (Exocet MM40)
    (anti_tank_atgm,            air)    → aircraft_rail   (Brimstone, Hellfire)
    (anti_tank_atgm,            ground) → soft_tube       (Javelin, TOW)
    (anti_tank_atgm,            none)   → free_body       (training)
    (artillery_rocket,          ground) → tube            (BM-21 Grad)
    (cruise_missile,            air)    → aircraft_pylon  (Storm Shadow)
    (cruise_missile,            ground) → tel             (Tomahawk)
    (hypersonic_glide_vehicle,  air)    → aircraft_pylon  (X-43 from B-52)
    (hypersonic_glide_vehicle,  ground) → tel             (DARK Eagle)
    (single_stage_tactical,     ground) → rail            (Lancet, Switchblade)
    (single_stage_tactical,     none)   → free_body       (training)
    (surface_to_air_long_range, ground) → canister_vls    (Patriot)
    (surface_to_air_multirole,  ship)   → canister_vls    (SM-6 / Mk 41 VLS)
    (tactical_ballistic_missile,ground) → tel             (Iskander)
    (tactical_ballistic_missile,none)   → free_body       (training)

Any unmapped ``(family, mode)`` pair raises an ``UnmappedLauncherFamily``
exception — the tool refuses to silently default. Operators add the
missing pair to ``FAMILY_MODE_TO_LAUNCHER_TYPE`` after a Phase E reviewer
pass (J-R7.21.19).

Idempotent: re-running on a rocket already migrated leaves the file
byte-identical. Existing ``launcher_type`` values are honoured (the
operator's authored choice is never overwritten).

Usage:

    # Migrate every rocket under web/public/data/rocket_models/
    python3 tools/migrate_universal_spec_v2_to_v2_1_launcher.py

    # Single rocket
    python3 tools/migrate_universal_spec_v2_to_v2_1_launcher.py \\
        web/public/data/rocket_models/aim9_lite

    # Dry-run / CI check mode (exits 1 on drift)
    python3 tools/migrate_universal_spec_v2_to_v2_1_launcher.py --check

After migration, run ``tools/regenerate_rocket_json.py`` to update the
JSON sidecars consumed by the web UI.

@req SR-LAUNCH-SCHEMA-001 SR-LAUNCH-TAX-001 (Rule #14 cross-language schema parity)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Iterable

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"
PROPERTIES_FILENAME = "rocket_properties.yaml"

# The 10 canonical launcher archetypes registered in
# core_cpp/src/sim/launchers/launcher_registrations.cpp. Mirrors the
# enum in shared/schemas/universal_spec_v2_1_launcher.json. Order =
# the registration order = the wizard card order.
LAUNCHER_ARCHETYPES: tuple[str, ...] = (
    "free_body",
    "rail",
    "tube",
    "soft_tube",
    "canister_vls",
    "silo",
    "tel",
    "tower",
    "aircraft_pylon",
    "aircraft_rail",
)

# Sentinel string used as the second tuple element when the rocket
# carries no `launch.mode` key. ``None`` is reserved for "absent" so we
# need a separate marker for "explicit empty but field present".
_NO_MODE = "none"

# Inference table — ``(meta.family, launch.mode_or_none)`` → archetype.
# Every entry is justified by an industry / catalog reference (see the
# rocket's `provenance.notes` for the citation).
FAMILY_MODE_TO_LAUNCHER_TYPE: dict[tuple[str, str], str] = {
    # --- Air-to-air (rail-launched from fighter pylons) -----------------
    ("air_to_air_short_range",    "air"):    "aircraft_rail",
    ("air_to_air_medium_range",   "air"):    "aircraft_rail",
    # --- Air-to-ground rail-launched (Spice, Brimstone, Hellfire) -------
    ("air_to_ground_atgm",        "air"):    "aircraft_rail",
    ("anti_tank_atgm",            "air"):    "aircraft_rail",
    # --- Air-to-ground pylon-drop (heavy / large-diameter stores) -------
    ("anti_radiation_missile",    "air"):    "aircraft_pylon",
    ("anti_ship_missile",         "air"):    "aircraft_pylon",
    ("cruise_missile",            "air"):    "aircraft_pylon",
    ("hypersonic_glide_vehicle",  "air"):    "aircraft_pylon",
    # --- Sea-launched canister VLS (Mk 41 family) -----------------------
    ("anti_ship_missile",         "ship"):   "canister_vls",
    ("surface_to_air_multirole",  "ship"):   "canister_vls",
    # --- Ground tube launchers (closed-tube + soft-launch) --------------
    ("anti_tank_atgm",            "ground"): "soft_tube",
    ("artillery_rocket",          "ground"): "tube",
    # --- Ground rail (loitering munition catapults, MLRS rails) ---------
    ("single_stage_tactical",     "ground"): "rail",
    # --- Ground canister VLS (Patriot, SM family ground-cells) ----------
    ("surface_to_air_long_range", "ground"): "canister_vls",
    # --- TEL (Transporter Erector Launcher) -----------------------------
    ("cruise_missile",            "ground"): "tel",
    ("hypersonic_glide_vehicle",  "ground"): "tel",
    ("tactical_ballistic_missile","ground"): "tel",
    # --- No-constraint / training rockets (free-body) -------------------
    ("anti_tank_atgm",            _NO_MODE): "free_body",
    ("single_stage_tactical",     _NO_MODE): "free_body",
    ("tactical_ballistic_missile",_NO_MODE): "free_body",
}

# J-R7.21.19 — Rule #18 Physics-Architecture Coupling.
#
# `applicable_launcher_types` extends `(family, mode) → primary archetype`
# (above) into `(family, mode) → set of valid archetypes`. The wizard's
# `LauncherTypePicker` greys out cards outside this set; the FastAPI run
# endpoint returns 422 when `launch.launcher_type` is not in the rocket's
# declared list.
#
# Each entry MUST include the inferred primary `launcher_type` so the
# v2.1 migration's primary choice always validates against its own
# applicability list. Beyond that, additional sensible alternatives are
# included when the family realistically supports them in published
# fielded systems (e.g. AIM-120 ships with both rail-launched LAU-128
# and pylon-drop AGM-120 variants → [aircraft_rail, aircraft_pylon]).
#
# The reviewer pass refines this table after looking at each rocket's
# `provenance.notes` and any per-rocket override declared in the YAML.
FAMILY_MODE_TO_APPLICABLE_LAUNCHER_TYPES: dict[tuple[str, str], list[str]] = {
    # Air-to-air — rail-primary, pylon as larger-store fallback
    ("air_to_air_short_range",    "air"):    ["aircraft_rail", "aircraft_pylon"],
    ("air_to_air_medium_range",   "air"):    ["aircraft_rail", "aircraft_pylon"],
    # Air-to-ground rail
    ("air_to_ground_atgm",        "air"):    ["aircraft_rail", "aircraft_pylon"],
    ("anti_tank_atgm",            "air"):    ["aircraft_rail", "aircraft_pylon"],
    # Pylon-drop heavy stores
    ("anti_radiation_missile",    "air"):    ["aircraft_pylon", "aircraft_rail"],
    ("anti_ship_missile",         "air"):    ["aircraft_pylon"],
    ("cruise_missile",            "air"):    ["aircraft_pylon"],
    ("hypersonic_glide_vehicle",  "air"):    ["aircraft_pylon"],
    # Sea-launched canisters
    ("anti_ship_missile",         "ship"):   ["canister_vls"],
    ("surface_to_air_multirole",  "ship"):   ["canister_vls"],
    # Ground tactical (Javelin / TOW soft-tube + closed-tube)
    ("anti_tank_atgm",            "ground"): ["soft_tube", "tube"],
    ("artillery_rocket",          "ground"): ["tube", "rail"],
    # Ground rail (loitering munitions, tactical missiles)
    ("single_stage_tactical",     "ground"): ["rail", "soft_tube"],
    # Ground canister + silo (Patriot / V-1000-class strategic SAM)
    ("surface_to_air_long_range", "ground"): ["canister_vls", "silo"],
    # TEL-deployable (multi-role mobile launchers)
    ("cruise_missile",            "ground"): ["tel", "canister_vls"],
    ("hypersonic_glide_vehicle",  "ground"): ["tel", "silo"],
    ("tactical_ballistic_missile","ground"): ["tel", "silo"],
    # Training / unconstrained — free_body primary, narrow alternatives
    ("anti_tank_atgm",            _NO_MODE): ["free_body", "soft_tube", "tube"],
    ("single_stage_tactical",     _NO_MODE): ["free_body", "rail", "soft_tube"],
    ("tactical_ballistic_missile",_NO_MODE): ["free_body", "tel"],
}


class UnmappedLauncherFamily(ValueError):
    """Raised when ``(family, mode)`` is not present in the inference table.

    The tool refuses to silently default — operators must extend
    :data:`FAMILY_MODE_TO_LAUNCHER_TYPE` after a Phase E reviewer pass
    (J-R7.21.19) so every catalog rocket gets an explicit, justified
    archetype.
    """


def infer_launcher_type(family: str | None, mode: str | None) -> str:
    """Map ``(family, mode)`` to a canonical 10-archetype launcher_type.

    Raises :exc:`UnmappedLauncherFamily` when the pair is not in
    :data:`FAMILY_MODE_TO_LAUNCHER_TYPE`. The caller is expected to
    extend the table rather than pass through a default.
    """
    if not isinstance(family, str) or not family:
        raise UnmappedLauncherFamily(
            f"meta.family is required to infer launcher_type, got {family!r}"
        )
    mode_key = mode if isinstance(mode, str) and mode else _NO_MODE
    key = (family, mode_key)
    archetype = FAMILY_MODE_TO_LAUNCHER_TYPE.get(key)
    if archetype is None:
        raise UnmappedLauncherFamily(
            f"unmapped (family, mode) pair: {key!r}. "
            f"Extend FAMILY_MODE_TO_LAUNCHER_TYPE in "
            f"tools/migrate_universal_spec_v2_to_v2_1_launcher.py "
            f"after Phase E reviewer pass (J-R7.21.19)."
        )
    if archetype not in LAUNCHER_ARCHETYPES:
        raise AssertionError(
            f"inference table corrupted: {archetype!r} is not in "
            f"LAUNCHER_ARCHETYPES {LAUNCHER_ARCHETYPES}"
        )
    return archetype


def infer_applicable_launcher_types(
    family: str | None, mode: str | None
) -> list[str]:
    """Map ``(family, mode)`` to the Rule #18 applicability list.

    The returned list is non-empty, all entries are canonical
    archetypes, and the inferred primary `launcher_type`
    (`infer_launcher_type`) is always a member. Order is preserved
    from :data:`FAMILY_MODE_TO_APPLICABLE_LAUNCHER_TYPES` so the
    primary lands first (Rule #29 acceptance: the wizard's default
    pre-selection matches the primary).

    Raises :exc:`UnmappedLauncherFamily` for unmapped pairs (matches
    the fail-loud policy of `infer_launcher_type`).
    """
    if not isinstance(family, str) or not family:
        raise UnmappedLauncherFamily(
            f"meta.family is required to infer applicable_launcher_types, got {family!r}"
        )
    mode_key = mode if isinstance(mode, str) and mode else _NO_MODE
    key = (family, mode_key)
    types = FAMILY_MODE_TO_APPLICABLE_LAUNCHER_TYPES.get(key)
    if types is None:
        raise UnmappedLauncherFamily(
            f"unmapped (family, mode) pair: {key!r}. "
            f"Extend FAMILY_MODE_TO_APPLICABLE_LAUNCHER_TYPES in "
            f"tools/migrate_universal_spec_v2_to_v2_1_launcher.py "
            f"after Phase E reviewer pass (J-R7.21.19)."
        )
    if not types:
        raise AssertionError(f"empty applicable list for {key!r}")
    for t in types:
        if t not in LAUNCHER_ARCHETYPES:
            raise AssertionError(
                f"applicable table corrupted: {t!r} not in canonical "
                f"LAUNCHER_ARCHETYPES tuple"
            )
    # Cross-table invariant: the primary must be in the applicable list.
    primary = infer_launcher_type(family, mode)
    if primary not in types:
        raise AssertionError(
            f"applicable table for {key!r} = {types!r} does not include "
            f"primary {primary!r} — Rule #18 invariant broken"
        )
    return list(types)


def _is_stage_yaml(path: Path) -> bool:
    """Stage-level YAML detector — anything under a ``/stages/`` parent.

    Stage YAMLs (e.g. ``aim9_lite/stages/booster/rocket_properties.yaml``)
    carry their own ``schema_version`` + ``stages: [<self>]`` blocks (a
    legacy artefact of the v1→v2 promotion) but no ``launch``. They
    inherit ``meta.family`` from the parent rocket. The migrator skips
    them — only top-level rocket YAMLs get a ``launcher_type``.
    """
    return "stages" in path.parts


def _migrate_doc(data: dict) -> bool:
    """Backfill v2.1 fields on one parsed YAML doc in-place.

    Returns True if the doc was mutated (any field added or minor
    bumped), False if every field was already present (idempotent).

    For top-level rockets that lack a ``launch:`` block entirely (e.g.
    legacy `Qabthah1` and the ``rocket_canard_*`` training rockets),
    a minimal block ``{launcher_type: <inferred>}`` is created so every
    rocket carries an explicit archetype after migration.

    Stage YAMLs (under ``/stages/``) are skipped at the call site via
    :func:`_is_stage_yaml`.
    """
    mutated = False
    family = (data.get("meta") or {}).get("family")

    # 1. Materialise the launch block if absent. We do not author any
    #    other launch fields (altitude_m, carrier_speed_mps, ...) — the
    #    operator-authored values stay sparse, only `launcher_type` is
    #    inferred deterministically from `(family, mode)`.
    launch = data.get("launch")
    if not isinstance(launch, dict):
        launch = {}
        data["launch"] = launch
        mutated = True

    mode = launch.get("mode")

    if "launcher_type" not in launch:
        archetype = infer_launcher_type(family, mode)
        launch["launcher_type"] = archetype
        mutated = True
    else:
        existing = launch["launcher_type"]
        if existing not in LAUNCHER_ARCHETYPES:
            raise UnmappedLauncherFamily(
                f"launch.launcher_type={existing!r} is not in canonical "
                f"enum {LAUNCHER_ARCHETYPES}. Fix the rocket YAML or "
                f"add the archetype to launcher_registrations.cpp."
            )

    # 2. J-R7.21.19 — Rule #18 Physics-Architecture Coupling.
    #    Populate `meta.applicable_launcher_types` from the
    #    (family, mode) → applicable_list table. The primary
    #    `launcher_type` is always in the list (cross-table invariant
    #    enforced by `infer_applicable_launcher_types`).
    meta = data.get("meta")
    if isinstance(meta, dict):
        if "applicable_launcher_types" not in meta:
            meta["applicable_launcher_types"] = infer_applicable_launcher_types(
                family, mode
            )
            mutated = True
        else:
            # Reviewer-edited / operator-authored value — validate every
            # entry against the canonical enum but never overwrite.
            existing_list = meta["applicable_launcher_types"]
            if not isinstance(existing_list, list) or not existing_list:
                raise UnmappedLauncherFamily(
                    f"meta.applicable_launcher_types must be a non-empty "
                    f"list of canonical archetypes, got {existing_list!r}"
                )
            for entry in existing_list:
                if entry not in LAUNCHER_ARCHETYPES:
                    raise UnmappedLauncherFamily(
                        f"meta.applicable_launcher_types contains {entry!r} "
                        f"which is not in canonical enum {LAUNCHER_ARCHETYPES}. "
                        f"Fix the rocket YAML."
                    )
            # Rule #18 cross-field invariant — the chosen launcher_type
            # must be in the applicable list. Catches stale data after a
            # manual edit (operator changed launch.launcher_type but
            # forgot to update applicable_launcher_types).
            chosen = launch["launcher_type"]
            if chosen not in existing_list:
                raise UnmappedLauncherFamily(
                    f"Rule #18 violation: launch.launcher_type={chosen!r} "
                    f"is not in meta.applicable_launcher_types={existing_list!r}. "
                    f"Update the rocket YAML to reconcile."
                )

    # 3. Bump schema_version.minor from 0 → 1.
    sv = data.get("schema_version") or {}
    if isinstance(sv, dict):
        if sv.get("minor", 0) < 1:
            sv["minor"] = 1
            data["schema_version"] = sv
            mutated = True

    return mutated


def migrate_yaml(path: Path, *, check_only: bool = False) -> bool:
    """Backfill v2.1 fields in one ``rocket_properties.yaml``.

    Returns True if the file was mutated (or would be in --check mode).
    Stage YAMLs (under ``/stages/``) are skipped silently.
    """
    if _is_stage_yaml(path):
        return False
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        return False

    mutated = _migrate_doc(data)
    if not mutated:
        return False
    if check_only:
        return True

    out = yaml.dump(
        data,
        default_flow_style=False,
        sort_keys=False,
        allow_unicode=True,
        width=1000,
    )
    leading_comment_lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("#") or line.strip() == "":
            leading_comment_lines.append(line)
        else:
            break
    if leading_comment_lines:
        out = "\n".join(leading_comment_lines) + "\n" + out
    path.write_text(out, encoding="utf-8")
    return True


def iter_rocket_yamls(root: Path) -> Iterable[Path]:
    """Yield every rocket_properties.yaml under `root` (recursive)."""
    yield from sorted(root.rglob(PROPERTIES_FILENAME))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "rocket_dir",
        nargs="?",
        type=Path,
        help=f"Specific rocket dir to migrate (default: every rocket under {DEFAULT_ROCKETS_DIR})",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run / CI gate: exit 1 if any file would change.",
    )
    args = parser.parse_args()

    target_root = args.rocket_dir or DEFAULT_ROCKETS_DIR
    if not target_root.exists():
        print(
            f"[migrate_v2_1_launcher] ERROR: target does not exist: {target_root}",
            file=sys.stderr,
        )
        return 2

    paths = list(iter_rocket_yamls(target_root))
    if not paths:
        print(
            f"[migrate_v2_1_launcher] no rocket_properties.yaml files under {target_root}",
            file=sys.stderr,
        )
        return 0

    mutated_count = 0
    skipped_count = 0
    for path in paths:
        try:
            mutated = migrate_yaml(path, check_only=args.check)
        except UnmappedLauncherFamily as e:
            print(
                f"[migrate_v2_1_launcher] ERROR migrating {path}: {e}",
                file=sys.stderr,
            )
            return 2
        except Exception as e:  # allow-silent-except: prints ERROR to stderr + returns exit 2 (fail-loud, never silently skips a malformed rocket)
            print(
                f"[migrate_v2_1_launcher] ERROR migrating {path}: {e!r}",
                file=sys.stderr,
            )
            return 2
        if mutated:
            mutated_count += 1
            rel = path.relative_to(ROOT) if path.is_absolute() else path
            print(
                f"[migrate_v2_1_launcher] {'would migrate' if args.check else 'migrated'} {rel}"
            )
        else:
            skipped_count += 1

    if args.check and mutated_count > 0:
        print(
            f"[migrate_v2_1_launcher] ❌ {mutated_count}/{len(paths)} files require migration. "
            f"Run `tools/migrate_universal_spec_v2_to_v2_1_launcher.py` to apply.",
            file=sys.stderr,
        )
        return 1

    print(
        f"[migrate_v2_1_launcher] ✅ {mutated_count}/{len(paths)} files "
        f"{'would change' if args.check else 'migrated'}; "
        f"{skipped_count} already at v2.1 or have no launch block."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
