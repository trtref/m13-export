// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-MOC Phase 3 — launcher release metric overlays across the three
// PreviewMultiView renderers (cinematic HUD badge + charts release-time
// vertical marker). Tests are deliberately renderer-local (no orchestrator
// mount) so they fail loud when either consumer regresses.

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import PreviewCharts from '@/components/preview/PreviewCharts.vue'
import PreviewLauncherReleaseOverlay from '@/components/preview/PreviewLauncherReleaseOverlay.vue'
import { CachedTrajectorySource } from '@/lib/preview/cachedTrajectorySource'
import type { TelemetryDataset, TelemetrySample } from '@/lib/mock-telemetry'
import type { LauncherReleaseMetrics } from '@/api/sim'
import type { TrajectorySourceMetadata } from '@/lib/preview/trajectoryTypes'

const react = vi.fn(
  async (
    _el: HTMLElement,
    _traces: unknown[],
    _layout: Record<string, unknown>,
    _config?: unknown,
  ) => undefined,
)
const purge = vi.fn()

vi.mock('@/lib/plotly-loader', () => ({
  loadPlotly: vi.fn(async () => ({ react, purge })),
}))

function sample(overrides: Partial<TelemetrySample>): TelemetrySample {
  return {
    t: 0,
    alt: 0,
    speed: 0,
    vz: 0,
    g: 1,
    q: 0,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: 'preflight',
    ...overrides,
  }
}

function datasetWithoutMetrics(): TelemetryDataset {
  const samples = [
    sample({ t: 0, alt: 0, q: 100, omega_body: [0, 0, 0] }),
    sample({ t: 1, alt: 100, q: 400, omega_body: [0.5, 0.5, 0.5], phase: 'boost' }),
    sample({ t: 2, alt: 250, q: 200, omega_body: [1, 1, 1], phase: 'coast' }),
  ]
  return {
    samples,
    gncTrace: null,
    meta: {
      durationSec: 2,
      apogee_m: 250,
      apogeeIndex: 2,
      max_q_pa: 400,
      maxQIndex: 1,
      maxG: 1,
      reliable: true,
      unreliableReason: null,
      flight_time_s: 2,
      dtHistorySec: 1,
      impactEvent: { kind: 'horizon', t_s: 2, altitude_m: 250, reason: null },
      minAltitudeM: 0,
      missDistanceM: null,
      missVerticalM: null,
      missMetricKind: null,
      missIntercepted: null,
      missHit: null,
      missPhysicalHit: null,
      missTofMet: null,
      terminalVelocityMps: null,
      terminalVelocityMet: null,
      launchSite: { lat: 0, lon: 0, alt: 0 },
      impactSite: { lat: 0, lon: 0, alt: 0 },
      stageEventIndices: [],
    } as TelemetryDataset['meta'],
  }
}

function datasetWithMetrics(
  metrics: Partial<LauncherReleaseMetrics> = {},
): { dataset: TelemetryDataset; launcher_release_metrics: LauncherReleaseMetrics } {
  const base = datasetWithoutMetrics()
  const launcher_release_metrics: LauncherReleaseMetrics = {
    exit_velocity_mps: 28.4,
    tip_off_omega_rad_s: 0.085,
    initial_dispersion_cep_m: 42,
    release_time_s: 1.0,
    ...metrics,
  }
  return { dataset: base, launcher_release_metrics }
}

function sourceWith(metrics: LauncherReleaseMetrics | null) {
  const { dataset } = datasetWithMetrics()
  const source = CachedTrajectorySource.fromDataset(dataset, { label: 'fixture-run' })
  ;(source.metadata as TrajectorySourceMetadata).launcher_release_metrics = metrics
  return source
}

afterEach(() => {
  react.mockClear()
  purge.mockClear()
})

describe('PreviewLauncherReleaseOverlay (J-MOC Phase 3)', () => {
  it('renders nothing when the source has no launcher release metrics', () => {
    const source = sourceWith(null)
    const wrapper = mount(PreviewLauncherReleaseOverlay, {
      props: { source, currentTimeS: 0 },
    })

    expect(wrapper.find('[data-testid="preview-launcher-release-overlay"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('renders the metric badge when launcher_release_metrics is present', () => {
    const source = sourceWith({
      exit_velocity_mps: 28.4,
      tip_off_omega_rad_s: 0.085,
      initial_dispersion_cep_m: 42,
      release_time_s: 1.0,
    })
    const wrapper = mount(PreviewLauncherReleaseOverlay, {
      props: { source, currentTimeS: 0 },
    })

    expect(wrapper.find('[data-testid="preview-launcher-release-overlay"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="preview-launcher-release-time"]').text()).toBe('1.00 s')
    expect(wrapper.find('[data-testid="preview-launcher-exit-velocity"]').text()).toBe('28.4 m/s')
    expect(wrapper.find('[data-testid="preview-launcher-current-speed"]').text()).toBe('0.0 m/s')
    expect(wrapper.find('[data-testid="preview-launcher-tip-off-omega"]').text()).toBe(
      '0.085 rad/s',
    )
    expect(wrapper.find('[data-testid="preview-launcher-cep"]').text()).toBe('42.0 m')
    wrapper.unmount()
  })

  it('reports PRE / RELEASE / POST state in sync with currentTimeS', async () => {
    const source = sourceWith({
      exit_velocity_mps: 28.4,
      tip_off_omega_rad_s: 0.085,
      initial_dispersion_cep_m: 42,
      release_time_s: 1.0,
    })
    const wrapper = mount(PreviewLauncherReleaseOverlay, {
      props: { source, currentTimeS: 0.5 },
    })

    const status = () =>
      wrapper.find('[data-testid="preview-launcher-release-status"]').text()
    const atRelease = () =>
      wrapper
        .find('[data-testid="preview-launcher-release-overlay"]')
        .attributes('data-at-release')
    const passedRelease = () =>
      wrapper
        .find('[data-testid="preview-launcher-release-overlay"]')
        .attributes('data-passed-release')

    expect(status()).toBe('PRE')
    expect(atRelease()).toBe('false')
    expect(passedRelease()).toBe('false')

    await wrapper.setProps({ currentTimeS: 1.0 })
    expect(status()).toBe('RELEASE')
    expect(atRelease()).toBe('true')
    expect(passedRelease()).toBe('true')

    await wrapper.setProps({ currentTimeS: 1.5 })
    expect(status()).toBe('POST')
    expect(atRelease()).toBe('false')
    expect(passedRelease()).toBe('true')

    wrapper.unmount()
  })

  it('shows em-dashes for individual missing metrics without hiding the panel', () => {
    const source = sourceWith({
      exit_velocity_mps: Number.NaN,
      tip_off_omega_rad_s: 0.05,
      initial_dispersion_cep_m: Number.NaN,
      release_time_s: 0.5,
    })
    const wrapper = mount(PreviewLauncherReleaseOverlay, {
      props: { source, currentTimeS: 0 },
    })

    expect(wrapper.find('[data-testid="preview-launcher-release-overlay"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="preview-launcher-exit-velocity"]').text()).toBe('—')
    expect(wrapper.find('[data-testid="preview-launcher-cep"]').text()).toBe('—')
    expect(wrapper.find('[data-testid="preview-launcher-tip-off-omega"]').text()).toBe(
      '0.050 rad/s',
    )
    wrapper.unmount()
  })
})

describe('PreviewCharts release-time vertical marker (J-MOC Phase 3)', () => {
  it('does not add a release marker when launcher_release_metrics is absent', async () => {
    const source = sourceWith(null)
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 0.5 },
      attachTo: document.body,
    })
    await flushPromises()

    const omegaCall = callForPanel('omega')
    expect(omegaCall.layout.shapes).toHaveLength(0)

    wrapper.unmount()
  })

  it('adds a release-time dashed vertical to every panel when metrics are present', async () => {
    const source = sourceWith({
      exit_velocity_mps: 28.4,
      tip_off_omega_rad_s: 0.085,
      initial_dispersion_cep_m: 42,
      release_time_s: 1.0,
    })
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 0.5 },
      attachTo: document.body,
    })
    await flushPromises()

    for (const kind of ['speed', 'omega', 'aoa', 'altitude', 'dynamic-pressure'] as const) {
      const call = callForPanel(kind)
      expect(call.layout.shapes).toHaveLength(1)
      expect(call.layout.shapes?.[0]).toMatchObject({
        x0: 1.0,
        x1: 1.0,
        yref: 'paper',
        line: { dash: 'dash' },
      })
    }
    wrapper.unmount()
  })

  it('drops the release marker again when release_time_s is non-positive', async () => {
    const source = sourceWith({
      exit_velocity_mps: 28.4,
      tip_off_omega_rad_s: 0.085,
      initial_dispersion_cep_m: 42,
      release_time_s: 0,
    })
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 0.5 },
      attachTo: document.body,
    })
    await flushPromises()

    const omegaCall = callForPanel('omega')
    expect(omegaCall.layout.shapes).toHaveLength(0)

    wrapper.unmount()
  })
})

function callForPanel(kind: string): {
  layout: { shapes?: Array<Record<string, unknown>> }
} {
  const call = react.mock.calls.find(([el]) => {
    return (el as HTMLElement).dataset.testid === `preview-chart-plot-${kind}`
  })
  if (!call) throw new Error(`missing Plotly call for ${kind}`)
  return {
    layout: call[2] as unknown as { shapes?: Array<Record<string, unknown>> },
  }
}
