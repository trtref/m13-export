// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncNavigationCard.spec.ts
//
// J-GNC-LIVE-LAB.2.B.2 — mount tests for the Navigation card. Pins
// the MVP behaviour and the Rule #83 / Rule #84 contracts:
//
//   * picker renders the server registry, including runnable and disabled
//     catalog entries plus explicit simulation/flight eligibility.
//   * Clicking a chip writes the FULL `defaultNavigationSpec()` seed
//     + sets `backend`, so the wire fields are always valid (Rule
//     #94 starting-point — no NaN sliders).
//   * Per-backend essentials match the C++ contract:
//       - truth → no scalars (honest note only)
//       - noisy → no scalars on THIS card (points at Stage 3.1)
//       - ekf15/22/ukf/ckf → 2 scalars editing `ekfQDiag[0]` and
//         `ekfRDiag[0]` (the run-wire fields, NOT `q`/`r`).
//   * Editing a scalar preserves the rest of the diagonal — only
//     index 0 changes (Page 3.2 owns the full editor for slice
//     2.B.3 migration).

import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/composables/useAlgorithmRegistry', async () => {
  const { ref } = await import('vue')
  const rows = [
    ['truth', 'Truth', true, false, false],
    ['noisy', 'Noisy truth', true, false, false],
    ['ekf15', 'EKF-15', true, true, true],
    ['ekf22', 'EKF-22', true, true, true],
    ['ukf15', 'UKF-15', true, true, true],
    ['ckf15', 'CKF-15', true, true, true],
    ['chain', 'Estimator chain', true, false, false],
    ['factor-graph', 'Factor graph', false, false, false],
    ['mht', 'MHT', false, false, false],
  ].map(([id, display_name, runnable, flight_runnable, chain_child]) => ({
    id,
    display_name,
    runnable,
    flight_runnable,
    chain_child,
    availability: runnable ? 'available' : 'unavailable',
    reason: runnable ? null : 'not a real-time vehicle-state estimator',
  }))
  return {
    useAlgorithmRegistry: () => ({
      algorithms: ref(rows),
      loading: ref(false),
      error: ref(null),
      isSelectable: (entry: { runnable?: boolean; availability?: string }) =>
        entry.runnable !== false && entry.availability !== 'unavailable',
    }),
  }
})

import GncNavigationCard from '../GncNavigationCard.vue'
import { useGncStore } from '@/stores/useGncStore'
import { useGncLiveComparison } from '@/stores/useGncLiveComparison'
import { defaultNavigationSpec } from '@/types/gnc'

beforeEach(() => {
  if (typeof localStorage !== 'undefined') localStorage.clear()
  setActivePinia(createPinia())
})

describe('GncNavigationCard — picker (Rule #84 SSOT mirror)', () => {
  it('renders the full registry with runtime and flight eligibility', () => {
    const w = mount(GncNavigationCard)
    for (const id of [
      'truth', 'noisy', 'ekf15', 'ekf22', 'ukf15', 'ckf15',
      'chain', 'mht', 'factor-graph',
    ]) expect(w.find(`[data-chip="${id}"]`).exists()).toBe(true)
    expect(w.find('[data-chip="chain"]').attributes('disabled')).toBeUndefined()
    expect(w.find('[data-chip="chain"] [data-badge="simulation-only"]').exists()).toBe(true)
    expect(w.find('[data-chip="mht"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-chip="factor-graph"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-chip="ekf15"]').attributes('data-flight-runnable')).toBe('true')
  })

  it('authors an ordered native chain and preserves it across A→B→A', async () => {
    const gnc = useGncStore()
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="chain"]').trigger('click')
    expect(gnc.draft.navigation?.backend).toBe('chain')
    expect(gnc.draft.navigation?.chain?.stages).toEqual([
      { backend: 'ekf15', phase: 'boost', enabled: true },
      { backend: 'ukf15', phase: 'coast', enabled: true },
    ])
    expect(w.findAll('[data-chain-stage]')).toHaveLength(2)
    await w.find('[data-action="add-chain-stage"]').trigger('click')
    expect(gnc.draft.navigation?.chain?.stages).toHaveLength(3)

    await w.find('[data-action="change-selection"]').trigger('click')
    await w.find('[data-chip="ekf15"]').trigger('click')
    expect(gnc.draft.navigation?.chain).toBeUndefined()
    await w.find('[data-action="change-selection"]').trigger('click')
    await w.find('[data-chip="chain"]').trigger('click')
    expect(gnc.draft.navigation?.chain?.stages).toEqual([
      { backend: 'ekf15', phase: 'boost', enabled: true },
      { backend: 'ukf15', phase: 'coast', enabled: true },
    ])
  })

  it('navigation_backend selector writes truth → noisy → truth', async () => {
    const gnc = useGncStore()
    const w = mount(GncNavigationCard)
    const observedNavigationBackends: string[] = []

    await w.find('[data-chip="truth"]').trigger('click')
    observedNavigationBackends.push(gnc.draft.navigation?.backend ?? '')
    await w.find('[data-action="change-selection"]').trigger('click')
    await w.find('[data-chip="noisy"]').trigger('click')
    observedNavigationBackends.push(gnc.draft.navigation?.backend ?? '')
    await w.find('[data-action="change-selection"]').trigger('click')
    await w.find('[data-chip="truth"]').trigger('click')
    observedNavigationBackends.push(gnc.draft.navigation?.backend ?? '')

    expect(observedNavigationBackends).toEqual(['truth', 'noisy', 'truth'])
  })

  it('chip click seeds the full default spec + writes through to the store', async () => {
    const gnc = useGncStore()
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')
    expect(gnc.draft.navigation?.backend).toBe('ekf15')
    // Rule #94 starting-point: defaults seed in so the wire fields
    // are valid + the scalars in the essentials render non-NaN.
    expect(Array.isArray(gnc.draft.navigation?.ekfQDiag)).toBe(true)
    expect((gnc.draft.navigation?.ekfQDiag ?? []).length).toBeGreaterThan(0)
    expect(Array.isArray(gnc.draft.navigation?.ekfRDiag)).toBe(true)
  })

  it('switching from EKF15 to UKF15 keeps the ekfQDiag/ekfRDiag the operator tuned', async () => {
    const gnc = useGncStore()
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')
    // Tweak the process-noise scalar so we can detect preservation.
    await w.find('[data-field="ekf-q"]').setValue('0.99')
    // Re-open the picker (the previous click hid it — correct UX).
    await w.find('[data-action="change-selection"]').trigger('click')
    await w.find('[data-chip="ukf15"]').trigger('click')
    expect(gnc.draft.navigation?.backend).toBe('ukf15')
    // Sandbox: keep what the operator tuned.
    expect((gnc.draft.navigation?.ekfQDiag ?? [])[0]).toBe(0.99)
  })
})

describe('GncNavigationCard — essentials per backend', () => {
  it('truth shows the perfect-knowledge note, no scalars', async () => {
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="truth"]').trigger('click')
    expect(w.find('[data-essentials="truth"]').exists()).toBe(true)
    expect(w.find('[data-field="ekf-q"]').exists()).toBe(false)
    expect(w.find('[data-field="ekf-r"]').exists()).toBe(false)
    expect(w.text()).toContain('Perfect-knowledge passthrough')
  })

  it('noisy points at Stage 3.1 (Sensors) — no scalars on THIS card', async () => {
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="noisy"]').trigger('click')
    expect(w.find('[data-essentials="noisy"]').exists()).toBe(true)
    // Sensor multipliers live elsewhere — Rule #38 honest about it.
    expect(w.text()).toContain('Sensor noise multipliers live on Stage 3.1')
    expect(w.find('[data-field="ekf-q"]').exists()).toBe(false)
  })

  it('every Kalman backend renders the 2 run-wire essentials', async () => {
    for (const id of ['ekf15', 'ekf22', 'ukf15', 'ckf15']) {
      // Fresh pinia per iteration — otherwise the prior backend's
      // selection persists and the next mount lands with the picker
      // already closed (so the next `[data-chip=...]` query finds
      // an empty DOMWrapper). Same lesson as the GncControlCard
      // backend-swap test (F40 isolation).
      if (typeof localStorage !== 'undefined') localStorage.clear()
      setActivePinia(createPinia())
      const w = mount(GncNavigationCard)
      await w.find(`[data-chip="${id}"]`).trigger('click')
      expect(w.find(`[data-essentials="${id}"]`).exists()).toBe(true)
      expect(w.find('[data-field="ekf-q"]').exists()).toBe(true)
      expect(w.find('[data-field="ekf-r"]').exists()).toBe(true)
    }
  })
})

describe('GncNavigationCard — essentials wire-through (Rule #83 — write the run-wire fields, NOT q/r)', () => {
  it('typing into Q writes through to navigation.ekfQDiag[0], preserves the rest', async () => {
    const gnc = useGncStore()
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')
    await w.find('[data-field="ekf-q"]').setValue('0.13')
    expect((gnc.draft.navigation?.ekfQDiag ?? [])[0]).toBe(0.13)
    // Indices 1..3 must remain at the seeded defaults — operator
    // only edited index 0, the rest belongs to Page 3.2's full editor.
    const diag = gnc.draft.navigation?.ekfQDiag ?? []
    expect(diag.length).toBeGreaterThanOrEqual(4)
    expect(diag.slice(1)).not.toContain(0.13)
  })

  it('typing into R writes through to navigation.ekfRDiag[0]', async () => {
    const gnc = useGncStore()
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')
    await w.find('[data-field="ekf-r"]').setValue('2.5')
    expect((gnc.draft.navigation?.ekfRDiag ?? [])[0]).toBe(2.5)
  })

  it('NEVER touches the persist-side covariance q/r (Rule #83 founding invariant)', async () => {
    const gnc = useGncStore()
    const w = mount(GncNavigationCard)
    // Capture the seed values written on first chip click.
    await w.find('[data-chip="ekf15"]').trigger('click')
    const qBefore = [...(gnc.draft.navigation?.q ?? [])]
    const rBefore = [...(gnc.draft.navigation?.r ?? [])]
    // Edit run-wire scalars.
    await w.find('[data-field="ekf-q"]').setValue('99.9')
    await w.find('[data-field="ekf-r"]').setValue('77.7')
    // The persist-side diagonals MUST be untouched — they are
    // design-time references per Rule #83 founding; the run-wire
    // owns the operator's edits via ekfQDiag/ekfRDiag.
    expect(gnc.draft.navigation?.q).toEqual(qBefore)
    expect(gnc.draft.navigation?.r).toEqual(rBefore)
  })
})

describe('GncNavigationCard — Change re-opens the picker', () => {
  it('clicking Change re-shows the picker, essentials hide', async () => {
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf22"]').trigger('click')
    expect(w.find('[data-state="picker-open"]').exists()).toBe(false)
    await w.find('[data-action="change-selection"]').trigger('click')
    expect(w.find('[data-state="picker-open"]').exists()).toBe(true)
    expect(w.find('[data-essentials="ekf22"]').exists()).toBe(false)
  })
})

describe('GncNavigationCard — read-only catalog inspection', () => {
  it('keeps tabs/source visible but blocks backend and Q/R mutation', async () => {
    const gnc = useGncStore()
    gnc.update({
      navigation: {
        ...defaultNavigationSpec(),
        backend: 'ekf15',
        ekfQDiag: [0.05, 0.005, 1e-4, 1e-6],
        ekfRDiag: [4.0, 0.04, 1.0],
      },
    })
    const qBefore = [...(gnc.draft.navigation?.ekfQDiag ?? [])]
    const rBefore = [...(gnc.draft.navigation?.ekfRDiag ?? [])]
    const w = mount(GncNavigationCard, { props: { readOnly: true } })

    const changeBtn = w.find('[data-action="change-selection"]')
    expect(changeBtn.exists()).toBe(true)
    expect(changeBtn.attributes('disabled')).toBeDefined()
    expect(changeBtn.attributes('data-change-disabled')).toBe('true')
    await changeBtn.trigger('click')
    expect(w.find('[data-state="picker-open"]').exists()).toBe(false)

    expect(w.find('[data-field="ekf-q"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-field="ekf-q"]').classes()).toContain('disabled:opacity-100')
    expect(w.find('[data-rule88-source="navigation-tuning"]').text()).toContain(
      'recommended_gnc.navigation_tuning',
    )

    await w.find('[data-tab="tuning"]').trigger('click')
    expect(w.find('[data-tab-panel="tuning"]').exists()).toBe(true)
    expect(w.find('[data-field="nav-q-0"]').attributes('disabled')).toBeDefined()
    await w.find('[data-field="nav-q-0"]').setValue('0.99')
    await w.find('[data-field="nav-r-0"]').setValue('9.9')
    expect(gnc.draft.navigation?.ekfQDiag).toEqual(qBefore)
    expect(gnc.draft.navigation?.ekfRDiag).toEqual(rBefore)

    await w.find('[data-tab="diagnostics"]').trigger('click')
    expect(w.find('[data-tab-panel="diagnostics"]').exists()).toBe(true)
  })
})

describe('GncNavigationCard — professional tabs + active prop', () => {
  it('renders the tabbed professional layout and keeps Advanced toggle out of this card', async () => {
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')

    expect(w.find('[data-layout-section="nav-professional-card"]').exists()).toBe(true)
    expect(w.find('[data-section="nav-tabs"]').exists()).toBe(true)
    expect(w.find('[data-tab="essentials"]').exists()).toBe(true)
    expect(w.find('[data-tab="tuning"]').exists()).toBe(true)
    expect(w.find('[data-tab="diagnostics"]').exists()).toBe(true)
    expect(w.find('[data-action="toggle-advanced"]').exists()).toBe(false)
  })

  it('Tuning tab surfaces full Q (4) + R (3) diagonals for ekf15/ukf15/ckf15 in-card', async () => {
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')
    await w.find('[data-tab="tuning"]').trigger('click')
    // 4 Q entries (accel/gyro density + accel/gyro bias RW).
    for (let i = 0; i < 4; i++) {
      expect(w.find(`[data-field="nav-q-${i}"]`).exists()).toBe(true)
    }
    // 3 R entries (gps pos + gps vel + baro).
    for (let i = 0; i < 3; i++) {
      expect(w.find(`[data-field="nav-r-${i}"]`).exists()).toBe(true)
    }
    expect(w.find('[data-tab-panel="tuning"]').text()).not.toContain('Page 3.2')
  })

  it('Tuning tab surfaces full Q (7) + R (4) diagonals for ekf22 in-card (per-axis mag/baro)', async () => {
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf22"]').trigger('click')
    await w.find('[data-tab="tuning"]').trigger('click')
    for (let i = 0; i < 7; i++) {
      expect(w.find(`[data-field="nav-q-${i}"]`).exists()).toBe(true)
    }
    for (let i = 0; i < 4; i++) {
      expect(w.find(`[data-field="nav-r-${i}"]`).exists()).toBe(true)
    }
  })

  it('Diagnostics tab identifies current-run telemetry without touching q/r', async () => {
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')
    await w.find('[data-tab="diagnostics"]').trigger('click')
    expect(w.find('[data-tab-panel="diagnostics"]').exists()).toBe(true)
    expect(w.find('[data-tab-panel="diagnostics"]').text()).toContain('current run telemetry')
  })

  it('renders an authoritative covariance ellipse and unsupported Mag state', async () => {
    const live = useGncLiveComparison()
    live.currentTrajectory = {
      gncTrace: [{
        t: 5,
        nav: {
          health: 1,
          has_position_covariance: true,
          position_covariance_ned_m2: [9, 0, 0, 4, 0, 1],
          gps: { supported: true, attempts: 5, accepted: 4, rejected: 1, last_attempt_time_s: 5, last_accepted_time_s: 4.8, last_status: 1 },
          imu: { supported: true, samples: 50, propagated: 50, invalid: 0, last_sample_time_s: 5, last_propagated_time_s: 5, last_status: 3 },
          baro: { supported: true, attempts: 10, accepted: 10, rejected: 0, last_attempt_time_s: 5, last_accepted_time_s: 5, last_status: 1 },
          mag: { supported: false, attempts: 0, accepted: 0, rejected: 0, last_attempt_time_s: -1, last_accepted_time_s: -1, last_status: 5 },
        },
      }],
    } as never
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')
    await w.find('[data-tab="diagnostics"]').trigger('click')
    expect(w.find('[data-testid="navigation-covariance-ellipse"]').exists()).toBe(true)
    expect(w.find('[data-sensor="mag"]').text()).toContain('NOT SUPPORTED')
    expect(w.find('button[aria-label="N E covariance plane"]').attributes('aria-pressed')).toBe('true')
    expect(w.find('button[aria-label="95 percent confidence"]').attributes('aria-pressed')).toBe('false')
  })

  it('separates semantic sensor states and aggregated measurement events', async () => {
    const live = useGncLiveComparison()
    const navAt = (
      gps: { attempts: number; accepted: number; rejected: number; status: number },
      imuPropagated: number,
      baroAccepted: number,
      magRejected: number,
    ) => ({
      health: 2,
      has_position_covariance: true,
      position_covariance_ned_m2: [4, 0, 0, 2, 0, 1],
      gps: { supported: true, attempts: gps.attempts, accepted: gps.accepted, rejected: gps.rejected, last_attempt_time_s: 6, last_accepted_time_s: 5.8, last_status: gps.status },
      imu: { supported: true, samples: imuPropagated, propagated: imuPropagated, invalid: 0, last_sample_time_s: 6, last_propagated_time_s: 6, last_status: 3 },
      baro: { supported: true, attempts: baroAccepted, accepted: baroAccepted, rejected: 0, last_attempt_time_s: 6, last_accepted_time_s: 6, last_status: 1 },
      mag: { supported: true, attempts: magRejected, accepted: 0, rejected: magRejected, last_attempt_time_s: 6, last_accepted_time_s: -1, last_status: magRejected > 0 ? 2 : 0 },
    })
    live.currentTrajectory = {
      gncTrace: [
        { t: 5, nav: navAt({ attempts: 0, accepted: 0, rejected: 0, status: 0 }, 0, 0, 0) },
        { t: 6, nav: navAt({ attempts: 5, accepted: 3, rejected: 2, status: 2 }, 20, 1, 1) },
      ],
    } as never

    const w = mount(GncNavigationCard)
    await w.find('[data-chip="ekf15"]').trigger('click')
    await w.find('[data-tab="diagnostics"]').trigger('click')

    expect(w.find('[data-sensor="gps"]').attributes('data-status-tone')).toBe('danger')
    expect(w.find('[data-sensor="gps"] [data-status-marker="danger"]').classes()).toContain('bg-danger')
    expect(w.find('[data-sensor="baro"]').attributes('data-status-tone')).toBe('success')
    expect(w.find('[data-sensor="imu"]').attributes('data-status-tone')).toBe('propagated')
    expect(w.find('[data-sensor="imu"]').text()).toContain('P/I')

    const accepted = w.find('[data-event-kind="accepted"]')
    expect(accepted.attributes('data-event-count')).toBe('4')
    expect(accepted.classes()).toContain('bg-success')
    expect(accepted.text()).toBe('×4')
    const rejected = w.find('[data-event-kind="rejected"]')
    expect(rejected.attributes('data-event-count')).toBe('3')
    expect(rejected.classes()).toContain('bg-danger')
    expect(rejected.text()).toBe('×3')
    expect(w.find('[data-event-kind="imu"]').classes()).toContain('bg-accent/45')
  })

  it('truth/noisy stay note-only with no tuning tabs or covariance authoring', async () => {
    const w = mount(GncNavigationCard)
    await w.find('[data-chip="truth"]').trigger('click')
    expect(w.find('[data-essentials="truth"]').exists()).toBe(true)
    expect(w.find('[data-section="nav-tabs"]').exists()).toBe(false)
    expect(w.find('[data-field^="nav-q-"]').exists()).toBe(false)
    expect(w.find('[data-action="toggle-advanced"]').exists()).toBe(false)
  })

  it('active prop paints the cyan accent (forwarded to GncStepCard)', () => {
    const w = mount(GncNavigationCard, { props: { active: true } })
    expect(w.find('[data-active-edge="true"]').exists()).toBe(true)
  })
})
