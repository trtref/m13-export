import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ESRI_WORLD_IMAGERY_MAXIMUM_LEVEL,
  ESRI_WORLD_IMAGERY_URL,
  ESRI_WORLD_LABELS_URL,
  installOnlineImagery,
  removeOnlineImagery,
} from '../onlineImagery'

const added: unknown[] = []
const removed: unknown[] = []

class Provider {
  readonly errorEvent = { addEventListener: vi.fn() }

  constructor(readonly options: Record<string, unknown>) {}
}

class Credit {
  constructor(
    readonly text: string,
    readonly showOnScreen: boolean,
  ) {}
}

function makeViewer() {
  return {
    scene: {
      imageryLayers: {
        addImageryProvider: vi.fn((provider: unknown) => {
          const layer = { provider }
          added.push(layer)
          return layer
        }),
        contains: vi.fn((layer: unknown) => added.includes(layer)),
        remove: vi.fn((layer: unknown) => {
          removed.push(layer)
          const index = added.indexOf(layer)
          if (index >= 0) added.splice(index, 1)
          return true
        }),
      },
    },
  } as unknown as import('cesium').Viewer
}

const Cesium = {
  UrlTemplateImageryProvider: Provider,
  Credit,
} as unknown as typeof import('cesium')

beforeEach(() => {
  added.length = 0
  removed.length = 0
  vi.clearAllMocks()
})

describe('online imagery lifecycle', () => {
  it('installs world imagery and labels exactly once', () => {
    const viewer = makeViewer()

    const first = installOnlineImagery(viewer, Cesium)
    const second = installOnlineImagery(viewer, Cesium)

    expect(second).toBe(first)
    expect(first).toHaveLength(2)
    expect(
      first.map(
        (layer) =>
          ((layer as unknown as { provider: Provider }).provider.options
            .url as string),
      ),
    ).toEqual([ESRI_WORLD_IMAGERY_URL, ESRI_WORLD_LABELS_URL])
    expect(
      ((first[0] as unknown as { provider: Provider }).provider.options
        .maximumLevel as number),
    ).toBe(ESRI_WORLD_IMAGERY_MAXIMUM_LEVEL)
    expect(ESRI_WORLD_IMAGERY_MAXIMUM_LEVEL).toBe(19)
    expect(
      ((first[0] as unknown as { provider: Provider }).provider.options
        .hasAlphaChannel as boolean),
    ).toBe(false)
  })

  it('removes both public layers for offline operation and reinstalls later', () => {
    const viewer = makeViewer()
    const first = installOnlineImagery(viewer, Cesium)

    removeOnlineImagery(viewer)

    expect(removed).toEqual(first)
    expect(installOnlineImagery(viewer, Cesium)).toHaveLength(2)
    expect(added).toHaveLength(2)
  })
})
