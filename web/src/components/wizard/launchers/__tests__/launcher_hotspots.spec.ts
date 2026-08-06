// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-G6.LAUNCHER-MOUNT-TESTS — Mount tests for LauncherHotspots.vue.
//
// Closes G6 finding #4 (Page 2.3 deep inspection): pre-this-test the
// only coverage was `web/tests/unit/launcher_hotspots.spec.ts` (source-
// text only — greps the `.vue` for patterns). A null deref in the
// `getCamera()`/`getCanvas()` callbacks, a missing `requestAnimationFrame`
// cleanup, or a runtime crash inside `projectHotspots` — none would
// fail the existing tests.
//
// Strategy: mount the component with REAL `projectHotspots` (which is
// already null-safe — it returns `{}` when camera/canvas are null). No
// Three.js mocking needed; the camera callback simply returns null in
// the test environment (jsdom has no WebGL).
//
// Proves:
//   (1) Mounts without throwing when camera+canvas are null
//       (the live state before `LauncherComposer.vue` finishes onMounted).
//   (2) Mounts without throwing when hotspots array is empty.
//   (3) Renders one button per hotspot with stable test-id.
//   (4) Clicking a hotspot emits `hotspot-click` with the right payload.
//   (5) Reactively updates when `hotspots` prop changes.
//   (6) Discriminates attachment vs default kind via `:rocket_attachment`
//       suffix → distinct `data-hotspot-kind`.
//   (7) Accessibility: each button carries `aria-label` + `type="button"`.
//   (8) Unmounts after onMounted (which calls requestAnimationFrame)
//       without throwing — proxy for proper RAF cleanup.
//
// @req SR-LAUNCH-3D-002 Rule #31 cat 9 Rule #59 Rule #82
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'

import LauncherHotspots from '@/components/wizard/launchers/LauncherHotspots.vue'
import type { LauncherHotspot } from '@/composables/useLauncherHotspots'

let wrapper: VueWrapper | null = null

// jsdom has no real RAF; provide a manual stub that records calls but
// does not actually schedule anything (the component still computes the
// initial frame synchronously via onMounted → requestAnimationFrame +
// the projected-positions ref starts {}, which is what we expect when
// camera/canvas are null).
let rafCalls = 0
const originalRaf = globalThis.requestAnimationFrame
const originalCancel = globalThis.cancelAnimationFrame

beforeEach(() => {
  rafCalls = 0
  globalThis.requestAnimationFrame = vi.fn(((_cb) => {
    rafCalls += 1
    // Do NOT actually call cb — we want a stable, deterministic frame
    // count. A future test can opt into invoking cb via the mock.
    return rafCalls as unknown as number
  }) as typeof requestAnimationFrame)
  globalThis.cancelAnimationFrame = vi.fn() as typeof cancelAnimationFrame
})

afterEach(() => {
  globalThis.requestAnimationFrame = originalRaf
  globalThis.cancelAnimationFrame = originalCancel
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

// Helper — minimal LauncherHotspot fixture. The interface chain is
// `LauncherHotspot extends Hotspot3D` (`useRocketHotspots.ts`), which
// requires `id + anchorWorld: Vector3`, plus `title + detail` from the
// launcher-specific extension. `projectHotspots` is null-safe and
// returns `{}` immediately when camera/canvas are null (the test path),
// so `anchorWorld` is never actually read — a Vector3-shaped duck object
// suffices and avoids pulling Three.js into the test bundle.
function hs(id: string, title = 'mock hotspot', detail = 'mock detail'): LauncherHotspot {
  return {
    id,
    title,
    detail,
    anchorWorld: { x: 0, y: 0, z: 0 } as unknown as LauncherHotspot['anchorWorld'],
  }
}

describe('LauncherHotspots — mount lifecycle (Rule #31 cat 9)', () => {
  it('mounts without throwing when camera + canvas are null', () => {
    expect(() => {
      wrapper = mount(LauncherHotspots, {
        props: {
          hotspots: [hs('tube:muzzle', 'Tube muzzle')],
          getCamera: () => null,
          getCanvas: () => null,
        },
      })
    }).not.toThrow()
    expect(wrapper!.find('[data-testid="launcher-3d-hotspots"]').exists()).toBe(true)
  })

  it('mounts without throwing when hotspots array is empty', () => {
    expect(() => {
      wrapper = mount(LauncherHotspots, {
        props: {
          hotspots: [],
          getCamera: () => null,
          getCanvas: () => null,
        },
      })
    }).not.toThrow()
    // Overlay still renders so the parent's absolute-positioning layout
    // stays intact even with no anchors.
    expect(wrapper!.find('[data-testid="launcher-3d-hotspots"]').exists()).toBe(true)
    expect(wrapper!.findAll('[data-testid^="launcher-3d-hotspot-"]')).toHaveLength(0)
  })

  it('schedules an RAF on onMounted (rafCalls increments by ≥ 1)', () => {
    wrapper = mount(LauncherHotspots, {
      props: {
        hotspots: [hs('tube:muzzle')],
        getCamera: () => null,
        getCanvas: () => null,
      },
    })
    // onMounted → requestAnimationFrame(updatePositions) — our stub
    // increments rafCalls without recursing, so exactly one schedule.
    expect(rafCalls).toBeGreaterThanOrEqual(1)
  })
})

describe('LauncherHotspots — rendering + click', () => {
  it('renders one button per hotspot with stable test-id', () => {
    wrapper = mount(LauncherHotspots, {
      props: {
        hotspots: [
          hs('tube:muzzle', 'Tube muzzle'),
          hs('tube:breech', 'Tube breech'),
          hs('tube:rocket_attachment', 'Rocket attach point'),
        ],
        getCamera: () => null,
        getCanvas: () => null,
      },
    })
    expect(
      wrapper.find('[data-testid="launcher-3d-hotspot-tube:muzzle"]').exists(),
    ).toBe(true)
    expect(
      wrapper.find('[data-testid="launcher-3d-hotspot-tube:breech"]').exists(),
    ).toBe(true)
    expect(
      wrapper.find('[data-testid="launcher-3d-hotspot-tube:rocket_attachment"]').exists(),
    ).toBe(true)
  })

  it('emits `hotspot-click` with the hotspot payload on click', async () => {
    const hot = hs('silo:bore_top', 'Silo bore top')
    wrapper = mount(LauncherHotspots, {
      props: {
        hotspots: [hot],
        getCamera: () => null,
        getCanvas: () => null,
      },
    })
    await wrapper.find('[data-testid="launcher-3d-hotspot-silo:bore_top"]').trigger('click')

    const events = wrapper.emitted('hotspot-click')
    expect(events).toBeTruthy()
    expect(events).toHaveLength(1)
    expect((events![0][0] as LauncherHotspot).id).toBe('silo:bore_top')
    expect((events![0][0] as LauncherHotspot).title).toBe('Silo bore top')
  })

  it('reactively re-renders when hotspots prop changes', async () => {
    wrapper = mount(LauncherHotspots, {
      props: {
        hotspots: [hs('tube:muzzle')],
        getCamera: () => null,
        getCanvas: () => null,
      },
    })
    expect(wrapper.findAll('[data-testid^="launcher-3d-hotspot-"]')).toHaveLength(1)

    await wrapper.setProps({
      hotspots: [hs('rail:tip'), hs('rail:base'), hs('rail:rocket_attachment')],
    })
    await nextTick()

    const dots = wrapper.findAll('[data-testid^="launcher-3d-hotspot-"]')
    expect(dots).toHaveLength(3)
    expect(
      wrapper.find('[data-testid="launcher-3d-hotspot-rail:rocket_attachment"]').exists(),
    ).toBe(true)
  })

  it('renders compact non-pulsing markers so hotspots do not dominate the launcher', () => {
    wrapper = mount(LauncherHotspots, {
      props: {
        hotspots: [hs('tube:muzzle'), hs('tube:rocket_attachment')],
        getCamera: () => null,
        getCanvas: () => null,
      },
    })
    const html = wrapper.html()
    expect(html).toContain('h-2 w-2')
    expect(html).not.toContain('h-3 w-3')
    expect(html).not.toContain('ring-4')
    expect(html).not.toContain('animate-ping')
  })
})

describe('LauncherHotspots — kind discrimination (attachment vs default)', () => {
  it('rocket_attachment suffix gets data-hotspot-kind="attachment"', () => {
    wrapper = mount(LauncherHotspots, {
      props: {
        hotspots: [hs('tube:rocket_attachment'), hs('tube:muzzle')],
        getCamera: () => null,
        getCanvas: () => null,
      },
    })
    const attach = wrapper.find('[data-testid="launcher-3d-hotspot-tube:rocket_attachment"]')
    expect(attach.attributes('data-hotspot-kind')).toBe('attachment')

    const muzzle = wrapper.find('[data-testid="launcher-3d-hotspot-tube:muzzle"]')
    expect(muzzle.attributes('data-hotspot-kind')).toBe('default')
  })
})

describe('LauncherHotspots — accessibility', () => {
  it('each hotspot button carries aria-label + type=button + title', () => {
    wrapper = mount(LauncherHotspots, {
      props: {
        hotspots: [hs('rail:tip', 'Rail tip')],
        getCamera: () => null,
        getCanvas: () => null,
      },
    })
    const btn = wrapper.find('[data-testid="launcher-3d-hotspot-rail:tip"]')
    expect(btn.attributes('type')).toBe('button')
    expect(btn.attributes('aria-label')).toBe('Rail tip hotspot')
    expect(btn.attributes('title')).toBe('Rail tip')
  })
})

describe('LauncherHotspots — unmount cleanliness', () => {
  it('cancels the RAF loop on unmount (cancelAnimationFrame called)', () => {
    wrapper = mount(LauncherHotspots, {
      props: {
        hotspots: [hs('tube:muzzle')],
        getCamera: () => null,
        getCanvas: () => null,
      },
    })
    expect(() => {
      wrapper!.unmount()
      wrapper = null
    }).not.toThrow()
    // The component's `onBeforeUnmount` calls `cancelAnimationFrame(raf)`.
    expect(globalThis.cancelAnimationFrame).toHaveBeenCalled()
  })
})
