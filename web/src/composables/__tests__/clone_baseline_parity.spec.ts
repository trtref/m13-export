// SPDX-License-Identifier: Apache-2.0
// web/src/composables/__tests__/clone_baseline_parity.spec.ts
//
// Regression proof for J-VEHICLE-BASELINE-PARITY (2026-05-30) — the
// Sandbox diff must report ZERO modifications for a catalog clone the
// operator has not touched.
//
// Root cause it locks (Rule #15): pre-fix the baseline was re-derived via
// a SHORTER pipeline than the loaded draft —
//
//   loaded draft = vehicleDraftFromSpec(spec) + hydrateDraftPropulsion
//                  + page aero/thermal bootstraps + live timestamps
//   baseline     = vehicleDraftFromSpec(spec)            (only)
//
// so an UNTOUCHED clone reported 5 phantom "modifications" (createdAt,
// lastEditedAt, stages.0.propulsion, aerodynamics, thermal). The fix
// makes both sides run the SAME content pipeline (vehicleDraftFromSpec
// now seeds aerodynamics/thermal; useBaseline now hydrates propulsion)
// and the diff excludes machine-managed timestamps — so an untouched
// clone shows 0, and a single real edit shows exactly 1.
//
// This exercises the REAL composers end-to-end (no test doubles at the
// SoT boundary; only the global `fetch` for the thrust-curve CSV is
// stubbed, mirroring `loadCatalogPropulsion`'s catalog read).
//
// @req SR-DSN-SANDBOX-BASELINE-001 Rule #34 Rule #36 Rule #23 Rule #15
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import { vehicleDraftFromSpec } from '@/composers/specToDraft'
import { hydrateDraftPropulsion } from '@/composers/loadCatalogPropulsion'
import { useDraftDiff } from '@/composables/useDraftDiff'
import type { RocketSpec } from '@/types/rocket'

const QABTHAH1_CSV = `Time [second],Thrust [N],mdot [kg/s]
0.0,100,0.05
0.5,1005,0.45
2.5,900,0.40
4.0,500,0.22
4.77,0,0`

function installFetchStub(): ReturnType<typeof vi.fn> {
  const f = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('.csv')) return new Response(QABTHAH1_CSV, { status: 200 })
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', f)
  return f
}

/** Minimal catalog spec with a v2 solid stage that points at a CSV. */
function makeSpec(): RocketSpec {
  const ref_length_m = 1.094
  const ref_diameter_m = 0.13
  const radius = ref_diameter_m / 2
  return {
    id: 'Qabthah1',
    name: 'Qabthah1',
    mass_dry_kg: 11.11,
    propellant_mass_kg: 1.63,
    cg_dry_body_m: [0.6, 0, 0],
    cg_propellant_body_m: [0.65, 0, 0],
    inertia_dry_kgm2: [0.02, 0.4, 0.4],
    inertia_full_kgm2: [0.03, 0.5, 0.5],
    ref_diameter_m,
    ref_length_m,
    ref_area_m2: Math.PI * radius * radius,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    tailFins: {
      count: 4,
      root_chord_m: 0.13,
      tip_chord_m: 0.06,
      span_m: 0.135,
      sweep_deg: 30,
      thickness_m: 0.004,
      position_from_tail_m: 0.13,
      roll_phase_rad: Math.PI / 4,
    },
    canardFins: null,
    _v2: {
      meta: {
        id: 'Qabthah1',
        display_name: 'Qabthah1',
        family: 'anti_tank_atgm',
      },
      mass: { mass_dry_kg: 11.11, mass_propellant_kg: 1.63 },
      stages: [
        {
          propellant: 'solid',
          solid: { thrust_curve_csv: 'thrust_curve.csv' },
          mass: { mass_dry_kg: 11.11, mass_propellant_kg: 1.63 },
        },
      ],
    },
  } as unknown as RocketSpec
}

/** Run the full load pipeline: convert + hydrate propulsion from catalog. */
async function loadClone(spec: RocketSpec) {
  const draft = vehicleDraftFromSpec(spec)
  await hydrateDraftPropulsion(draft, spec, spec.id)
  return draft
}

describe('Sandbox baseline parity — untouched clone shows 0 modifications', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('draft + baseline through the same pipeline → 0 content diffs', async () => {
    installFetchStub()
    const spec = makeSpec()

    const liveDraft = await loadClone(spec)
    // The baseline is derived LATER (different machine timestamps) — the
    // exact lazy-derivation timing of `useBaseline`.
    await new Promise((r) => setTimeout(r, 2))
    const baselineDraft = await loadClone(spec)

    const handle = useDraftDiff(ref(liveDraft), ref(baselineDraft))
    // The only raw differences are createdAt/lastEditedAt (excluded as
    // machine metadata) — so the content diff is empty.
    expect([...handle.modifiedPaths.value]).toEqual([])
    expect(handle.count.value).toBe(0)
  })

  it('the three derivation-parity fields are present after load', async () => {
    installFetchStub()
    const draft = await loadClone(makeSpec())
    // Propulsion hydrated from the catalog CSV (was the phantom #3).
    expect(draft.stages[0]!.propulsion).not.toBeNull()
    expect(draft.stages[0]!.propulsion?.thrust_curve_ref).toBe(
      'Qabthah1/thrust_curve.csv',
    )
    // aerodynamics + thermal seeded by vehicleDraftFromSpec (were #4/#5),
    // matching the Page 1.7/1.8 bootstrap defaults via the shared factory.
    expect(draft.aerodynamics).not.toBeNull()
    expect(draft.aerodynamics?.preset).toBe('tactical-tail')
    expect(draft.thermal).not.toBeNull()
    expect(draft.thermal?.ablationMaterial).toBe('carbon-carbon')
  })

  it('a single real operator edit surfaces as exactly one modification', async () => {
    installFetchStub()
    const spec = makeSpec()
    const baselineDraft = await loadClone(spec)
    const liveDraft = await loadClone(spec)

    // Operator changes one real content field on Page 1.2.
    liveDraft.frame!.length_m = (liveDraft.frame!.length_m ?? 1) + 0.5

    const handle = useDraftDiff(ref(liveDraft), ref(baselineDraft))
    expect([...handle.modifiedPaths.value]).toEqual(['frame.length_m'])
    expect(handle.count.value).toBe(1)
  })
})
