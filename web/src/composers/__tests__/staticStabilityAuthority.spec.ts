import { describe, expect, it } from 'vitest'

import {
  catalogStabilityPhysicsMatches,
  resolveStaticStabilityAuthority,
} from '@/composers/staticStabilityAuthority'
import { freshVehicleDraft, type VehicleDraft } from '@/types/vehicle'

function catalogDraft(): VehicleDraft {
  const draft = freshVehicleDraft()
  draft.cloneSource = 'rocket_canard_single_Sa_r'
  draft.physicsLineage = {
    kind: 'library-clone',
    representativeId: 'rocket_canard_single_Sa_r',
    recordedAt: '2026-07-30T00:00:00Z',
  }
  draft.frame = {
    length_m: 6.385,
    diameter_m: 0.3245,
    finenessRatio: 19.676,
    wallThicknessMm: 2,
    wingSet: null,
  }
  draft.massProperties = {
    wet: { mass_kg: 830.42, cg_x_m: 3.337, inertia_kgm2: [1, 2, 2] },
    dry: { mass_kg: 358.02, cg_x_m: 2.808, inertia_kgm2: [1, 2, 2] },
  }
  draft.stages = [
    {
      index: 1,
      name: 'SAIER',
      finConfig: 'X',
      finCount: 4,
      finLocation: 'canard',
      finSetId: 'saier-canard',
      canardGeom: {
        root_chord_m: 0.5,
        tip_chord_m: 0.2,
        span_m: 0.34,
        sweep_deg: 20,
        thickness_m: 0.01,
        position_from_tail_m: 5.279,
      },
      massProperties: null,
      aerodynamics: null,
      thermal: null,
    },
  ]
  return draft
}

const catalogStability = {
  derived: true,
  derived_by: 'tools/compute_rocket_stability.py',
  method: 'aero_coefficient_slopes' as const,
  source: 'catalog_aero' as const,
  aero_coeffs_csv: 'aero_coeffs.csv',
  moment_reference_semantics: 'fixed_reference_station' as const,
  moment_reference_point_m: 3.087,
  mach_min: 0.3,
  mach_max: 6,
  critical_mach: 5,
  critical_loading: 'full' as const,
  cn_alpha_per_rad: 5.369187,
  cm_alpha_reference_per_rad: -4.109826,
  x_cp_m_from_nose: 3.335387,
  x_cg_full_m_from_nose: 3.337,
  x_cg_dry_m_from_nose: 2.808,
  static_margin_full_calibers: -0.004969,
  static_margin_dry_calibers: 1.625231,
  static_margin_calibers: -0.004969,
  classification: 'unstable' as const,
  response_type: 'minimum_phase' as const,
}

describe('static-stability authority', () => {
  it('uses one coherent aero-table payload for an unmodified library clone', () => {
    const draft = catalogDraft()
    const result = resolveStaticStabilityAuthority({
      draft,
      baseline: structuredClone(draft),
      catalogStability,
      liveFull: {
        CN_alpha_total_per_rad: 13.13,
        x_cp_m_from_nose: 1.064,
        x_cg_m_from_nose: 3.337,
        static_margin_calibers: -7,
        d_ref_m: 0.3245,
      },
      liveDry: null,
    })

    expect(result.source).toBe('catalog-aero')
    expect(result.criticalMach).toBe(5)
    expect(result.full?.x_cp_m_from_nose).toBe(3.335387)
    expect(result.full?.static_margin_calibers).toBe(-0.004969)
    expect(result.dry?.static_margin_calibers).toBe(1.625231)
  })

  it('invalidates catalog authority after a stability-relevant edit', () => {
    const draft = catalogDraft()
    const baseline = structuredClone(draft)
    draft.stages[0]!.canardGeom!.span_m += 0.05
    const live = {
      CN_alpha_total_per_rad: 8,
      x_cp_m_from_nose: 3.1,
      x_cg_m_from_nose: 3,
      static_margin_calibers: 0.31,
      d_ref_m: 0.3245,
    }

    expect(catalogStabilityPhysicsMatches(draft, baseline)).toBe(false)
    expect(
      resolveStaticStabilityAuthority({
        draft,
        baseline,
        catalogStability,
        liveFull: live,
        liveDry: live,
      }).source,
    ).toBe('live-barrowman')
  })

  it('waits for baseline instead of flashing a mixed heuristic result', () => {
    const draft = catalogDraft()
    const result = resolveStaticStabilityAuthority({
      draft,
      baseline: null,
      catalogStability,
      liveFull: null,
      liveDry: null,
    })
    expect(result.source).toBe('catalog-pending')
    expect(result.full).toBeNull()
    expect(result.dry).toBeNull()
  })
})
