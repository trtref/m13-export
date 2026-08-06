// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncControlCard.threeLoopDesign.spec.ts
//
// J-DFA.1 (DESIGN_FROM_AERO_SURFACING_PLAN Wave 1) — the "Design from
// aero" button in the three-loop Advanced section. Pins the consumer
// wiring of the (already-shipping) `designThreeLoopFromAero` backend:
//
//   * Button renders ONLY in the three-loop advanced section (Rule #16
//     wrong-backend surface never mounts).
//   * Click calls `designThreeLoopFromAero` with the resolved preset
//     (`_presetId()` — Rule #23 shared with the stability filter).
//   * Success writes {kA, kQ, kD, kRoll, momentMax} into
//     `gnc.draft.control.threeLoop` (the run forwards them as
//     `control_params.three_loop_*`) + surfaces provenance.
//   * 422 (non-designable airframe) shows an amber error and writes NO
//     gains (Rule #13 fail-loud / Rule #36 no fabrication).
//   * Null preset (custom from-scratch rocket) shows the no-preset
//     message and never calls the backend.

import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { defineComponent, h } from 'vue'
import type { ComponentObjectPropsOptions } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import GncControlCard from '../GncControlCard.vue'
import { useGncStore } from '@/stores/useGncStore'
import { useVehicleStore } from '@/stores/useVehicleStore'

// The mocked design-from-aero call (hoisted so vi.mock's factory can
// close over it without a TDZ trap).
const { designThreeLoopFromAeroMock } = vi.hoisted(() => ({
  designThreeLoopFromAeroMock: vi.fn(),
}))

vi.mock('@/api/controlsPreview', () => ({
  designThreeLoopFromAero: designThreeLoopFromAeroMock,
}))

// ── pane + composable stubs (mirror GncControlCard.spec.ts) ─────────
const _makeStub = (dataTestId: string, props: ComponentObjectPropsOptions = {}) =>
  defineComponent({
    props,
    setup() {
      return () => h('div', { 'data-testid': dataTestId }, `[${dataTestId} stub]`)
    },
  })

vi.mock('@/components/wizard/controller_panes/LqrTuningPane.vue', () => ({
  __esModule: true,
  default: _makeStub('lqr-tuning-pane-stub'),
}))
vi.mock('@/components/wizard/controller_panes/MpcTuningPane.vue', () => ({
  __esModule: true,
  default: _makeStub('mpc-tuning-pane-stub'),
}))
vi.mock('@/components/wizard/controller_panes/SmcTuningPane.vue', () => ({
  __esModule: true,
  default: _makeStub('smc-tuning-pane-stub'),
}))
vi.mock('@/components/wizard/controller_panes/IndiInspectorPane.vue', () => ({
  __esModule: true,
  default: _makeStub('indi-inspector-pane-stub'),
}))
vi.mock('@/components/wizard/controller_panes/AttitudeDesignSummary.vue', () => ({
  __esModule: true,
  default: _makeStub('attitude-design-summary-stub', {
    preset: { type: String, default: '' },
    controller: { type: String, default: '' },
  }),
}))

vi.mock('@/composables/useAlgorithmRegistry', async () => {
  const actual = await vi.importActual<
    typeof import('@/composables/useAlgorithmRegistry')
  >('@/composables/useAlgorithmRegistry')
  return {
    ...actual,
    useAlgorithmRegistry: () => ({
      algorithms: {
        get value() {
          return [
            { id: 'passthrough', display_name: 'Passthrough', availability: 'available', applicable_classifications: ['stable', 'marginal', 'unstable'] },
            { id: 'pid-cascade', display_name: 'PID Cascade', availability: 'available', applicable_classifications: ['stable'] },
            { id: 'three-loop', display_name: 'Three-loop', availability: 'available', applicable_classifications: ['stable', 'marginal'] },
            { id: 'lqr', display_name: 'LQR', availability: 'available', applicable_classifications: ['marginal', 'unstable'] },
            { id: 'linear-mpc', display_name: 'Linear MPC', availability: 'available', applicable_classifications: ['stable', 'marginal', 'unstable'] },
            { id: 'sliding-mode-control', display_name: 'Sliding Mode', availability: 'available', applicable_classifications: ['marginal', 'unstable'] },
            { id: 'h-infinity', display_name: 'H∞', availability: 'available', applicable_classifications: ['marginal', 'unstable'] },
            { id: 'dynamic-inversion', display_name: 'Dynamic Inversion', availability: 'available', applicable_classifications: ['stable', 'marginal', 'unstable'] },
          ]
        },
      },
      boardIncompatibilityReason: () => null,
      actuatorIncompatibilityReason: () => null,
      launcherIncompatibilityReason: () => null,
    }),
  }
})

vi.mock('@/lib/wasm/useDesignFeedback', () => ({
  useDesignFeedback: () => ({ staticMarginDry: { value: null }, update: vi.fn() }),
}))
vi.mock('@/composers/draftToDesignSpec', () => ({
  vehicleDraftToDesignSpec: () => null,
}))
vi.mock('@/composers/familyDesignProfile', () => ({
  getDefaultLaunchAngleDeg: () => 85,
}))

// A canonical happy-path design response (three_loop_* names verbatim).
function happyResponse() {
  return {
    preset: 'fake-rocket',
    three_loop_k_a: 0.42,
    three_loop_k_q: 1.7,
    three_loop_k_d: 0.09,
    three_loop_k_roll: 3.5,
    three_loop_moment_max: [12.0, 480.0, 480.0],
    airframe: {
      velocity_mps: 340.0,
      altitude_m: 5000.0,
      mach: 1.02,
      q_bar_pa: 35000.0,
      iyy_kgm2: 220.0,
      cm_alpha_per_rad: -8.0,
      cn_alpha_per_rad: 18.0,
      cm_delta_per_rad: -2.0,
      cm_q_per_rad: -120.0,
      omega_af_rad_s: 14.3,
      classification: 'stable',
      response_type: 'minimum_phase',
    },
    warnings: [] as string[],
  }
}

// Reach the three-loop "Design from aero" button: pick the chip, then
// open the Advanced section (the button lives in the accel-loop panel).
async function openThreeLoopAdvanced(w: ReturnType<typeof mount>): Promise<void> {
  await w.find('[data-chip="three-loop"]').trigger('click')
  await w.find('[data-mode="static"]').trigger('click')
  await w.find('[data-action="toggle-advanced"]').trigger('click')
}

beforeEach(() => {
  if (typeof localStorage !== 'undefined') localStorage.clear()
  setActivePinia(createPinia())
  designThreeLoopFromAeroMock.mockReset()
})

describe('GncControlCard — three-loop Design-from-aero (J-DFA.1)', () => {
  it('renders the Design button only in the three-loop advanced section (Rule #16)', async () => {
    // Wrong backend: pid-cascade advanced has no design button. Fresh
    // mounts avoid coupling to the (persistent) advanced-toggle state.
    const w1 = mount(GncControlCard)
    await w1.find('[data-chip="pid-cascade"]').trigger('click')
    await w1.find('[data-mode="static"]').trigger('click')
    await w1.find('[data-action="toggle-advanced"]').trigger('click')
    expect(w1.find('[data-testid="three-loop-design-btn"]').exists()).toBe(false)
    // Right backend: three-loop advanced surfaces the design button.
    // Fresh Pinia so w1's pid-cascade pick (shared store) doesn't bleed
    // into w2 and leave the picker closed.
    if (typeof localStorage !== 'undefined') localStorage.clear()
    setActivePinia(createPinia())
    const w2 = mount(GncControlCard)
    await openThreeLoopAdvanced(w2)
    expect(w2.find('[data-testid="three-loop-design-btn"]').exists()).toBe(true)
  })

  it('click calls designThreeLoopFromAero with the resolved preset', async () => {
    const vehicle = useVehicleStore()
    vehicle.draft.cloneSource = 'fake-rocket'
    vehicle.draft.physicsLineage = { kind: 'library-clone', representativeId: 'fake-rocket', recordedAt: '2026-06-22T00:00:00Z' }
    designThreeLoopFromAeroMock.mockResolvedValue(happyResponse())

    const w = mount(GncControlCard)
    await openThreeLoopAdvanced(w)
    await w.find('[data-testid="three-loop-design-btn"]').trigger('click')
    await flushPromises()

    expect(designThreeLoopFromAeroMock).toHaveBeenCalledTimes(1)
    expect(designThreeLoopFromAeroMock).toHaveBeenCalledWith({ preset: 'fake-rocket' })
  })

  it('success writes the designed gains into gnc.draft.control.threeLoop', async () => {
    const vehicle = useVehicleStore()
    const gnc = useGncStore()
    vehicle.draft.cloneSource = 'fake-rocket'
    vehicle.draft.physicsLineage = { kind: 'library-clone', representativeId: 'fake-rocket', recordedAt: '2026-06-22T00:00:00Z' }
    designThreeLoopFromAeroMock.mockResolvedValue(happyResponse())

    const w = mount(GncControlCard)
    await openThreeLoopAdvanced(w)
    await w.find('[data-testid="three-loop-design-btn"]').trigger('click')
    await flushPromises()

    const c = gnc.draft.control as unknown as {
      threeLoop?: { kA?: number; kQ?: number; kD?: number; kRoll?: number; momentMax?: number[] }
    } | null
    expect(c?.threeLoop?.kA).toBe(0.42)
    expect(c?.threeLoop?.kQ).toBe(1.7)
    expect(c?.threeLoop?.kD).toBe(0.09)
    expect(c?.threeLoop?.kRoll).toBe(3.5)
    expect(c?.threeLoop?.momentMax).toEqual([12.0, 480.0, 480.0])
  })

  it('success surfaces the airframe provenance (Mach / ω_AF / classification)', async () => {
    const vehicle = useVehicleStore()
    vehicle.draft.cloneSource = 'fake-rocket'
    vehicle.draft.physicsLineage = { kind: 'library-clone', representativeId: 'fake-rocket', recordedAt: '2026-06-22T00:00:00Z' }
    designThreeLoopFromAeroMock.mockResolvedValue(happyResponse())

    const w = mount(GncControlCard)
    await openThreeLoopAdvanced(w)
    await w.find('[data-testid="three-loop-design-btn"]').trigger('click')
    await flushPromises()

    const prov = w.find('[data-testid="three-loop-design-provenance"]')
    expect(prov.exists()).toBe(true)
    expect(prov.text()).toContain('Mach 1.02')
    expect(prov.text()).toContain('14.3')
    expect(prov.text()).toContain('stable')
    // No error shown on the happy path.
    expect(w.find('[data-testid="three-loop-design-error"]').exists()).toBe(false)
  })

  it('422 (non-designable airframe) shows an error and writes NO gains (Rule #13/#36)', async () => {
    const vehicle = useVehicleStore()
    const gnc = useGncStore()
    vehicle.draft.cloneSource = 'fake-rocket'
    vehicle.draft.physicsLineage = { kind: 'library-clone', representativeId: 'fake-rocket', recordedAt: '2026-06-22T00:00:00Z' }
    designThreeLoopFromAeroMock.mockRejectedValue({
      response: { status: 422, data: { detail: { what: 'Cm_alpha is ~0 (no static restoring moment)' } } },
    })

    const w = mount(GncControlCard)
    await openThreeLoopAdvanced(w)
    await w.find('[data-testid="three-loop-design-btn"]').trigger('click')
    await flushPromises()

    const err = w.find('[data-testid="three-loop-design-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('Cm_alpha is ~0')
    // Rule #36 — gains must NOT be fabricated on failure.
    const c = gnc.draft.control as unknown as { threeLoop?: { kA?: number } } | null
    expect(c?.threeLoop?.kA).toBeUndefined()
    expect(w.find('[data-testid="three-loop-design-provenance"]').exists()).toBe(false)
  })

  it('null preset (custom from-scratch rocket) shows the no-preset message and never calls the backend', async () => {
    // Custom rocket: blank draft (no clone source), no library pick,
    // and no catalog loaded ⇒ defaultRocketId computed resolves null ⇒
    // _presetId() is null. The default jsdom store state already has
    // selectedId=null + rockets=[], so no setup is needed.
    const w = mount(GncControlCard)
    await openThreeLoopAdvanced(w)
    await w.find('[data-testid="three-loop-design-btn"]').trigger('click')
    await flushPromises()

    expect(designThreeLoopFromAeroMock).not.toHaveBeenCalled()
    const err = w.find('[data-testid="three-loop-design-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text().length).toBeGreaterThan(0)
  })
})
