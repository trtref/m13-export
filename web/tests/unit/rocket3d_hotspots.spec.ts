/**
 * J-R12.1.3 — `Rocket3DHotspots.vue` overlay component coverage.
 *
 * The project intentionally has no `@vue/test-utils` dependency (see the
 * comment block at the top of `tests/unit/seeker_designer_pane.spec.ts`
 * and the same pattern in `tests/unit/design_reviewer_studio.spec.ts`).
 * Component behaviour is therefore split across:
 *
 *   • Source-text contract checks — assert that the .vue file ships
 *     the right `v-for`, `v-show`, `@click` and `data-testid` bindings
 *     so a future template refactor that silently drops them trips CI
 *     before Playwright ever runs.
 *
 *   • Behavioural checks of the pure `projectHotspots()` helper that
 *     the component runs every animation frame. The helper lives in
 *     `useRocketHotspots.ts` precisely so the maths can be exercised
 *     without booting a Vue component instance.
 *
 * Coverage map (≥ 6 required by the J-R12.1.3 acceptance gate):
 *
 *   DOM-shape (source-text):
 *     1. one `<button>` per hotspot via `v-for="hs in hotspots"`.
 *     2. each button carries `data-testid="rocket-3d-hotspot-${hs.id}"`.
 *     3. click emits `hotspot-click` with the hotspot payload.
 *     4. overlay wrapper carries `data-testid="rocket-3d-hotspots"`.
 *     5. badges hidden via `v-show` when `visible === false`.
 *
 *   Behavioural (projectHotspots):
 *     6. null camera does not throw and returns an empty map.
 *     7. null canvas does not throw and returns an empty map.
 *     8. returns one entry per hotspot with finite screen coords.
 *     9. y > 0 anchor projects into the upper half; y < 0 anchor
 *        projects into the lower half (sanity for the centred
 *        convention from buildRocket.ts).
 *    10. anchor behind the camera (NDC z ≥ 1.0) is marked invisible.
 *
 * @req SR-PRODPAGE-005
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import { PerspectiveCamera, Vector3 } from 'three'

import {
  projectHotspots,
  type RocketHotspot,
} from '@/composables/useRocketHotspots'

// ──────────────────────────────────────────────────────────────────────────
// Source-text loader (matches existing repo pattern)
// ──────────────────────────────────────────────────────────────────────────

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const COMPONENT_PATH = resolve(
  __dirname,
  '..',
  '..',
  'src',
  'components',
  'library',
  'Rocket3DHotspots.vue',
)

function readComponent(): string {
  return readFileSync(COMPONENT_PATH, 'utf-8')
}

// ──────────────────────────────────────────────────────────────────────────
// Fixtures
// ──────────────────────────────────────────────────────────────────────────

function makeHotspot(id: string, y: number): RocketHotspot {
  return {
    id,
    title: `${id} title`,
    detail: `${id} detail`,
    anchorAxialOffset_m: Math.abs(y),
    anchorWorld: new Vector3(0, y, 0),
  }
}

/**
 * Real `three.js` camera looking down -Z at the origin from (0, 0, 5).
 * Cheap to instantiate (no WebGL context required) and gives us the real
 * projection matrix so the screen-pixel math is exercised end-to-end.
 */
function makeCamera(): PerspectiveCamera {
  const cam = new PerspectiveCamera(50, 1, 0.1, 100)
  cam.position.set(0, 0, 5)
  cam.lookAt(0, 0, 0)
  cam.updateMatrixWorld(true)
  return cam
}

const CANVAS_800_600 = { clientWidth: 800, clientHeight: 600 }

// ──────────────────────────────────────────────────────────────────────────
// 1-5. Source-text DOM contract
// ──────────────────────────────────────────────────────────────────────────

describe('Rocket3DHotspots.vue — DOM-shape contract', () => {
  it('renders one <button> per hotspot via v-for', () => {
    const src = readComponent()
    expect(src).toMatch(/v-for="hs in hotspots"/)
    expect(src).toMatch(/<button[\s\S]*?:key="hs\.id"/)
  })

  it('each button carries data-testid="rocket-3d-hotspot-<id>"', () => {
    const src = readComponent()
    expect(src).toMatch(/:data-testid="`rocket-3d-hotspot-\$\{hs\.id\}`"/)
  })

  it('click on button emits hotspot-click with the hotspot payload', () => {
    const src = readComponent()
    expect(src).toMatch(/@click="emit\('hotspot-click', hs\)"/)
    expect(src).toMatch(/\(e: 'hotspot-click', hotspot: RocketHotspot\): void/)
  })

  it('overlay wrapper carries data-testid="rocket-3d-hotspots"', () => {
    const src = readComponent()
    expect(src).toMatch(/data-testid="rocket-3d-hotspots"/)
  })

  it('badges hidden via v-show when visible === false', () => {
    const src = readComponent()
    expect(src).toMatch(
      /v-show="screenPositions\[hs\.id\]\?\.visible !== false"/,
    )
  })

  it('exposes getCamera and getCanvas as prop callbacks', () => {
    const src = readComponent()
    expect(src).toMatch(/getCamera:\s*\(\)\s*=>\s*PerspectiveCamera\s*\|\s*null/)
    expect(src).toMatch(/getCanvas:\s*\(\)\s*=>\s*HTMLCanvasElement\s*\|\s*null/)
  })

  it('drives screen positions through the pure projectHotspots helper', () => {
    const src = readComponent()
    expect(src).toMatch(/from '@\/composables\/useRocketHotspots'/)
    expect(src).toMatch(/projectHotspots\([\s\S]*?props\.hotspots/)
  })

  it('cleans up its rAF loop in onBeforeUnmount', () => {
    const src = readComponent()
    expect(src).toMatch(/onBeforeUnmount\(\(\)\s*=>\s*\{\s*cancelAnimationFrame\(raf\)/)
  })
})

// ──────────────────────────────────────────────────────────────────────────
// 6-10. Pure helper behaviour
// ──────────────────────────────────────────────────────────────────────────

describe('projectHotspots — pure projection helper', () => {
  it('null camera does not throw and returns an empty map', () => {
    const hotspots = [makeHotspot('nose', 1), makeHotspot('motor', -1)]
    const result = projectHotspots(hotspots, null, CANVAS_800_600)
    expect(result).toEqual({})
  })

  it('null canvas does not throw and returns an empty map', () => {
    const hotspots = [makeHotspot('nose', 1)]
    const result = projectHotspots(hotspots, makeCamera(), null)
    expect(result).toEqual({})
  })

  it('returns one entry per hotspot with finite screen coordinates', () => {
    const hotspots = [makeHotspot('nose', 1), makeHotspot('motor', -1)]
    const result = projectHotspots(hotspots, makeCamera(), CANVAS_800_600)
    expect(Object.keys(result).sort()).toEqual(['motor', 'nose'])
    for (const key of Object.keys(result)) {
      expect(Number.isFinite(result[key].x)).toBe(true)
      expect(Number.isFinite(result[key].y)).toBe(true)
    }
  })

  it('y>0 anchor projects above midline; y<0 anchor projects below', () => {
    const hotspots = [makeHotspot('nose', 1), makeHotspot('motor', -1)]
    const result = projectHotspots(hotspots, makeCamera(), CANVAS_800_600)
    expect(result.nose.y).toBeLessThan(300) // upper half
    expect(result.motor.y).toBeGreaterThan(300) // lower half
    expect(result.nose.visible).toBe(true)
    expect(result.motor.visible).toBe(true)
  })

  it('anchor behind the camera is marked invisible (NDC z >= 1.0)', () => {
    // Camera at +Z=5 looks at origin → -Z. World point at +Z=10 is on the
    // far side of the camera; perspective projection yields NDC z > 1.
    const camera = makeCamera()
    const behind = makeHotspot('behind', 0)
    behind.anchorWorld = new Vector3(0, 0, 10)
    const result = projectHotspots([behind], camera, CANVAS_800_600)
    expect(result.behind.visible).toBe(false)
  })

  it('on-axis anchor projects to the canvas centre when the camera looks at origin', () => {
    const hotspot = makeHotspot('origin', 0)
    hotspot.anchorWorld = new Vector3(0, 0, 0)
    const result = projectHotspots([hotspot], makeCamera(), CANVAS_800_600)
    expect(result.origin.x).toBeCloseTo(400, 1)
    expect(result.origin.y).toBeCloseTo(300, 1)
    expect(result.origin.visible).toBe(true)
  })

  it('respects the canvas size for NDC → pixel conversion', () => {
    const hotspot = makeHotspot('origin', 0)
    hotspot.anchorWorld = new Vector3(0, 0, 0)
    const small = projectHotspots([hotspot], makeCamera(), {
      clientWidth: 200,
      clientHeight: 100,
    })
    expect(small.origin.x).toBeCloseTo(100, 1)
    expect(small.origin.y).toBeCloseTo(50, 1)
  })

  it('handles an empty hotspots array without error', () => {
    const result = projectHotspots([], makeCamera(), CANVAS_800_600)
    expect(result).toEqual({})
  })

  it('does not mutate the source anchorWorld vectors between projections', () => {
    const hotspot = makeHotspot('nose', 1)
    const before = hotspot.anchorWorld.clone()
    projectHotspots([hotspot], makeCamera(), CANVAS_800_600)
    expect(hotspot.anchorWorld.x).toBe(before.x)
    expect(hotspot.anchorWorld.y).toBe(before.y)
    expect(hotspot.anchorWorld.z).toBe(before.z)
  })
})
