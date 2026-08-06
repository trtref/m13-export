// SPDX-License-Identifier: Apache-2.0
//
// One authority resolver for every Stage-1 static-stability surface.
//
// An unmodified library clone uses its authored aerodynamic CN/CM table
// envelope. A scratch or physically modified draft uses live WASM Barrowman.
// The resolver returns both numbers and provenance atomically, preventing the
// former mixed state (catalog verdict beside draft-derived CP/CG/SM).

import type { ComputedRef, InjectionKey } from 'vue'

import type { RocketProperties } from '@/api/rockets'
import { stableStringify } from '@/lib/hash'
import type { StaticMarginResult } from '@/lib/wasm/types'
import type { VehicleDraft } from '@/types/vehicle'

export type StaticStabilitySource =
  | 'catalog-aero'
  | 'live-barrowman'
  | 'catalog-pending'

export interface ResolvedStaticStability {
  source: StaticStabilitySource
  full: StaticMarginResult | null
  dry: StaticMarginResult | null
  criticalMach: number | null
  aeroTable: string | null
  momentReferencePointM: number | null
}

export interface StaticStabilityAuthorityHandle {
  result: ComputedRef<ResolvedStaticStability>
}

export const staticStabilityAuthorityKey: InjectionKey<StaticStabilityAuthorityHandle> =
  Symbol('jihad.staticStabilityAuthority')

interface ResolveStaticStabilityInput {
  draft: VehicleDraft
  baseline: VehicleDraft | null
  catalogStability: RocketProperties['stability'] | null | undefined
  liveFull: StaticMarginResult | null
  liveDry: StaticMarginResult | null
}

/**
 * Only fields capable of changing CP, CG, or reference diameter participate.
 * Names, timestamps, mission class, components, propulsion, and TPS cannot
 * invalidate an aerodynamic stability result.
 */
function stabilityPhysicsIdentity(draft: VehicleDraft): unknown {
  return {
    frame: draft.frame,
    massProperties: draft.massProperties,
    aerodynamics: draft.aerodynamics,
    stages: draft.stages.map((stage) => ({
      index: stage.index,
      length_m: stage.length_m ?? null,
      finConfig: stage.finConfig,
      finCount: stage.finCount,
      finLocation: stage.finLocation,
      finSetId: stage.finSetId ?? null,
      canardGeom: stage.canardGeom ?? null,
      massProperties: stage.massProperties ?? null,
      aerodynamics: stage.aerodynamics ?? null,
    })),
  }
}

export function catalogStabilityPhysicsMatches(
  draft: VehicleDraft,
  baseline: VehicleDraft | null,
): boolean {
  if (
    draft.physicsLineage?.kind !== 'library-clone' ||
    !draft.cloneSource ||
    !baseline
  ) {
    return false
  }
  return (
    stableStringify(stabilityPhysicsIdentity(draft)) ===
    stableStringify(stabilityPhysicsIdentity(baseline))
  )
}

function finite(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function catalogResults(
  draft: VehicleDraft,
  stability: NonNullable<RocketProperties['stability']>,
): { full: StaticMarginResult; dry: StaticMarginResult } | null {
  const diameter = draft.frame?.diameter_m
  if (
    stability.derived !== true ||
    stability.method !== 'aero_coefficient_slopes' ||
    stability.source !== 'catalog_aero' ||
    !finite(diameter) ||
    diameter <= 0 ||
    !finite(stability.cn_alpha_per_rad) ||
    !finite(stability.x_cp_m_from_nose) ||
    !finite(stability.x_cg_full_m_from_nose) ||
    !finite(stability.x_cg_dry_m_from_nose) ||
    !finite(stability.static_margin_full_calibers) ||
    !finite(stability.static_margin_dry_calibers)
  ) {
    return null
  }

  const common = {
    CN_alpha_total_per_rad: stability.cn_alpha_per_rad,
    x_cp_m_from_nose: stability.x_cp_m_from_nose,
    d_ref_m: diameter,
  }
  return {
    full: {
      ...common,
      x_cg_m_from_nose: stability.x_cg_full_m_from_nose,
      static_margin_calibers: stability.static_margin_full_calibers,
    },
    dry: {
      ...common,
      x_cg_m_from_nose: stability.x_cg_dry_m_from_nose,
      static_margin_calibers: stability.static_margin_dry_calibers,
    },
  }
}

export function resolveStaticStabilityAuthority(
  input: ResolveStaticStabilityInput,
): ResolvedStaticStability {
  const isLibraryClone =
    input.draft.physicsLineage?.kind === 'library-clone' &&
    input.draft.cloneSource != null
  const catalog = input.catalogStability
    ? catalogResults(input.draft, input.catalogStability)
    : null

  if (catalog && catalogStabilityPhysicsMatches(input.draft, input.baseline)) {
    return {
      source: 'catalog-aero',
      full: catalog.full,
      dry: catalog.dry,
      criticalMach: finite(input.catalogStability?.critical_mach)
        ? input.catalogStability.critical_mach
        : null,
      aeroTable: input.catalogStability?.aero_coeffs_csv ?? null,
      momentReferencePointM: finite(
        input.catalogStability?.moment_reference_point_m,
      )
        ? input.catalogStability.moment_reference_point_m
        : null,
    }
  }

  // Do not briefly show a heuristic result while an untouched catalog clone's
  // baseline is still loading. Once the baseline arrives the resolver either
  // selects catalog aero or proves the draft was modified and selects WASM.
  if (isLibraryClone && catalog && !input.baseline) {
    return {
      source: 'catalog-pending',
      full: null,
      dry: null,
      criticalMach: input.catalogStability?.critical_mach ?? null,
      aeroTable: input.catalogStability?.aero_coeffs_csv ?? null,
      momentReferencePointM:
        input.catalogStability?.moment_reference_point_m ?? null,
    }
  }

  return {
    source: 'live-barrowman',
    full: input.liveFull,
    dry: input.liveDry,
    criticalMach: null,
    aeroTable: null,
    momentReferencePointM: null,
  }
}
