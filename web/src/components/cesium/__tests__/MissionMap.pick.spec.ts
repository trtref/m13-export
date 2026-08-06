// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-MIS.MAP-PICK — MissionMap click-to-pick contract.
//
// Verifies that when `pickEnabled` is true, a LEFT_CLICK on the Cesium
// canvas emits a `pick` event with {lat, lon, alt}. Also verifies that
// when `pickEnabled` is false, no handler is installed and no event
// fires.

import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { D2R, greatCircleRangeM } from '@/lib/cesium-projection'
import { deepClone } from '@/lib/deepClone'

// ── Cesium harness ──────────────────────────────────────────────────────────
//
// We mock CesiumViewer so it synchronously emits `ready` with a fake
// viewer whose `camera.pickEllipsoid` returns a Cartesian3 that
// `Cartographic.fromCartesian` maps to known lat/lon/alt values.

const cesiumHarness = vi.hoisted(() => {
  const pickEllipsoidFn = vi.fn()
  const setInputActionFn = vi.fn()
  const destroyHandlerFn = vi.fn()

  class Cartesian2 {
    constructor(
      readonly x: number,
      readonly y: number,
    ) {}
  }
  class Cartesian3 {
    constructor(
      readonly x: number,
      readonly y: number,
      readonly z: number,
    ) {}
    static fromDegrees = vi.fn(
      (lon: number, lat: number, alt = 0) => new Cartesian3(lon, lat, alt),
    )
    static fromDegreesArrayHeights = vi.fn((arr: number[]) => [...arr])
    static fromDegreesArray = vi.fn((arr: number[]) => [...arr])
  }
  class PolygonHierarchy {
    constructor(readonly positions: unknown) {}
  }
  class Cartographic {
    constructor(
      readonly latitude: number,
      readonly longitude: number,
      readonly height: number,
    ) {}
    static fromCartesian = vi.fn(() => new Cartographic(0.5, 1.0, 0))
  }
  class ScreenSpaceEventHandler {
    setInputAction = setInputActionFn
    destroy = destroyHandlerFn
  }
  class PolylineDashMaterialProperty {
    constructor(readonly options: unknown) {}
  }
  class PolylineArrowMaterialProperty {
    constructor(readonly color: unknown) {}
  }
  class Color {
    static WHITE = new Color('#ffffff', 1)
    constructor(
      readonly css: string,
      readonly alpha = 1,
    ) {}
    withAlpha(alpha: number) {
      return new Color(this.css, alpha)
    }
    static fromCssColorString = vi.fn((s: string) => new Color(s, 1))
  }
  class BoundingSphere {
    constructor(
      readonly center: unknown,
      readonly radius: number,
    ) {}
  }
  class HeadingPitchRange {
    constructor(
      readonly heading: number,
      readonly pitch: number,
      readonly range: number,
    ) {}
  }
  const scenePickFn = vi.fn()
  const flyToBoundingSphereFn = vi.fn()
  const viewer = {
    entities: {
      add: vi.fn((e: Record<string, unknown>) => e),
      remove: vi.fn(() => true),
    },
    scene: {
      canvas: document.createElement('div'),
      globe: { ellipsoid: {} },
      pick: scenePickFn,
    },
    camera: {
      pickEllipsoid: pickEllipsoidFn,
      flyToBoundingSphere: flyToBoundingSphereFn,
    },
  }
  return {
    pickEllipsoidFn,
    setInputActionFn,
    destroyHandlerFn,
    viewer,
    Cesium: {
      Cartesian2,
      Cartesian3,
      Cartographic,
      ScreenSpaceEventHandler,
      ScreenSpaceEventType: {
        LEFT_CLICK: 1,
        LEFT_DOWN: 2,
        MOUSE_MOVE: 3,
        LEFT_UP: 4,
      },
      Math: {
        toDegrees: (rad: number) => (rad * 180) / Math.PI,
        toRadians: (deg: number) => (deg * Math.PI) / 180,
      },
      Color,
      BoundingSphere,
      HeadingPitchRange,
      PolylineDashMaterialProperty,
      PolylineArrowMaterialProperty,
      PolygonHierarchy,
      LabelStyle: { FILL: 'fill' },
      HeightReference: { NONE: 0, CLAMP_TO_GROUND: 1 },
      ArcType: { NONE: 0 },
      VerticalOrigin: { CENTER: 0 },
      HorizontalOrigin: { CENTER: 0 },
    },
    scenePickFn,
    flyToBoundingSphereFn,
  }
})

vi.mock('@/components/cesium/CesiumViewer.vue', async () => {
  const { defineComponent, h, onMounted } = await import('vue')
  return {
    default: defineComponent({
      name: 'CesiumViewer',
      props: {
        anchor: { type: Object, default: null },
        height: { type: String, default: '500px' },
      },
      emits: ['ready'],
      setup(props, { emit, expose }) {
        expose({ getCesium: () => cesiumHarness.Cesium })
        onMounted(() => emit('ready', cesiumHarness.viewer))
        return () =>
          h('div', {
            'data-testid': 'mock-cesium-viewer',
            style: { height: props.height },
          })
      },
    }),
  }
})

vi.mock('@/lib/missionTargetIcons', () => ({
  getMissionTargetIcon: () => null,
  movingIconKindFor: () => 'moving-aircraft',
}))

import MissionMap from '@/components/cesium/MissionMap.vue'

beforeEach(() => {
  vi.clearAllMocks()
  cesiumHarness.pickEllipsoidFn.mockReturnValue(
    new cesiumHarness.Cesium.Cartesian3(1, 2, 3),
  )
  cesiumHarness.Cesium.Cartographic.fromCartesian.mockReturnValue(
    new cesiumHarness.Cesium.Cartographic(0.5, 1.0, 0),
  )
})

function inputActionFor(eventType: number) {
  const call = cesiumHarness.setInputActionFn.mock.calls.find(
    ([, registeredType]) => registeredType === eventType,
  )
  expect(call).toBeTruthy()
  return call![0] as (e: { position: { x: number; y: number } }) => void
}

describe('MissionMap — click-to-pick', () => {
  it('emits pick {lat, lon, alt} on LEFT_CLICK when pickEnabled is true', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15, lon: 44, alt: 0 },
        pickEnabled: true,
      },
    })
    await flushPromises()

    // setupPickHandler should have called setInputAction with LEFT_CLICK
    expect(cesiumHarness.setInputActionFn).toHaveBeenCalledWith(
      expect.any(Function),
      cesiumHarness.Cesium.ScreenSpaceEventType.LEFT_CLICK,
    )

    // Grab the click callback and simulate a click.
    const clickCb = inputActionFor(
      cesiumHarness.Cesium.ScreenSpaceEventType.LEFT_CLICK,
    )
    clickCb({ position: new cesiumHarness.Cesium.Cartesian2(10, 20) })

    const pickEvents = wrapper.emitted('pick')
    expect(pickEvents).toBeTruthy()
    expect(pickEvents!.length).toBe(1)
    const payload = pickEvents![0][0] as {
      lat: number
      lon: number
      alt: number
    }
    // Cartographic(0.5, 1.0, 0) → toDegrees: lat=28.647..., lon=57.295..., alt=0
    expect(payload.alt).toBe(0)
    expect(payload.lat).toBeCloseTo(28.6478, 3)
    expect(payload.lon).toBeCloseTo(57.2957, 3)

    wrapper.unmount()
  })

  it('does NOT install a click handler when pickEnabled is false', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15, lon: 44, alt: 0 },
        pickEnabled: false,
      },
    })
    await flushPromises()

    expect(cesiumHarness.setInputActionFn).not.toHaveBeenCalled()

    wrapper.unmount()
  })

  it('destroys the handler on unmount', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15, lon: 44, alt: 0 },
        pickEnabled: true,
      },
    })
    await flushPromises()

    expect(cesiumHarness.destroyHandlerFn).not.toHaveBeenCalled()

    wrapper.unmount()

    expect(cesiumHarness.destroyHandlerFn).toHaveBeenCalledTimes(1)
  })

  it('does not emit when pickEllipsoid returns undefined (click off-globe)', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15, lon: 44, alt: 0 },
        pickEnabled: true,
      },
    })
    await flushPromises()

    cesiumHarness.pickEllipsoidFn.mockReturnValue(undefined)

    const clickCb = inputActionFor(
      cesiumHarness.Cesium.ScreenSpaceEventType.LEFT_CLICK,
    )
    clickCb({ position: new cesiumHarness.Cesium.Cartesian2(0, 0) })

    expect(wrapper.emitted('pick')).toBeFalsy()

    wrapper.unmount()
  })

  it('renders authoritative HAE endpoints above the clamped coordinate track', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: {
          lat: 15.3694,
          lon: 44.191,
          alt: 2250,
          altHae: 2245.3146,
          heightMode: 'ground',
        },
        targetView: {
          kind: 'stationary',
          lat_deg: 15.3964,
          lon_deg: 44.191,
          alt_m: 2310,
          worldAltitudeHaeM: 2305.4,
          heightMode: 'ground',
          variant: 'authored',
        },
        showTrajectory: true,
      },
    })
    await flushPromises()

    const added = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => entity as Record<string, any>,
    )
    const launchMarker = added.find((entity) => entity.name === 'Launch site')
    expect(launchMarker).toBeTruthy()
    expect(launchMarker!.position.z).toBeCloseTo(2245.3146, 6)
    expect(launchMarker!.point.heightReference).toBe(
      cesiumHarness.Cesium.HeightReference.NONE,
    )

    const targetMarker = added.find(
      (entity) => entity.name === 'Target (terrain-locked)',
    )
    expect(targetMarker).toBeTruthy()
    expect(targetMarker!.position.z).toBeCloseTo(2305.4, 6)
    expect(targetMarker!.point.heightReference).toBe(
      cesiumHarness.Cesium.HeightReference.NONE,
    )

    const track = added.find(
      (entity) => entity.name === 'Launch-target coordinate track',
    )
    expect(track).toBeTruthy()
    const trackPositions = track!.polyline.positions as number[]
    expect(trackPositions[0]).toBeCloseTo(44.191, 6)
    expect(trackPositions[1]).toBeCloseTo(15.3694, 6)
    expect(trackPositions[2]).toBe(0)
    expect(trackPositions.at(-3)).toBeCloseTo(44.191, 6)
    expect(trackPositions.at(-2)).toBeCloseTo(15.3964, 6)
    expect(trackPositions.at(-1)).toBe(0)
    expect(track!.polyline.clampToGround).toBe(true)

    const pathPoints = added.filter((entity) =>
      String(entity.name).startsWith('Path coordinate P'),
    )
    expect(pathPoints).toHaveLength(5)
    expect(pathPoints.map((entity) => entity.label.text)).toEqual([
      'P0',
      'P1',
      'P2',
      'P3',
      'P4',
    ])
    expect(pathPoints[0].position.z).toBe(0)
    expect(pathPoints[0].point.heightReference).toBe(
      cesiumHarness.Cesium.HeightReference.CLAMP_TO_GROUND,
    )
    expect(String(pathPoints[0].name)).toContain('2250 m')

    wrapper.unmount()
  })

  it('keeps an airborne moving target and its heading arrow at absolute altitude', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15.3694, lon: 44.191, alt: 2250 },
        targetView: {
          kind: 'moving',
          subKind: 'aircraft',
          lat_deg: 15.3964,
          lon_deg: 44.191,
          alt_m: 5000,
          heading_deg: 90,
          speed_mps: 250,
          variant: 'authored',
        },
        showTrajectory: false,
      },
    })
    await flushPromises()

    const added = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => entity as Record<string, any>,
    )
    const marker = added.find(
      (entity) => entity.name === 'Target (aircraft) (absolute MSL)',
    )
    expect(marker?.position.z).toBe(5000)
    expect(marker?.point.heightReference).toBe(
      cesiumHarness.Cesium.HeightReference.NONE,
    )
    expect(marker?.label.heightReference).toBe(
      cesiumHarness.Cesium.HeightReference.NONE,
    )
    const heading = added.find(
      (entity) =>
        entity.name === 'Target (aircraft) (absolute MSL) heading',
    )
    expect(heading?.polyline.clampToGround).toBe(false)

    wrapper.unmount()
  })

  it('places terrain-locked circle and polygon targets at authoritative HAE', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15.3694, lon: 44.191, alt: 2250 },
        targetView: {
          kind: 'area',
          subKind: 'circle',
          lat_deg: 15.3964,
          lon_deg: 44.191,
          alt_m: 0,
          worldAltitudeHaeM: -5.8,
          heightMode: 'ground',
          radius_m: 500,
          variant: 'authored',
        },
        showTrajectory: false,
      },
    })
    await flushPromises()

    const absoluteReference = cesiumHarness.Cesium.HeightReference.NONE
    const circle = cesiumHarness.viewer.entities.add.mock.calls
      .map(([entity]) => entity as Record<string, any>)
      .find((entity) => entity.name === 'Target (circle) (terrain-locked)')
    expect(circle?.ellipse).toMatchObject({
      height: -5.8,
      heightReference: absoluteReference,
    })
    expect(circle?.label.heightReference).toBe(absoluteReference)

    await wrapper.setProps({
      targetView: {
        kind: 'area',
        subKind: 'polygon',
        lat_deg: 15.39,
        lon_deg: 44.18,
        alt_m: 0,
        worldAltitudeHaeM: -4.2,
        heightMode: 'ground',
        polygon_deg: [
          15.39, 44.18,
          15.40, 44.18,
          15.40, 44.20,
        ],
        variant: 'authored',
      },
    })
    await flushPromises()

    const polygon = cesiumHarness.viewer.entities.add.mock.calls
      .map(([entity]) => entity as Record<string, any>)
      .filter(
        (entity) => entity.name === 'Target (polygon) (terrain-locked)',
      )
      .at(-1)
    expect(polygon?.polygon).toMatchObject({
      height: -4.2,
      heightReference: absoluteReference,
      perPositionHeight: true,
    })
    expect(polygon?.label.heightReference).toBe(absoluteReference)

    wrapper.unmount()
  })

  it('draws authored AGL wind samples, TOWARD arrows, and selects a picked layer', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15, lon: 44, alt: 1200, altHae: 1215 },
        atmosphericMode: true,
        selectedWindLayerIndex: 2,
        windLayers: [
          { altitude_m: 5000, speed_mps: 12, heading_deg: 270 },
          { altitude_m: 0, speed_mps: 3, heading_deg: 90 },
          { altitude_m: 5000, speed_mps: 18, heading_deg: 450 },
          { altitude_m: 12000, speed_mps: 40, heading_deg: 45 },
        ],
      },
    })
    await flushPromises()

    const added = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => entity as Record<string, any>,
    )
    const rings = added.filter((entity) => entity.ellipse)
    expect(rings).toHaveLength(4)
    const layerOneRing = rings.find((entity) => entity.name.startsWith('Wind sample 1'))!
    expect(layerOneRing.position.z).toBe(6215)
    expect(layerOneRing.ellipse.height).toBe(6215)

    const wrappedArrow = added.find((entity) =>
      entity.name?.includes('Wind 90° E FROM toward 270° W'),
    )
    expect(wrappedArrow).toBeTruthy()
    expect(wrappedArrow!.polyline.material).toBeInstanceOf(
      cesiumHarness.Cesium.PolylineArrowMaterialProperty,
    )
    const readout = wrapper.get('[data-testid="atmospheric-wind-readout"]').text()
    expect(readout).toContain('90° E')
    expect(readout).toContain('270° W')
    expect(cesiumHarness.flyToBoundingSphereFn).toHaveBeenCalledTimes(1)

    cesiumHarness.scenePickFn.mockReturnValue({ id: layerOneRing })
    inputActionFor(cesiumHarness.Cesium.ScreenSpaceEventType.LEFT_CLICK)({
      position: new cesiumHarness.Cesium.Cartesian2(5, 5),
    })
    expect(wrapper.emitted('select-wind-layer')).toEqual([[0]])

    cesiumHarness.viewer.entities.add.mockClear()
    await wrapper.setProps({
      selectedWindLayerIndex: 37,
      windLayers: Array.from({ length: 64 }, (_, index) => ({
        altitude_m: index * 900,
        speed_mps: index + 1,
        heading_deg: index * 10,
      })),
    })
    await flushPromises()
    const bounded = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => entity as Record<string, any>,
    )
    expect(bounded.filter((entity) => entity.ellipse)).toHaveLength(12)
    expect(
      bounded.some((entity) => entity.name?.startsWith('Wind sample 38')),
    ).toBe(true)

    const unrelatedEntity = cesiumHarness.viewer.entities.add({
      name: 'Unrelated launch/target entity',
    })
    cesiumHarness.viewer.entities.remove.mockClear()
    await wrapper.setProps({ atmosphericMode: false })
    expect(cesiumHarness.viewer.entities.remove).not.toHaveBeenCalledWith(
      unrelatedEntity,
    )
    wrapper.unmount()
  })

  it('suppresses target and coordinate-track labels in atmospheric mode', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15, lon: 44, alt: 1200 },
        targetView: {
          kind: 'stationary',
          lat_deg: 15.1,
          lon_deg: 44.1,
          alt_m: 0,
          variant: 'authored',
        },
        showTrajectory: true,
        atmosphericMode: true,
        windLayers: [{ altitude_m: 1000, speed_mps: 10, heading_deg: 270 }],
      },
    })
    await flushPromises()

    const names = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => String((entity as Record<string, unknown>).name ?? ''),
    )
    expect(names).toContain('Launch site')
    expect(names.some((name) => name.startsWith('Wind sample'))).toBe(true)
    expect(names.some((name) => name.startsWith('Target'))).toBe(false)
    expect(names.some((name) => name.startsWith('Trajectory'))).toBe(false)
    expect(names.some((name) => name.startsWith('Path coordinate P'))).toBe(
      false,
    )
    wrapper.unmount()
  })

  it('shows an honest waiting state instead of anchoring atmosphere at 0°,0°', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: null,
        atmosphericMode: true,
        windLayers: [{ altitude_m: 1000, speed_mps: 10, heading_deg: 0 }],
      },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="wind-column-waiting"]').exists()).toBe(true)
    const added = cesiumHarness.viewer.entities.add.mock.calls.map(([entity]) => entity)
    expect(added.some((entity: any) => entity.ellipse)).toBe(false)
    wrapper.unmount()
  })

  it('shows the explicit wind-off state without inventing sampling layers', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15, lon: 44, alt: 1200 },
        atmosphericMode: true,
        windLayers: [],
      },
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="wind-column-off"]').text()).toContain(
      'Wind profile is off',
    )
    const added = cesiumHarness.viewer.entities.add.mock.calls.map(([entity]) => entity)
    expect(added.some((entity: any) => entity.ellipse)).toBe(false)
    wrapper.unmount()
  })

  it('draws exact independently named stationary radius and CEP gate rings', async () => {
    const targetView = {
      kind: 'stationary' as const,
      lat_deg: 15.5,
      lon_deg: 44.3,
      alt_m: 0,
      heightMode: 'ground' as const,
      targetRadiusM: 37.5,
      cepM: 12.25,
      variant: 'authored' as const,
    }
    const wrapper = mount(MissionMap, {
      props: {
        targetView,
        targetAccuracyMode: true,
        showTrajectory: false,
        showFootprint: false,
      },
    })
    await flushPromises()

    const added = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => entity as Record<string, any>,
    )
    const radius = added.find((entity) => entity.name === 'Target radius')
    const cep = added.find((entity) => entity.name === 'Required accuracy / CEP gate')
    expect(radius).toBeTruthy()
    expect(cep).toBeTruthy()
    expect(radius!.properties).toMatchObject({
      radius_m: 37.5,
      semantics: 'physical-hit-extent',
    })
    expect(cep!.properties).toMatchObject({
      cep_m: 12.25,
      semantics: 'deterministic-success-radius-gate',
    })
    expect(radius!.polyline.material).toBeInstanceOf(cesiumHarness.Cesium.Color)
    expect(cep!.polyline.material).toBeInstanceOf(
      cesiumHarness.Cesium.PolylineDashMaterialProperty,
    )
    expect(radius!.polyline.clampToGround).toBe(true)
    expect(cep!.polyline.clampToGround).toBe(true)

    const positions = radius!.polyline.positions as number[]
    expect(positions).toHaveLength(194)
    expect(
      greatCircleRangeM(
        targetView.lat_deg * D2R,
        targetView.lon_deg * D2R,
        positions[1]! * D2R,
        positions[0]! * D2R,
      ),
    ).toBeCloseTo(37.5, 5)
    expect(wrapper.get('[data-testid="target-radius-value"]').text()).toBe(
      '37.5 m',
    )
    expect(wrapper.get('[data-testid="target-cep-value"]').text()).toBe(
      '12.25 m',
    )
    expect(wrapper.text()).toContain('not measured dispersion')
    wrapper.unmount()
  })

  it('keeps equal-valued rings independently identifiable and toggleable without mutation', async () => {
    const targetView = {
      kind: 'stationary' as const,
      lat_deg: 15.5,
      lon_deg: 44.3,
      alt_m: 0,
      targetRadiusM: 25,
      cepM: 25,
      variant: 'authored' as const,
    }
    const snapshot = deepClone(targetView)
    const wrapper = mount(MissionMap, {
      props: { targetView, targetAccuracyMode: true },
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="toggle-target-radius"]').attributes('aria-pressed')).toBe('true')
    expect(wrapper.get('[data-testid="toggle-target-cep"]').attributes('aria-pressed')).toBe('true')

    cesiumHarness.viewer.entities.add.mockClear()
    await wrapper.get('[data-testid="toggle-target-radius"]').trigger('click')
    await flushPromises()
    const names = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => String((entity as Record<string, unknown>).name),
    )
    expect(names).not.toContain('Target radius')
    expect(names).toContain('Required accuracy / CEP gate')
    expect(wrapper.get('[data-testid="toggle-target-radius"]').attributes('aria-pressed')).toBe('false')
    expect(targetView).toEqual(snapshot)
    expect(wrapper.emitted('update:targetView')).toBeUndefined()
    wrapper.unmount()
  })

  it('redraws live values without moving the camera automatically', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        targetAccuracyMode: true,
        targetView: {
          kind: 'stationary',
          lat_deg: 15.5,
          lon_deg: 44.3,
          alt_m: 0,
          targetRadiusM: 5,
          cepM: 7,
          variant: 'authored',
        },
      },
    })
    await flushPromises()
    cesiumHarness.viewer.entities.add.mockClear()
    await wrapper.setProps({
      targetView: {
        kind: 'stationary',
        lat_deg: 15.5,
        lon_deg: 44.3,
        alt_m: 0,
        targetRadiusM: 83,
        cepM: 19,
        variant: 'authored',
      },
    })
    await flushPromises()
    const radius = cesiumHarness.viewer.entities.add.mock.calls
      .map(([entity]) => entity as Record<string, any>)
      .find((entity) => entity.name === 'Target radius')
    expect(radius!.properties.radius_m).toBe(83)
    expect(wrapper.get('[data-testid="target-radius-value"]').text()).toBe('83 m')
    expect(cesiumHarness.flyToBoundingSphereFn).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it.each([
    ['context off', false, { kind: 'stationary', variant: 'authored', targetRadiusM: 5, cepM: 5 }],
    ['schematic', true, { kind: 'stationary', variant: 'schematic', targetRadiusM: 5, cepM: 5 }],
    ['moving', true, { kind: 'moving', variant: 'authored', targetRadiusM: 5, cepM: 5 }],
    ['area', true, { kind: 'area', variant: 'authored', targetRadiusM: 5, cepM: 5 }],
  ])('suppresses rings for %s', async (_label, targetAccuracyMode, partial) => {
    const wrapper = mount(MissionMap, {
      props: {
        targetAccuracyMode,
        targetView: {
          ...partial,
          lat_deg: 15.5,
          lon_deg: 44.3,
          alt_m: 0,
        } as any,
      },
    })
    await flushPromises()
    const names = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => String((entity as Record<string, unknown>).name),
    )
    expect(names).not.toContain('Target radius')
    expect(names).not.toContain('Required accuracy / CEP gate')
    expect(wrapper.find('[data-testid="target-rings-overlay"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows unavailable zero values and fits the largest visible ring on demand', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        targetAccuracyMode: true,
        targetView: {
          kind: 'stationary',
          lat_deg: 15.5,
          lon_deg: 44.3,
          alt_m: 0,
          targetRadiusM: undefined,
          cepM: 120,
          variant: 'authored',
        },
      },
    })
    await flushPromises()
    const overlay = wrapper.get('[data-testid="target-rings-overlay"]')
    expect(overlay.classes()).toContain('w-[calc(100%-1rem)]')
    expect(overlay.classes()).toContain('overflow-hidden')
    expect(wrapper.get('[data-testid="target-radius-value"]').text()).toBe('Unavailable')
    expect(wrapper.get('[data-testid="toggle-target-radius"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="fit-target-rings"]').trigger('click')
    expect(cesiumHarness.flyToBoundingSphereFn).toHaveBeenCalledTimes(1)
    const sphere = cesiumHarness.flyToBoundingSphereFn.mock.calls[0]![0]
    const options = cesiumHarness.flyToBoundingSphereFn.mock.calls[0]![1]
    expect(sphere.radius).toBe(120)
    expect(options.offset.range).toBe(750)
    wrapper.unmount()
  })

  it('creates, updates, clears, and unmounts Page 2.7 constraint entities without leaks', async () => {
    const wrapper = mount(MissionMap, {
      props: {
        launch: { lat: 15.3694, lon: 44.191, alt: 2255 },
        constraintOverlay: {
          maxRangeM: 45_000,
          maxAltitudeM: 25_000,
          lateralBoundM: 3_500,
          headingDeg: 30,
          corridorLengthM: 45_000,
          noFlyZonesEnabled: false,
        },
      },
    })
    await flushPromises()

    const initialNames = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => String((entity as Record<string, unknown>).name),
    )
    expect(initialNames).toContain('Configured geofence max range')
    expect(initialNames).toContain('Configured geofence lateral corridor')
    expect(wrapper.get('[data-testid="constraint-map-legend"]').text()).toContain(
      '45.0 km',
    )
    expect(cesiumHarness.flyToBoundingSphereFn).toHaveBeenCalledTimes(1)

    await wrapper.setProps({
      constraintOverlay: {
        maxRangeM: 50_000,
        maxAltitudeM: 25_000,
        lateralBoundM: 3_500,
        headingDeg: 30,
        corridorLengthM: 50_000,
        noFlyZonesEnabled: false,
      },
    })
    await flushPromises()
    // Live numeric redraws preserve the operator's camera.
    expect(cesiumHarness.flyToBoundingSphereFn).toHaveBeenCalledTimes(1)
    await wrapper.get('[data-testid="fit-constraint-geometry"]').trigger('click')
    expect(cesiumHarness.flyToBoundingSphereFn).toHaveBeenCalledTimes(2)

    cesiumHarness.viewer.entities.add.mockClear()
    cesiumHarness.viewer.entities.remove.mockClear()
    await wrapper.setProps({
      constraintOverlay: {
        maxRangeM: 0,
        maxAltitudeM: 0,
        lateralBoundM: 0,
        headingDeg: 30,
        corridorLengthM: 0,
        noFlyZonesEnabled: true,
      },
    })
    await flushPromises()
    const removalCalls = cesiumHarness.viewer.entities.remove.mock.calls as unknown as Array<
      [Record<string, unknown>]
    >
    const removedNames = removalCalls.map(([entity]) => String(entity.name))
    expect(removedNames).toContain('Configured geofence max range')
    expect(removedNames).toContain('Configured geofence lateral corridor')
    const updatedNames = cesiumHarness.viewer.entities.add.mock.calls.map(
      ([entity]) => String((entity as Record<string, unknown>).name),
    )
    expect(updatedNames).not.toContain('Configured geofence max range')
    expect(updatedNames).not.toContain('Configured geofence lateral corridor')
    expect(wrapper.get('[data-testid="constraint-map-legend"]').text()).toContain(
      'geometry unavailable',
    )

    await wrapper.setProps({ constraintOverlay: null })
    await flushPromises()
    expect(wrapper.find('[data-testid="constraint-map-legend"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
