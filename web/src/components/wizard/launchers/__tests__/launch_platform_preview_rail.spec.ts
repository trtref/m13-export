// @vitest-environment jsdom
/* eslint-disable vue/one-component-per-file, vue/prop-name-casing */
// SPDX-License-Identifier: Apache-2.0
//
// J-G6.LAUNCHER-MOUNT-TESTS — Mount tests for LaunchPlatformPreviewRail.vue.
//
// Closes G6 finding #5 (Page 2.3 deep inspection). This is the
// integration shell that owns:
//   * LauncherComposer (the 3D viewport)
//   * LauncherHotspots (the DOM overlay)
//   * LifecycleScrubber (the timeline UI)
//   * Rule #18 banner (incompatible launcher/rocket)
//   * Hotspot info panel (drawer)
//
// Existing coverage was source-text only (`launcher_composer.spec.ts`
// reads the .vue file as text). Pre-this-spec, a regression that
// crashed `composerRef.value?.getMetadata()` or skipped the Rule #18
// banner wiring would slip through.
//
// Strategy: STUB the 3 heavy children (LauncherComposer, LauncherHotspots,
// LifecycleScrubber) with minimal display-only components — the same
// pattern existing Page 2.3 tests use. Then prove the shell itself
// orchestrates them correctly.
//
// Proves:
//   (1) Mounts without throwing when stores are empty (the page-1-only
//       state — no rocket picked, no launcher picked).
//   (2) Mounts for each archetype (10 cases) when the store is
//       populated.
//   (3) Mounts with both stores populated (rocket + launcher).
//   (4) Rule #18 banner appears when launcher is incompatible with rocket.
//   (5) Rule #18 banner disappears when launcher IS compatible.
//   (6) Rule #18 banner stays hidden when no rocket is selected
//       (permissive fallback — same as the picker).
//   (7) Hotspot panel renders the empty hint when nothing is selected.
//   (8) Unmounts cleanly (RAF cancelled).
//
// @req SR-LAUNCH-UI-001 SR-LAUNCH-3D-001 SR-LAUNCH-3D-002 SR-LAUNCH-3D-003
// @req Rule #31 cat 9 Rule #59 Rule #82
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'

// ──────────────────────────────────────────────────────────────────────
// Stubs for the 3 heavy children — they get the SAME data-testids the
// real components emit so the shell's own integration assertions
// continue to work even with stubbed renderers.
//
// vi.hoisted() is required because vi.mock factories are hoisted ABOVE
// any top-level `const`. Defining the stubs inside vi.hoisted lifts
// them with the factories so the closure references resolve.
// ──────────────────────────────────────────────────────────────────────

const stubs = vi.hoisted(() => {
  const { defineComponent, h } = require('vue')
  const state = {
    worldMatrix: null as null | {
      applyToVector?: (v: { x: number; y: number; z: number }) => {
        x: number
        y: number
        z: number
      }
    },
  }

  return {
    state,
    LauncherComposerStub: defineComponent({
      name: 'LauncherComposer',
      props: {
        archetype: { type: null, default: null },
        config: { type: Object, default: () => ({}) },
        rocketSpec: { type: null, default: null },
        interactive: { type: Boolean, default: true },
        autoFit: { type: Boolean, default: true },
        idleAutoRotate: { type: Boolean, default: true },
        lifecyclePosition_s: { type: null, default: null },
        lifecycleDuration_s: { type: Number, default: 4.0 },
        // J-PMV Phase 8D — pose-driver prop the rail computes from the
        // shared `source.tickAt(currentSimTime)` + `release_time_s`. The
        // stub surfaces it as `data-ballistic-pose` so the spec can
        // assert the entire wiring (source → cursor → computed →
        // composer prop) without booting the real Three.js renderer.
        ballisticPose: { type: null, default: null },
      },
      setup(
        props: {
          archetype: unknown
          config: Record<string, unknown>
          rocketSpec: unknown
          ballisticPose: unknown
        },
        { expose }: { expose: (s: unknown) => void },
      ) {
        // Mirror the LauncherComposer defineExpose surface so the
        // rail's computeds (`launcherHotspots`) do not crash on null.
        expose({
          isReady: () => true,
          isInteractive: () => true,
          getMetadata: () => ({
            total_height_m: 5,
            footprint_radius_m: 1,
            rocket_attachment_point: [0, 0, 0],
            rocket_axis: [0, 1, 0],
          }),
          getWorldMatrix: () => state.worldMatrix,
          getWorldOffset: () => ({ x: 0, y: 0, z: 0 }),
          getCamera: () => null,
          getScene: () => null,
          getRenderer: () => null,
        })
        // J-LAUNCH-PREVIEW-ATTITUDE — surface the props as data-*
        // attributes so the Rule #41 wire tests can assert the
        // rail's launcherConfig computed shape without needing the
        // typed VueWrapper API (which loses the prop type at the
        // `findComponent(stub as never)` cast boundary).
        return () =>
          h(
            'div',
            {
              'data-testid': 'launcher-composer',
              'data-archetype': String(props.archetype ?? ''),
              'data-config': JSON.stringify(props.config ?? {}),
              'data-has-rocket': props.rocketSpec ? 'true' : 'false',
              // J-PMV Phase 8D — surface the ballistic pose so tests
              // can assert pre/post-release branches without booting
              // a real WebGL renderer.
              'data-ballistic-pose': JSON.stringify(
                props.ballisticPose ?? null,
              ),
            },
            'composer-stub',
          )
      },
    }),

    LauncherHotspotsStub: defineComponent({
      name: 'LauncherHotspots',
      props: {
        hotspots: { type: Array, default: () => [] },
        getCamera: { type: Function, required: true },
        getCanvas: { type: Function, required: true },
      },
      emits: ['hotspot-click'],
      setup(props: { hotspots: unknown[] }) {
        const payload = () =>
          JSON.stringify(
            (
              props.hotspots as Array<{
                id: string
                anchorWorld?: { x: number; y: number; z: number }
              }>
            ).map((hotspot) => ({
              id: hotspot.id,
              x: hotspot.anchorWorld?.x,
              y: hotspot.anchorWorld?.y,
              z: hotspot.anchorWorld?.z,
            })),
          )
        return () =>
          h(
            'div',
            {
              'data-testid': 'launcher-3d-hotspots',
              'data-hotspots': payload(),
            },
            `hotspots-stub (${(props.hotspots as unknown[]).length})`,
          )
      },
    }),

    LifecycleScrubberStub: defineComponent({
      name: 'LifecycleScrubber',
      props: {
        totalDuration_s: { type: Number, default: 4.0 },
        disabled: { type: Boolean, default: false },
        archetype: { type: null, default: null },
        // J-LAUNCH-PREVIEW-UNIFY-PLAY — surface the new controlled-mode
        // props so the rail spec can assert one-Play wiring without
        // mounting the real Vue component.
        hidePlayControls: { type: Boolean, default: false },
        position_s: { type: null, default: null },
      },
      emits: ['update:position', 'phase-change'],
      setup(props: {
        disabled: boolean
        hidePlayControls: boolean
        position_s: number | null
      }) {
        return () =>
          h(
            'div',
            {
              'data-testid': 'lifecycle-scrubber',
              'data-disabled': props.disabled ? 'true' : 'false',
              'data-hide-play-controls': props.hidePlayControls
                ? 'true'
                : 'false',
              'data-position-s':
                typeof props.position_s === 'number' &&
                Number.isFinite(props.position_s)
                  ? String(props.position_s)
                  : '',
            },
            'scrubber-stub',
          )
      },
    }),

    PreviewMultiViewStub: defineComponent({
      name: 'PreviewMultiView',
      props: {
        source: { type: null, default: null },
        currentTimeS: { type: Number, required: true },
        isPlaying: { type: Boolean, required: true },
        playSpeed: { type: Number, required: true },
        canPlay: { type: Boolean, default: false },
        waitingForRange: { type: Boolean, default: false },
        stepS: { type: Number, default: 0.02 },
        analysisOpen: { type: Boolean, default: false },
        foregroundMinHeight: { type: String, default: '320px' },
        chartHeight: { type: Number, default: 168 },
        mapHeight: { type: String, default: '360px' },
        compact: { type: Boolean, default: false },
      },
      setup(
        props: {
          source: { kind?: string; label?: string } | null
          canPlay: boolean
          waitingForRange: boolean
          stepS: number
          analysisOpen: boolean
          foregroundMinHeight: string
          chartHeight: number
          mapHeight: string
          compact: boolean
        },
        { slots }: { slots: Record<string, () => unknown> },
      ) {
        return () =>
          h(
            'section',
            {
              'data-testid': 'preview-multiview',
              'data-source-kind': props.source?.kind ?? '',
              'data-source-label': props.source?.label ?? '',
              'data-can-play': props.canPlay ? 'true' : 'false',
              'data-waiting': props.waitingForRange ? 'true' : 'false',
              'data-step': props.stepS,
              'data-analysis-open': props.analysisOpen ? 'true' : 'false',
              'data-foreground-min-height': props.foregroundMinHeight,
              'data-chart-height': String(props.chartHeight),
              'data-map-height': props.mapHeight,
              'data-compact': props.compact ? 'true' : 'false',
            },
            slots.cinematic?.() ?? [],
          )
      },
    }),
  }
})

const wasmMocks = vi.hoisted(() => {
  const defaultCreate = async (options: { label?: string }) => ({
    kind: 'wasm-ballistic',
    label: options.label ?? 'wasm-ballistic',
    samples: [],
    metadata: {
      durationSec: 1,
      apogee_m: 0,
      apogeeIndex: 0,
      max_q_pa: 0,
      maxQIndex: 0,
      maxG: 0,
      reliable: true,
      unreliableReason: null,
      flight_time_s: 1,
      dtHistorySec: 0.02,
      impactEvent: null,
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
    },
    timeRange: { start_s: 0, end_s: 1 },
    sampleCount: 0,
    tickAt: () => null,
  })
  return { create: vi.fn(defaultCreate), defaultCreate }
})

vi.mock('@/components/preview/PreviewMultiView.vue', () => ({
  default: stubs.PreviewMultiViewStub,
}))
vi.mock('@/components/wizard/launchers/LauncherComposer.vue', () => ({
  default: stubs.LauncherComposerStub,
}))
vi.mock('@/components/wizard/launchers/LauncherHotspots.vue', () => ({
  default: stubs.LauncherHotspotsStub,
}))
vi.mock('@/components/wizard/launchers/LifecycleScrubber.vue', () => ({
  default: stubs.LifecycleScrubberStub,
}))
vi.mock('@/lib/preview/wasmBallisticSource', () => ({
  WasmBallisticSource: {
    create: wasmMocks.create,
  },
  formatWasmPreviewError: (err: unknown) =>
    err instanceof Error ? err.message : String(err),
}))

// useLauncherHotspots — return a stable list of 3 fake anchors so the
// hotspot count is predictable.
const hotspotMocks = vi.hoisted(() => {
  function v(x: number, y: number, z: number): any {
    return {
      x,
      y,
      z,
      clone() {
        return v(this.x, this.y, this.z)
      },
      add(other: { x: number; y: number; z: number }) {
        this.x += other.x
        this.y += other.y
        this.z += other.z
        return this
      },
      applyMatrix4(matrix: {
        applyToVector?: (point: { x: number; y: number; z: number }) => {
          x: number
          y: number
          z: number
        }
      }) {
        const out = matrix.applyToVector?.(this) ?? this
        this.x = out.x
        this.y = out.y
        this.z = out.z
        return this
      },
    }
  }
  return { v }
})
vi.mock('@/composables/useLauncherHotspots', () => ({
  computeLauncherHotspots: vi.fn(() => [
    {
      id: 'rail:tip',
      title: 'Rail tip',
      detail: 'top of the rail',
      anchorWorld: hotspotMocks.v(0, 1, 0),
    },
    {
      id: 'rail:base',
      title: 'Rail base',
      detail: 'bottom of the rail',
      anchorWorld: hotspotMocks.v(0, -1, 0),
    },
    {
      id: 'rail:rocket_attachment',
      title: 'Rocket attach point',
      detail: 'where the rocket sits',
      anchorWorld: hotspotMocks.v(0, 0, 0),
    },
  ]),
}))

// ResizeObserver / IntersectionObserver / RAF — jsdom lacks some of these.
class FakeResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
class FakeIntersectionObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() {
    return []
  }
}
Object.assign(globalThis, {
  ResizeObserver: FakeResizeObserver,
  IntersectionObserver: FakeIntersectionObserver,
})
// requestAnimationFrame — synchronous no-op so the rail's metadata
// poll doesn't accumulate frames.
let rafSeq = 0
globalThis.requestAnimationFrame = ((_cb: FrameRequestCallback) => {
  rafSeq += 1
  return rafSeq as unknown as number
}) as typeof requestAnimationFrame
globalThis.cancelAnimationFrame = vi.fn() as typeof cancelAnimationFrame

// ──────────────────────────────────────────────────────────────────────
// SUT — import AFTER the mocks above are wired.
// ──────────────────────────────────────────────────────────────────────
import LaunchPlatformPreviewRail from '@/components/wizard/launchers/LaunchPlatformPreviewRail.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useRocketStore } from '@/stores/useRocketStore'
import { useSimStore } from '@/stores/useSimStore'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from '@/types/rocket'
import { makeFreshStage } from '@/types/vehicle'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  const vehicle = useVehicleStore()
  const rocketStore = useRocketStore()
  vehicle.draft.cloneSource = 'test_launcher_authority'
  vehicle.draft.physicsLineage = {
    kind: 'library-clone',
    representativeId: 'test_launcher_authority',
    recordedAt: '2026-07-13T00:00:00Z',
  }
  rocketStore.propertiesById.test_launcher_authority = {
    applicable_launcher_types: [...LAUNCHER_ARCHETYPES],
  } as unknown as (typeof rocketStore.propertiesById)[string]
  vi.clearAllMocks()
  stubs.state.worldMatrix = null
  wasmMocks.create.mockReset()
  wasmMocks.create.mockImplementation(wasmMocks.defaultCreate)
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

describe('LaunchPlatformPreviewRail — mount lifecycle (Rule #31 cat 9)', () => {
  it('mounts without throwing on a fresh draft (no rocket, no launcher)', () => {
    expect(() => {
      wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    }).not.toThrow()
    expect(wrapper!.find('[data-testid="launch-platform-rail"]').exists()).toBe(
      true,
    )
    expect(wrapper!.find('[data-testid="preview-multiview"]').exists()).toBe(
      true,
    )
    expect(wrapper!.find('[data-testid="launcher-viewport"]').exists()).toBe(
      true,
    )
    expect(wrapper!.find('[data-testid="launcher-composer"]').exists()).toBe(
      true,
    )
    expect(wrapper!.find('[data-testid="launcher-3d-hotspots"]').exists()).toBe(
      true,
    )
    expect(wrapper!.find('[data-testid="lifecycle-scrubber"]').exists()).toBe(
      true,
    )
    expect(
      wrapper!.find('[data-testid="launcher-hotspot-panel"]').exists(),
    ).toBe(false)
    expect(
      wrapper!.find('[data-testid="launcher-hotspot-summary"]').exists(),
    ).toBe(false)
  })

  it('passes compact sizing to the shared PreviewMultiView on mobile inline mounts', () => {
    wrapper = mount(LaunchPlatformPreviewRail, {
      attachTo: document.body,
      props: { compact: true },
    })

    expect(
      wrapper.find('[data-testid="launch-platform-rail"]').attributes(
        'data-compact',
      ),
    ).toBe('true')
    const multiview = wrapper.find('[data-testid="preview-multiview"]')
    expect(multiview.attributes('data-compact')).toBe('true')
    expect(multiview.attributes('data-foreground-min-height')).toBe('220px')
    expect(multiview.attributes('data-chart-height')).toBe('116')
    expect(multiview.attributes('data-map-height')).toBe('260px')
  })

  it.each(LAUNCHER_ARCHETYPES as readonly LauncherArchetype[])(
    'mounts with archetype="%s" picked in the mission store',
    async (archetype) => {
      const mission = useSimulationScenarioStore()
      mission.draft.launchMode = {
        ...(mission.draft.launchMode ?? { mode: 'rail' }),
        launcher_type: archetype,
      } as typeof mission.draft.launchMode

      expect(() => {
        wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
      }).not.toThrow()
      await nextTick()
      expect(wrapper!.find('[data-testid="launcher-composer"]').exists()).toBe(
        true,
      )
    },
  )

  it('feeds the shared PreviewMultiView from the live WASM ballistic source', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 45,
      azimuth_mode: 'manual',
      azimuth_deg: 90,
      window_start: null,
      window_end: null,
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    expect(wasmMocks.create).toHaveBeenCalled()
    const options = wasmMocks.create.mock.calls.at(-1)?.[0] as {
      label?: string
      launcherType?: LauncherArchetype | null
      launcherConfig?: Record<string, unknown> | null
      launchState?: {
        vel?: [number, number, number]
        quat?: [number, number, number, number]
      }
    }
    expect(options.label).toBe('Stage 2.3 live launcher')
    expect(options.launcherType).toBe('tube')
    expect(options.launcherConfig?.pose_elevation_deg).toBe(45)
    expect(options.launcherConfig?.pose_azimuth_deg).toBe(90)
    expect(options.launchState?.vel?.[0]).toBeCloseTo(0, 6)
    expect(options.launchState?.vel?.[1]).toBeCloseTo(0, 6)
    expect(options.launchState?.vel?.[2]).toBeCloseTo(0, 6)
    expect(options.launchState?.quat?.[0]).toBeCloseTo(
      Math.cos(Math.PI / 8) * Math.cos(Math.PI / 4),
      6,
    )
    expect(options.launchState?.quat?.[1]).toBeCloseTo(
      -Math.sin(Math.PI / 8) * Math.sin(Math.PI / 4),
      6,
    )
    expect(options.launchState?.quat?.[2]).toBeCloseTo(
      Math.sin(Math.PI / 8) * Math.cos(Math.PI / 4),
      6,
    )
    expect(options.launchState?.quat?.[3]).toBeCloseTo(
      Math.cos(Math.PI / 8) * Math.sin(Math.PI / 4),
      6,
    )

    const multiview = wrapper.find('[data-testid="preview-multiview"]')
    expect(multiview.attributes('data-source-kind')).toBe('wasm-ballistic')
    expect(multiview.attributes('data-source-label')).toBe(
      'Stage 2.3 live launcher',
    )
    expect(multiview.attributes('data-can-play')).toBe('true')
    expect(
      wrapper
        .find('[data-testid="launcher-lifecycle-physics-disclosure"]')
        .text(),
    ).toMatch(/C\+\+ 6-DoF WASM simulation/)
  })

  it('uses the GNC/sim run config for WASM preview timing and impact stop', async () => {
    const mission = useSimulationScenarioStore()
    const sim = useSimStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    sim.draft.config = {
      preset: 'baseline',
      integrator: 'rk4',
      dt_s: 0.04,
      end_time_s: 12.5,
      monteCarloCount: 1,
      seed: null,
      injectNoise: false,
      mcDispersions: {
        windSigmaMps: 0,
        launchPitchSigmaDeg: 0,
        launchHeadingSigmaDeg: 0,
        massSigmaPct: 0,
        cgSigmaM: 0,
        aeroDragPct: 0,
      },
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const options = wasmMocks.create.mock.calls.at(-1)?.[0] as {
      simConfig?: Record<string, unknown>
    }
    expect(options.simConfig).toMatchObject({
      dt: 0.04,
      duration: 12.5,
      historyMinDt: 0.05,
      logHistory: false,
      stopOnGroundImpact: true,
    })
  })

  it('passes manual launcher_config overrides through to the 3D composer and WASM source', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'ground' }),
      launcher_type: 'tube',
      launcher_config: {
        tube_length_m: 0.3,
        tube_inner_diameter_m: 0.05,
      },
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 35,
      azimuth_mode: 'manual',
      azimuth_deg: 90,
      window_start: null,
      window_end: null,
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const composer = wrapper.find('[data-testid="launcher-composer"]')
    const composerConfig = JSON.parse(
      composer.attributes('data-config') ?? '{}',
    ) as Record<string, unknown>
    expect(composerConfig.tube_length_m).toBe(0.3)
    expect(composerConfig.tube_inner_diameter_m).toBe(0.05)
    expect(composerConfig.pose_elevation_deg).toBe(35)
    expect(composerConfig.pose_azimuth_deg).toBe(90)

    const options = wasmMocks.create.mock.calls.at(-1)?.[0] as {
      launcherConfig?: Record<string, unknown> | null
    }
    expect(options.launcherConfig?.tube_length_m).toBe(0.3)
    expect(options.launcherConfig?.tube_inner_diameter_m).toBe(0.05)
  })
})

describe('LaunchPlatformPreviewRail — Rule #18 banner wiring', () => {
  it('holds a reference-only state when compatibility authority is unavailable', async () => {
    const mission = useSimulationScenarioStore()
    const vehicle = useVehicleStore()
    const rocketStore = useRocketStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'rail',
    } as typeof mission.draft.launchMode
    vehicle.draft.cloneSource = null
    vehicle.draft.physicsLineage = {
      kind: 'scratch',
      representativeId: null,
      recordedAt: '2026-07-13T00:00:00Z',
    }
    rocketStore.selectedId = null

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    expect(
      wrapper.find('[data-testid="launcher-rule18-banner"]').exists(),
    ).toBe(false)
    expect(wasmMocks.create).not.toHaveBeenCalled()
    expect(
      wrapper.find('[data-testid="launcher-reference-disclosure"]').text(),
    ).toMatch(/checking compatibility/i)
    expect(
      wrapper.find('[data-testid="preview-multiview"]').attributes('data-can-play'),
    ).toBe('false')
  })

  it('never flashes a live source before deferred compatibility properties resolve', async () => {
    const mission = useSimulationScenarioStore()
    const vehicle = useVehicleStore()
    const rocketStore = useRocketStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'rail',
    } as typeof mission.draft.launchMode
    vehicle.draft.cloneSource = 'deferred_rocket'
    vehicle.draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'deferred_rocket',
      recordedAt: '2026-07-13T00:00:00Z',
    }
    delete rocketStore.propertiesById.deferred_rocket

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    expect(wasmMocks.create).not.toHaveBeenCalled()
    expect(
      wrapper.find('[data-testid="preview-multiview"]').attributes('data-can-play'),
    ).toBe('false')

    rocketStore.propertiesById.deferred_rocket = {
      applicable_launcher_types: ['rail'],
    } as unknown as (typeof rocketStore.propertiesById)[string]
    await nextTick()
    await flushPromises()

    expect(wasmMocks.create).toHaveBeenCalled()
    expect(
      wrapper.find('[data-testid="preview-multiview"]').attributes('data-can-play'),
    ).toBe('true')
  })

  it('shows the Rule #18 banner when launcher is incompatible with rocket', async () => {
    const mission = useSimulationScenarioStore()
    const vehicle = useVehicleStore()
    const rocketStore = useRocketStore()

    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'silo',
    } as typeof mission.draft.launchMode
    vehicle.draft.cloneSource = 'aim9_lite'
    vehicle.draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'aim9_lite',
      recordedAt: '2026-06-22T00:00:00Z',
    }
    // Seed the rocket-store properties cache so applicable_launcher_types
    // is non-empty AND does NOT include 'silo' (an AIM-9 cannot be silo-launched).
    rocketStore.propertiesById['aim9_lite'] = {
      // The store accesses .applicable_launcher_types directly; the rest
      // of the props are not needed for the banner computation.
      applicable_launcher_types: ['rail', 'aircraft_pylon', 'aircraft_rail'],
    } as unknown as (typeof rocketStore.propertiesById)[string]

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    expect(
      wrapper.find('[data-testid="launcher-rule18-banner"]').exists(),
    ).toBe(true)
    const banner = wrapper.find('[data-testid="launcher-rule18-banner"]')
    expect(banner.text()).toMatch(/Rule #18/i)
    expect(banner.text()).toMatch(/incompatible/i)
    expect(banner.text()).toMatch(/aim9_lite/i)
  })

  it('keeps manual launcher_config visible when Rule #18 hides the incompatible rocket', async () => {
    const mission = useSimulationScenarioStore()
    const vehicle = useVehicleStore()
    const rocketStore = useRocketStore()

    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'ground' }),
      launcher_type: 'rail',
      launcher_config: {
        rail_length_m: 2.1,
        rail_effective_length_m: 50,
        rail_friction_coefficient: 1,
        tip_off_time_constant_s: 1,
      },
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 34.9,
      azimuth_mode: 'manual',
      azimuth_deg: 0,
      window_start: null,
      window_end: null,
    }
    vehicle.draft.cloneSource = 'qabthah1'
    vehicle.draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'qabthah1',
      recordedAt: '2026-06-22T00:00:00Z',
    }
    rocketStore.propertiesById.qabthah1 = {
      applicable_launcher_types: ['free_body', 'soft_tube', 'tube'],
    } as unknown as (typeof rocketStore.propertiesById)[string]

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    expect(
      wrapper.find('[data-testid="launcher-rule18-banner"]').exists(),
    ).toBe(true)
    const composer = wrapper.find('[data-testid="launcher-composer"]')
    expect(composer.attributes('data-has-rocket')).toBe('false')
    const composerConfig = JSON.parse(
      composer.attributes('data-config') ?? '{}',
    ) as Record<string, unknown>
    expect(composerConfig.rail_length_m).toBe(2.1)
    // Cross-field invariants remain authoritative even for an authored
    // reference silhouette: effective travel cannot exceed the 2.1 m rail.
    expect(composerConfig.rail_effective_length_m).toBe(2.1)
    expect(composerConfig.rail_friction_coefficient).toBe(1)
    expect(composerConfig.tip_off_time_constant_s).toBe(1)
    expect(composerConfig.rail_elevation_deg).toBe(34.9)
    expect(composerConfig.rail_azimuth_deg).toBe(0)
    expect(wasmMocks.create).not.toHaveBeenCalled()
    expect(
      wrapper.find('[data-testid="preview-multiview"]').attributes('data-can-play'),
    ).toBe('false')
    expect(
      wrapper.find('[data-testid="launcher-reference-disclosure"]').exists(),
    ).toBe(true)
    expect(wrapper.find('[data-testid="lifecycle-scrubber"]').exists()).toBe(
      false,
    )

    const alternatives = wrapper.find(
      '[data-testid="launcher-compatible-alternatives"]',
    )
    expect(alternatives.exists()).toBe(true)
    expect(alternatives.text()).toContain('Free body')
    expect(alternatives.text()).toContain('Soft launch tube')
    expect(alternatives.text()).not.toContain('soft_tube')

    await wrapper
      .find('[data-testid="launcher-compatible-soft_tube"]')
      .trigger('click')
    expect(mission.draft.launchMode?.launcher_type).toBe('soft_tube')
  })

  it('hides the Rule #18 banner when launcher IS compatible with rocket', async () => {
    const mission = useSimulationScenarioStore()
    const vehicle = useVehicleStore()
    const rocketStore = useRocketStore()

    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'rail',
    } as typeof mission.draft.launchMode
    vehicle.draft.cloneSource = 'aim9_lite'
    vehicle.draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'aim9_lite',
      recordedAt: '2026-06-22T00:00:00Z',
    }
    rocketStore.propertiesById['aim9_lite'] = {
      applicable_launcher_types: ['rail', 'aircraft_pylon'],
    } as unknown as (typeof rocketStore.propertiesById)[string]

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    expect(
      wrapper.find('[data-testid="launcher-rule18-banner"]').exists(),
    ).toBe(false)
  })
})

describe('LaunchPlatformPreviewRail — launcher-only composition boundaries', () => {
  function seedRenderableRocket(): void {
    const vehicle = useVehicleStore()
    vehicle.draft.frame = {
      length_m: 2.4,
      diameter_m: 0.18,
      finenessRatio: 2.4 / 0.18,
      wallThicknessMm: 2,
      wingSet: null,
    }
    vehicle.draft.stages = [makeFreshStage(1)]
  }

  function hasComposerRocket(): boolean {
    const composer = wrapper!.find('[data-testid="launcher-composer"]')
    expect(composer.exists()).toBe(true)
    return composer.attributes('data-has-rocket') === 'true'
  }

  it('keeps a compatible physical launcher composed with the rocket', async () => {
    const mission = useSimulationScenarioStore()
    seedRenderableRocket()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    expect(hasComposerRocket()).toBe(true)
  })

  it('keeps the rocket visible when free_body is selected', async () => {
    const mission = useSimulationScenarioStore()
    seedRenderableRocket()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'free_body',
    } as typeof mission.draft.launchMode

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const composer = wrapper.find('[data-testid="launcher-composer"]')
    expect(composer.attributes('data-archetype')).toBe('free_body')
    expect(hasComposerRocket()).toBe(true)
  })
})

describe('LaunchPlatformPreviewRail — hotspot panel default state', () => {
  it('hides the empty detail panel and keeps a compact anchor-count when no hotspot is selected', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'rail',
    } as typeof mission.draft.launchMode

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    // The detail panel is hidden until it has actual content.
    const panel = wrapper.find('[data-testid="launcher-hotspot-panel"]')
    expect(panel.exists()).toBe(false)

    // Count text mentions the 3 fake anchors from the mocked composable.
    const count = wrapper.find('[data-testid="launcher-hotspot-summary"]')
    expect(count.exists()).toBe(true)
    expect(count.text()).toMatch(/3 anchor\(s\) available/i)
  })

  it('applies the composer world matrix to hotspot anchors before projection', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'rail',
    } as typeof mission.draft.launchMode
    stubs.state.worldMatrix = {
      applyToVector: (point) => ({
        x: point.x + 10,
        y: point.y * 2,
        z: point.z + 30,
      }),
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    const overlay = wrapper.find('[data-testid="launcher-3d-hotspots"]')
    const anchors = JSON.parse(
      overlay.attributes('data-hotspots') ?? '[]',
    ) as Array<{
      id: string
      x: number
      y: number
      z: number
    }>
    expect(anchors).toContainEqual({ id: 'rail:tip', x: 10, y: 2, z: 30 })
    expect(anchors).toContainEqual({ id: 'rail:base', x: 10, y: -2, z: 30 })
  })
})

// ──────────────────────────────────────────────────────────────────────
// J-LAUNCH-PREVIEW-ATTITUDE (Rule #41 closure, 2026-06-05) — the
// Stage 2.3 form attitude (`mission.draft.launchSetup.attitude_deg`
// = "° from vertical") must route to whichever elevation field the
// active archetype's builder consumes:
//
//   * rail  → rail_elevation_deg            (legacy, buildRail)
//   * tel   → target_erection_angle_deg     (legacy, buildTel)
//   * tube / soft_tube / aircraft_rail /
//     aircraft_pylon                        → pose_elevation_deg
//                                             (universal, buildLauncher)
//   * free_body                             → ignored by the mesh; launchState
//                                             owns the rocket attitude.
//   * canister_vls / silo / tower           → ignored (vertical only)
//
// The rail materialises the same family/catalog default as Page 2.3 when
// launchSetup is still null, so the first preview frame does not flash a
// hard-coded vertical launch before the page seed lands.
// ──────────────────────────────────────────────────────────────────────
describe('LaunchPlatformPreviewRail — Rule #41 attitude → launcher_config wire', () => {
  function getComposerConfig(): Record<string, unknown> {
    // The stub surfaces props as `data-config="<JSON>"` (see the
    // hoisted stub factory above) so this assertion path stays
    // independent of the @vue/test-utils generic prop typing.
    const composer = wrapper!.find('[data-testid="launcher-composer"]')
    expect(composer.exists()).toBe(true)
    const raw = composer.attributes('data-config') ?? '{}'
    return JSON.parse(raw) as Record<string, unknown>
  }

  const POSE_ARCHETYPES: readonly LauncherArchetype[] = [
    'tube',
    'soft_tube',
  ]
  const VERTICAL_ONLY: readonly LauncherArchetype[] = [
    'canister_vls',
    'silo',
    'tower',
  ]

  it('uses the family default elevation + heading when launchSetup is null', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = null // canonical fresh-draft state

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    const cfg = getComposerConfig()
    expect(cfg.pose_elevation_deg).toBe(90)
    expect(cfg.pose_azimuth_deg).toBe(90)
    expect(cfg).not.toHaveProperty('rail_elevation_deg')
    expect(cfg).not.toHaveProperty('target_erection_angle_deg')
  })

  it.each(POSE_ARCHETYPES)(
    'writes pose_elevation_deg + pose_azimuth_deg for archetype="%s"',
    async (archetype) => {
      const mission = useSimulationScenarioStore()
      mission.draft.launchMode = {
        ...(mission.draft.launchMode ?? { mode: 'rail' }),
        launcher_type: archetype,
      } as typeof mission.draft.launchMode
      mission.draft.launchSetup = {
        elevation_deg: 50,
        azimuth_mode: 'manual',
        azimuth_deg: 90,
        window_start: null,
        window_end: null,
      }

      wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
      await nextTick()

      const cfg = getComposerConfig()
      expect(cfg.pose_elevation_deg).toBe(50)
      expect(cfg.pose_azimuth_deg).toBe(90)
      // Legacy per-archetype fields stay absent for these archetypes —
      // the wire routes everything through pose_elevation_deg.
      expect(cfg.rail_elevation_deg).toBeUndefined()
      expect(cfg.target_erection_angle_deg).toBeUndefined()
    },
  )

  it.each(['aircraft_rail', 'aircraft_pylon'] as const)(
    'uses carrier pitch and effective mission heading for "%s"',
    async (archetype) => {
      const mission = useSimulationScenarioStore()
      mission.draft.launchMode = {
        ...(mission.draft.launchMode ?? { mode: 'air' }),
        mode: 'air',
        launcher_type: archetype,
        carrier_pitch_deg: 6,
        carrier_heading_deg: 42,
      } as typeof mission.draft.launchMode
      mission.draft.launchSetup = {
        elevation_deg: 90,
        azimuth_mode: 'manual',
        azimuth_deg: 270,
        window_start: null,
        window_end: null,
      }

      wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
      await nextTick()

      const cfg = getComposerConfig()
      expect(cfg.carrier_pitch_deg).toBe(6)
      expect(cfg.carrier_heading_deg).toBe(270)
      expect(cfg.pose_elevation_deg).toBeUndefined()
      expect(cfg.pose_azimuth_deg).toBeUndefined()
    },
  )

  it('reactively turns an aircraft carrier with the target-derived bearing', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'air' }),
      mode: 'air', launcher_type: 'aircraft_pylon', carrier_pitch_deg: 4,
    } as typeof mission.draft.launchMode
    mission.draft.launchSite = {
      country: null, siteName: 'Origin', lat_deg: 0, lon_deg: 0, alt_m: 0,
    }
    mission.draft.targetType = 'stationary'
    mission.draft.target = {
      type: 'stationary', lat_deg: 1, lon_deg: 0, alt_m: 0,
      facility: '', radius_m: 10, cep_m: 0, tot_s: null,
      altitudeMode: 'absolute',
    }
    mission.draft.launchSetup = {
      elevation_deg: 60, azimuth_mode: 'target', azimuth_deg: 222,
      window_start: null, window_end: null,
    }
    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()
    expect(getComposerConfig().carrier_heading_deg).toBeCloseTo(0, 8)

    expect(mission.draft.target?.type).toBe('stationary')
    if (mission.draft.target?.type !== 'stationary') throw new Error('stationary target required')
    mission.draft.target.lon_deg = 1
    mission.draft.target.lat_deg = 0
    await nextTick()
    expect(getComposerConfig().carrier_heading_deg).toBeCloseTo(90, 8)
  })

  it('writes rail_elevation_deg and heading yaw for archetype="rail"', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'rail',
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 60,
      azimuth_mode: 'manual',
      azimuth_deg: 270,
      window_start: null,
      window_end: null,
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    const cfg = getComposerConfig()
    expect(cfg.rail_elevation_deg).toBe(60)
    expect(cfg.rail_azimuth_deg).toBe(270)
    expect(cfg.pose_azimuth_deg).toBe(270)
    expect(cfg.pose_elevation_deg).toBeUndefined()
  })

  it('writes target_erection_angle_deg and heading yaw for archetype="tel"', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tel',
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 85,
      azimuth_mode: 'manual',
      azimuth_deg: 180,
      window_start: null,
      window_end: null,
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    const cfg = getComposerConfig()
    expect(cfg.target_erection_angle_deg).toBe(85)
    expect(cfg.pose_azimuth_deg).toBe(180)
    expect(cfg.pose_elevation_deg).toBeUndefined()
  })

  it.each(VERTICAL_ONLY)(
    'leaves config without elevation override for vertical-only archetype="%s"',
    async (archetype) => {
      const mission = useSimulationScenarioStore()
      mission.draft.launchMode = {
        ...(mission.draft.launchMode ?? { mode: 'rail' }),
        launcher_type: archetype,
      } as typeof mission.draft.launchMode
      mission.draft.launchSetup = {
        elevation_deg: 50, // user tries to tilt — ignored by physical design
        azimuth_mode: 'manual',
        azimuth_deg: 0,
        window_start: null,
        window_end: null,
      }

      wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
      await nextTick()

      const cfg = getComposerConfig()
      expect(cfg.pose_elevation_deg).toBeUndefined()
      expect(cfg.rail_elevation_deg).toBeUndefined()
      expect(cfg.target_erection_angle_deg).toBeUndefined()
    },
  )

  it('leaves mesh pose unset for free_body while the source still receives launch attitude', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'free_body',
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 35,
      azimuth_mode: 'manual',
      azimuth_deg: 270,
      window_start: null,
      window_end: null,
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const cfg = getComposerConfig()
    expect(cfg.pose_elevation_deg).toBeUndefined()
    expect(cfg.pose_azimuth_deg).toBeUndefined()

    const options = wasmMocks.create.mock.calls.at(-1)?.[0] as {
      launchState?: {
        vel?: [number, number, number]
      }
    }
    expect(options.launchState?.vel?.[0]).toBeCloseTo(0, 6)
    expect(options.launchState?.vel?.[1]).toBeCloseTo(
      -50 * Math.cos((35 * Math.PI) / 180),
      6,
    )
    expect(options.launchState?.vel?.[2]).toBeCloseTo(
      -50 * Math.sin((35 * Math.PI) / 180),
      6,
    )
  })

  it('boundary: attitude_deg=0 (vertical) → elevation_deg=90 (canonical pose)', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 90,
      azimuth_mode: 'manual',
      azimuth_deg: 0,
      window_start: null,
      window_end: null,
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    const cfg = getComposerConfig()
    expect(cfg.pose_elevation_deg).toBe(90)
  })

  it('boundary: attitude_deg=89 (near-horizontal) → elevation_deg=1', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 1,
      azimuth_mode: 'manual',
      azimuth_deg: 0,
      window_start: null,
      window_end: null,
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()

    const cfg = getComposerConfig()
    expect(cfg.pose_elevation_deg).toBe(1)
  })

  it('reactive: changing attitude_deg after mount updates the config', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    mission.draft.launchSetup = {
      elevation_deg: 70,
      azimuth_mode: 'manual',
      azimuth_deg: 0,
      window_start: null,
      window_end: null,
    }

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()
    expect(getComposerConfig().pose_elevation_deg).toBe(70)

    // Simulate the operator typing a new value on Page 2.3 — the
    // mission store updates, the rail's computed reacts, the stubbed
    // composer receives the new config.
    mission.draft.launchSetup = {
      ...(mission.draft.launchSetup ?? {
        azimuth_mode: 'manual', azimuth_deg: 0,
        window_start: null, window_end: null,
      }),
      elevation_deg: 45,
    }
    await nextTick()
    expect(getComposerConfig().pose_elevation_deg).toBe(45)
  })
})

describe('LaunchPlatformPreviewRail — scrubber disabled state', () => {
  it('passes disabled=true to the scrubber when no archetype picked', async () => {
    // Explicitly seed an empty launchMode (no launcher_type) so the
    // result is deterministic regardless of prior test state or any
    // localStorage hydration in the mission store.
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'ground' }),
      launcher_type: undefined,
    } as typeof mission.draft.launchMode

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()
    const scrubber = wrapper.find('[data-testid="lifecycle-scrubber"]')
    expect(scrubber.attributes('data-disabled')).toBe('true')
  })

  it('passes disabled=false to the scrubber when an archetype is picked', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'rail',
    } as typeof mission.draft.launchMode

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await nextTick()
    const scrubber = wrapper.find('[data-testid="lifecycle-scrubber"]')
    expect(scrubber.attributes('data-disabled')).toBe('false')
  })
})

// ──────────────────────────────────────────────────────────────────────
// J-PMV Phase 8D — ballistic pose wiring (Stage 2.3 3D rocket motion).
//
// The rail must turn `source.tickAt(currentSimTime)` into a
// LauncherBallisticPose and feed it to LauncherComposer so the 3D
// scene's rocket mesh visibly tracks the ballistic source post-release.
// These tests pin down the wire — source -> cursor -> computed -> prop —
// without booting a WebGL renderer; the composer-internal detach/
// reattach logic is verified separately in the composer spec.
// ──────────────────────────────────────────────────────────────────────
describe('LaunchPlatformPreviewRail — J-PMV Phase 8D ballistic pose wire', () => {
  function readBallisticPose(): unknown {
    const composer = wrapper!.find('[data-testid="launcher-composer"]')
    expect(composer.exists()).toBe(true)
    const raw = composer.attributes('data-ballistic-pose') ?? 'null'
    return JSON.parse(raw)
  }

  function makeSyntheticSource(releaseTimeS: number) {
    // Single canonical tick used at every time so the pre/post-release
    // branch is the only variable. Values are recognisable so a
    // regression that swaps fields would surface immediately.
    return {
      kind: 'wasm-ballistic',
      label: 'Stage 2.3 live launcher',
      samples: [],
      metadata: {
        durationSec: 30,
        apogee_m: 1500,
        dtHistorySec: 0.02,
        // ... other fields trimmed; the rail only reads
        // launcher_release_metrics.release_time_s here.
        launcher_release_metrics: {
          release_time_s: releaseTimeS,
          exit_velocity_mps: 50,
          tip_off_omega_rad_s: 0,
          initial_dispersion_cep_m: 0,
        },
      },
      timeRange: { start_s: 0, end_s: 30 },
      sampleCount: 1,
      tickAt: vi.fn(() => ({
        t: 1.25,
        sampleIndex0: 0,
        sampleIndex1: 0,
        interpolationFraction: 0,
        pos_ned: [100, 50, -200],
        vel_ned: [10, 20, -30],
        quat: [1, 0, 0, 0],
        pitch: 45,
        roll: 5,
        yaw: 90,
        alt: 200,
        speed: 250,
        g: 1,
        phase: 'launch' as const,
        q: 0,
        thrust: 1000,
        finDeflections: [],
      })),
    }
  }

  it('returns null pose when no source is attached yet', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: undefined,
    } as typeof mission.draft.launchMode
    // Force the WASM mock to reject (or no archetype → no source).
    wasmMocks.create.mockImplementationOnce(async () => {
      throw new Error('synthetic — no source')
    })
    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()
    expect(readBallisticPose()).toBe(null)
  })

  it('marks pose as released=true at t=0 when release_time_s=0', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    const fakeSource = makeSyntheticSource(0)
    wasmMocks.create.mockResolvedValue(fakeSource as never)

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const pose = readBallisticPose() as {
      released: boolean
      t_s: number
      releaseTime_s: number
      pos_ned: number[]
      vel_ned: number[]
      pitch: number
      roll: number
      yaw: number
    } | null
    expect(pose).not.toBeNull()
    expect(pose!.released).toBe(true)
    expect(pose!.t_s).toBe(0)
    expect(pose!.releaseTime_s).toBe(0)
    expect(pose!.pos_ned).toEqual([100, 50, -200])
    expect(pose!.vel_ned).toEqual([10, 20, -30])
    expect(pose!.pitch).toBe(45)
    expect(pose!.roll).toBe(5)
    expect(pose!.yaw).toBe(90)
    expect(pose).toMatchObject({
      sceneScale: {
        horizontalScale: 1 / 500,
        altitudeScale: 1 / 500,
      },
    })
  })

  it('marks pose as released=false at t=0 when release_time_s>0 (pre-release)', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    const fakeSource = makeSyntheticSource(5.0)
    wasmMocks.create.mockResolvedValue(fakeSource as never)

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const pose = readBallisticPose() as { released: boolean } | null
    expect(pose).not.toBeNull()
    expect(pose!.released).toBe(false)
  })

  it('returns null pose when source.tickAt returns null at current time', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    const fakeSource = makeSyntheticSource(0)
    fakeSource.tickAt = vi.fn(() => null) as never
    wasmMocks.create.mockResolvedValue(fakeSource as never)

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    expect(readBallisticPose()).toBe(null)
  })

  it('falls back to release_time_s=0 when launcher_release_metrics is absent', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    const fakeSource = makeSyntheticSource(0)
    // Drop launcher_release_metrics so the rail must apply its fallback.
    delete (fakeSource.metadata as Record<string, unknown>)
      .launcher_release_metrics
    wasmMocks.create.mockResolvedValue(fakeSource as never)

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const pose = readBallisticPose() as { released: boolean } | null
    expect(pose).not.toBeNull()
    // 0 >= 0 → released = true (the rail's documented fallback).
    expect(pose!.released).toBe(true)
  })

  it('forces null composer pose when Rule #18 hides the rocket', async () => {
    const mission = useSimulationScenarioStore()
    const vehicle = useVehicleStore()
    const rocketStore = useRocketStore()

    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tower',
    } as typeof mission.draft.launchMode
    vehicle.draft.cloneSource = 'aim9_lite'
    vehicle.draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'aim9_lite',
      recordedAt: '2026-06-22T00:00:00Z',
    }
    rocketStore.propertiesById['aim9_lite'] = {
      applicable_launcher_types: ['free_body', 'soft_tube', 'tube'],
    } as unknown as (typeof rocketStore.propertiesById)[string]
    const fakeSource = makeSyntheticSource(0)
    wasmMocks.create.mockResolvedValue(fakeSource as never)

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    expect(
      wrapper.find('[data-testid="launcher-rule18-banner"]').exists(),
    ).toBe(true)
    expect(readBallisticPose()).toBe(null)
  })
})

// ──────────────────────────────────────────────────────────────────────
// J-LAUNCH-PREVIEW-UNIFY-PLAY — one Play button drives both the
// platform lifecycle AND the rocket flight. The rail must:
//   (1) pass `hide-play-controls=true` to LifecycleScrubber so the
//       in-scrubber Play / Reset buttons disappear (one Play in the
//       cinematic shell wins).
//   (2) feed the scrubber a controlled `position_s` mapped from the
//       flight cursor onto [0, release_time_s] (sim time) →
//       [0, lifecycleDuration_s] (visual). At t = release_time_s the
//       lifecycle reaches Free in lockstep with the WASM release.
// ──────────────────────────────────────────────────────────────────────
describe('LaunchPlatformPreviewRail — J-LAUNCH-PREVIEW-UNIFY-PLAY', () => {
  function makeSyntheticSourceForUnify(releaseTimeS: number) {
    return {
      kind: 'wasm-ballistic',
      label: 'Stage 2.3 live launcher',
      samples: [],
      metadata: {
        durationSec: 30,
        dtHistorySec: 0.02,
        launcher_release_metrics: {
          release_time_s: releaseTimeS,
          exit_velocity_mps: 50,
          tip_off_omega_rad_s: 0,
          initial_dispersion_cep_m: 0,
        },
      },
      timeRange: { start_s: 0, end_s: 30 },
      sampleCount: 1,
      tickAt: vi.fn(() => ({
        t: 0,
        sampleIndex0: 0,
        sampleIndex1: 0,
        interpolationFraction: 0,
        pos_ned: [0, 0, 0],
        quat: [1, 0, 0, 0],
        pitch: 90,
        roll: 0,
        yaw: 0,
        alt: 0,
        speed: 0,
        g: 1,
        phase: 'launch' as const,
        q: 0,
        thrust: 1000,
        finDeflections: [],
      })),
    }
  }

  it('hides the scrubber play/reset controls (one Play in the cinematic shell)', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    const fakeSource = makeSyntheticSourceForUnify(2.0)
    wasmMocks.create.mockResolvedValue(fakeSource as never)

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const scrubber = wrapper.find('[data-testid="lifecycle-scrubber"]')
    expect(scrubber.attributes('data-hide-play-controls')).toBe('true')
  })

  it('drives lifecyclePosition_s from the flight cursor (sim t=0 → lifecycle 0)', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    const fakeSource = makeSyntheticSourceForUnify(2.0)
    wasmMocks.create.mockResolvedValue(fakeSource as never)

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const scrubber = wrapper.find('[data-testid="lifecycle-scrubber"]')
    // At sim t=0 the lifecycle position is 0 (Attached pose).
    expect(scrubber.attributes('data-position-s')).toBe('0')
  })

  it('passes lifecyclePosition_s=0 to the scrubber when no release_time_s is known', async () => {
    const mission = useSimulationScenarioStore()
    mission.draft.launchMode = {
      ...(mission.draft.launchMode ?? { mode: 'rail' }),
      launcher_type: 'tube',
    } as typeof mission.draft.launchMode
    const fakeSource = makeSyntheticSourceForUnify(0)
    // Drop launcher_release_metrics so the rail's auto-derivation
    // returns null → coalesces to 0 on the scrubber prop.
    delete (fakeSource.metadata as Record<string, unknown>)
      .launcher_release_metrics
    wasmMocks.create.mockResolvedValue(fakeSource as never)

    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    await flushPromises()
    await nextTick()

    const scrubber = wrapper.find('[data-testid="lifecycle-scrubber"]')
    expect(scrubber.attributes('data-position-s')).toBe('0')
  })
})

describe('LaunchPlatformPreviewRail — unmount cleanliness', () => {
  it('cancels the metadata-poll RAF on unmount', () => {
    wrapper = mount(LaunchPlatformPreviewRail, { attachTo: document.body })
    expect(() => {
      wrapper!.unmount()
      wrapper = null
    }).not.toThrow()
    expect(globalThis.cancelAnimationFrame).toHaveBeenCalled()
  })
})
