// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Sanaa basemap contract — one coherent local imagery pyramid.

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const terrainHarness = vi.hoisted(() => {
  const settled = (options?: {
    online?: boolean
    preferLocal?: boolean
  }) =>
    options?.online === true && options.preferLocal === false
      ? {
          state: 'terrain3d' as const,
          source: 'online-world' as const,
          url: 'https://elevation3d.arcgis.com/online',
          failures: [],
        }
      : {
          state: 'terrain3d' as const,
          source: 'local-yemen' as const,
          url: '/tiles/terrain/yemen',
          failures: [],
        }
  let pendingGate: Promise<void> | null = null
  let releaseGate: (() => void) | null = null
  const ensureCesiumTerrainFn = vi.fn(
    async (
      _viewer: unknown,
      _Cesium: unknown,
      options?: {
        online?: boolean
        preferLocal?: boolean
        onStatus?: (status: unknown) => void
      },
    ) => {
      options?.onStatus?.({ state: 'loading', source: null })
      const gate = pendingGate
      if (gate) await gate
      const status = settled(options)
      options?.onStatus?.(status)
      return status
    },
  )
  const refreshCesiumTerrainFn = vi.fn(
    async (
      _viewer: unknown,
      _Cesium: unknown,
      options?: {
        online?: boolean
        preferLocal?: boolean
        onStatus?: (status: unknown) => void
      },
    ) => {
      options?.onStatus?.({ state: 'loading', source: null })
      const status = settled(options)
      options?.onStatus?.(status)
      return status
    },
  )
  const defer = () => {
    pendingGate = new Promise<void>((resolve) => {
      releaseGate = resolve
    })
  }
  const release = () => {
    releaseGate?.()
    releaseGate = null
    pendingGate = null
  }
  return {
    defer,
    ensureCesiumTerrainFn,
    refreshCesiumTerrainFn,
    release,
  }
})

const cesiumHarness = vi.hoisted(() => {
  const addedProviders: unknown[] = []
  const addImageryProviderFn = vi.fn((provider: unknown) => {
    addedProviders.push(provider)
    return provider
  })
  const containsImageryLayerFn = vi.fn((layer: unknown) =>
    addedProviders.includes(layer),
  )
  const removeImageryLayerFn = vi.fn((layer: unknown) => {
    const index = addedProviders.indexOf(layer)
    if (index >= 0) addedProviders.splice(index, 1)
    return index >= 0
  })
  const destroyFn = vi.fn()
  const flyToFn = vi.fn()
  const flyToBoundingSphereFn = vi.fn()
  let viewRectangle: {
    west: number
    south: number
    east: number
    north: number
  } | null = null
  const moveStartListeners = new Set<() => void>()
  const moveEndListeners = new Set<() => void>()
  const camera = {
    flyTo: flyToFn,
    flyToBoundingSphere: flyToBoundingSphereFn,
    positionCartographic: { height: 65_000 },
    computeViewRectangle: vi.fn(() => viewRectangle ?? undefined),
    moveStart: {
      addEventListener: vi.fn((listener: () => void) => {
        moveStartListeners.add(listener)
      }),
      removeEventListener: vi.fn((listener: () => void) => {
        moveStartListeners.delete(listener)
      }),
    },
    moveEnd: {
      addEventListener: vi.fn((listener: () => void) => {
        moveEndListeners.add(listener)
      }),
      removeEventListener: vi.fn((listener: () => void) => {
        moveEndListeners.delete(listener)
      }),
    },
  }
  const tmsCalls: Array<{ url: string; options: Record<string, unknown> }> = []
  const urlTemplateCalls: Array<Record<string, unknown>> = []
  const viewerOptions: Record<string, unknown>[] = []
  const viewers: Viewer[] = []

  class Credit {
    constructor(
      readonly text: string,
      readonly showOnScreen: boolean,
    ) {}
  }

  class UrlTemplateImageryProvider {
    readonly options: Record<string, unknown>
    readonly errorEvent = {
      addEventListener: vi.fn(),
    }

    constructor(options: Record<string, unknown>) {
      this.options = options
      urlTemplateCalls.push(options)
    }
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

  class Viewer {
    private destroyed = false
    readonly scene = {
      imageryLayers: {
        addImageryProvider: addImageryProviderFn,
        contains: containsImageryLayerFn,
        remove: removeImageryLayerFn,
      },
      globe: {
        maximumScreenSpaceError: 2,
        depthTestAgainstTerrain: false,
        ellipsoid: {},
      },
      canvas: { clientWidth: 1024 },
      requestRender: vi.fn(),
    }
    resolutionScale = 1
    readonly camera = camera
    readonly creditDisplay = { container: document.createElement('div') }
    readonly destroy = vi.fn(() => {
      this.destroyed = true
      destroyFn()
    })
    readonly isDestroyed = vi.fn(() => this.destroyed)

    constructor(
      readonly _container: HTMLElement,
      readonly options: Record<string, unknown>,
    ) {
      viewerOptions.push(options)
      viewers.push(this)
    }
  }

  const Cesium = {
    Viewer,
    Credit,
    UrlTemplateImageryProvider,
    BoundingSphere,
    HeadingPitchRange,
    TileMapServiceImageryProvider: {
      fromUrl: vi.fn(async (url: string, options: Record<string, unknown>) => {
        tmsCalls.push({ url, options })
        return { kind: 'natural-earth', url, options }
      }),
    },
    Ion: { defaultAccessToken: 'token-before-test' },
    buildModuleUrl: vi.fn((path: string) => `/cesium/${path}`),
    Cartesian3: {
      fromDegrees: vi.fn((lon: number, lat: number, alt: number) => ({
        lon,
        lat,
        alt,
      })),
    },
    Rectangle: {
      fromDegrees: vi.fn(
        (west: number, south: number, east: number, north: number) => ({
          west,
          south,
          east,
          north,
        }),
      ),
    },
    Math: {
      toRadians: (deg: number) => (deg * Math.PI) / 180,
      toDegrees: (rad: number) => (rad * 180) / Math.PI,
    },
  }

  return {
    addImageryProviderFn,
    addedProviders,
    containsImageryLayerFn,
    removeImageryLayerFn,
    destroyFn,
    flyToFn,
    flyToBoundingSphereFn,
    camera,
    setViewRectangle: (
      rectangle: {
        west: number
        south: number
        east: number
        north: number
      } | null,
    ) => {
      viewRectangle = rectangle
    },
    raiseMoveEnd: () => {
      for (const listener of moveEndListeners) listener()
    },
    raiseMoveStart: () => {
      for (const listener of moveStartListeners) listener()
    },
    tmsCalls,
    urlTemplateCalls,
    viewerOptions,
    viewers,
    Cesium,
  }
})

vi.mock('cesium', () => cesiumHarness.Cesium)
vi.mock('@/lib/cesium/systemTerrain', () => ({
  ensureCesiumTerrain: terrainHarness.ensureCesiumTerrainFn,
  refreshCesiumTerrain: terrainHarness.refreshCesiumTerrainFn,
  cesiumTerrainStatusLabel: (status: { state: string; source?: string }) =>
    status.state === 'terrain3d'
      ? status.source === 'online-world'
        ? 'Worldwide 3D terrain · ArcGIS World Elevation (online)'
        : '3D terrain · offline Yemen cache'
      : 'Loading terrain…',
}))

import CesiumViewer from '@/components/cesium/CesiumViewer.vue'
import { addLocalOfflineImagery } from '@/lib/cesium/localImagery'

function imageryProviderKey(provider: unknown): unknown {
  const value = provider as {
    kind?: unknown
    options?: { url?: unknown }
  }
  return value.kind ?? value.options?.url
}

beforeEach(() => {
  terrainHarness.release()
  cesiumHarness.setViewRectangle(null)
  vi.unstubAllEnvs()
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: true,
      json: async () => ({
        version: 2,
        complete: true,
        resolutionProfile: 'sanaa-single-source-z12',
        derivation: 'downsampled-single-source',
        sourceLevel: 12,
        sources: [
          {
            id: 'sanaa-uniform',
            label: 'Sanaa uniform offline imagery',
            url: '/tiles/sanaa-uniform/{z}/{x}/{y}.jpg',
            minimumLevel: 8,
            maximumLevel: 12,
            rectangle: {
              west: 43.59375,
              south: 13.923403897723347,
              east: 46.40625,
              north: 16.636191878397657,
            },
            tileCount: 1_364,
            complete: true,
            credit: 'Offline Sanaa imagery',
          },
        ],
      }),
    })),
  )
  vi.clearAllMocks()
  cesiumHarness.addedProviders.length = 0
  cesiumHarness.tmsCalls.length = 0
  cesiumHarness.urlTemplateCalls.length = 0
  cesiumHarness.viewerOptions.length = 0
  cesiumHarness.viewers.length = 0
  cesiumHarness.Cesium.Ion.defaultAccessToken = 'token-before-test'
  cesiumHarness.camera.positionCartographic.height = 65_000
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('CesiumViewer imagery stack', () => {
  it('does not create a viewer when immediately unmounted during the lazy import', async () => {
    const onReady = vi.fn()
    const onError = vi.fn()
    const wrapper = mount(CesiumViewer, {
      props: { onReady, onError },
    })

    wrapper.unmount()
    await flushPromises()

    expect(cesiumHarness.viewers).toHaveLength(0)
    expect(onReady).not.toHaveBeenCalled()
    expect(onError).not.toHaveBeenCalled()
  })

  it('destroys a pre-ready viewer once when late async setup resolves after unmount', async () => {
    terrainHarness.defer()
    const onReady = vi.fn()
    const onError = vi.fn()
    const onTerrainStatus = vi.fn()
    const wrapper = mount(CesiumViewer, {
      props: { onReady, onError, onTerrainStatus },
    })
    await flushPromises()

    expect(cesiumHarness.viewers).toHaveLength(1)
    const pendingViewer = cesiumHarness.viewers[0]
    expect(terrainHarness.ensureCesiumTerrainFn).toHaveBeenCalledTimes(1)
    expect(onTerrainStatus).toHaveBeenCalledTimes(1)
    expect(onTerrainStatus).toHaveBeenLastCalledWith({
      state: 'loading',
      source: null,
    })
    expect(onReady).not.toHaveBeenCalled()

    wrapper.unmount()
    expect(pendingViewer.destroy).toHaveBeenCalledTimes(1)

    terrainHarness.release()
    await flushPromises()

    expect(pendingViewer.destroy).toHaveBeenCalledTimes(1)
    expect(onTerrainStatus).toHaveBeenCalledTimes(1)
    expect(onReady).not.toHaveBeenCalled()
    expect(onError).not.toHaveBeenCalled()
  })

  it('installs the complete local imagery manifest at most once per viewer', async () => {
    const viewer = new cesiumHarness.Cesium.Viewer(
      document.createElement('div'),
      {},
    )
    const typedViewer = viewer as unknown as import('cesium').Viewer
    const typedCesium =
      cesiumHarness.Cesium as unknown as typeof import('cesium')

    const first = addLocalOfflineImagery(typedViewer, typedCesium)
    const second = addLocalOfflineImagery(typedViewer, typedCesium)

    expect(first).toBe(second)
    await first
    expect(cesiumHarness.addImageryProviderFn).toHaveBeenCalledTimes(1)
  })

  it('adds one coherent Sanaa source plus public imagery outside anchored coverage', async () => {
    const wrapper = mount(CesiumViewer)
    await flushPromises()

    expect(cesiumHarness.viewerOptions[0]).toMatchObject({
      baseLayer: false,
      geocoder: false,
      baseLayerPicker: false,
      requestRenderMode: true,
      maximumRenderTimeChange: Number.POSITIVE_INFINITY,
      scene3DOnly: false,
      orderIndependentTranslucency: true,
    })
    expect(cesiumHarness.Cesium.Ion.defaultAccessToken).toBe('')

    expect(cesiumHarness.tmsCalls).toHaveLength(1)
    expect(cesiumHarness.tmsCalls[0].url).toContain(
      'Assets/Textures/NaturalEarthII',
    )
    expect(cesiumHarness.tmsCalls[0].options.maximumLevel).toBe(2)

    const urls = cesiumHarness.urlTemplateCalls.map((c) => String(c.url))
    expect(urls).toEqual([
      '/tiles/sanaa-uniform/{z}/{x}/{y}.jpg',
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
    ])
    expect(cesiumHarness.addedProviders.map(imageryProviderKey)).toEqual([
      'natural-earth',
      '/tiles/sanaa-uniform/{z}/{x}/{y}.jpg',
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
    ])
    expect(cesiumHarness.addImageryProviderFn).toHaveBeenCalledTimes(4)
    expect(cesiumHarness.urlTemplateCalls[0].hasAlphaChannel).toBe(false)
    expect(cesiumHarness.urlTemplateCalls[1].hasAlphaChannel).toBe(false)
    expect(terrainHarness.ensureCesiumTerrainFn).toHaveBeenCalledTimes(1)

    wrapper.unmount()
  })

  it('allows a consuming surface to opt out of the idle render budget', async () => {
    const wrapper = mount(CesiumViewer, {
      props: { requestRenderMode: false },
    })
    await flushPromises()

    expect(cesiumHarness.viewerOptions[0]).toMatchObject({
      requestRenderMode: false,
      maximumRenderTimeChange: 0,
    })

    wrapper.unmount()
  })

  it('refines terrain after movement while keeping interaction lightweight', async () => {
    const wrapper = mount(CesiumViewer)
    await flushPromises()

    const globe = cesiumHarness.viewers[0].scene.globe
    expect(globe.maximumScreenSpaceError).toBe(0.75)

    cesiumHarness.raiseMoveStart()
    expect(globe.maximumScreenSpaceError).toBe(2)

    cesiumHarness.raiseMoveEnd()
    expect(globe.maximumScreenSpaceError).toBe(0.75)
    expect(cesiumHarness.viewers[0].scene.requestRender).toHaveBeenCalled()

    wrapper.unmount()
  })

  it('shows public imagery above complete local Sanaa coverage while connected', async () => {
    const wrapper = mount(CesiumViewer, {
      props: {
        anchor: { lat: 15.3694, lon: 44.191, alt: 2250 },
      },
    })
    await flushPromises()

    expect(cesiumHarness.urlTemplateCalls.map((c) => String(c.url))).toEqual([
      '/tiles/sanaa-uniform/{z}/{x}/{y}.jpg',
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
    ])
    expect(terrainHarness.ensureCesiumTerrainFn).toHaveBeenCalledWith(
      cesiumHarness.viewers[0],
      cesiumHarness.Cesium,
      expect.objectContaining({ online: true, preferLocal: false }),
    )

    wrapper.unmount()
  })

  it('uses the uniform Sanaa-scale range inside local coverage', async () => {
    const wrapper = mount(CesiumViewer, {
      props: {
        anchor: { lat: 15.3694, lon: 44.191, alt: 2250 },
      },
    })
    await flushPromises()

    const [, options] = cesiumHarness.flyToBoundingSphereFn.mock.calls[0] as [
      unknown,
      { offset: { range: number } },
    ]
    expect(options.offset.range).toBe(80_000)

    wrapper.unmount()
  })

  it('keeps the camera range across the Sanaa coverage', async () => {
    const wrapper = mount(CesiumViewer, {
      props: {
        anchor: { lat: 14, lon: 45, alt: 0 },
      },
    })
    await flushPromises()

    const [, options] = cesiumHarness.flyToBoundingSphereFn.mock.calls[0] as [
      unknown,
      { offset: { range: number } },
    ]
    expect(options.offset.range).toBe(80_000)

    wrapper.unmount()
  })

  it('keeps an explicit initial distance authoritative over local detail', async () => {
    const wrapper = mount(CesiumViewer, {
      props: {
        anchor: { lat: 15.3694, lon: 44.191, alt: 2250 },
        cameraDistance: 27_500,
      },
    })
    await flushPromises()

    const [, options] = cesiumHarness.flyToBoundingSphereFn.mock.calls[0] as [
      unknown,
      { offset: { range: number } },
    ]
    expect(options.offset.range).toBe(27_500)

    wrapper.unmount()
  })

  it('settles terrain before ready and exposes its provenance', async () => {
    const order: string[] = []
    const wrapper = mount(CesiumViewer, {
      props: {
        depthTestAgainstTerrain: true,
        onTerrainStatus: (status: { state: string }) =>
          order.push(status.state),
        onReady: () => order.push('ready'),
      },
    })
    await flushPromises()

    expect(order).toEqual(['loading', 'terrain3d', 'ready'])
    expect(cesiumHarness.viewers[0].scene.globe.depthTestAgainstTerrain).toBe(
      true,
    )
    await wrapper.setProps({ depthTestAgainstTerrain: false })
    expect(cesiumHarness.viewers[0].scene.globe.depthTestAgainstTerrain).toBe(
      false,
    )
    expect(
      wrapper.get('[data-testid="cesium-terrain-status"]').text(),
    ).toContain('ArcGIS World Elevation')

    wrapper.unmount()
  })

  it('keeps coherent Sanaa imagery above Natural Earth without public requests offline', async () => {
    vi.stubEnv('VITE_JIHAD_CESIUM_OFFLINE', 'true')
    const wrapper = mount(CesiumViewer)
    await flushPromises()

    expect(cesiumHarness.urlTemplateCalls.map((c) => String(c.url))).toEqual([
      '/tiles/sanaa-uniform/{z}/{x}/{y}.jpg',
    ])
    expect(cesiumHarness.addedProviders.map(imageryProviderKey)).toEqual([
      'natural-earth',
      '/tiles/sanaa-uniform/{z}/{x}/{y}.jpg',
    ])

    wrapper.unmount()
  })

  it('removes public imagery and refreshes terrain when connectivity drops', async () => {
    let online = true
    vi.spyOn(window.navigator, 'onLine', 'get').mockImplementation(
      () => online,
    )
    const wrapper = mount(CesiumViewer)
    await flushPromises()

    online = false
    window.dispatchEvent(new Event('offline'))
    await flushPromises()

    // Public layers are removed; local layers may also be refreshed by the
    // manifest-backed cache installer, so assert identity rather than count.
    expect(cesiumHarness.removeImageryLayerFn).toHaveBeenCalled()
    expect(terrainHarness.refreshCesiumTerrainFn).toHaveBeenCalledWith(
      cesiumHarness.viewers[0],
      cesiumHarness.Cesium,
      expect.objectContaining({ online: false, preferLocal: true }),
    )

    wrapper.unmount()
  })

  it('restores public imagery after reconnecting inside local Sanaa coverage', async () => {
    let online = false
    vi.spyOn(window.navigator, 'onLine', 'get').mockImplementation(
      () => online,
    )
    const wrapper = mount(CesiumViewer, {
      props: {
        anchor: { lat: 15.3694, lon: 44.191, alt: 2250 },
      },
    })
    await flushPromises()

    expect(cesiumHarness.urlTemplateCalls.map((c) => String(c.url))).toEqual([
      '/tiles/sanaa-uniform/{z}/{x}/{y}.jpg',
    ])

    online = true
    window.dispatchEvent(new Event('online'))
    await flushPromises()

    expect(cesiumHarness.urlTemplateCalls.map((c) => String(c.url))).toEqual([
      '/tiles/sanaa-uniform/{z}/{x}/{y}.jpg',
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
    ])
    expect(terrainHarness.refreshCesiumTerrainFn).toHaveBeenCalledWith(
      cesiumHarness.viewers[0],
      cesiumHarness.Cesium,
      expect.objectContaining({ online: true, preferLocal: false }),
    )

    wrapper.unmount()
  })

  it('centers anchor flights exactly and preserves the current zoom on updates', async () => {
    const wrapper = mount(CesiumViewer, {
      props: {
        anchor: { lat: 15.3694, lon: 44.191, alt: 2250 },
        cameraDistance: 80_000,
      },
    })
    await flushPromises()

    cesiumHarness.camera.positionCartographic.height = 20
    await wrapper.setProps({
      anchor: { lat: 16.625710859, lon: 43.47484826698, alt: 0 },
      cameraDistance: 40_000,
    })
    await flushPromises()

    expect(cesiumHarness.flyToBoundingSphereFn).toHaveBeenCalledTimes(2)
    const [sphere, options] = cesiumHarness.flyToBoundingSphereFn.mock
      .calls[1] as [
      { center: { lon: number; lat: number; alt: number }; radius: number },
      {
        offset: { heading: number; pitch: number; range: number }
        duration: number
      },
    ]

    expect(sphere.center).toEqual({
      lon: 43.47484826698,
      lat: 16.625710859,
      alt: 0,
    })
    expect(sphere.radius).toBe(1)
    expect(options.offset).toMatchObject({
      heading: 0,
      pitch: -((55 * Math.PI) / 180),
    })
    expect(options.offset.range).toBe(50)
    expect(options.offset.range).not.toBe(40_000)
    expect(options.duration).toBe(1.2)

    wrapper.unmount()
  })
})
