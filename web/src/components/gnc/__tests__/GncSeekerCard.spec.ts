// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncSeekerCard.spec.ts
//
// J-GNC-LIVE-LAB.2.B.8 — mount tests for the Seeker card. Pins:
//   * Master toggle is the gate — disabled state hides kind + essentials.
//   * 5 kind chips (Rule #84 SSOT mirror of SeekerKindRequest).
//   * 3 universal essentials (FOV deg ↔ rad, max range km ↔ m, SNR dB).
//   * Inner LOS-noise sub-toggle + 2 Zarchan Ch.7 scalars (σ, β).
//   * `gnc.draft.seeker` shape stays consistent (enabled / config /
//     losNoise) — wire forward is the GncFlowView spec's job.

import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { defineComponent, h } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import GncSeekerCard from '../GncSeekerCard.vue'
import { useGncStore } from '@/stores/useGncStore'

// Stub the heavy SeekerDesignerPane so the Card's Advanced collapsible
// test can assert wiring (prop forward + emit handler) without spinning
// the full pane (which pulls `useSeekerDesignStore` + lucide icons).
// Same `__esModule: true` envelope GncGainSchedulePanel.spec uses for
// `defineAsyncComponent` resolution under jsdom (Vue's resolver inspects
// the module for ESM markers; a bare `{ default: ... }` trips an
// unhandled rejection even though every assertion still passes).
vi.mock('@/components/wizard/SeekerDesignerPane.vue', () => {
  const Stub = defineComponent({
    name: 'SeekerDesignerPane',
    props: {
      initialOverride: { type: Object, default: null },
    },
    emits: ['update:seekerConfig'],
    setup(_, { emit }) {
      return () =>
        h(
          'div',
          {
            'data-testid': 'seeker-pane-embed',
            onClick: () => {
              // Simulates the pane emitting a full payload after the
              // operator tweaks something inside (target preset, gimbal
              // envelope, etc.). The Card's `onPaneUpdate` must merge
              // this into `gnc.draft.seeker.config`.
              emit('update:seekerConfig', {
                kind: 'RFActive',
                fov_half_angle_rad: 0.0349, // 2°
                max_range_m: 12000,
                snr_threshold_db: 12,
              })
            },
          },
          '[SeekerDesignerPane stub]',
        )
    },
  })
  return { __esModule: true, default: Stub }
})

beforeEach(() => {
  if (typeof localStorage !== 'undefined') localStorage.clear()
  setActivePinia(createPinia())
})

// ── Master toggle ────────────────────────────────────────────────────

describe('GncSeekerCard — master toggle', () => {
  it('default state is DISABLED + summary reads "disabled"', () => {
    const w = mount(GncSeekerCard)
    expect(w.find('[data-action="toggle-enabled"]').attributes('data-enabled')).toBe('false')
    expect(w.find('[data-state="summary"]').attributes('data-seeker-status')).toBe('off')
    expect(w.find('[data-state="summary"]').text()).toContain('Seeker OFF')
    expect(w.find('[data-action="toggle-enabled"]').text()).toContain('Enable seeker')
  })

  it('shows the honest "OFF — wire drops seeker_override" note when disabled', () => {
    const w = mount(GncSeekerCard)
    expect(w.find('[data-state="disabled-note"]').exists()).toBe(true)
    expect(w.find('[data-state="disabled-note"]').text()).toContain('drops')
  })

  it('hides kind + essentials + los-noise sections when disabled', () => {
    const w = mount(GncSeekerCard)
    expect(w.find('[data-section="kind"]').exists()).toBe(false)
    expect(w.find('[data-section="essentials"]').exists()).toBe(false)
    expect(w.find('[data-section="los-noise"]').exists()).toBe(false)
  })

  it('clicking enable writes through to gnc.draft.seeker.enabled + seeds the default IR config', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    expect(gnc.draft.seeker?.enabled).toBe(true)
    // Default config seeded so the operator never sees a blank essentials section (Rule #94).
    expect(gnc.draft.seeker?.config?.kind).toBe('IR')
    expect(gnc.draft.seeker?.config?.fov_half_angle_rad).toBeGreaterThan(0)
    expect(gnc.draft.seeker?.config?.max_range_m).toBeGreaterThan(0)
  })

  it('reveals kind + essentials sections once enabled', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    expect(w.find('[data-section="kind"]').exists()).toBe(true)
    expect(w.find('[data-section="essentials"]').exists()).toBe(true)
    expect(w.find('[data-section="los-noise"]').exists()).toBe(true)
  })

  it('toggling enable OFF preserves the config (R7.34 sandbox — operator can re-enable without re-authoring)', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-chip="RFActive"]').trigger('click')
    expect(gnc.draft.seeker?.config?.kind).toBe('RFActive')
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    expect(gnc.draft.seeker?.enabled).toBe(false)
    // Config kept — re-enable would show RFActive.
    expect(gnc.draft.seeker?.config?.kind).toBe('RFActive')
  })
})

describe('GncSeekerCard — read-only catalog inspection', () => {
  it('surfaces the catalog no-seeker source next to the OFF state and blocks writes', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard, { props: { readOnly: true } })

    const source = w.get('[data-rule88-source="seeker-state"]')
    expect(source.attributes('data-source')).toBe('catalog.seekers[]')
    expect(source.text()).toContain('catalog.seekers[]')
    expect(w.get('[data-state="summary"]').text()).toContain('Seeker OFF · catalog')
    expect(w.get('[data-action="toggle-enabled"]').text()).toContain('read-only')
    expect(w.get('[data-state="disabled-note"]').text()).toContain('catalog reference declares no seeker')
    expect(w.get('[data-action="toggle-enabled"]').attributes('disabled')).toBeDefined()

    await w.get('[data-action="toggle-enabled"]').trigger('click')
    expect(gnc.draft.seeker).toBeNull()
  })

  it('does not fabricate FOV/range/SNR defaults for catalog seeker presence-only data', () => {
    const gnc = useGncStore()
    gnc.update({
      seeker: {
        enabled: true,
        config: null,
        losNoise: null,
      },
    })
    const w = mount(GncSeekerCard, { props: { readOnly: true } })

    expect(w.get('[data-state="summary"]').text()).toContain('Seeker present · catalog only')
    expect(w.get('[data-state="presence-only-note"]').text()).toContain('No FOV/range/SNR defaults')
    expect(w.find('[data-section="kind"]').exists()).toBe(false)
    expect(w.find('[data-section="essentials"]').exists()).toBe(false)
    expect(w.find('[data-section="los-noise"]').exists()).toBe(false)
    expect(w.get('[data-rule88-source="seeker-state"]').attributes('data-source')).toBe('catalog.seekers[]')
  })

  it('keeps authored seeker values inspectable while freezing all card edits', async () => {
    const gnc = useGncStore()
    gnc.update({
      seeker: {
        enabled: true,
        config: {
          kind: 'IR',
          fov_half_angle_rad: 0.0872665,
          max_range_m: 15000,
          snr_threshold_db: 14,
        },
        losNoise: {
          angle_noise_sigma_mrad: 0.7,
          angle_bias_sigma_mrad: 0,
          filter_beta: 0.8,
        },
      },
    })
    const w = mount(GncSeekerCard, { props: { readOnly: true } })

    expect(w.get('[data-rule88-source="seeker-state"]').attributes('data-source')).toBe('catalog.gnc_draft.seeker')
    expect(w.get('[data-state="summary"]').text()).toContain('Seeker ON · catalog')
    expect((w.get('[data-field="fov-deg"]').element as HTMLInputElement).disabled).toBe(true)
    expect((w.get('[data-action="toggle-los-noise"]').element as HTMLButtonElement).disabled).toBe(true)

    await w.get('[data-chip="RFActive"]').trigger('click')
    expect(gnc.draft.seeker?.config?.kind).toBe('IR')

    await w.get('[data-action="toggle-advanced"]').trigger('click')
    expect(w.find('[data-testid="seeker-pane-embed"]').exists()).toBe(false)
    expect(w.get('[data-state="advanced-readonly-wire"]').text()).toContain('"kind": "IR"')
    expect(w.get('[data-state="advanced-readonly-wire"]').text()).toContain('"filter_beta": 0.8')
  })
})

// ── Kind picker ──────────────────────────────────────────────────────

describe('GncSeekerCard — kind picker (Rule #84 SSOT mirror)', () => {
  beforeEach(async () => {
    // Pre-enable for all kind tests.
  })

  it('renders all 5 SeekerKindRequest chips when enabled', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    for (const id of ['IR', 'RFActive', 'RFSemiActive', 'Optical', 'Multispectral']) {
      expect(w.find(`[data-chip="${id}"]`).exists()).toBe(true)
    }
  })

  it('default kind chip is IR (matches the seeded config)', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    expect(w.find('[data-chip="IR"]').classes()).toContain('border-accent')
  })

  it('chip click writes through to gnc.draft.seeker.config.kind', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-chip="Optical"]').trigger('click')
    expect(gnc.draft.seeker?.config?.kind).toBe('Optical')
  })
})

// ── Essentials ───────────────────────────────────────────────────────

describe('GncSeekerCard — universal essentials (FOV / range / SNR)', () => {
  it('mounts the physical envelope beside the essentials and follows the authored values', async () => {
    const w = mount(GncSeekerCard)
    expect(w.get('[data-testid="seeker-envelope-visualizer"]').attributes('data-state')).toBe('off')
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    expect(w.get('[data-testid="seeker-envelope-visualizer"]').attributes('data-state')).toBe('ready')
    expect(w.find('[data-testid="seeker-envelope-geometry"]').exists()).toBe(true)
    expect(w.find('[data-testid="seeker-snr-profile"]').exists()).toBe(true)
  })

  it('forwards only the supplied backend run report into the evidence surface', async () => {
    const w = mount(GncSeekerCard, {
      props: {
        runReport: {
          kind: 'IR',
          measurements_total: 10,
          locked_ticks: 7,
          lock_acquired_time_s: 1,
          lock_lost_time_s: 4,
          lock_duration_s: 3,
          max_range_during_lock_m: 1500,
          min_range_during_lock_m: 200,
          peak_snr_db: 22,
          final_snr_db: 11,
          final_los_rate_dps_norm: 0.25,
          lost_of_lock_count: 1,
          primary_fail_reason: 'SnrTooLow',
          target_position_ned: [1000, 0, 0],
          target_velocity_ned: [0, 0, 0],
        },
      },
    })
    expect(w.get('[data-testid="seeker-run-evidence"]').text()).toContain('7 / 10')
    expect(w.get('[data-testid="seeker-run-evidence"]').text()).toContain('SnrTooLow')
  })

  it('FOV slider value is shown in degrees (the rad → deg conversion is hidden from the operator)', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    // Default 0.0524 rad ≈ 3°.
    const fovInput = w.find('[data-field="fov-deg"]').element as HTMLInputElement
    expect(Number(fovInput.value)).toBeCloseTo(3, 0)
  })

  it('FOV input writes back as radians (Rule #14 wire-shape parity with Pydantic)', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-field="fov-deg"]').setValue(10)
    // 10° = 10 × π/180 rad.
    expect(gnc.draft.seeker?.config?.fov_half_angle_rad).toBeCloseTo(
      10 * (Math.PI / 180),
      4,
    )
  })

  it('Max range input writes back as metres (km → m conversion)', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-field="max-range-km"]').setValue(25)
    expect(gnc.draft.seeker?.config?.max_range_m).toBeCloseTo(25_000, 0)
  })

  it('SNR threshold input writes back as dB (no conversion)', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-field="snr-threshold-db"]').setValue(18)
    expect(gnc.draft.seeker?.config?.snr_threshold_db).toBeCloseTo(18, 0)
  })

  it('summary mirrors the kind + FOV + range (Rule #36 honest)', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    // Default: IR · 3.0° · 5.0 km.
    expect(w.find('[data-state="summary"]').text()).toContain('IR')
    expect(w.find('[data-state="summary"]').text()).toContain('3.0°')
    expect(w.find('[data-state="summary"]').text()).toContain('5.0 km')
  })
})

// ── LOS-noise sub-toggle (Zarchan Ch.7) ──────────────────────────────

describe('GncSeekerCard — LOS-noise sub-toggle (Zarchan Ch.7)', () => {
  it('default state is OFF (gnc.draft.seeker.losNoise = null)', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    expect(gnc.draft.seeker?.losNoise).toBeNull()
    expect(w.find('[data-action="toggle-los-noise"]').attributes('data-enabled')).toBe('false')
  })

  it('hides the σ + β sliders when LOS-noise is OFF', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    expect(w.find('[data-field="angle-noise-sigma-mrad"]').exists()).toBe(false)
    expect(w.find('[data-field="filter-beta"]').exists()).toBe(false)
  })

  it('toggling LOS-noise ON seeds defaults (σ=0.5 mrad, β=0.8) — Zarchan Table 7.1 nominal', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-los-noise"]').trigger('click')
    expect(gnc.draft.seeker?.losNoise?.angle_noise_sigma_mrad).toBeCloseTo(0.5, 2)
    expect(gnc.draft.seeker?.losNoise?.filter_beta).toBeCloseTo(0.8, 2)
  })

  it('reveals the σ + β sliders once LOS-noise is ON', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-los-noise"]').trigger('click')
    expect(w.find('[data-field="angle-noise-sigma-mrad"]').exists()).toBe(true)
    expect(w.find('[data-field="filter-beta"]').exists()).toBe(true)
  })

  it('σ slider writes through to gnc.draft.seeker.losNoise.angle_noise_sigma_mrad', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-los-noise"]').trigger('click')
    await w.find('[data-field="angle-noise-sigma-mrad"]').setValue(2.5)
    expect(gnc.draft.seeker?.losNoise?.angle_noise_sigma_mrad).toBeCloseTo(2.5, 2)
  })

  it('β slider writes through + clamps at 0.99 (server validator MAX, never 1.0)', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-los-noise"]').trigger('click')
    await w.find('[data-field="filter-beta"]').setValue(2.0)
    // Clamped to the slider max (0.99).
    expect(gnc.draft.seeker?.losNoise?.filter_beta).toBeCloseTo(0.99, 2)
  })

  it('toggling LOS-noise OFF after ON nulls the losNoise (Rule #36 — wire drops the field)', async () => {
    const gnc = useGncStore()
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-los-noise"]').trigger('click')
    await w.find('[data-action="toggle-los-noise"]').trigger('click')
    expect(gnc.draft.seeker?.losNoise).toBeNull()
  })
})

describe('GncSeekerCard — active prop', () => {
  it('active prop paints the cyan accent edge', () => {
    const w = mount(GncSeekerCard, { props: { active: true } })
    expect(w.find('[data-active-edge="true"]').exists()).toBe(true)
  })
})

// ── J-GNC-LIVE-LAB.SEEKER-EXPERT — Advanced (SeekerDesignerPane) ────

describe('GncSeekerCard — advanced (SeekerDesignerPane embed)', () => {
  it('does NOT render the Advanced toggle while the seeker master is disabled', () => {
    const w = mount(GncSeekerCard)
    expect(w.find('[data-action="toggle-advanced"]').exists()).toBe(false)
  })

  it('renders the Advanced toggle (collapsed) once the seeker is enabled', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    const toggle = w.find('[data-action="toggle-advanced"]')
    expect(toggle.exists()).toBe(true)
    expect(toggle.attributes('aria-expanded')).toBe('false')
    // collapsed → pane stub not mounted yet (defineAsyncComponent
    // resolution never settles inside a sync mount under jsdom, but
    // the v-if guard already prevents the import from running).
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(false)
  })

  it('clicking Advanced flips aria-expanded + renders the embed container with the Rule #94 marker', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-advanced"]').trigger('click')
    const toggle = w.find('[data-action="toggle-advanced"]')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    const open = w.find('[data-state="advanced-open"]')
    expect(open.exists()).toBe(true)
    expect(open.attributes('data-rule94-surface')).toBe('seeker-designer-pane-embed')
  })

  it('clicking Advanced twice collapses again (chevron + aria toggle round-trip)', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-advanced"]').trigger('click')
    await w.find('[data-action="toggle-advanced"]').trigger('click')
    expect(w.find('[data-action="toggle-advanced"]').attributes('aria-expanded')).toBe('false')
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(false)
  })

  it('renders the advancedNote i18n string so the operator sees the wire-shape note before opening the embed', async () => {
    const w = mount(GncSeekerCard)
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-advanced"]').trigger('click')
    const open = w.find('[data-state="advanced-open"]')
    // The note mentions "target presets" + "boresight" + "gimbal" so
    // any one of those tokens is sufficient evidence the i18n key
    // resolved (avoids brittle full-string match).
    expect(open.text()).toMatch(/preset|target|boresight|gimbal/i)
  })

  it('disabling the seeker after opening Advanced hides the embed entirely (no zombie pane)', async () => {
    const w = mount(GncSeekerCard)
    // Open the pane in the enabled state first.
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    await w.find('[data-action="toggle-advanced"]').trigger('click')
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(true)
    // Now disable — the whole `v-if="isEnabled"` block (which wraps
    // both the essentials AND the Advanced) must collapse.
    await w.find('[data-action="toggle-enabled"]').trigger('click')
    expect(w.find('[data-action="toggle-advanced"]').exists()).toBe(false)
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(false)
  })
})
