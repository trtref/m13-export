// SPDX-License-Identifier: Apache-2.0
//
// Shared stage-mass readiness predicates for the Stage 1 wizard.
//
// Catalog-cloned multi-stage rockets arrive with per-stage dry /
// propellant masses hydrated into `stage.propulsion`, while
// `stage.massProperties` intentionally stays null until the operator
// authors CG / inertia on Page 1.6. Navigation readiness can accept
// those catalog masses, but the simulation override path must not
// receive synthetic `massProperties` objects.
//
// @req SR-DSN-MULTISTAGE-MASS-001 SR-DSN-CATALOG-PROP-002 Rule #23

import { isStagePropulsionDefault } from "@/composers/loadCatalogPropulsion";
import type {
  MassPropertiesSpec,
  StagePropulsionSpec,
  StageSpec,
  VehicleDraft,
} from "@/types/vehicle";

const PASSIVE_STAGE_ROLES = new Set([
  "coast",
  "terminal",
  "payload_bus",
  "spacer",
]);

/** True when the stage represents a no-burn flight configuration. */
export function isStageUnpowered(stage: StageSpec): boolean {
  const propulsion = stage.propulsion;
  if (propulsion?.kind === "coast") return true;
  const passiveRole =
    typeof stage.role === "string" && PASSIVE_STAGE_ROLES.has(stage.role);
  return (
    passiveRole && (propulsion == null || propulsion.propellant_mass_kg === 0)
  );
}

/**
 * Single source of truth for stage masses (J-MASS-SINGLE-SOURCE).
 *
 * Wet / dry mass are NOT independent operator inputs — they are fully
 * described by the propulsion spec authored on Page 1.3:
 *
 *   dry_kg = propulsion.dry_mass_kg          (structure + warhead)
 *   wet_kg = dry_mass_kg + propellant_mass_kg
 *
 * Page 1.6 therefore only authors CG + inertia; the mass anchors are
 * derived from here so the two pages can never drift (Rule #3 + #15).
 *
 * Returns `null` when propulsion is absent or its masses are
 * non-finite / non-positive-dry (caller keeps its legacy fallback).
 */
export function propulsionMassAnchorsKg(
  prop: StagePropulsionSpec | null | undefined,
): { wetKg: number; dryKg: number } | null {
  if (prop == null) return null;
  const dry = prop.dry_mass_kg;
  const propellant = prop.propellant_mass_kg ?? 0;
  if (!Number.isFinite(dry) || dry <= 0) return null;
  if (!Number.isFinite(propellant) || propellant < 0) return null;
  return { dryKg: dry, wetKg: dry + propellant };
}

/**
 * Overlay propulsion-derived mass onto an existing `MassPropertiesSpec`,
 * preserving the operator-authored CG + inertia. When propulsion is
 * absent (or degenerate) the spec is returned unchanged so legacy /
 * no-stage drafts stay bit-exact.
 */
export function withPropulsionMass(
  mp: MassPropertiesSpec,
  prop: StagePropulsionSpec | null | undefined,
): MassPropertiesSpec {
  const anchors = propulsionMassAnchorsKg(prop);
  if (anchors == null) return mp;
  return {
    wet: { ...mp.wet, mass_kg: anchors.wetKg },
    dry: { ...mp.dry, mass_kg: anchors.dryKg },
  };
}

/**
 * Combine additive component-stage properties into one launch-vehicle
 * property set. Snapshot records must never enter this function because each
 * record already describes the complete vehicle at that event boundary.
 */
export function aggregateComponentStageMass(
  stages: readonly StageSpec[],
): MassPropertiesSpec | null {
  const properties = stages.map((stage) => stage.massProperties);
  if (properties.some((value) => value == null)) return null;

  const combine = (anchor: "wet" | "dry") => {
    const entries = properties.map((value) => value![anchor]);
    const mass = entries.reduce((sum, entry) => sum + entry.mass_kg, 0);
    if (!(mass > 0) || !Number.isFinite(mass)) return null;
    const cg =
      entries.reduce((sum, entry) => sum + entry.mass_kg * entry.cg_x_m, 0) /
      mass;
    const inertia: [number, number, number] = [0, 0, 0];
    for (const entry of entries) {
      const dx = entry.cg_x_m - cg;
      inertia[0] += entry.inertia_kgm2[0];
      inertia[1] += entry.inertia_kgm2[1] + entry.mass_kg * dx * dx;
      inertia[2] += entry.inertia_kgm2[2] + entry.mass_kg * dx * dx;
    }
    return { mass_kg: mass, cg_x_m: cg, inertia_kgm2: inertia };
  };

  const wet = combine("wet");
  const dry = combine("dry");
  return wet && dry ? { wet, dry } : null;
}

/** Exact additive wet/dry anchors; partial stage stacks are never summed. */
export function componentStageMassAnchorsKg(
  stages: readonly StageSpec[],
): { wetKg: number; dryKg: number } | null {
  if (stages.length === 0) return null;
  let wetKg = 0;
  let dryKg = 0;
  for (const stage of stages) {
    const anchors = propulsionMassAnchorsKg(stage.propulsion);
    if (anchors == null) return null;
    wetKg += anchors.wetKg;
    dryKg += anchors.dryKg;
  }
  return { wetKg, dryKg };
}

export interface StagePropulsionMassEditProjection {
  stages: StageSpec[];
  massProperties: MassPropertiesSpec | null;
}

/**
 * Apply one propulsion edit while preserving the declared multi-stage mass
 * meaning.
 *
 * ``component_stack`` records are additive physical components, so only the
 * edited component changes. ``configuration_snapshots`` records are complete
 * vehicle states (Raj v4: intact vehicle, then separated warhead). A full-mass
 * delta in snapshot ``k`` is therefore present in every earlier snapshot. For
 * an earlier record the carried later configuration belongs to dry mass, while
 * that earlier record's own propellant remains unchanged.
 *
 * Keeping this in one pure helper prevents Page 1.3, Page 1.6, design feedback,
 * and the run wire from inventing different arithmetic for the same edit.
 */
export function applyStagePropulsionMassEdit(
  draft: Readonly<VehicleDraft>,
  stageIndex: number,
  nextPropulsion: StagePropulsionSpec,
): StagePropulsionMassEditProjection {
  const currentStage = draft.stages[stageIndex];
  if (currentStage == null) {
    throw new RangeError(`stage mass edit index ${stageIndex} is out of range`);
  }

  const currentAnchors = propulsionMassAnchorsKg(currentStage.propulsion);
  const nextAnchors = propulsionMassAnchorsKg(nextPropulsion);
  const usesSnapshots =
    draft.stageMassSemantics === "configuration_snapshots" &&
    draft.stages.length > 1;

  if (usesSnapshots && (currentAnchors == null || nextAnchors == null)) {
    throw new Error(
      "configuration snapshot mass edit requires finite dry and propellant masses",
    );
  }

  const carriedFullMassDeltaKg =
    usesSnapshots && currentAnchors != null && nextAnchors != null
      ? nextAnchors.wetKg - currentAnchors.wetKg
      : 0;

  const stages = draft.stages.map((stage, index): StageSpec => {
    let propulsion = stage.propulsion;
    if (index === stageIndex) {
      propulsion = nextPropulsion;
    } else if (usesSnapshots && index < stageIndex) {
      if (propulsion == null || !Number.isFinite(propulsion.dry_mass_kg)) {
        throw new Error(
          `configuration snapshot ${index + 1} has no finite dry mass`,
        );
      }
      propulsion = {
        ...propulsion,
        dry_mass_kg: propulsion.dry_mass_kg + carriedFullMassDeltaKg,
      };
    }

    const massProperties =
      stage.massProperties != null && propulsion != null
        ? withPropulsionMass(stage.massProperties, propulsion)
        : stage.massProperties;
    return { ...stage, propulsion, massProperties };
  });

  const firstPropulsion = stages[0]?.propulsion ?? null;
  const componentAnchors = componentStageMassAnchorsKg(stages);
  const aggregateComponentMass = aggregateComponentStageMass(stages);
  const massProperties = usesSnapshots
    ? draft.massProperties != null && firstPropulsion != null
      ? withPropulsionMass(draft.massProperties, firstPropulsion)
      : draft.massProperties
    : aggregateComponentMass ??
      (draft.massProperties != null && componentAnchors != null
        ? {
            wet: {
              ...draft.massProperties.wet,
              mass_kg: componentAnchors.wetKg,
            },
            dry: {
              ...draft.massProperties.dry,
              mass_kg: componentAnchors.dryKg,
            },
          }
        : draft.massProperties);

  return { stages, massProperties };
}

export function isCompleteMassProperties(
  mp: MassPropertiesSpec | null | undefined,
  allowZeroPropellant = false,
): boolean {
  if (mp == null || mp.wet == null || mp.dry == null) return false;
  return (
    Number.isFinite(mp.wet.mass_kg) &&
    Number.isFinite(mp.dry.mass_kg) &&
    mp.wet.mass_kg > 0 &&
    mp.dry.mass_kg > 0 &&
    (allowZeroPropellant
      ? mp.wet.mass_kg >= mp.dry.mass_kg
      : mp.wet.mass_kg > mp.dry.mass_kg)
  );
}

export function catalogStageWetMassKg(
  stage: StageSpec,
  allowCatalogMass: boolean,
): number | null {
  const prop = stage.propulsion;
  if (!allowCatalogMass || prop == null) return null;

  // Fresh wizard-created stages carry the exact SOLID_DEFAULTS triple.
  // Even when a draft still has `cloneSource`, those placeholders are
  // not catalog mass evidence.
  if (isStagePropulsionDefault(prop)) return null;

  const dry = prop.dry_mass_kg;
  const propellant = prop.propellant_mass_kg;
  if (!Number.isFinite(dry) || !Number.isFinite(propellant)) return null;
  if (dry <= 0 || propellant < 0) return null;
  if (!isStageUnpowered(stage) && propellant <= 0) return null;

  const wet = dry + propellant;
  return wet >= dry ? wet : null;
}

/**
 * A stage's mass is "authored" (the green ✓ on Page 1.4 and the Page 1.7
 * review checklist) IFF the value the SERVER accepts for `mass_dry_kg` is
 * present.
 *
 * GAP 7/8/23 — the run wire (`useSimStore._extractStageOverride`) sources
 * `mass_dry_kg` from `propulsion.dry_mass_kg` ONLY — never from
 * `massProperties` (J-MASS-SINGLE-SOURCE) — and the server's
 * `StageOverrideSpec` hard-rejects the stage when that value is missing or
 * `<= 0`. Pre-fix this returned `true` on `isCompleteMassProperties` ALONE,
 * so a stage carrying authored CG / inertia but an absent / non-positive
 * `propulsion.dry_mass_kg` lit the green "mass authored ✓" row while the
 * EXACT SAME stage 400'd on `/api/runs` for a missing `mass_dry_kg`. Gating
 * the `massProperties` arm on `propulsionMassAnchorsKg(...) != null` (the
 * same derivation the wire uses) makes the row honest: green ⟹ the server
 * has a valid `mass_dry_kg`. The catalog arm already guarantees a positive
 * `dry_mass_kg` (it back-derives wet from dry + propellant).
 */
export function isStageMassComplete(
  stage: StageSpec,
  allowCatalogMass: boolean,
): boolean {
  const unpowered = isStageUnpowered(stage);
  const massPropertiesAuthored =
    isCompleteMassProperties(stage.massProperties, unpowered) &&
    propulsionMassAnchorsKg(stage.propulsion) != null;
  return (
    massPropertiesAuthored ||
    catalogStageWetMassKg(stage, allowCatalogMass) != null
  );
}

export function stageWetMassLabelKg(
  stage: StageSpec,
  allowCatalogMass: boolean,
): number | null {
  if (isCompleteMassProperties(stage.massProperties, isStageUnpowered(stage))) {
    return stage.massProperties!.wet.mass_kg;
  }
  return catalogStageWetMassKg(stage, allowCatalogMass);
}
