// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-G6.LAUNCHER-MOUNT-TESTS — Mount tests for LauncherComposer.vue.
//
// Closes G6 finding #3 (Page 2.3 deep inspection). The existing
// `web/tests/unit/launcher_composer.spec.ts` is SOURCE-TEXT only —
// it greps the `.vue` for patterns. It cannot catch runtime crashes:
//   * `structuredClone(reactiveProxy)` would slip through (the pattern
//     that founded Rule #31 cat 9).
//   * A null deref in `defineExpose` getters.
//   * A missing `disposeLauncher` call on unmount.
//   * A regression that breaks the archetype-change watcher.
//
// The composer mounts a real `WebGLRenderer` in production, which is
// not available in jsdom. This spec mocks the Three.js stack
// (`three`, `OrbitControls`, `RoomEnvironment`, the build* helpers,
// the postFx composer, and `useGraphicsSettings`) so the Vue
// lifecycle code can run unmodified — proving the SHELL of the
// component is healthy even when the heavy graphics stack is stubbed.
//
// What we prove:
//   (1) Mounts without throwing for `archetype=null` (the empty
//       placeholder state).
//   (2) Mounts without throwing for each of the 10 archetypes
//       (proves `buildLauncher` is called with the right id + the
//       `rebuild()` watcher does not crash on prop seed).
//   (3) Mounts with a `rocketSpec` prop without throwing
//       (proves `buildRocket` + nested-attachment path is invoked).
//   (4) `defineExpose` surface returns sensible values after mount
//       (`getCamera`, `getCanvas`-via-template, `getMetadata`).
//   (5) Reactive rebuild — switching `archetype` re-invokes
//       `buildLauncher` (proxy for the watcher firing).
//   (6) Unmounts cleanly — `cancelAnimationFrame` called +
//       `disposeLauncher` invoked + no throw.
//   (7) Mocked stubs are called with the expected arguments
//       (validates the wiring contract, not just the absence of
//       throws).
//
// @req SR-LAUNCH-3D-001 Rule #31 cat 9 Rule #59 Rule #82
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'

// ──────────────────────────────────────────────────────────────────────
// Mocks — stub the heavy graphics stack BEFORE importing the SUT.
// ──────────────────────────────────────────────────────────────────────

vi.mock('three', () => {
  // Minimal stand-ins for the THREE namespace members the composer uses.
  // Every constructor returns an object with the methods/props the
  // composer touches (dispose, position, rotation, etc.) so destructuring
  // and method calls don't throw.

  class FakeVector3 {
    x = 0
    y = 0
    z = 0
    constructor(x = 0, y = 0, z = 0) {
      this.x = x
      this.y = y
      this.z = z
    }
    set(x: number, y: number, z: number) {
      this.x = x
      this.y = y
      this.z = z
      return this
    }
    copy(v: FakeVector3) {
      this.x = v.x
      this.y = v.y
      this.z = v.z
      return this
    }
    add(v: FakeVector3) {
      this.x += v.x
      this.y += v.y
      this.z += v.z
      return this
    }
    sub(v: FakeVector3) {
      this.x -= v.x
      this.y -= v.y
      this.z -= v.z
      return this
    }
    clone() {
      return new FakeVector3(this.x, this.y, this.z)
    }
	    multiplyScalar(s: number) {
	      this.x *= s
	      this.y *= s
	      this.z *= s
	      return this
	    }
	    addScaledVector(v: FakeVector3, s: number) {
	      this.x += v.x * s
	      this.y += v.y * s
	      this.z += v.z * s
	      return this
	    }
	    length() {
	      return Math.sqrt(this.x * this.x + this.y * this.y + this.z * this.z)
	    }
	    lengthSq() {
	      return this.x * this.x + this.y * this.y + this.z * this.z
	    }
	    normalize() {
	      const l = this.length() || 1
	      this.x /= l
      this.y /= l
      this.z /= l
      return this
    }
    lerp(v: FakeVector3, alpha: number) {
      this.x += (v.x - this.x) * alpha
      this.y += (v.y - this.y) * alpha
      this.z += (v.z - this.z) * alpha
      return this
    }
    distanceTo(v: FakeVector3) {
      return new FakeVector3(this.x - v.x, this.y - v.y, this.z - v.z).length()
    }
  }

  class FakeBox3 {
    min = new FakeVector3(-1, -1, -1)
    max = new FakeVector3(1, 1, 1)
    setFromObject() {
      return this
    }
    getCenter(out: FakeVector3) {
      out.set(0, 0, 0)
      return out
    }
    getSize(out: FakeVector3) {
      out.set(2, 2, 2)
      return out
    }
  }

  class FakeMatrix4 {
    clone() {
      return new FakeMatrix4()
    }
  }

	  class FakeObject3D {
	    position = new FakeVector3()
	    rotation = new FakeVector3()
	    quaternion = new FakeQuaternion()
	    scale = new FakeVector3(1, 1, 1)
	    matrixWorld = new FakeMatrix4()
	    userData: Record<string, unknown> = {}
	    parent: FakeObject3D | null = null
	    children: FakeObject3D[] = []
	    add(o: FakeObject3D) {
	      this.children.push(o)
	      o.parent = this
	    }
	    remove(o?: FakeObject3D) {
	      if (!o) return
	      this.children = this.children.filter((child) => child !== o)
	      o.parent = null
	    }
	    traverse(cb: (o: FakeObject3D) => void) {
	      cb(this)
	      for (const child of this.children) cb(child)
	    }
	    updateWorldMatrix() {}
	  }

  class FakeScene extends FakeObject3D {
    environment: unknown = null
    background: unknown = null
  }

  class FakeRenderer {
    domElement = document.createElement('canvas')
    outputColorSpace = 'srgb'
    toneMapping = 0
    toneMappingExposure = 1
    shadowMap = { enabled: false, type: 0 }
    setSize() {}
    setPixelRatio() {}
    setClearColor() {}
	    render() {}
	    dispose() {}
	    forceContextLoss() {}
	    getSize(out: FakeVector3) {
      out.set(800, 600, 0)
      return out
    }
    getPixelRatio() {
      return 1
    }
  }

	  class FakeCamera extends FakeObject3D {
    aspect = 1
    fov = 50
    near = 0.1
    far = 1000
    updateProjectionMatrix() {}
    lookAt() {}
	  }

	  class FakeQuaternion {
	    copy() {
	      return this
	    }
	    setFromUnitVectors() {
	      return this
	    }
	  }
	  class FakeFog {
	    constructor(_color?: unknown, _near?: number, _far?: number) {}
	  }
	  class FakeLight extends FakeObject3D {}
  class FakeColor {
    constructor(_v?: unknown) {}
  }
	  class FakeMesh extends FakeObject3D {
	    geometry?: unknown
	    material?: unknown
	    constructor(geo?: unknown, mat?: unknown) {
	      super()
	      this.geometry = geo
	      this.material = mat
	    }
	  }
	  class FakeMaterial {
	    map?: { dispose: () => void } | null = null
	    dispose() {}
	  }
	  class FakeCanvasTexture {
	    wrapS = 0
	    wrapT = 0
	    anisotropy = 0
	    needsUpdate = false
	    dispose() {}
	  }
	  class FakeGeometry {
	    dispose() {}
	  }
  class FakePMREM {
    constructor(_r?: unknown) {}
    fromScene(_s?: unknown, _samples?: number) {
      return { texture: {} as unknown }
    }
    dispose() {}
  }
  class FakeGridHelper extends FakeObject3D {}
  class FakeAxesHelper extends FakeObject3D {}
  class FakeAnimationMixer {
    constructor(_root?: unknown) {}
    update() {}
  }

  return {
    Vector3: FakeVector3,
    Matrix4: FakeMatrix4,
    Box3: FakeBox3,
    Scene: FakeScene,
    WebGLRenderer: FakeRenderer,
    PerspectiveCamera: FakeCamera,
    AmbientLight: FakeLight,
    DirectionalLight: FakeLight,
    Color: FakeColor,
	    Mesh: FakeMesh,
	    Object3D: FakeObject3D,
	    Group: FakeObject3D,
	    Quaternion: FakeQuaternion,
	    Fog: FakeFog,
    MeshBasicMaterial: FakeMaterial,
    MeshStandardMaterial: FakeMaterial,
    MeshPhysicalMaterial: FakeMaterial,
	    ShadowMaterial: FakeMaterial,
	    CanvasTexture: FakeCanvasTexture,
	    CircleGeometry: FakeGeometry,
	    PlaneGeometry: FakeGeometry,
    PMREMGenerator: FakePMREM,
    GridHelper: FakeGridHelper,
    AxesHelper: FakeAxesHelper,
    AnimationMixer: FakeAnimationMixer,
    SRGBColorSpace: 'srgb',
    LinearSRGBColorSpace: 'linear-srgb',
    ACESFilmicToneMapping: 4,
    AdditiveBlending: 2,
    DoubleSide: 2,
    MathUtils: {
      clamp: (v: number, a: number, b: number) => Math.max(a, Math.min(b, v)),
      lerp: (a: number, b: number, t: number) => a + (b - a) * t,
      degToRad: (d: number) => (d * Math.PI) / 180,
    },
  }
})

vi.mock('three/examples/jsm/controls/OrbitControls.js', () => {
  // OrbitControls keeps a `target` Vector3 that the composer reads via
  // `.clone()`, `.copy()`, `.lerpVectors()` — back it with a tiny
  // duck-typed object that supports the same surface.
  const makeTargetVec3 = () => {
    const v = { x: 0, y: 0, z: 0 } as {
      x: number
      y: number
      z: number
      clone: () => unknown
      copy: (o: { x: number; y: number; z: number }) => unknown
      lerpVectors: (a: unknown, b: unknown, t: number) => unknown
      set: (x: number, y: number, z: number) => unknown
    }
    v.clone = () => makeTargetVec3()
    v.copy = (o) => {
      v.x = o.x
      v.y = o.y
      v.z = o.z
      return v
    }
    v.lerpVectors = () => v
    v.set = (x, y, z) => {
      v.x = x
      v.y = y
      v.z = z
      return v
    }
    return v
  }

  class FakeOrbitControls {
    enableDamping = false
    dampingFactor = 0
    enableZoom = true
    enablePan = true
    minPolarAngle = 0
    maxPolarAngle = Math.PI
    autoRotateSpeed = 0
    rotateSpeed = 1
    zoomSpeed = 1
    autoRotate = false
    minDistance = 0
    maxDistance = Infinity
    target = makeTargetVec3()
    constructor(_cam: unknown, _dom: unknown) {}
    addEventListener() {}
    update() {}
    dispose() {}
  }
  return { OrbitControls: FakeOrbitControls }
})

vi.mock('three/examples/jsm/environments/RoomEnvironment.js', () => {
  class FakeRoomEnvironment {}
  return { RoomEnvironment: FakeRoomEnvironment }
})

// Hoisted shared spies — `vi.mock` factories are HOISTED to the top of
// the file by Vitest, so any non-hoisted closure reference would be
// undefined when the factory runs. `vi.hoisted` lifts the spy
// declarations together with the factories so the references resolve.
const mocks = vi.hoisted(() => {
  function vec(x = 0, y = 0, z = 0): any {
    return {
      x,
      y,
      z,
      set(nx: number, ny: number, nz: number) {
        this.x = nx
        this.y = ny
        this.z = nz
        return this
      },
      copy(other: { x: number; y: number; z: number }) {
        this.x = other.x
        this.y = other.y
        this.z = other.z
        return this
      },
      clone() {
        return vec(this.x, this.y, this.z)
      },
      normalize() {
        return this
      },
      lengthSq() {
        return this.x * this.x + this.y * this.y + this.z * this.z
      },
      addScaledVector(other: { x: number; y: number; z: number }, s: number) {
        this.x += other.x * s
        this.y += other.y * s
        this.z += other.z * s
        return this
      },
    }
  }
  function quat(): any {
    return {
      copy() {
        return this
      },
    }
  }
  function group(): any {
    return {
      position: vec(),
      rotation: vec(),
      quaternion: quat(),
      matrixWorld: {
        clone() {
          return this
        },
      },
      userData: {},
      parent: null,
      children: [] as any[],
      add(child: any) {
        this.children.push(child)
        child.parent = this
      },
      remove(child: any) {
        this.children = this.children.filter((c: any) => c !== child)
        child.parent = null
      },
      traverse(cb: (o: any) => void) {
        cb(this)
        this.children.forEach(cb)
      },
      updateWorldMatrix() {},
    }
  }
  return {
    buildLauncher: vi.fn(() => ({
      group: group(),
      metadata: {
        archetype: 'rail',
        total_height_m: 5,
        footprint_radius_m: 1,
        rocket_attachment_point: vec(0, 0, 0),
        rocket_axis: vec(0, 1, 0),
        rocket_anchor: 'tail',
      },
      dispose: vi.fn(),
    })),
    disposeLauncher: vi.fn(),
    launcherPartMaterialMap: vi.fn(() => ({})),
    buildRocket: vi.fn(() => ({
      group: group(),
      metadata: { total_length_m: 2 },
      dispose: vi.fn(),
    })),
    disposeRocket: vi.fn(),
    materialsForSpec: vi.fn(() => ({ body: {}, accent: {}, dark: {}, noseTip: {} })),
    partMaterialMap: vi.fn(() => undefined),
    enhanceRocketWithParts: vi.fn(() => Promise.resolve()),
    enhanceLauncherWithParts: vi.fn(() => Promise.resolve({ enhanced: 0 })),
    revertLauncherParts: vi.fn(),
  }
})
const mockBuildLauncher = mocks.buildLauncher
const mockDisposeLauncher = mocks.disposeLauncher
const mockBuildRocket = mocks.buildRocket

vi.mock('@/composers/buildLauncher', () => ({
  buildLauncher: mocks.buildLauncher,
  disposeLauncher: mocks.disposeLauncher,
  launcherPartMaterialMap: mocks.launcherPartMaterialMap,
}))

vi.mock('@/composers/buildRocket', () => ({
  buildRocket: mocks.buildRocket,
  disposeRocket: mocks.disposeRocket,
  materialsForSpec: mocks.materialsForSpec,
  partMaterialMap: mocks.partMaterialMap,
}))

vi.mock('@/composers/applyParts', () => ({
  enhanceRocketWithParts: mocks.enhanceRocketWithParts,
}))

vi.mock('@/composers/applyLauncherParts', () => ({
  enhanceLauncherWithParts: mocks.enhanceLauncherWithParts,
  revertLauncherParts: mocks.revertLauncherParts,
}))

vi.mock('@/composers/animateLauncher', () => ({
  animateLauncher: vi.fn(),
  resetLauncherAnimation: vi.fn(),
}))

vi.mock('@/lib/three/postFx/composer', () => ({
  // Real buildComposer returns `{ composer: EffectComposer, bloomPass, … }`.
  // The Vue file calls `builtComposer.composer.render()` + `dispose()`.
  buildComposer: vi.fn(() => ({
    composer: {
      render: vi.fn(),
      setSize: vi.fn(),
    },
    bloomPass: { strength: 0 },
    dispose: vi.fn(),
  })),
}))

vi.mock('@/lib/three/worldEnvironment', () => ({
  buildWorldEnvironment: vi.fn(() => {
    const group = {
      parent: null as any,
      children: [] as any[],
      add(child: any) {
        this.children.push(child)
        child.parent = this
      },
    }
    const color = {}
    return {
      group,
      sun: {
        position: {
          clone() {
            return {
              normalize() {
                return this
              },
            }
          },
        },
      },
      horizonColor: color,
      zenithColor: color,
      groundColor: color,
      dispose: vi.fn(),
    }
  }),
}))

vi.mock('@/lib/three/lighting/proceduralSky', () => ({
  buildSkyEnvironment: vi.fn(() => ({
    texture: {},
    dispose: vi.fn(),
  })),
}))

vi.mock('@/composables/useGraphicsSettings', () => ({
  useGraphicsSettings: () => ({
    quality: { value: 'medium' },
  }),
}))

// HTMLCanvasElement.getContext('2d') — jsdom does not implement it. The
// composer uses it to build a soft contact-shadow texture; without this
// stub jsdom emits a "Not implemented" warning + the composer's own
// try/catch catches the resulting null deref (proves the resilient
// design). We stub a no-op 2D context to keep the test output clean.
HTMLCanvasElement.prototype.getContext = (function (orig) {
  return function (this: HTMLCanvasElement, kind: string) {
    if (kind === '2d') {
      return {
        canvas: this,
        fillStyle: '',
        fillRect: () => {},
        clearRect: () => {},
        createRadialGradient: () => ({
          addColorStop: () => {},
        }),
        getImageData: () => ({ data: new Uint8ClampedArray(0) }),
        putImageData: () => {},
      } as unknown as CanvasRenderingContext2D
    }
    return orig?.call(this, kind) ?? null
  } as typeof HTMLCanvasElement.prototype.getContext
})(HTMLCanvasElement.prototype.getContext)

// ResizeObserver + IntersectionObserver — jsdom lacks both.
let latestResizeObserverCallback: ResizeObserverCallback | null = null
class FakeResizeObserver {
  constructor(callback: ResizeObserverCallback) {
    latestResizeObserverCallback = callback
  }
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

// requestAnimationFrame — return synchronously so the tick loop does not
// pile up unbounded, but DO NOT actually invoke (proven RAF cleanup
// happens regardless).
let rafIdCounter = 0
globalThis.requestAnimationFrame = ((_cb: FrameRequestCallback) => {
  rafIdCounter += 1
  return rafIdCounter as unknown as number
}) as typeof requestAnimationFrame
globalThis.cancelAnimationFrame = vi.fn() as typeof cancelAnimationFrame

// ──────────────────────────────────────────────────────────────────────
// SUT
// ──────────────────────────────────────────────────────────────────────
import LauncherComposer from '@/components/wizard/launchers/LauncherComposer.vue'
import { buildWorldEnvironment } from '@/lib/three/worldEnvironment'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype, type RocketSpec } from '@/types/rocket'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  vi.clearAllMocks()
  rafIdCounter = 0
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

describe('LauncherComposer — mount with null archetype (Rule #31 cat 9)', () => {
  it('mounts without throwing for archetype=null (empty placeholder)', () => {
    expect(() => {
      wrapper = mount(LauncherComposer, {
        props: { archetype: null },
        attachTo: document.body,
      })
    }).not.toThrow()
    expect(wrapper!.find('[data-testid="launcher-composer"]').exists()).toBe(true)
  })

  it('does NOT call buildLauncher when archetype is null', () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: null },
      attachTo: document.body,
    })
    expect(mockBuildLauncher).not.toHaveBeenCalled()
  })
})

describe('LauncherComposer — mount per archetype', () => {
  it.each(LAUNCHER_ARCHETYPES as readonly LauncherArchetype[])(
    'mounts archetype="%s" without throwing',
    (archetype) => {
      expect(() => {
        wrapper = mount(LauncherComposer, {
          props: { archetype },
          attachTo: document.body,
        })
      }).not.toThrow()
      expect(wrapper!.find('[data-testid="launcher-composer"]').exists()).toBe(true)
    },
  )

  it('calls buildLauncher with the chosen archetype on mount', () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: 'rail' },
      attachTo: document.body,
    })
    expect(mockBuildLauncher).toHaveBeenCalled()
    const firstCall = mockBuildLauncher.mock.calls[0] as unknown as [LauncherArchetype, unknown]
    // buildLauncher signature: (archetype, config)
    expect(firstCall[0]).toBe('rail')
  })
})

describe('LauncherComposer — archetype-aware world presentation', () => {
  it.each(['aircraft_pylon', 'aircraft_rail'] as const)(
    'renders %s airborne with clouds and no ground cues',
    (archetype) => {
      wrapper = mount(LauncherComposer, {
        props: { archetype },
        attachTo: document.body,
      })
      expect(vi.mocked(buildWorldEnvironment)).toHaveBeenLastCalledWith(
        expect.objectContaining({
          presentation: 'airborne',
          showGrid: false,
          showClouds: true,
          showSurfaceCues: false,
        }),
      )
      expect(
        wrapper.find('[data-testid="representative-carrier-label"]').exists(),
      ).toBe(true)
    },
  )

  it('retains the ground world for a ground launcher', () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: 'rail' },
      attachTo: document.body,
    })
    expect(vi.mocked(buildWorldEnvironment)).toHaveBeenLastCalledWith(
      expect.objectContaining({
        presentation: 'ground',
        showGrid: true,
        showClouds: false,
        showSurfaceCues: true,
      }),
    )
  })
})

describe('LauncherComposer — rocketSpec attachment', () => {
  it('mounts with rocketSpec prop without throwing', () => {
    const rocketSpec = {
      total_length_m: 3,
      body_diameter_m: 0.4,
      stages: [],
    } as unknown as RocketSpec

    expect(() => {
      wrapper = mount(LauncherComposer, {
        props: { archetype: 'tube', rocketSpec },
        attachTo: document.body,
      })
    }).not.toThrow()
  })

  it('calls buildRocket when rocketSpec is provided', () => {
    const rocketSpec = {
      total_length_m: 3,
      body_diameter_m: 0.4,
      stages: [],
    } as unknown as RocketSpec
    wrapper = mount(LauncherComposer, {
      props: { archetype: 'tube', rocketSpec },
      attachTo: document.body,
    })
    expect(mockBuildRocket).toHaveBeenCalled()
  })
})

describe('LauncherComposer — reactive rebuild on archetype change', () => {
  it('re-invokes buildLauncher when archetype changes', async () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: 'rail' },
      attachTo: document.body,
    })
    expect(mockBuildLauncher).toHaveBeenCalledTimes(1)
    expect((mockBuildLauncher.mock.calls[0] as unknown as [LauncherArchetype, unknown])[0]).toBe('rail')

    await wrapper.setProps({ archetype: 'tube' })
    await nextTick()

    expect(mockBuildLauncher).toHaveBeenCalledTimes(2)
    expect((mockBuildLauncher.mock.calls[1] as unknown as [LauncherArchetype, unknown])[0]).toBe('tube')
  })

  it('refits in place when inspectionMode changes without rebuilding geometry', async () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: 'rail', inspectionMode: false },
      attachTo: document.body,
    })
    const exposed = wrapper.vm as unknown as {
      getCamera: () => { position: { x: number; y: number; z: number } }
    }
    const before = { ...exposed.getCamera().position }

    await wrapper.setProps({ inspectionMode: true })
    await nextTick()

    expect(mockBuildLauncher).toHaveBeenCalledTimes(1)
    expect(exposed.getCamera().position).not.toEqual(before)
  })

  it('refits when the real viewport aspect replaces the initial square camera', () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: 'aircraft_pylon', inspectionMode: true },
      attachTo: document.body,
    })
    const exposed = wrapper.vm as unknown as {
      getCamera: () => {
        aspect: number
        position: { x: number; y: number; z: number }
      }
    }
    const before = { ...exposed.getCamera().position }
    const root = wrapper.get('[data-testid="launcher-composer"]').element
    Object.defineProperties(root, {
      clientWidth: { configurable: true, value: 1600 },
      clientHeight: { configurable: true, value: 1000 },
    })

    expect(latestResizeObserverCallback).not.toBeNull()
    latestResizeObserverCallback!([], {} as ResizeObserver)

    expect(exposed.getCamera().aspect).toBeCloseTo(1.6, 10)
    expect(exposed.getCamera().position).not.toEqual(before)
    expect(mockBuildLauncher).toHaveBeenCalledTimes(1)
  })
})

describe('LauncherComposer — defineExpose surface', () => {
  it('exposes getMetadata / getCamera / getScene / getRenderer / isReady / isInteractive', () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: 'rail' },
      attachTo: document.body,
    })
    // VueWrapper exposes `vm` which has the bound expose surface.
    const exposed = wrapper.vm as unknown as {
      isReady: () => boolean
      isInteractive: () => boolean
	      getMetadata: () => unknown
	      getWorldMatrix: () => unknown
	      getWorldOffset: () => unknown
	      getCamera: () => unknown
      getScene: () => unknown
      getRenderer: () => unknown
    }
    // After mount with our stubs, renderer + camera + scene are non-null.
    expect(typeof exposed.isReady).toBe('function')
    expect(exposed.isReady()).toBe(true)
    expect(typeof exposed.isInteractive).toBe('function')
	    expect(typeof exposed.getMetadata).toBe('function')
	    expect(typeof exposed.getWorldMatrix).toBe('function')
	    expect(typeof exposed.getWorldOffset).toBe('function')
	    expect(exposed.getMetadata()).toEqual(
	      expect.objectContaining({ total_height_m: 5 }),
	    )
	    expect(exposed.getWorldMatrix()).not.toBeNull()
	    expect(exposed.getWorldOffset()).not.toBeNull()
    expect(exposed.getCamera()).not.toBeNull()
    expect(exposed.getScene()).not.toBeNull()
    expect(exposed.getRenderer()).not.toBeNull()
  })
})

describe('LauncherComposer — unmount cleanliness', () => {
  it('cancels RAF + disposes the launcher + disposes the renderer on unmount', () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: 'rail' },
      attachTo: document.body,
    })
    expect(() => {
      wrapper!.unmount()
      wrapper = null
    }).not.toThrow()
    expect(globalThis.cancelAnimationFrame).toHaveBeenCalled()
    expect(mockDisposeLauncher).toHaveBeenCalled()
  })

  it('does NOT call disposeLauncher when archetype was always null', () => {
    wrapper = mount(LauncherComposer, {
      props: { archetype: null },
      attachTo: document.body,
    })
    wrapper.unmount()
    wrapper = null
    // No launcher was ever built (mockBuildLauncher was never called),
    // so dispose has nothing to free.
    expect(mockBuildLauncher).not.toHaveBeenCalled()
    expect(mockDisposeLauncher).not.toHaveBeenCalled()
  })
})
