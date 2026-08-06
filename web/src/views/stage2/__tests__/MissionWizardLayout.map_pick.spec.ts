// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-MIS.MAP-PICK — MissionWizardLayout map-click → draft-update contract.
//
// Verifies that:
// 1. On the `launch-site` page, a MissionMap `pick` event updates
//    `mission.draft.launchSite.lat_deg/lon_deg/alt_m`.
// 2. On the `target-details` page with a stationary target, a pick
//    updates `target.lat_deg/lon_deg`.
// 3. On the `target-details` page with a moving target, a pick updates
//    `target.initial_lat_deg/initial_lon_deg`.
// 4. On the `target-details` page with an area-circle target, a pick
//    updates `target.geometry[0]/[1]`.
// 5. On a non-pick page (e.g. trajectory), `pickEnabled` is false and
//    no hint is shown.
// 6. When the wizard is locked (signed), `pickEnabled` is false even on
//    `launch-site`.

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// ── Route mock — configurable per-test via `currentRoute` ──────────────────
let currentRoute = {
  meta: { title: 'Launch site', rightRail: 'globe', wizardSlug: 'launch-site' },
  path: '/stage/mission/launch-site',
  fullPath: '/stage/mission/launch-site',
  name: 'stage.mission.launch-site',
  params: {},
  query: {},
  hash: '',
}

vi.mock('vue-router', () => ({
  useRoute: () => currentRoute,
}))

vi.mock('@/api/simulationScenarios', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/simulationScenarios')>()
  return {
    ...actual,
    createSimulationScenario: vi.fn().mockResolvedValue({ id: 'x', version: 1 }),
    patchSimulationScenarioDraft: vi.fn().mockResolvedValue({ version: 2 }),
    getSimulationScenario: vi.fn().mockResolvedValue({
      id: 'x',
      version: 1,
      draft: {},
      signedAt: null,
      signedHash: null,
      signedBy: null,
    }),
  }
})

vi.mock('@/api/vehicles', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/vehicles')>()
  return {
    ...actual,
    getVehicle: vi.fn().mockResolvedValue({
      id: 'v-id',
      version: 1,
      draft: { cloneSource: null },
      signedAt: null,
      signedHash: null,
      signedBy: null,
    }),
  }
})

// Stub MissionMap so we can emit `pick` programmatically + inspect props.
vi.mock('@/components/cesium/MissionMap.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    default: defineComponent({
      name: 'MissionMap',
      props: {
        launch: { type: Object, default: null },
        targetView: { type: Object, default: null },
        targetAccuracyMode: { type: Boolean, default: false },
        showTrajectory: { type: Boolean, default: true },
        pickEnabled: { type: Boolean, default: false },
        atmosphericMode: { type: Boolean, default: false },
        windLayers: { type: Array, default: () => [] },
        selectedWindLayerIndex: { type: Number, default: 0 },
        constraintOverlay: { type: Object, default: null },
        height: { type: String, default: '380px' },
      },
      emits: ['pick', 'select-wind-layer'],
      setup(_props) {
        return () =>
          h('div', {
            'data-testid': 'mission-map-stub',
            'data-pick-enabled': String(_props.pickEnabled),
            'data-target-accuracy-mode': String(_props.targetAccuracyMode),
            'data-atmospheric-mode': String(_props.atmosphericMode),
            'data-wind-layer-count': String(_props.windLayers.length),
            'data-selected-wind-layer': String(_props.selectedWindLayerIndex),
            'data-constraint-overlay': String(Boolean(_props.constraintOverlay)),
          })
      },
    }),
  }
})

vi.mock('@/components/wizard/launchers/LaunchPlatformPreviewRail.vue', () => ({
  default: { name: 'LaunchPlatformPreviewRail', template: '<div />' },
}))

const elevationSample = vi.hoisted(() => ({
  lat: 10.1,
  lon: 20.2,
  alt_m: 1234,
  alt_hae_m: 1230,
  datum: 'egm96_msl' as const,
  source: 'nasa_srtm1_global_cache',
  source_tile: 'N10E020',
  source_uri: 'https://example.test/N10E020.hgt.gz',
  source_sha256: 'a'.repeat(64),
  resolution_arcsec: 1,
  resolution_m: 30.9,
  authoritative: true,
  geoid_undulation_m: -4,
  geoid_source: 'egm96_15min_gtx',
  geoid_resolution_arcmin: 15,
  geoid_source_sha256: 'b'.repeat(64),
}))

vi.mock('@/api/elevation', () => ({
  fetchElevation: vi.fn((lat: number, lon: number) =>
    Promise.resolve({ ...elevationSample, lat, lon }),
  ),
  elevationProvenance: vi.fn((sample) => ({
    source: sample.source,
    sourceTile: sample.source_tile,
    sourceSha256: sample.source_sha256,
    datum: 'msl',
    resolutionArcsec: sample.resolution_arcsec,
    resolutionM: sample.resolution_m,
    authoritative: sample.authoritative,
    sampledLatDeg: sample.lat,
    sampledLonDeg: sample.lon,
    sampledHeightM: sample.alt_m,
    geoidUndulationM: sample.geoid_undulation_m,
    geoidSource: sample.geoid_source,
  })),
}))

import MissionWizardLayout from '@/views/stage2/MissionWizardLayout.vue'
import { fetchElevation } from '@/api/elevation'
import { useScenarioStore } from '@/stores/useScenarioStore'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import type {
  SimulationScenarioDraft,
  StationaryTargetSpec,
  MovingTargetSpec,
  AreaTargetSpec,
} from '@/types/simulationScenario'

let wrapper: VueWrapper | null = null
const fetchElevationMock = vi.mocked(fetchElevation)

function mountLayout(): VueWrapper {
  return mount(MissionWizardLayout, {
    global: {
      stubs: {
        MissionWizardNav: {
          name: 'MissionWizardNav',
          template: '<div data-testid="mission-nav-stub" />',
        },
        'router-view': { template: '<div data-testid="route" />' },
        ScenarioModeBanner: {
          name: 'ScenarioModeBanner',
          template: '<span />',
        },
      },
    },
  })
}

async function flush(w: VueWrapper) {
  await flushPromises()
  await w.vm.$nextTick()
}

beforeEach(() => {
  setActivePinia(createPinia())
  fetchElevationMock.mockReset()
  fetchElevationMock.mockImplementation((lat, lon) =>
    Promise.resolve({ ...elevationSample, lat, lon }),
  )
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

function seedLaunchSite(draft: SimulationScenarioDraft) {
  draft.launchSite = {
    siteName: 'Sanaa',
    country: 'YE',
    lat_deg: 15.3694,
    lon_deg: 44.191,
    alt_m: 2250,
  }
}

function seedStationaryTarget(draft: SimulationScenarioDraft) {
  draft.targetType = 'stationary'
  draft.target = {
    type: 'stationary',
    lat_deg: 33.01,
    lon_deg: 35.0,
    alt_m: 0,
    facility: 'bridge',
    radius_m: 5,
    cep_m: 5,
    tot_s: null,
  } as StationaryTargetSpec
}

function seedMovingTarget(draft: SimulationScenarioDraft) {
  draft.targetType = 'moving'
  draft.target = {
    type: 'moving',
    vehicle: 'aircraft',
    initial_lat_deg: 33.02,
    initial_lon_deg: 35.0,
    initial_alt_m: 5000,
    speed_mps: 250,
    heading_deg: 90,
    maneuverability_g: 4,
    maneuver_g: 0,
    maneuver_dir: 'right',
    maneuver_kind: 'constant',
    maneuver_freq_rad_s: 0,
  } as MovingTargetSpec
}

function seedAreaCircleTarget(draft: SimulationScenarioDraft) {
  draft.targetType = 'area'
  draft.target = {
    type: 'area',
    shape: 'circle',
    geometry: [33.0, 35.0, 1000],
  } as AreaTargetSpec
}

describe('MissionWizardLayout — map click-to-pick draft update', () => {
  it('updates launchSite lat/lon on pick (launch-site page) and uses DEM altitude', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Launch site',
        rightRail: 'globe',
        wizardSlug: 'launch-site',
      },
      path: '/stage/mission/launch-site',
      fullPath: '/stage/mission/launch-site',
      name: 'stage.mission.launch-site',
    }

    const mission = useSimulationScenarioStore()
    mission.ensureCreated()
    seedLaunchSite(mission.draft)

    wrapper = mountLayout()
    await flush(wrapper)

    // Verify pickEnabled is true
    const mapStub = wrapper.find('[data-testid="mission-map-stub"]')
    expect(mapStub.attributes('data-pick-enabled')).toBe('true')

    // Verify hint is shown
    expect(wrapper.find('[data-testid="map-pick-hint"]').exists()).toBe(true)

    // Emit pick
    wrapper!.findComponent({ name: 'MissionMap' }).vm.$emit('pick', { lat: 12.345, lon: 67.89, alt: 678.4 })
    await flush(wrapper)

    expect(mission.draft.launchSite!.lat_deg).toBeCloseTo(12.345, 4)
    expect(mission.draft.launchSite!.lon_deg).toBeCloseTo(67.89, 4)
    // Uses DEM altitude (authoritative source)
    expect(mission.draft.launchSite!.alt_m).toBe(1234)
  })

  it('updates stationary target lat/lon on pick (target-details page) and uses DEM altitude', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Target details',
        rightRail: 'globe',
        wizardSlug: 'target-details',
      },
      path: '/stage/mission/target-details',
      fullPath: '/stage/mission/target-details',
      name: 'stage.mission.target-details',
    }

    const mission = useSimulationScenarioStore()
    mission.ensureCreated()
    seedStationaryTarget(mission.draft)

    wrapper = mountLayout()
    await flush(wrapper)

    const mapStub = wrapper.find('[data-testid="mission-map-stub"]')
    expect(mapStub.attributes('data-pick-enabled')).toBe('true')
    expect(mapStub.attributes('data-target-accuracy-mode')).toBe('true')
    expect(wrapper.findComponent({ name: 'MissionMap' }).props('targetView')).toMatchObject({
      kind: 'stationary',
      targetRadiusM: 5,
      cepM: 5,
    })

    wrapper!.findComponent({ name: 'MissionMap' }).vm.$emit('pick', { lat: 40.0, lon: -74.0, alt: 150.6 })
    await flush(wrapper)

    const tgt = mission.draft.target as StationaryTargetSpec
    expect(tgt.lat_deg).toBeCloseTo(40.0, 4)
    expect(tgt.lon_deg).toBeCloseTo(-74.0, 4)
    // Uses DEM altitude (authoritative source)
    expect(tgt.alt_m).toBe(1234)
  })

  it('updates moving target initial_lat/initial_lon on pick', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Target details',
        rightRail: 'globe',
        wizardSlug: 'target-details',
      },
      path: '/stage/mission/target-details',
      fullPath: '/stage/mission/target-details',
      name: 'stage.mission.target-details',
    }

    const mission = useSimulationScenarioStore()
    mission.ensureCreated()
    seedMovingTarget(mission.draft)

    wrapper = mountLayout()
    await flush(wrapper)

    wrapper!.findComponent({ name: 'MissionMap' }).vm.$emit('pick', { lat: 41.0, lon: -73.0, alt: 0 })
    await flush(wrapper)

    const tgt = mission.draft.target as MovingTargetSpec
    expect(tgt.initial_lat_deg).toBeCloseTo(41.0, 4)
    expect(tgt.initial_lon_deg).toBeCloseTo(-73.0, 4)
    expect(tgt.initial_alt_m).toBe(5000)
    expect(tgt.altitudeMode).toBe('absolute')
    expect(fetchElevationMock).not.toHaveBeenCalled()
  })

  it('updates area-circle target geometry[0]/[1] on pick', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Target details',
        rightRail: 'globe',
        wizardSlug: 'target-details',
      },
      path: '/stage/mission/target-details',
      fullPath: '/stage/mission/target-details',
      name: 'stage.mission.target-details',
    }

    const mission = useSimulationScenarioStore()
    mission.ensureCreated()
    seedAreaCircleTarget(mission.draft)

    wrapper = mountLayout()
    await flush(wrapper)

    wrapper!.findComponent({ name: 'MissionMap' }).vm.$emit('pick', { lat: 42.0, lon: -72.0, alt: 0 })
    await flush(wrapper)

    const tgt = mission.draft.target as AreaTargetSpec
    expect(tgt.geometry[0]).toBeCloseTo(42.0, 4)
    expect(tgt.geometry[1]).toBeCloseTo(-72.0, 4)
    // radius (geometry[2]) preserved
    expect(tgt.geometry[2]).toBe(1000)
    expect(tgt.centerAltM).toBe(1234)
    expect(tgt.altitudeMode).toBe('ground')
    expect(tgt.elevationProvenance?.sourceTile).toBe('N10E020')
  })

  it('disables pickEnabled and hides hint on non-pick pages (trajectory)', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Trajectory',
        rightRail: 'globe',
        wizardSlug: 'trajectory',
      },
      path: '/stage/mission/trajectory',
      fullPath: '/stage/mission/trajectory',
      name: 'stage.mission.trajectory',
    }

    const mission = useSimulationScenarioStore()
    mission.ensureCreated()

    wrapper = mountLayout()
    await flush(wrapper)

    const mapStub = wrapper.find('[data-testid="mission-map-stub"]')
    expect(mapStub.attributes('data-pick-enabled')).toBe('false')
    expect(mapStub.attributes('data-target-accuracy-mode')).toBe('false')
    expect(wrapper.find('[data-testid="map-pick-hint"]').exists()).toBe(false)
  })

  it('labels coordinate-derived path numbers as a spherical-Earth map estimate', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Trajectory',
        rightRail: 'globe',
        wizardSlug: 'trajectory',
      },
      path: '/stage/mission/trajectory',
      fullPath: '/stage/mission/trajectory',
      name: 'stage.mission.trajectory',
    }

    const mission = useSimulationScenarioStore()
    mission.draft.launchSite = {
      siteName: 'L2',
      country: null,
      lat_deg: 18.09999967,
      lon_deg: 45.04999967,
      alt_m: 1500,
      altitudeMode: 'absolute',
      elevationProvenance: null,
    }
    mission.draft.targetType = 'stationary'
    mission.draft.target = {
      type: 'stationary',
      lat_deg: 18.95959467907327,
      lon_deg: 47.240160774896964,
      alt_m: 330,
      altitudeMode: 'absolute',
      elevationProvenance: null,
      facility: 'fixed point',
      radius_m: 100,
      cep_m: 100,
      tot_s: null,
    }
    useScenarioStore().currentScenarioMode = 'catalog-reference'

    wrapper = mountLayout()
    await flush(wrapper)

    expect(wrapper.get('[data-testid="map-path-estimate-label"]').text()).toBe(
      'Map estimate (spherical Earth; not the sealed firing-frame reference):',
    )
    expect(wrapper.text()).toContain(
      '249.907 km, 67.168° initial true bearing',
    )
    expect(wrapper.text()).not.toContain('Path: 249.9 km, 67° true')
  })

  it('disables pickEnabled when the wizard is signed', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Launch site',
        rightRail: 'globe',
        wizardSlug: 'launch-site',
      },
      path: '/stage/mission/launch-site',
      fullPath: '/stage/mission/launch-site',
      name: 'stage.mission.launch-site',
    }

    const mission = useSimulationScenarioStore()
    mission.ensureCreated()
    seedLaunchSite(mission.draft)
    // Simulate signed state
    mission.draft.lastEditedAt = '2026-06-28T00:00:00Z'
    mission.signedAt = '2026-06-28T00:00:00Z'

    wrapper = mountLayout()
    await flush(wrapper)

    const mapStub = wrapper.find('[data-testid="mission-map-stub"]')
    expect(mapStub.attributes('data-pick-enabled')).toBe('false')
  })

  it('uses DEM elevation even when clicked altitude is invalid', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Launch site',
        rightRail: 'globe',
        wizardSlug: 'launch-site',
      },
      path: '/stage/mission/launch-site',
      fullPath: '/stage/mission/launch-site',
      name: 'stage.mission.launch-site',
    }

    const mission = useSimulationScenarioStore()
    mission.ensureCreated()
    seedLaunchSite(mission.draft)

    wrapper = mountLayout()
    await flush(wrapper)

    wrapper!.findComponent({ name: 'MissionMap' }).vm.$emit('pick', { lat: 10.1, lon: 20.2, alt: Number.NaN })
    await flush(wrapper)

    expect(mission.draft.launchSite!.lat_deg).toBeCloseTo(10.1, 4)
    expect(mission.draft.launchSite!.lon_deg).toBeCloseTo(20.2, 4)
    // invalid clicked alt => mocked DEM fallback
    expect(mission.draft.launchSite!.alt_m).toBe(1234)
  })

  it('does not persist a click when authoritative terrain lookup fails', async () => {
    fetchElevationMock.mockResolvedValueOnce(null)
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Launch site',
        rightRail: 'globe',
        wizardSlug: 'launch-site',
      },
      path: '/stage/mission/launch-site',
      fullPath: '/stage/mission/launch-site',
      name: 'stage.mission.launch-site',
    }

    const mission = useSimulationScenarioStore()
    mission.ensureCreated()
    seedLaunchSite(mission.draft)

    wrapper = mountLayout()
    await flush(wrapper)

    wrapper!.findComponent({ name: 'MissionMap' }).vm.$emit('pick', { lat: 10.1, lon: 20.2, alt: 678.4 })
    await flush(wrapper)

    expect(mission.draft.launchSite!.lat_deg).not.toBeCloseTo(10.1, 4)
    expect(mission.draft.launchSite!.lon_deg).not.toBeCloseTo(20.2, 4)
    expect(mission.draft.launchSite!.alt_m).not.toBe(678)
  })

  it('gives Page 2.6 the full-width canvas for its co-located atmospheric workspace', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Environment',
        rightRail: 'globe',
        wizardSlug: 'environment',
      },
      path: '/stage/mission/environment',
      fullPath: '/stage/mission/environment',
      name: 'stage.mission.environment',
    }
    const mission = useSimulationScenarioStore()
    mission.draft.environment = {
      atmosphere: 'isa',
      windLayers: [
        { altitude_m: 0, speed_mps: 4, heading_deg: 270 },
        { altitude_m: 4200, speed_mps: 17, heading_deg: 315 },
      ],
    }

    wrapper = mountLayout()
    await flush(wrapper)

    expect(wrapper.findComponent({ name: 'MissionMap' }).exists()).toBe(false)
    expect(wrapper.find('[data-testid="mission-right-rail-globe"]').exists()).toBe(
      false,
    )
    expect(wrapper.get('main').classes()).toContain('lg:col-span-12')
    expect(mission.draft.environment).toMatchObject({
      windLayers: [
        { altitude_m: 0, speed_mps: 4, heading_deg: 270 },
        { altitude_m: 4200, speed_mps: 17, heading_deg: 315 },
      ],
    })
  })

  it('does not create a duplicate layout globe while Page 2.6 wind is off', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Environment',
        rightRail: 'globe',
        wizardSlug: 'environment',
      },
      path: '/stage/mission/environment',
      fullPath: '/stage/mission/environment',
      name: 'stage.mission.environment',
    }
    const mission = useSimulationScenarioStore()
    mission.draft.environment = { atmosphere: 'isa', windLayers: [] }

    wrapper = mountLayout()
    await flush(wrapper)

    expect(wrapper.findComponent({ name: 'MissionMap' }).exists()).toBe(false)
    expect(wrapper.find('[data-testid="mission-right-rail-globe"]').exists()).toBe(
      false,
    )
    expect(mission.draft.environment).toMatchObject({ windLayers: [] })
  })

  it('uses the shared globe rail for Page 2.7 and passes authored geofence values', async () => {
    currentRoute = {
      ...currentRoute,
      meta: {
        title: 'Constraints',
        rightRail: 'globe',
        wizardSlug: 'constraints',
      },
      path: '/stage/mission/constraints',
      fullPath: '/stage/mission/constraints',
      name: 'stage.mission.constraints',
    }
    const mission = useSimulationScenarioStore()
    seedLaunchSite(mission.draft)
    seedStationaryTarget(mission.draft)
    mission.draft.launchSetup = {
      ...(mission.draft.launchSetup ?? {}),
      azimuth_deg: 27,
    } as SimulationScenarioDraft['launchSetup']
    mission.draft.constraints = {
      geofence: {
        max_range_km: 45,
        max_altitude_m: 25_000,
        lateral_bound_km: 3.5,
      },
      noFlyZonesEnabled: false,
    }

    wrapper = mountLayout()
    await flush(wrapper)

    const map = wrapper.findComponent({ name: 'MissionMap' })
    expect(map.exists()).toBe(true)
    expect(wrapper.get('main').classes()).toContain('lg:col-span-7')
    expect(map.props('showFootprint')).toBeUndefined()
    expect(map.props('constraintOverlay')).toMatchObject({
      maxRangeM: 45_000,
      maxAltitudeM: 25_000,
      lateralBoundM: 3_500,
      headingDeg: 27,
      corridorLengthM: 45_000,
      noFlyZonesEnabled: false,
    })
  })
})
