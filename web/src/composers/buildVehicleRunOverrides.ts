// SPDX-License-Identifier: Apache-2.0
// web/src/composers/buildVehicleRunOverrides.ts
//
// J-REF-VEHICLE-UI-READ — the reference-trajectory generator must read the
// operator-authored (signed-vehicle) draft from the UI, NOT the catalog preset
// alone. The catalog only POPULATES the UI; every physics read flows through
// the UI draft.
//
// This composer produces the SAME per-vehicle override bundle
// (`stages_override` / `geometry_override` / `wing_override` / `mass_override`)
// that `useSimStore.buildCurrentRequest` sends on a normal run, so the
// reference generation and the live run fly the identical authored vehicle
// (Rule #23 SSOT, Rule #16 wizard→engine reach). Each field is `null` when the
// operator has not authored it ⇒ the server uses the catalog preset. Wing
// deletion is the deliberate non-null `{remove:true}` command, never null.

import { buildStagesOverride } from "@/composers/buildStagesOverride";
import type { StageOverrideRequest, WingOverrideWireRequest } from "@/api/sim";
import { stableStringify } from "@/lib/hash";
import type { FrameSpec, VehicleDraft } from "@/types/vehicle";

const NON_PHYSICAL_STAGE_WIRE_KEYS = new Set(["name"]);

/**
 * Return true when the materialised stage wire carries no physical value that
 * differs from the catalog baseline.
 *
 * A persisted catalog fork is intentionally allowed to omit optional fields:
 * `null`/`undefined` means "inherit the catalog value" at the Python boundary.
 * The catalog-spec adapter, however, often materialises those same inherited
 * values. A byte/string comparison therefore turned a no-edit fork into a
 * complete stages override and silently replaced catalog physics. Compare the
 * effective authored values instead:
 *
 * - null/undefined in the fork inherits and cannot be an override;
 * - display-only stage names do not affect the plant;
 * - every non-null physical value must still equal the catalog baseline.
 *
 * This does not hide an operator edit: any concrete changed scalar, vector,
 * propulsion curve, mass property, aero reference, or separation-device value
 * makes the comparison fail and emits the stages override.
 */
function inheritsCatalogStagePhysics(
  value: unknown,
  baselineValue: unknown,
  key: string | null = null,
): boolean {
  if (key !== null && NON_PHYSICAL_STAGE_WIRE_KEYS.has(key)) return true;
  if (value === null || value === undefined) return true;

  if (Array.isArray(value)) {
    if (!Array.isArray(baselineValue) || value.length !== baselineValue.length) {
      return false;
    }
    return value.every((item, index) =>
      inheritsCatalogStagePhysics(item, baselineValue[index]),
    );
  }

  if (typeof value === "object") {
    if (
      baselineValue === null ||
      baselineValue === undefined ||
      Array.isArray(baselineValue) ||
      typeof baselineValue !== "object"
    ) {
      return false;
    }
    const baselineRecord = baselineValue as Record<string, unknown>;
    return Object.entries(value as Record<string, unknown>).every(
      ([childKey, childValue]) =>
        inheritsCatalogStagePhysics(
          childValue,
          baselineRecord[childKey],
          childKey,
        ),
    );
  }

  return Object.is(value, baselineValue);
}

export interface GeometryOverridePayload {
  length_m: number;
  diameter_m: number;
  wall_thickness_mm: number;
}

export interface MassAnchorPayload {
  mass_kg: number;
  cg_x_m: number;
  inertia_kgm2: readonly number[];
}

export interface MassOverridePayload {
  wet: MassAnchorPayload;
  dry: MassAnchorPayload;
}

export interface VehicleRunOverrides {
  stages_override: StageOverrideRequest[] | null;
  stage_mass_semantics: VehicleDraft['stageMassSemantics'];
  geometry_override: GeometryOverridePayload | null;
  wing_override: WingOverrideWireRequest | null;
  mass_override: MassOverridePayload | null;
}

/** Convert persisted frame intent into the atomic run-wire wing command. */
export function buildWingOverride(
  frame: Readonly<Pick<FrameSpec, 'wingSet' | 'wingRemoved'>> | null | undefined,
): WingOverrideWireRequest | null {
  if (frame?.wingRemoved === true) return { remove: true };
  const wing = frame?.wingSet;
  if (
    !wing ||
    wing.count <= 0 ||
    wing.span_m <= 0 ||
    wing.root_chord_m <= 0
  ) {
    return null;
  }
  return { ...wing };
}

/**
 * Build the vehicle-override bundle from an operator-authored draft, mirroring
 * `useSimStore.buildCurrentRequest`. Multi-stage vehicles carry mass/geometry
 * per stage via `stages_override`; single-stage vehicles use the rocket-level
 * `geometry_override` / `mass_override`. `null` fields ⇒ catalog preset.
 */
export function buildVehicleRunOverrides(
  draft: VehicleDraft | null | undefined,
  catalogBaseline?: Readonly<VehicleDraft> | null,
): VehicleRunOverrides {
  if (!draft) {
    return {
      stages_override: null,
      stage_mass_semantics: 'component_stack',
      geometry_override: null,
      wing_override: null,
      mass_override: null,
    };
  }

  const frame = draft.frame;
  const mass = draft.massProperties;
  const baselineFrame = catalogBaseline?.frame ?? null;
  const stagesOverride = buildStagesOverride(draft);
  const baselineStagesOverride = catalogBaseline
    ? buildStagesOverride(catalogBaseline as VehicleDraft)
    : undefined;
  const sameAsBaseline = (value: unknown, baselineValue: unknown): boolean =>
    catalogBaseline !== undefined &&
    stableStringify(value) === stableStringify(baselineValue);
  const stagesInheritBaseline =
    catalogBaseline !== undefined &&
    inheritsCatalogStagePhysics(stagesOverride, baselineStagesOverride);

  const geometryOverride = frame
    ? {
        length_m: frame.length_m,
        diameter_m: frame.diameter_m,
        wall_thickness_mm: frame.wallThicknessMm,
      }
    : null;
  const baselineGeometryOverride = baselineFrame
    ? {
        length_m: baselineFrame.length_m,
        diameter_m: baselineFrame.diameter_m,
        wall_thickness_mm: baselineFrame.wallThicknessMm,
      }
    : null;
  const wingOverride = buildWingOverride(frame);
  const baselineWingOverride = buildWingOverride(baselineFrame);
  const massOverride =
    draft.stages.length < 2 && mass
      ? {
          wet: {
            mass_kg: mass.wet.mass_kg,
            cg_x_m: mass.wet.cg_x_m,
            inertia_kgm2: mass.wet.inertia_kgm2,
          },
          dry: {
            mass_kg: mass.dry.mass_kg,
            cg_x_m: mass.dry.cg_x_m,
            inertia_kgm2: mass.dry.inertia_kgm2,
          },
        }
      : null;
  const baselineMass = catalogBaseline?.massProperties;
  const baselineMassOverride =
    catalogBaseline && catalogBaseline.stages.length < 2 && baselineMass
      ? {
          wet: {
            mass_kg: baselineMass.wet.mass_kg,
            cg_x_m: baselineMass.wet.cg_x_m,
            inertia_kgm2: baselineMass.wet.inertia_kgm2,
          },
          dry: {
            mass_kg: baselineMass.dry.mass_kg,
            cg_x_m: baselineMass.dry.cg_x_m,
            inertia_kgm2: baselineMass.dry.inertia_kgm2,
          },
        }
      : null;

  return {
    stages_override: stagesInheritBaseline ? null : stagesOverride,
    stage_mass_semantics:
      !stagesInheritBaseline && stagesOverride
        ? (draft.stageMassSemantics ?? 'component_stack')
        : 'component_stack',
    geometry_override: sameAsBaseline(
      geometryOverride,
      baselineGeometryOverride,
    )
      ? null
      : geometryOverride,
    wing_override: sameAsBaseline(wingOverride, baselineWingOverride)
      ? null
      : wingOverride,
    // Rocket-level mass override applies only to single-stage drafts; multi-
    // stage mass rides on stages_override[].mass_properties (Rule #41).
    mass_override: sameAsBaseline(massOverride, baselineMassOverride)
      ? null
      : massOverride,
  };
}
