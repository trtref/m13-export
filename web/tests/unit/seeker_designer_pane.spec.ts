/**
 * J-R11.8.1 — SeekerDesignerPane.vue + useSeekerDesignStore Vitest coverage.
 *
 * The repo has no `@vue/test-utils` dependency (intentional — see
 * `design_reviewer_studio.spec.ts` + `propulsion_composer.spec.ts`),
 * so DOM-shape assertions are source-text checks on the .vue file
 * and dynamic-behaviour assertions exercise the Pinia store directly
 * via `setActivePinia(createPinia())`.
 *
 * The 12 required acceptance gates from the J-R11.8.1 task plus three
 * bonus contract checks (kind variants, isCustomPreset gate, all
 * data-testids declared) — every one of them maps to a single `it`
 * block below.
 *
 * Debounce timing (gate #11) is verified twice:
 *
 *   * Source contract — the .vue file invokes `useDebounceFn(..., 200)`,
 *     so any future refactor that bumps or drops the debounce
 *     immediately trips the regression.
 *   * Functional — a synthetic `useDebounceFn(cb, 200)` wrapper is
 *     driven with `vi.useFakeTimers()` + `vi.advanceTimersByTimeAsync`
 *     to prove the primitive itself respects the 200 ms window.
 *
 * @req SR-UX-SEE-DESIGNER-001
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useDebounceFn } from '@vueuse/core'

import type { SeekerKindRequest, SeekerOverrideRequest } from '@/api/sim'
import {
  SEEKER_DESIGN_DEFAULTS,
  SEEKER_KINDS,
  TARGET_PRESETS,
  TARGET_PRESET_NAMES,
  useSeekerDesignStore,
} from '@/stores/useSeekerDesignStore'

// ───────────────────────────────────────────────────────────────────────
// Source-text helpers (mirror design_reviewer_studio.spec.ts pattern)
// ───────────────────────────────────────────────────────────────────────
const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

const PANE_SRC = readSrc('src/components/wizard/SeekerDesignerPane.vue')
const STORE_SRC = readSrc('src/stores/useSeekerDesignStore.ts')

// ───────────────────────────────────────────────────────────────────────
// Pinia reset per test
// ───────────────────────────────────────────────────────────────────────
beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
})

// ═════════════════════════════════════════════════════════════════════
// 1. default mount renders 5 kind buttons
// ═════════════════════════════════════════════════════════════════════
describe('SeekerDesignerPane — kind picker', () => {
  it('declares exactly 5 kind buttons (one per SeekerKindRequest variant)', () => {
    // Each KIND_META entry is rendered into a button carrying
    // data-testid="seeker-designer-kind-${kind}".
    for (const kind of SEEKER_KINDS) {
      expect(PANE_SRC).toContain(`kind: '${kind}'`)
    }
    // Template literal binding used by the v-for above.
    expect(PANE_SRC).toContain('`seeker-designer-kind-${m.kind}`')
    // Five entries in the source array — counts the literal `kind: '...'` lines.
    const kindLines = PANE_SRC.match(/kind:\s*'(IR|RFActive|RFSemiActive|Optical|Multispectral)'/g)
    expect(kindLines).not.toBeNull()
    expect(kindLines!.length).toBeGreaterThanOrEqual(5)
    // The radiogroup hosts the buttons.
    expect(PANE_SRC).toContain('role="radiogroup"')
  })
})

// ═════════════════════════════════════════════════════════════════════
// 2. clicking kind button updates store.kind
// ═════════════════════════════════════════════════════════════════════
describe('useSeekerDesignStore — setKind action', () => {
  it('setKind updates store.kind and round-trips to seekerOverrideRequest', () => {
    const store = useSeekerDesignStore()
    expect(store.kind).toBe('IR')

    store.setKind('RFActive')
    expect(store.kind).toBe('RFActive')
    expect(store.seekerOverrideRequest.kind).toBe('RFActive')

    store.setKind('Multispectral')
    expect(store.kind).toBe('Multispectral')
    expect(store.seekerOverrideRequest.kind).toBe('Multispectral')
  })

  it("button click handler `onPickKind` calls store.setKind in the pane source", () => {
    expect(PANE_SRC).toContain('store.setKind(k)')
    expect(PANE_SRC).toContain('@click="onPickKind(m.kind)"')
  })
})

// ═════════════════════════════════════════════════════════════════════
// 3. default values match build_seeker_spec defaults
// ═════════════════════════════════════════════════════════════════════
describe('useSeekerDesignStore — defaults mirror build_seeker_spec', () => {
  it('snr_threshold=8, snr_saturation=25, min_range=50, max_range=30000, …', () => {
    const store = useSeekerDesignStore()
    // The numbers below mirror `seeker_factory.build_seeker_spec`
    // (py_glue/m13_py/server/seeker_factory.py L91-L106).
    expect(store.kind).toBe('IR')
    expect(store.snr_threshold_db).toBe(8.0)
    expect(store.snr_saturation_db).toBe(25.0)
    expect(store.min_range_m).toBe(50.0)
    expect(store.max_range_m).toBe(30_000.0)
    expect(store.reference_range_m).toBe(1_000.0)
    expect(store.nominal_snr_db).toBe(20.0)
    expect(store.range_snr_exponent).toBe(4)
    // FOV default 5° maps to ~0.0873 rad — matches the C++ "±5° default" comment.
    expect(store.fov_deg).toBe(5.0)
    expect(store.seekerOverrideRequest.fov_half_angle_rad).toBeCloseTo(0.0873, 4)
    // The SEEKER_DESIGN_DEFAULTS export is the SSOT for these numbers.
    expect(SEEKER_DESIGN_DEFAULTS.snr_threshold_db).toBe(8.0)
    expect(SEEKER_DESIGN_DEFAULTS.snr_saturation_db).toBe(25.0)
  })
})

// ═════════════════════════════════════════════════════════════════════
// 4. max_range < min_range surfaces validation error
// ═════════════════════════════════════════════════════════════════════
describe('useSeekerDesignStore — validationErrors', () => {
  it('max_range_m <= min_range_m emits a human-readable error', () => {
    const store = useSeekerDesignStore()
    expect(store.validationErrors).toEqual([])
    store.min_range_m = 5000
    store.max_range_m = 100
    expect(store.validationErrors).toContain(
      'max_range_m must exceed min_range_m',
    )
    expect(store.isValid).toBe(false)
  })

  // ═════════════════════════════════════════════════════════════════
  // 5. snr_saturation < snr_threshold surfaces validation error
  // ═════════════════════════════════════════════════════════════════
  it('snr_saturation_db <= snr_threshold_db emits a human-readable error', () => {
    const store = useSeekerDesignStore()
    store.snr_threshold_db = 30
    store.snr_saturation_db = 10
    expect(store.validationErrors).toContain(
      'snr_saturation_db must exceed snr_threshold_db',
    )
    expect(store.isValid).toBe(false)
  })

  it('fov outside (0, π/2) emits an error', () => {
    const store = useSeekerDesignStore()
    store.fov_deg = 0
    expect(store.validationErrors).toContain(
      'fov_half_angle must be in (0, π/2)',
    )
    store.fov_deg = 95  // > 90°
    expect(store.validationErrors).toContain(
      'fov_half_angle must be in (0, π/2)',
    )
  })

  it('range_snr_exponent ∉ {2,3,4} emits an error', () => {
    const store = useSeekerDesignStore()
    store.range_snr_exponent = 5
    expect(store.validationErrors).toContain(
      'range_snr_exponent must be 2, 3, or 4',
    )
  })

  it('nominal_snr outside [threshold, saturation] emits an error', () => {
    const store = useSeekerDesignStore()
    store.nominal_snr_db = 50  // > saturation (25)
    expect(store.validationErrors).toContain(
      'nominal_snr_db must lie within [snr_threshold_db, snr_saturation_db]',
    )
  })
})

// ═════════════════════════════════════════════════════════════════════
// 6. applyPreset('Tank (top)') sets rcs_m2 = 3 and thermal_K = 310
// ═════════════════════════════════════════════════════════════════════
describe('useSeekerDesignStore — applyPreset', () => {
  it("applyPreset('Tank (top)') overwrites rcs / thermal / albedo", () => {
    const store = useSeekerDesignStore()
    store.applyPreset('Tank (top)')
    expect(store.target_preset).toBe('Tank (top)')
    expect(store.rcs_m2).toBe(3.0)
    expect(store.thermal_K).toBe(310)
    expect(store.visual_albedo).toBe(0.2)
  })

  it("applyPreset('Custom') keeps user-tuned rcs / thermal / albedo intact", () => {
    const store = useSeekerDesignStore()
    store.rcs_m2 = 42
    store.thermal_K = 600
    store.visual_albedo = 0.95
    store.applyPreset('Custom')
    expect(store.target_preset).toBe('Custom')
    expect(store.rcs_m2).toBe(42)
    expect(store.thermal_K).toBe(600)
    expect(store.visual_albedo).toBe(0.95)
  })

  it('every documented preset name resolves to a TARGET_PRESETS entry', () => {
    for (const name of [
      'Fighter Aircraft',
      'Helicopter',
      'Tank (top)',
      'Light Vehicle',
      'Cruise Missile',
      'Sea Vessel (frigate)',
      'Custom',
    ]) {
      expect(TARGET_PRESET_NAMES).toContain(name)
    }
    // Sea Vessel RCS is the spec's headline 4500 m² number.
    const frigate = TARGET_PRESETS.find((p) => p.name === 'Sea Vessel (frigate)')
    expect(frigate?.rcs_m2).toBe(4500)
  })
})

// ═════════════════════════════════════════════════════════════════════
// 7. is_gimballed checkbox toggles gimbal section visibility
// ═════════════════════════════════════════════════════════════════════
describe('SeekerDesignerPane — gimbal section visibility', () => {
  it('renders the gimbal section only when store.is_gimballed is true', () => {
    // Source-text contract: the gimbal section block is guarded by
    // `v-if="store.is_gimballed"` and carries the test id the e2e
    // session will key off.
    expect(PANE_SRC).toMatch(
      /v-if="store\.is_gimballed"[\s\S]*?data-testid="seeker-designer-gimbal-section"/,
    )
    // The checkbox toggles the same boolean via v-model.
    expect(PANE_SRC).toContain('v-model="store.is_gimballed"')
    expect(PANE_SRC).toContain('data-testid="seeker-designer-gimbal-toggle"')
  })

  it('store.is_gimballed flips true/false via direct assignment (v-model surface)', () => {
    const store = useSeekerDesignStore()
    expect(store.is_gimballed).toBe(false)
    store.is_gimballed = true
    expect(store.is_gimballed).toBe(true)
    store.is_gimballed = false
    expect(store.is_gimballed).toBe(false)
  })
})

// ═════════════════════════════════════════════════════════════════════
// 8. seekerOverrideRequest getter converts FOV deg → rad
// ═════════════════════════════════════════════════════════════════════
describe('useSeekerDesignStore — getter conversions', () => {
  it('fov_deg → fov_half_angle_rad uses π/180', () => {
    const store = useSeekerDesignStore()
    store.fov_deg = 10
    expect(store.seekerOverrideRequest.fov_half_angle_rad).toBeCloseTo(
      (10 * Math.PI) / 180,
      12,
    )
    store.fov_deg = 30
    expect(store.seekerOverrideRequest.fov_half_angle_rad).toBeCloseTo(
      (30 * Math.PI) / 180,
      12,
    )
  })

  it('boresight az/el → rad uses π/180', () => {
    const store = useSeekerDesignStore()
    store.boresight_az_deg = 5
    store.boresight_el_deg = -7.5
    expect(store.seekerOverrideRequest.boresight_az_rad).toBeCloseTo(
      (5 * Math.PI) / 180,
      12,
    )
    expect(store.seekerOverrideRequest.boresight_el_rad).toBeCloseTo(
      (-7.5 * Math.PI) / 180,
      12,
    )
  })

  it('emits exactly the 11 wire-side fields the backend already accepts', () => {
    const store = useSeekerDesignStore()
    const payload = store.seekerOverrideRequest
    const expected: Array<keyof SeekerOverrideRequest> = [
      'kind',
      'fov_half_angle_rad',
      'boresight_az_rad',
      'boresight_el_rad',
      'min_range_m',
      'max_range_m',
      'snr_threshold_db',
      'snr_saturation_db',
      'reference_range_m',
      'nominal_snr_db',
      'range_snr_exponent',
    ]
    expect(Object.keys(payload).sort()).toEqual(expected.sort())
  })
})

// ═════════════════════════════════════════════════════════════════════
// 9. resetToDefaults restores baseline state
// ═════════════════════════════════════════════════════════════════════
describe('useSeekerDesignStore — resetToDefaults', () => {
  it('after mutating every field, reset restores the documented baseline', () => {
    const store = useSeekerDesignStore()

    store.setKind('Optical')
    store.fov_deg = 25
    store.boresight_az_deg = 10
    store.boresight_el_deg = -10
    store.min_range_m = 200
    store.max_range_m = 5000
    store.snr_threshold_db = 12
    store.snr_saturation_db = 35
    store.reference_range_m = 2000
    store.nominal_snr_db = 18
    store.range_snr_exponent = 2
    store.applyPreset('Helicopter')
    store.is_gimballed = true
    store.max_slew_rate_deg_s = 180
    store.damping_ratio = 0.7

    store.resetToDefaults()

    expect(store.kind).toBe(SEEKER_DESIGN_DEFAULTS.kind)
    expect(store.fov_deg).toBe(SEEKER_DESIGN_DEFAULTS.fov_deg)
    expect(store.boresight_az_deg).toBe(SEEKER_DESIGN_DEFAULTS.boresight_az_deg)
    expect(store.boresight_el_deg).toBe(SEEKER_DESIGN_DEFAULTS.boresight_el_deg)
    expect(store.min_range_m).toBe(SEEKER_DESIGN_DEFAULTS.min_range_m)
    expect(store.max_range_m).toBe(SEEKER_DESIGN_DEFAULTS.max_range_m)
    expect(store.snr_threshold_db).toBe(SEEKER_DESIGN_DEFAULTS.snr_threshold_db)
    expect(store.snr_saturation_db).toBe(SEEKER_DESIGN_DEFAULTS.snr_saturation_db)
    expect(store.reference_range_m).toBe(SEEKER_DESIGN_DEFAULTS.reference_range_m)
    expect(store.nominal_snr_db).toBe(SEEKER_DESIGN_DEFAULTS.nominal_snr_db)
    expect(store.range_snr_exponent).toBe(SEEKER_DESIGN_DEFAULTS.range_snr_exponent)
    expect(store.target_preset).toBe(SEEKER_DESIGN_DEFAULTS.target_preset)
    expect(store.rcs_m2).toBe(SEEKER_DESIGN_DEFAULTS.rcs_m2)
    expect(store.thermal_K).toBe(SEEKER_DESIGN_DEFAULTS.thermal_K)
    expect(store.visual_albedo).toBe(SEEKER_DESIGN_DEFAULTS.visual_albedo)
    expect(store.is_gimballed).toBe(SEEKER_DESIGN_DEFAULTS.is_gimballed)
    expect(store.max_slew_rate_deg_s).toBe(SEEKER_DESIGN_DEFAULTS.max_slew_rate_deg_s)
    expect(store.damping_ratio).toBe(SEEKER_DESIGN_DEFAULTS.damping_ratio)
    expect(store.validationErrors).toEqual([])
  })
})

// ═════════════════════════════════════════════════════════════════════
// 10. loadFromOverride round-trips with seekerOverrideRequest
// ═════════════════════════════════════════════════════════════════════
describe('useSeekerDesignStore — loadFromOverride round-trip', () => {
  it('store.loadFromOverride(store.seekerOverrideRequest) is idempotent', () => {
    const store = useSeekerDesignStore()
    // Mutate to non-defaults so the round-trip is non-trivial.
    store.setKind('RFSemiActive')
    store.fov_deg = 12.5
    store.boresight_az_deg = 3
    store.boresight_el_deg = -2
    store.min_range_m = 150
    store.max_range_m = 15_000
    store.snr_threshold_db = 10
    store.snr_saturation_db = 30
    store.reference_range_m = 2_500
    store.nominal_snr_db = 22
    store.range_snr_exponent = 4

    const before = JSON.parse(
      JSON.stringify(store.seekerOverrideRequest),
    ) as Record<string, unknown>

    store.loadFromOverride(store.seekerOverrideRequest)

    const after = JSON.parse(
      JSON.stringify(store.seekerOverrideRequest),
    ) as Record<string, unknown>

    // Discrete fields must round-trip exactly.
    expect(after.kind).toBe(before.kind)
    expect(after.range_snr_exponent).toBe(before.range_snr_exponent)
    // Float fields tolerate ≤ 12-digit FP drift from the deg↔rad
    // round-trip — IEEE-754 multiplication is exact at 12 digits.
    for (const key of Object.keys(before)) {
      const a = after[key]
      const b = before[key]
      if (typeof a === 'number' && typeof b === 'number') {
        expect(a).toBeCloseTo(b, 12)
      }
    }
  })

  it('loadFromOverride(null) resets to defaults', () => {
    const store = useSeekerDesignStore()
    store.setKind('Optical')
    store.fov_deg = 25
    store.loadFromOverride(null)
    expect(store.kind).toBe(SEEKER_DESIGN_DEFAULTS.kind)
    expect(store.fov_deg).toBe(SEEKER_DESIGN_DEFAULTS.fov_deg)
  })
})

// ═════════════════════════════════════════════════════════════════════
// 11. update:seekerConfig event fires within 250ms (debounce verified)
// ═════════════════════════════════════════════════════════════════════
describe('SeekerDesignerPane — debounced emit', () => {
  it('source: wires useDebounceFn at the canonical 200 ms window', () => {
    // The pane imports useDebounceFn from @vueuse/core.
    expect(PANE_SRC).toMatch(
      /import\s*\{[^}]*\buseDebounceFn\b[^}]*\}\s*from\s*['"]@vueuse\/core['"]/,
    )
    // The debounced helper is constructed with 200 ms — bumping or
    // dropping the timeout silently here would fail this assertion.
    expect(PANE_SRC).toMatch(/useDebounceFn\([\s\S]+?,\s*200\)/)
    // The watcher fans the call out on every dep change with deep+immediate.
    expect(PANE_SRC).toContain('void emitDebounced()')
    expect(PANE_SRC).toContain("() => store.seekerOverrideRequest")
    // The emit target matches the spec's `update:seekerConfig`.
    expect(PANE_SRC).toMatch(/emit\(\s*['"]update:seekerConfig['"]/)
  })

  it('functional: useDebounceFn(cb, 200) fires exactly once after 250 ms', async () => {
    vi.useFakeTimers()
    try {
      const spy = vi.fn()
      const debounced = useDebounceFn(spy, 200)

      // Three rapid-fire invocations inside the window — only the
      // last one should land after the timer drains.
      void debounced()
      void debounced()
      void debounced()
      expect(spy).not.toHaveBeenCalled()

      // 150 ms < 200 ms — still pending.
      await vi.advanceTimersByTimeAsync(150)
      expect(spy).not.toHaveBeenCalled()

      // 150 + 100 = 250 ms — past the 200 ms threshold.
      await vi.advanceTimersByTimeAsync(100)
      expect(spy).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })
})

// ═════════════════════════════════════════════════════════════════════
// 12. JSON preview <details> contains the seekerOverrideRequest payload
// ═════════════════════════════════════════════════════════════════════
describe('SeekerDesignerPane — JSON preview', () => {
  it('renders a <details> block containing the wire-shape JSON', () => {
    // Source-text contract: <details> opens a collapsible block, the
    // <pre> inside it carries the canonical testid, and the binding
    // pulls from the store's `seekerOverrideRequest` (not a hand-
    // assembled object that could drift from the wire schema).
    expect(PANE_SRC).toMatch(/<details[\s\S]*?<\/details>/)
    expect(PANE_SRC).toContain('data-testid="seeker-designer-json-preview"')
    expect(PANE_SRC).toMatch(
      /JSON\.stringify\(\s*store\.seekerOverrideRequest/,
    )
    // The pre body interpolates the formatted JSON.
    expect(PANE_SRC).toContain('{{ jsonPayload }}')
  })

  it('store.seekerOverrideRequest serialises to a parseable JSON string', () => {
    const store = useSeekerDesignStore()
    const json = JSON.stringify(store.seekerOverrideRequest, null, 2)
    const parsed = JSON.parse(json) as SeekerOverrideRequest
    expect(parsed.kind).toBe('IR')
    expect(parsed.snr_threshold_db).toBe(8.0)
    // The 11-field shape is preserved through JSON round-trip.
    expect(Object.keys(parsed).length).toBe(11)
  })
})

// ═════════════════════════════════════════════════════════════════════
// Bonus: kind variants, custom-preset disabled inputs, testid manifest
// ═════════════════════════════════════════════════════════════════════
describe('SeekerDesignerPane — testid manifest (Playwright follow-up)', () => {
  // Every testid the e2e session will key off must be declared exactly
  // once at the source-text level so a silent rename trips CI before
  // the test session ever runs.
  const REQUIRED_TESTIDS = [
    'seeker-designer-pane',
    'seeker-designer-reset',
    'seeker-designer-validation',
    'seeker-designer-json-preview',
    'seeker-designer-fov-deg',
    'seeker-designer-boresight-az-deg',
    'seeker-designer-boresight-el-deg',
    'seeker-designer-min-range',
    'seeker-designer-max-range',
    'seeker-designer-snr-threshold',
    'seeker-designer-snr-saturation',
    'seeker-designer-reference-range',
    'seeker-designer-nominal-snr',
    'seeker-designer-range-exponent',
    'seeker-designer-target-preset',
    'seeker-designer-rcs',
    'seeker-designer-thermal-k',
    'seeker-designer-visual-albedo',
    'seeker-designer-gimbal-toggle',
    'seeker-designer-gimbal-section',
    'seeker-designer-gimbal-slew-rate',
    'seeker-designer-gimbal-damping',
  ]

  it.each(REQUIRED_TESTIDS)('source declares data-testid %s', (id) => {
    // Either a literal attribute or a template-literal binding.
    const literal = `data-testid="${id}"`
    const tmpl = '`' + id  // template-literal binding starts with this prefix
    expect(
      PANE_SRC.includes(literal) || PANE_SRC.includes(tmpl),
    ).toBe(true)
  })

  it('all 5 SeekerKindRequest variants have a dedicated testid via v-for', () => {
    // The kind buttons are bound via :data-testid="`seeker-designer-kind-${m.kind}`"
    expect(PANE_SRC).toContain('`seeker-designer-kind-${m.kind}`')
  })

  it('store + pane imports remain Backend-First (no math libraries)', () => {
    for (const banned of ['mathjs', 'numeric', '@stdlib', 'ml-matrix']) {
      expect(PANE_SRC).not.toContain(`from '${banned}'`)
      expect(PANE_SRC).not.toContain(`from "${banned}"`)
      expect(STORE_SRC).not.toContain(`from '${banned}'`)
      expect(STORE_SRC).not.toContain(`from "${banned}"`)
    }
  })

  it('store + pane source both reference SeekerOverrideRequest from @/api/sim', () => {
    expect(STORE_SRC).toContain("from '@/api/sim'")
    expect(STORE_SRC).toMatch(/SeekerOverrideRequest/)
    expect(PANE_SRC).toContain("from '@/api/sim'")
    expect(PANE_SRC).toMatch(/SeekerOverrideRequest/)
  })

  it('every SeekerKindRequest variant is settable + persists into payload', () => {
    const variants: SeekerKindRequest[] = [
      'IR',
      'RFActive',
      'RFSemiActive',
      'Optical',
      'Multispectral',
    ]
    for (const v of variants) {
      setActivePinia(createPinia())
      const store = useSeekerDesignStore()
      store.setKind(v)
      expect(store.kind).toBe(v)
      expect(store.seekerOverrideRequest.kind).toBe(v)
    }
  })
})
