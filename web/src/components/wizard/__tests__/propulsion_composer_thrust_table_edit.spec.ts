// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// MN · L1-PROP-A01 follow-up — behavioural guard for the "edit the thrust
// table itself" path (user directive: «مادام يتجاهلها اجعلها غير قابلة للتحرير
// إذا كان يستخدم جدول» + «الجدول قابل للتحرير قم بتغيير الجدول نفسه»).
//
// Covers the gap disclosed after the campaign run:
//   1. `downsampleCurveRows` caps a catalog-class curve (5726 rows) to the
//      <=256 wire limit (StageOverrideSpec.thrust_profile) while keeping the
//      burn window + peak — else the run 422s.
//   2. A curve-backed solid stage DISABLES the misleading manual-mode button
//      (its thrust/Isp scalars are ignored server-side — the CSV wins).
//   3. "Convert to editable table" switches the stage to table mode.
//   4. An operator-edited thrust value reaches the run wire
//      (stages_override[0].thrust_profile) — the behavioural guarantee behind
//      the PASS-PROPAGATION campaign result (not UI theatre).
//
// @req SR-UX-PROP-COMPOSER-001 Rule #16 Rule #36 Rule #59
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { nextTick, ref } from 'vue'

import PropulsionComposerPane from '@/components/wizard/PropulsionComposerPane.vue'
import { buildStagesOverride } from '@/composers/buildStagesOverride'
import { downsampleCurveRows } from '@/lib/operatorThrustCurve'
import type { ThrustCurveData } from '@/composers/loadCatalogPropulsion'
import type { OperatorThrustCurvePoint } from '@/api/propulsionPreview'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { makeFreshStage } from '@/types/vehicle'
import type { StageSpec } from '@/types/vehicle'

// A small deterministic curve for the (light) mount test.
function smallCurve(): ThrustCurveData {
  const points = [
    { t_s: 0.001, thrust_N: 400, mdot_kg_s: null },
    { t_s: 0.5, thrust_N: 900, mdot_kg_s: null },
    { t_s: 1.0, thrust_N: 850, mdot_kg_s: null },
    { t_s: 1.5, thrust_N: 300, mdot_kg_s: null },
  ]
  return {
    points,
    peak_thrust_N: 900,
    nominal_thrust_N: 700,
    burn_time_s: 1.5,
    total_impulse_Ns: 1000,
    sample_count: points.length,
    has_mdot: false,
    mean_mdot_kg_s: Number.NaN,
  }
}

vi.mock('@/composers/loadCatalogPropulsion', async () => {
  const actual = await vi.importActual<
    typeof import('@/composers/loadCatalogPropulsion')
  >('@/composers/loadCatalogPropulsion')
  return { ...actual, fetchThrustCurveDataByRef: vi.fn(async () => smallCurve()) }
})

vi.mock('@/api/propulsionPreview', async () => {
  const actual = await vi.importActual<
    typeof import('@/api/propulsionPreview')
  >('@/api/propulsionPreview')
  return {
    ...actual,
    previewPropulsion: vi.fn(async () => ({
      stages: [],
      total_delta_v_mps: 0,
      total_burn_time_s: 0,
      total_propellant_kg: 0,
      total_initial_mass_kg: 0,
      bindings_ok: true,
    })),
  }
})

function curveBackedSolidStage(): StageSpec {
  return {
    ...makeFreshStage(1),
    propulsion: {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 11.11,
      propellant_mass_kg: 1.63,
      propulsion_mode: 'curve',
      thrust_curve_ref: 'Qabthah1/thrust_curve.csv',
      solid: { nominal_thrust_N: 820, isp_s: 248, burn_time_s: 4.77 },
    },
  }
}

// A stage already in table mode whose interior point #1 has been EDITED.
const EDITED_THRUST_N = 12345
function tableModeEditedStage(): StageSpec {
  const curve: OperatorThrustCurvePoint[] = [
    { t_s: 0, thrust_N: 0, mdot_kg_s: null },
    { t_s: 0.5, thrust_N: EDITED_THRUST_N, mdot_kg_s: null },
    { t_s: 1.0, thrust_N: 800, mdot_kg_s: null },
    { t_s: 1.5, thrust_N: 0, mdot_kg_s: null },
  ]
  return {
    ...makeFreshStage(1),
    propulsion: {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 11.11,
      propellant_mass_kg: 1.63,
      propulsion_mode: 'table',
      thrust_curve_ref: 'Qabthah1/thrust_curve.csv',
      operator_thrust_curve: curve,
      thrust_profile_source: 'operator_table',
      solid: { nominal_thrust_N: 820, isp_s: 248, burn_time_s: 4.77 },
    },
  }
}

let wrapper: VueWrapper | null = null
afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
  vi.clearAllMocks()
})

// ---------------------------------------------------------------------------
// 1. Pure — downsample cap (keeps a catalog curve under the wire limit). No
//    mount, so immune to render-loop flakiness.
// ---------------------------------------------------------------------------
describe('downsampleCurveRows — <=256 wire cap for catalog thrust curves', () => {
  const mk = (n: number): OperatorThrustCurvePoint[] =>
    Array.from({ length: n }, (_, i) => ({
      t_s: i * 0.01,
      thrust_N: 500 + 400 * Math.sin((Math.PI * i) / (n - 1)),
      mdot_kg_s: null,
    }))

  it('returns the input unchanged when already within budget', () => {
    expect(downsampleCurveRows(mk(10), 256)).toHaveLength(10)
  })

  it('caps a 5726-row-class curve to <=256 and keeps first + last + peak', () => {
    const rows = mk(5726)
    const out = downsampleCurveRows(rows, 256)
    expect(out.length).toBeGreaterThanOrEqual(2)
    expect(out.length).toBeLessThanOrEqual(256)
    expect(out[0]!.t_s).toBe(rows[0]!.t_s)
    expect(out[out.length - 1]!.t_s).toBe(rows[rows.length - 1]!.t_s)
    const srcPeak = Math.max(...rows.map((r) => r.thrust_N))
    const outPeak = Math.max(...out.map((r) => r.thrust_N))
    expect(outPeak).toBe(srcPeak)
  })

  it('preserves total impulse within 1% under downsampling', () => {
    const rows = mk(5726)
    const out = downsampleCurveRows(rows, 200)
    const imp = (r: OperatorThrustCurvePoint[]) => {
      let s = 0
      for (let i = 1; i < r.length; i++)
        s += 0.5 * (r[i]!.thrust_N + r[i - 1]!.thrust_N) * (r[i]!.t_s - r[i - 1]!.t_s)
      return s
    }
    expect(Math.abs(imp(out) / imp(rows) - 1)).toBeLessThan(0.01)
  })
})

// ---------------------------------------------------------------------------
// 2. Pure — the edited thrust reaches the run wire (Rule #16/#99). Proven by
//    the campaign, guarded here without a browser.
// ---------------------------------------------------------------------------
describe('operator-table thrust edit → run wire (stages_override.thrust_profile)', () => {
  it('carries the edited thrust value into the wire payload; propulsion_spec is null', () => {
    setActivePinia(createPinia())
    const vehicle = useVehicleStore()
    vehicle.update({
      stages: [tableModeEditedStage()],
      missionClass: 'single-stage',
    })

    const override = buildStagesOverride(vehicle.draft)
    expect(override).not.toBeNull()
    const profile = override![0]!.thrust_profile ?? []
    expect(profile[1]!.thrust_n).toBe(EDITED_THRUST_N)
    // Table mode ⇒ propulsion_spec null so the server consumes the explicit
    // thrust_profile (not the catalog CSV).
    expect(override![0]!.propulsion_spec ?? null).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// 3. Mount (light, small curve) — honesty fix + convert affordance.
// ---------------------------------------------------------------------------
describe('PropulsionComposerPane — curve-backed solid honesty + convert', () => {
  function mountWith(stage: StageSpec) {
    setActivePinia(createPinia())
    try {
      localStorage.clear()
    } catch {
      /* jsdom noop */
    }
    const vehicle = useVehicleStore()
    vehicle.update({ stages: [stage], missionClass: 'single-stage' })
    const w = mount(PropulsionComposerPane, {
      global: { provide: { wizardSigned: ref(false) } },
    })
    return { w, vehicle }
  }

  it('disables the misleading manual-mode button (ignored scalars)', async () => {
    const { w } = mountWith(curveBackedSolidStage())
    wrapper = w
    await nextTick()
    const manual = w.find('[data-testid="propulsion-stage-0-mode-manual"]')
    expect(manual.exists()).toBe(true)
    expect(manual.attributes('disabled')).toBeDefined()
  })

  it('convert-to-table switches the stage into editable table mode', async () => {
    const { w, vehicle } = mountWith(curveBackedSolidStage())
    wrapper = w
    await new Promise((r) => setTimeout(r, 0)) // curve-ref watch prefetch
    await nextTick()
    const convert = w.find(
      '[data-testid="propulsion-stage-0-convert-curve-to-table"]',
    )
    expect(convert.exists()).toBe(true)
    await convert.trigger('click')
    await new Promise((r) => setTimeout(r, 0))
    await nextTick()
    const prop = vehicle.draft.stages[0]!.propulsion!
    expect(prop.propulsion_mode).toBe('table')
    expect((prop.operator_thrust_curve ?? []).length).toBeGreaterThanOrEqual(2)
  })
})
