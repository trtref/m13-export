// SPDX-License-Identifier: Apache-2.0
//
// J-R7.8.7 — buildTemplateInput round-trip contracts (BUG-07 regression).
//
// The 2026-05-20 audit caught Page 1.9 Review feeding the C1..C14
// contract validator a hardcoded 80 kg dry / 50 kg propellant rocket.
// The cause was a shape mismatch: the inline composer did
//
//   const mass = (d.massProperties as Record<string, number>) ?? null
//   ...
//   mass_dry: mass?.mass_dry ?? 80.0,
//
// but the canonical `MassPropertiesSpec` is nested:
//
//   { wet: { mass_kg, cg_x_m, inertia_kgm2: [Ixx,Iyy,Izz] },
//     dry: { mass_kg, cg_x_m, inertia_kgm2: [Ixx,Iyy,Izz] } }
//
// so every flat-key lookup returned `undefined`, every `?? 80.0` /
// `?? 50.0` fallback fired, and the validator silently graded the
// wrong rocket. C3 thrust-to-weight, C9 inertia ratios, every
// mass-derived clause — all wrong.
//
// These tests pin the post-fix wet→dry extraction so the regression
// cannot reappear without a deliberate edit + reviewer override.
//
// @req SR-UX-WIZARD-REVIEW-001
import { describe, expect, it } from 'vitest'
import { freshVehicleDraft } from '@/types/vehicle'
import type { MassPropertiesSpec, VehicleDraft } from '@/types/vehicle'
import type { StagePreviewInput } from '@/api/propulsionPreview'
import type { StaticMarginResult } from '@/lib/wasm/types'
import {
  buildTemplateInput,
  TEMPLATE_INPUT_DEFAULTS,
} from '../buildTemplateInput'
import { extractPropulsionFromStage } from '../draftToDesignSpec'

/**
 * Minimal `StaticMarginResult` mirroring what `useDesignFeedback` hands the
 * Review page. GAP-9 tests pass this pair into `buildTemplateInput` so the
 * C5 clause verifies the CP/CG the Static Margin card shows.
 */
function staticMarginResult(cpM: number, cgM: number): StaticMarginResult {
  const dRefM = 0.2
  return {
    CN_alpha_total_per_rad: 12.0,
    x_cp_m_from_nose: cpM,
    x_cg_m_from_nose: cgM,
    static_margin_calibers: (cpM - cgM) / dRefM,
    d_ref_m: dRefM,
  }
}

// ─────────────────────────────────────────────────────────────────────
// Test fixtures
// ─────────────────────────────────────────────────────────────────────

function draftWithMass(mass: MassPropertiesSpec | null): VehicleDraft {
  const d = freshVehicleDraft()
  d.name = 'Test Rocket'
  // Family value isn't material to the mass-extraction contract;
  // leave it null so the test stays decoupled from the taxonomy.
  d.family = null
  d.frame = {
    length_m: 2.0,
    diameter_m: 0.2,
    finenessRatio: 10.0,
    wallThicknessMm: 3.0,
  }
  d.stages = [{
    id: 'stage-0',
    finCount: 4,
  } as unknown as VehicleDraft['stages'][0]]
  d.massProperties = mass
  return d
}

function richMass(): MassPropertiesSpec {
  return {
    wet: {
      mass_kg: 250.0,
      cg_x_m: 1.10,
      inertia_kgm2: [8.5, 95.0, 95.0],
    },
    dry: {
      mass_kg: 90.0,
      cg_x_m: 0.92,
      inertia_kgm2: [4.2, 42.0, 42.0],
    },
  }
}

// ─────────────────────────────────────────────────────────────────────
// 1. The core bug — operator-typed mass actually reaches the validator.
// ─────────────────────────────────────────────────────────────────────

describe('buildTemplateInput — wet/dry mass extraction (BUG-07 root cause)', () => {
  it('extracts mass_dry from dry.mass_kg (was hardcoded 80 kg)', () => {
    const draft = draftWithMass(richMass())
    const dto = buildTemplateInput(draft)
    expect(dto.mass_dry).toBe(90.0)
    expect(dto.mass_dry).not.toBe(TEMPLATE_INPUT_DEFAULTS.mass_dry)
  })

  it('extracts mass_propellant as wet→dry delta (was hardcoded 50 kg)', () => {
    const draft = draftWithMass(richMass())
    const dto = buildTemplateInput(draft)
    // 250 wet − 90 dry = 160 propellant
    expect(dto.mass_propellant).toBe(160.0)
    expect(dto.mass_propellant).not.toBe(
      TEMPLATE_INPUT_DEFAULTS.mass_propellant,
    )
  })

  it('extracts the full inertia tensor (wet → full, dry → empty)', () => {
    const draft = draftWithMass(richMass())
    const dto = buildTemplateInput(draft)
    expect(dto.Ixx_full).toBe(8.5)
    expect(dto.Iyy_full).toBe(95.0)
    expect(dto.Izz_full).toBe(95.0)
    expect(dto.Ixx_empty).toBe(4.2)
    expect(dto.Iyy_empty).toBe(42.0)
    expect(dto.Izz_empty).toBe(42.0)
  })

  it('extracts both CG anchors (wet.cg_x_m → xcg_full, dry → xcg_empty)', () => {
    const draft = draftWithMass(richMass())
    const dto = buildTemplateInput(draft)
    expect(dto.xcg_full).toBe(1.10)
    expect(dto.xcg_empty).toBe(0.92)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 2. The full pipeline — operator changes mass, validator sees it.
//    This is the regression test that would have caught BUG-07 in
//    isolation if it had existed pre-fix.
// ─────────────────────────────────────────────────────────────────────

describe('buildTemplateInput — operator mass changes reach the validator', () => {
  it('200 kg dry rocket reaches the validator as 200 kg (not 80 kg)', () => {
    const mass: MassPropertiesSpec = {
      wet: { mass_kg: 350.0, cg_x_m: 1.0, inertia_kgm2: [10, 100, 100] },
      dry: { mass_kg: 200.0, cg_x_m: 0.9, inertia_kgm2: [6, 55, 55] },
    }
    const draft = draftWithMass(mass)
    const dto = buildTemplateInput(draft)
    expect(dto.mass_dry).toBe(200.0)
    expect(dto.mass_propellant).toBe(150.0)
  })

  it.each([
    [10, 5, 5],     // micro rocket
    [50, 25, 25],   // small sounding
    [500, 300, 200], // medium tactical
    [5000, 3000, 2000], // large
  ])(
    'wet=%s dry=%s → mass_dry=%s, mass_propellant=%s',
    (wet, dry, propellant) => {
      const m: MassPropertiesSpec = {
        wet: { mass_kg: wet, cg_x_m: 1.0, inertia_kgm2: [1, 1, 1] },
        dry: { mass_kg: dry, cg_x_m: 1.0, inertia_kgm2: [1, 1, 1] },
      }
      const dto = buildTemplateInput(draftWithMass(m))
      expect(dto.mass_dry).toBe(dry)
      expect(dto.mass_propellant).toBe(propellant)
    },
  )
})

// ─────────────────────────────────────────────────────────────────────
// 3. Defensive fallbacks — null / partial mass spec.
// ─────────────────────────────────────────────────────────────────────

describe('buildTemplateInput — defensive fallbacks for empty inputs', () => {
  it('null massProperties falls back to defaults (Page 1.6 never visited)', () => {
    const draft = draftWithMass(null)
    const dto = buildTemplateInput(draft)
    expect(dto.mass_dry).toBe(TEMPLATE_INPUT_DEFAULTS.mass_dry)
    expect(dto.mass_propellant).toBe(TEMPLATE_INPUT_DEFAULTS.mass_propellant)
    expect(dto.Ixx_full).toBe(TEMPLATE_INPUT_DEFAULTS.Ixx_full)
    expect(dto.Izz_empty).toBe(TEMPLATE_INPUT_DEFAULTS.Izz_empty)
  })

  it('wet < dry (operator mid-edit) does not produce negative propellant', () => {
    const m: MassPropertiesSpec = {
      wet: { mass_kg: 50.0, cg_x_m: 1.0, inertia_kgm2: [1, 1, 1] },
      dry: { mass_kg: 90.0, cg_x_m: 1.0, inertia_kgm2: [1, 1, 1] },
    }
    const dto = buildTemplateInput(draftWithMass(m))
    // mass_dry honours the typed value...
    expect(dto.mass_dry).toBe(90.0)
    // ...but propellant clamps to the default rather than going negative.
    expect(dto.mass_propellant).toBe(TEMPLATE_INPUT_DEFAULTS.mass_propellant)
    expect(dto.mass_propellant).toBeGreaterThan(0)
  })

  it('wet === dry (zero propellant typed) also falls back to default', () => {
    // Validator demands non-zero propellant for thrust/weight checks;
    // a 0 wet→dry delta is treated as "operator hasn't filled in yet".
    const m: MassPropertiesSpec = {
      wet: { mass_kg: 80.0, cg_x_m: 1.0, inertia_kgm2: [1, 1, 1] },
      dry: { mass_kg: 80.0, cg_x_m: 1.0, inertia_kgm2: [1, 1, 1] },
    }
    const dto = buildTemplateInput(draftWithMass(m))
    expect(dto.mass_dry).toBe(80.0)
    expect(dto.mass_propellant).toBe(TEMPLATE_INPUT_DEFAULTS.mass_propellant)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 4. Geometry hand-off — frame length / diameter drive ref + CG default.
// ─────────────────────────────────────────────────────────────────────

describe('buildTemplateInput — frame geometry propagation', () => {
  it('S_ref is π·D²/4 from the frame diameter', () => {
    const draft = draftWithMass(richMass())
    if (draft.frame) draft.frame.diameter_m = 0.4
    const dto = buildTemplateInput(draft)
    const expected = (Math.PI * 0.4 * 0.4) / 4
    expect(dto.S_ref).toBeCloseTo(expected, 10)
    expect(dto.L_ref).toBe(0.4)
    expect(dto.D_body).toBe(0.4)
  })

  it('falls back to default geometry when frame is null', () => {
    const draft = draftWithMass(richMass())
    draft.frame = null
    const dto = buildTemplateInput(draft)
    // D_body default = 0.2 m → S_ref = π·0.04/4
    const expected = (Math.PI * 0.2 * 0.2) / 4
    expect(dto.D_body).toBe(0.2)
    expect(dto.S_ref).toBeCloseTo(expected, 10)
  })

  it('xcg defaults scale with the rocket length when CG is unspecified', () => {
    const draft = draftWithMass(null)
    if (draft.frame) draft.frame.length_m = 5.0
    const dto = buildTemplateInput(draft)
    // wet → 0.5·L, dry → 0.45·L
    expect(dto.xcg_full).toBe(2.5)
    expect(dto.xcg_empty).toBe(2.25)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 5. Independent fallbacks — partial mass spec.
// ─────────────────────────────────────────────────────────────────────

describe('buildTemplateInput — partial mass spec field-by-field fallback', () => {
  it('only wet present → dry uses default mass_dry, inertia_empty etc', () => {
    // Operator typed wet mass but hasn't moved to the burnout anchor.
    // We force `dry` to null via a cast — the type-system contract says
    // both halves are required, but the runtime fixture exercises the
    // operator-mid-edit case where one half is still being filled in.
    const m = {
      wet: {
        mass_kg: 200.0,
        cg_x_m: 1.1,
        inertia_kgm2: [9, 90, 90] as [number, number, number],
      },
      dry: null,
    } as unknown as MassPropertiesSpec
    const dto = buildTemplateInput(draftWithMass(m))
    // wet values propagate
    expect(dto.Ixx_full).toBe(9)
    // dry values fall back
    expect(dto.mass_dry).toBe(TEMPLATE_INPUT_DEFAULTS.mass_dry)
    expect(dto.Izz_empty).toBe(TEMPLATE_INPUT_DEFAULTS.Izz_empty)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 6. Thrust profile wiring — F-1 closure (Rule #16 / Rule #34).
//
// Pre-fix the C6 thrust-profile clause always graded the hardcoded
// `[0,1500,1900,1700,200,0]` N / 6 s placeholder regardless of the
// motor the operator authored on Page 1.3 — the exact BUG-07 pattern,
// half-fixed (mass wired, thrust left hardcoded). These tests pin the
// derivation so the regression cannot reappear without a deliberate edit.
//
// @req SR-UX-WIZARD-REVIEW-001
// ─────────────────────────────────────────────────────────────────────

/** Attach an authored propulsion spec to the (single) stage of a draft. */
function draftWithPropulsion(
  propulsion: StagePreviewInput | null,
  mass: MassPropertiesSpec | null = richMass(),
): VehicleDraft {
  const d = draftWithMass(mass)
  d.stages = [{
    id: 'stage-0',
    index: 1,
    name: 'Booster',
    finCount: 4,
    propulsion,
  } as unknown as VehicleDraft['stages'][0]]
  return d
}

describe('buildTemplateInput — thrust profile derived from authored motor', () => {
  it('solid motor → boxcar curve at nominal thrust, not the placeholder', () => {
    const solid: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 90,
      propellant_mass_kg: 160,
      // mdot = 8000/(240·g0) ≈ 3.40 kg/s; 160 kg / 3.40 ≈ 47 s ≫ 5 s,
      // so the propellant clip does NOT bite — burn stays at 5 s.
      solid: { nominal_thrust_N: 8000, isp_s: 240, burn_time_s: 5 },
    }
    const dto = buildTemplateInput(draftWithPropulsion(solid))
    expect(dto.thrust_newton).toEqual([8000, 8000])
    expect(dto.thrust_times_s).toEqual([0, 5])
    expect(dto.burn_time_s).toBe(5)
    // …and provably NOT the old hardcoded placeholder.
    expect(dto.thrust_newton).not.toEqual([
      ...TEMPLATE_INPUT_DEFAULTS.thrust_newton,
    ])
    expect(dto.burn_time_s).not.toBe(TEMPLATE_INPUT_DEFAULTS.burn_time_s)
  })

  it('solid burn is clipped to the realized burn (propellant-budget parity)', () => {
    // Qabthah1-class ATGM: thrust=5000, isp=248, burn=39 authored, but
    // only 1.63 kg propellant. mdot = 5000/(248·g0) ≈ 2.056 kg/s →
    // realized burn ≈ 1.63/2.056 ≈ 0.793 s ≪ 39 s authored.
    const solid: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 11.11,
      propellant_mass_kg: 1.63,
      solid: { nominal_thrust_N: 5000, isp_s: 248, burn_time_s: 39 },
    }
    const mass: MassPropertiesSpec = {
      wet: { mass_kg: 12.74, cg_x_m: 1.0, inertia_kgm2: [1, 1, 1] },
      dry: { mass_kg: 11.11, cg_x_m: 1.0, inertia_kgm2: [1, 1, 1] },
    }
    const dto = buildTemplateInput(draftWithPropulsion(solid, mass))
    expect(dto.burn_time_s).toBeCloseTo(0.793, 2)
    expect(dto.burn_time_s).toBeLessThan(39)
    expect(dto.thrust_times_s[1]).toBeCloseTo(dto.burn_time_s, 10)
  })

  it('liquid engine → thrust + burn derived from m_dot = T/(Isp·g0)', () => {
    const liquid: StagePreviewInput = {
      name: 'Booster',
      kind: 'liquid',
      dry_mass_kg: 90,
      propellant_mass_kg: 160,
      liquid: {
        nominal_thrust_vac_N: 50_000,
        isp_vac_s: 320,
        isp_sl_s: 290,
        mixture_ratio: 2.5,
        throttle: 1.0,
      },
    }
    const dto = buildTemplateInput(draftWithPropulsion(liquid))
    expect(dto.thrust_newton).toEqual([50_000, 50_000])
    // mdot = 50000/(320·g0) ≈ 15.93 kg/s; 160 kg / 15.93 ≈ 10.04 s.
    expect(dto.burn_time_s).toBeCloseTo(10.04, 1)
  })

  it('the derived burn time agrees with extractPropulsionFromStage (badge parity)', () => {
    // Rule #16/#34 invariant: the 14-clause check and the design-feedback
    // badges (right-rail "Burn time") must read the same motor — both go
    // through extractPropulsionFromStage on the last stage.
    const solid: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 90,
      propellant_mass_kg: 160,
      solid: { nominal_thrust_N: 5000, isp_s: 248, burn_time_s: 39 },
    }
    const draft = draftWithPropulsion(solid)
    const dto = buildTemplateInput(draft)
    const delta = draft.massProperties!.wet.mass_kg - draft.massProperties!.dry.mass_kg
    const realized = extractPropulsionFromStage(solid, Math.max(0, delta))
    expect(realized).not.toBeNull()
    expect(dto.burn_time_s).toBe(realized!.burn_time_s)
    expect(dto.thrust_newton[0]).toBe(realized!.thrust_N)
  })

  it('multi-stage → uses the LAST stage (matches the rest of the Review page)', () => {
    const booster: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 90,
      propellant_mass_kg: 160,
      solid: { nominal_thrust_N: 99_999, isp_s: 240, burn_time_s: 2 },
    }
    const sustainer: StagePreviewInput = {
      name: 'Sustainer',
      kind: 'solid',
      dry_mass_kg: 30,
      propellant_mass_kg: 40,
      solid: { nominal_thrust_N: 8000, isp_s: 240, burn_time_s: 7 },
    }
    const d = draftWithMass(richMass())
    d.stages = [
      { id: 's0', index: 1, name: 'Booster', finCount: 4, propulsion: booster },
      { id: 's1', index: 2, name: 'Sustainer', finCount: 3, propulsion: sustainer },
    ] as unknown as VehicleDraft['stages']
    const dto = buildTemplateInput(d)
    // Sustainer (last stage) thrust wins — not the booster's 99,999 N.
    expect(dto.thrust_newton[0]).toBe(8000)
    // …and the fin count is read from the SAME (last) stage, so the
    // C-clause fin check grades the sustainer's 3 fins, not the booster's
    // 4 — keeping the 14-clause DTO consistent with the design-feedback
    // spec (Rule #23 single-source). Pre-fix this read stages[0].finCount.
    expect(dto.fin_count).toBe(3)
  })

  it('the derived curve satisfies the C6 clause shape contract', () => {
    const solid: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 90,
      propellant_mass_kg: 160,
      solid: { nominal_thrust_N: 8000, isp_s: 240, burn_time_s: 5 },
    }
    const dto = buildTemplateInput(draftWithPropulsion(solid))
    // C6: equal length, ≥2 points, strictly increasing time, non-negative
    // thrust, |span − burn| ≤ 0.5 s.
    expect(dto.thrust_times_s.length).toBe(dto.thrust_newton.length)
    expect(dto.thrust_times_s.length).toBeGreaterThanOrEqual(2)
    for (let i = 1; i < dto.thrust_times_s.length; i++) {
      expect(dto.thrust_times_s[i]).toBeGreaterThan(dto.thrust_times_s[i - 1])
    }
    for (const t of dto.thrust_newton) expect(t).toBeGreaterThanOrEqual(0)
    const span = dto.thrust_times_s[dto.thrust_times_s.length - 1] - dto.thrust_times_s[0]
    expect(Math.abs(span - dto.burn_time_s)).toBeLessThanOrEqual(0.5)
  })
})

describe('buildTemplateInput — thrust placeholder fallback (no derivable peak)', () => {
  it('propulsion not authored → keeps the documented placeholder curve', () => {
    const dto = buildTemplateInput(draftWithPropulsion(null))
    expect(dto.thrust_times_s).toEqual([
      ...TEMPLATE_INPUT_DEFAULTS.thrust_times_s,
    ])
    expect(dto.thrust_newton).toEqual([
      ...TEMPLATE_INPUT_DEFAULTS.thrust_newton,
    ])
    expect(dto.burn_time_s).toBe(TEMPLATE_INPUT_DEFAULTS.burn_time_s)
  })

  it('air-breathing (ramjet) → condition-dependent thrust, falls back', () => {
    const ramjet: StagePreviewInput = {
      name: 'Sustainer',
      kind: 'ramjet',
      dry_mass_kg: 90,
      propellant_mass_kg: 160,
      ramjet: {
        capture_area_m2: 0.015,
        design_mach: 3.0,
        design_altitude_m: 15_000,
        throttle: 0.85,
        mach: 3.0,
        altitude_m: 15_000,
        fuel_mass_kg: 80,
        inlet_half_angle_deg: 12,
        fuel_heat_of_combustion_J_per_kg: 43e6,
      },
    }
    const dto = buildTemplateInput(draftWithPropulsion(ramjet))
    expect(dto.burn_time_s).toBe(TEMPLATE_INPUT_DEFAULTS.burn_time_s)
    expect(dto.thrust_newton).toEqual([
      ...TEMPLATE_INPUT_DEFAULTS.thrust_newton,
    ])
  })

  it('existing draftWithMass fixtures (no propulsion) keep placeholder thrust', () => {
    // Guards the pre-existing mass-extraction tests: their stages carry no
    // propulsion, so the thrust path must still yield the placeholder and
    // not throw.
    const dto = buildTemplateInput(draftWithMass(richMass()))
    expect(dto.burn_time_s).toBe(TEMPLATE_INPUT_DEFAULTS.burn_time_s)
  })
})

// ─────────────────────────────────────────────────────────────────────
// GAP-9 — the WASM Barrowman CP the Review page displays must reach the
// C5 clause. Pre-fix `xcp_full`/`xcp_empty` were hardcoded 0, so C5 always
// warned "xcp not provided — static margin cannot be verified" even though
// the Static Margin card beside it showed a live CP (=3.675 m). These pin
// the forwarding + its graceful fallbacks (Rule #31 — one page, one truth).
// ─────────────────────────────────────────────────────────────────────

describe('buildTemplateInput — GAP-9 WASM CP/CG forwarding (Rule #31)', () => {
  it('forwards WASM CP into xcp_full/xcp_empty (was hardcoded 0 ⇒ C5 warned)', () => {
    const dto = buildTemplateInput(draftWithMass(richMass()), {
      full: staticMarginResult(3.675, 1.1),
      dry: staticMarginResult(3.7, 0.92),
    })
    expect(dto.xcp_full).toBe(3.675)
    expect(dto.xcp_empty).toBe(3.7)
    // The whole point: a non-zero xcp means C5 no longer emits C5_XCP_UNSET.
    expect(dto.xcp_full).not.toBe(0)
    expect(dto.xcp_empty).not.toBe(0)
  })

  it('forwards WASM CG so C5 (xcp − xcg) equals the card (x_cp − x_cg)', () => {
    // WASM CG (1.05 / 0.88) deliberately differs from massProperties
    // (1.10 / 0.92) to prove the WASM run wins — both surfaces then agree.
    const dto = buildTemplateInput(draftWithMass(richMass()), {
      full: staticMarginResult(3.675, 1.05),
      dry: staticMarginResult(3.7, 0.88),
    })
    expect(dto.xcg_full).toBe(1.05)
    expect(dto.xcg_empty).toBe(0.88)
    // `xcp_*` is optional in the DTO type (C++ auto-solves when 0); the
    // builder always writes a number, so assert non-null for the arithmetic.
    expect(dto.xcp_full! - dto.xcg_full).toBeCloseTo(3.675 - 1.05, 10)
    expect(dto.xcp_empty! - dto.xcg_empty).toBeCloseTo(3.7 - 0.88, 10)
  })

  it('no static-margin arg → xcp stays 0 (legacy C5 warning, backward compat)', () => {
    const dto = buildTemplateInput(draftWithMass(richMass()))
    expect(dto.xcp_full).toBe(0)
    expect(dto.xcp_empty).toBe(0)
    // xcg keeps the massProperties anchors (authored-case behaviour unchanged).
    expect(dto.xcg_full).toBe(1.1)
    expect(dto.xcg_empty).toBe(0.92)
  })

  it('one null side → that loading keeps xcp=0 + the massProperties CG', () => {
    const dto = buildTemplateInput(draftWithMass(richMass()), {
      full: staticMarginResult(3.675, 1.05),
      dry: null,
    })
    expect(dto.xcp_full).toBe(3.675)
    expect(dto.xcg_full).toBe(1.05)
    // Dry side unresolved → legacy fallbacks (xcp 0, xcg from massProperties).
    expect(dto.xcp_empty).toBe(0)
    expect(dto.xcg_empty).toBe(0.92)
  })

  it('non-finite WASM values (NaN / Inf) → fall back to 0 / massProperties CG', () => {
    const dto = buildTemplateInput(draftWithMass(richMass()), {
      full: staticMarginResult(Number.NaN, Number.NaN),
      dry: staticMarginResult(
        Number.POSITIVE_INFINITY,
        Number.POSITIVE_INFINITY,
      ),
    })
    expect(dto.xcp_full).toBe(0)
    expect(dto.xcp_empty).toBe(0)
    expect(dto.xcg_full).toBe(1.1)
    expect(dto.xcg_empty).toBe(0.92)
  })

  it('un-authored mass + WASM result → xcg follows the card, not the 0.5·L default', () => {
    // massProperties null ⇒ legacy xcg_full default = 0.5·L = 1.0 (L=2.0).
    // With a WASM result the DTO adopts the card's CG so C5 verifies the
    // displayed margin instead of a length-relative placeholder.
    const dto = buildTemplateInput(draftWithMass(null), {
      full: staticMarginResult(1.6, 1.2),
      dry: staticMarginResult(1.62, 1.1),
    })
    expect(dto.xcg_full).toBe(1.2)
    expect(dto.xcg_empty).toBe(1.1)
    expect(dto.xcp_full).toBe(1.6)
    expect(dto.xcp_empty).toBe(1.62)
  })
})
