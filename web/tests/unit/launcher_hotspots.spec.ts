/**
 * @req SR-LAUNCH-HOTSPOTS-001
 *
 * J-R7.21.18 — Behaviour + source-text tests for the launcher hotspots
 * overlay.
 *
 * Three layers covered:
 *
 *   1. **Composable** (`useLauncherHotspots.ts`) — pure-TS so we can
 *      exercise the full anchor table behaviourally:
 *        * Every archetype has ≥ 1 hotspot.
 *        * 9/10 archetypes (free_body excepted) carry the canonical
 *          `:rocket_attachment` anchor at metadata.rocket_attachment_point.
 *        * Anchors are stable Vector3 instances (no NaN / Infinity
 *          propagation under Rule #12 adversarial inputs).
 *        * `LAUNCHER_HOTSPOT_ARCHETYPES` SSOT covers all 10 archetypes
 *          declared by `LAUNCHER_ARCHETYPES`.
 *        * Per-archetype anchor counts match the documented contract.
 *
 *   2. **`projectHotspots`** generalised helper (J-R7.21.18 widening) —
 *      asserts the structural `Hotspot3D` type accepts both
 *      `RocketHotspot` and `LauncherHotspot` shapes without copy-paste.
 *
 *   3. **Source-text** for `LauncherHotspots.vue` and the Page 2.3
 *      wiring — mounts a real Three.js viewport (covered by the e2e
 *      suite landing in J-R7.21.21), so until then we lock the
 *      structural contracts that diff-noise should not silently break:
 *        * Imports + props contract.
 *        * Click → `hotspot-click` emit.
 *        * Keyboard a11y (`<button>` + `aria-label` + focus ring).
 *        * Hotspot kind discriminator (`:rocket_attachment` → cyan,
 *          others → accent).
 *        * Page 2.3 mounts the overlay only when archetype picked,
 *          info panel reflects `selectedHotspot`, click toggles.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { Vector3 } from 'three'

import {
  computeLauncherHotspots,
  LAUNCHER_HOTSPOT_ARCHETYPES,
  type LauncherHotspot,
} from '../../src/composables/useLauncherHotspots'
import {
  projectHotspots,
  type Hotspot3D,
} from '../../src/composables/useRocketHotspots'
import {
  LAUNCHER_ARCHETYPES,
  type LauncherArchetype,
} from '../../src/types/rocket'

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function makeMetadata(overrides: Partial<{
  archetype: LauncherArchetype
  total_height_m: number
  footprint_radius_m: number
  rocket_attachment_point: Vector3
  rocket_axis: Vector3
  rocket_anchor: 'tail' | 'center' | 'nose'
}> = {}) {
  return {
    archetype: 'tube' as LauncherArchetype,
    total_height_m: 2.0,
    footprint_radius_m: 0.4,
    rocket_attachment_point: new Vector3(0, 0.15, 0),
    rocket_axis: new Vector3(0, 1, 0),
    // J-R7.21.24 — match the real tube builder's anchor so hotspot
    // tests that synthesise metadata stay structurally identical
    // to what `buildLauncher('tube')` would produce.
    rocket_anchor: 'tail' as const,
    ...overrides,
  }
}

const OVERLAY_SRC = readFileSync(
  resolve(__dirname, '../../src/components/wizard/launchers/LauncherHotspots.vue'),
  'utf8',
)
const PAGE_SRC = readFileSync(
  resolve(__dirname, '../../src/views/stage2/Page23LaunchSetup.vue'),
  'utf8',
)
// J-R7.21.22 — the LauncherHotspots wiring (composerRef, selectedHotspot,
// metadataTick, launcherHotspots computed, click handlers, info panel)
// moved out of Page 2.3 into `LaunchPlatformPreviewRail.vue` so the
// wizard shell can host the viewer on the right rail. The structural
// contracts move with it.
const RAIL_SRC = readFileSync(
  resolve(
    __dirname,
    '../../src/components/wizard/launchers/LaunchPlatformPreviewRail.vue',
  ),
  'utf8',
)
const ROCKET_HOTSPOTS_SRC = readFileSync(
  resolve(__dirname, '../../src/composables/useRocketHotspots.ts'),
  'utf8',
)

// ===========================================================================
// 1. Composable — anchor table contract
// ===========================================================================

describe('useLauncherHotspots — SSOT parity', () => {
  it('LAUNCHER_HOTSPOT_ARCHETYPES covers every archetype in LAUNCHER_ARCHETYPES', () => {
    const launcherSet = new Set<string>(LAUNCHER_ARCHETYPES)
    const hotspotSet = new Set<string>(LAUNCHER_HOTSPOT_ARCHETYPES)
    expect(hotspotSet).toEqual(launcherSet)
  })

  it('LAUNCHER_HOTSPOT_ARCHETYPES is frozen (compile-time + runtime SSOT)', () => {
    expect(Object.isFrozen(LAUNCHER_HOTSPOT_ARCHETYPES)).toBe(true)
  })
})

describe('useLauncherHotspots — per-archetype anchor counts', () => {
  // Documented contract from the J-R7.21.18 plan: free_body has 1
  // hotspot ("no constraint" archetype); every other archetype carries
  // 4 hotspots (3 archetype-specific + the universal :rocket_attachment).
  const EXPECTED_COUNTS: Record<LauncherArchetype, number> = {
    free_body: 1,
    rail: 4,
    tube: 4,
    soft_tube: 4,
    canister_vls: 4,
    silo: 4,
    tel: 4,
    tower: 4,
    aircraft_pylon: 4,
    aircraft_rail: 4,
  }

  for (const archetype of LAUNCHER_ARCHETYPES) {
    it(`${archetype} produces exactly ${EXPECTED_COUNTS[archetype]} hotspots`, () => {
      const hs = computeLauncherHotspots(archetype, makeMetadata({ archetype }))
      expect(hs.length).toBe(EXPECTED_COUNTS[archetype])
    })
  }

  it('total anchor count matches the plan (37 across 10 archetypes)', () => {
    let total = 0
    for (const archetype of LAUNCHER_ARCHETYPES) {
      total += computeLauncherHotspots(
        archetype,
        makeMetadata({ archetype }),
      ).length
    }
    expect(total).toBe(37)
  })
})

describe('useLauncherHotspots — universal :rocket_attachment anchor', () => {
  // Every archetype except free_body emits the universal attachment
  // anchor at metadata.rocket_attachment_point. free_body's single
  // hotspot is itself the launch reference, also at the attachment
  // point — so the operator-visible "where the rocket sits" is always
  // available, just under different ids.
  for (const archetype of LAUNCHER_ARCHETYPES) {
    it(`${archetype} carries a hotspot at metadata.rocket_attachment_point`, () => {
      const attachment = new Vector3(0.5, 1.25, -0.75)
      const hs = computeLauncherHotspots(
        archetype,
        makeMetadata({ archetype, rocket_attachment_point: attachment }),
      )
      const found = hs.find(
        (h) =>
          h.id.endsWith(':rocket_attachment') ||
          h.id === 'free_body:launch_point',
      )
      expect(found, `${archetype} missing attachment-class anchor`).toBeDefined()
      expect(found!.anchorWorld.x).toBeCloseTo(attachment.x)
      expect(found!.anchorWorld.y).toBeCloseTo(attachment.y)
      expect(found!.anchorWorld.z).toBeCloseTo(attachment.z)
    })
  }
})

describe('useLauncherHotspots — every hotspot has title + detail', () => {
  it('no archetype emits a hotspot with empty title or detail', () => {
    const offenders: string[] = []
    for (const archetype of LAUNCHER_ARCHETYPES) {
      const hs = computeLauncherHotspots(archetype, makeMetadata({ archetype }))
      for (const h of hs) {
        if (!h.title || h.title.trim() === '') offenders.push(`${h.id}: empty title`)
        if (!h.detail || h.detail.trim() === '') offenders.push(`${h.id}: empty detail`)
      }
    }
    expect(offenders).toEqual([])
  })

  it('every id is namespaced with the archetype prefix (or free_body for the abstract case)', () => {
    for (const archetype of LAUNCHER_ARCHETYPES) {
      const hs = computeLauncherHotspots(archetype, makeMetadata({ archetype }))
      for (const h of hs) {
        expect(h.id.startsWith(`${archetype}:`)).toBe(true)
      }
    }
  })
})

// ===========================================================================
// 2. Rule #12 — adversarial inputs
// ===========================================================================

describe('useLauncherHotspots — Rule #12 adversarial inputs', () => {
  const archetypesNeedingAxis: LauncherArchetype[] = [
    'rail',
    'tube',
    'soft_tube',
    'canister_vls',
    'aircraft_rail',
  ]

  for (const archetype of archetypesNeedingAxis) {
    it(`${archetype}: zero rocket_axis falls back to a finite anchor set`, () => {
      const hs = computeLauncherHotspots(
        archetype,
        makeMetadata({
          archetype,
          rocket_axis: new Vector3(0, 0, 0),
        }),
      )
      expect(hs.length).toBeGreaterThan(0)
      for (const h of hs) {
        expect(Number.isFinite(h.anchorWorld.x)).toBe(true)
        expect(Number.isFinite(h.anchorWorld.y)).toBe(true)
        expect(Number.isFinite(h.anchorWorld.z)).toBe(true)
      }
    })

    it(`${archetype}: NaN rocket_axis still produces finite anchors`, () => {
      const hs = computeLauncherHotspots(
        archetype,
        makeMetadata({
          archetype,
          rocket_axis: new Vector3(NaN, NaN, NaN),
        }),
      )
      for (const h of hs) {
        expect(Number.isFinite(h.anchorWorld.x)).toBe(true)
        expect(Number.isFinite(h.anchorWorld.y)).toBe(true)
        expect(Number.isFinite(h.anchorWorld.z)).toBe(true)
      }
    })
  }

  it('Infinity in total_height_m / footprint_radius_m does not crash', () => {
    expect(() =>
      computeLauncherHotspots(
        'tube',
        makeMetadata({
          archetype: 'tube',
          total_height_m: Infinity,
          footprint_radius_m: Infinity,
        }),
      ),
    ).not.toThrow()
  })
})

// ===========================================================================
// 3. Pure helper purity — no aliasing of metadata's Vector3 instances
// ===========================================================================

describe('useLauncherHotspots — purity (no aliasing of metadata vectors)', () => {
  it('mutating an anchorWorld does not mutate metadata.rocket_attachment_point', () => {
    const attachment = new Vector3(1, 2, 3)
    const hs = computeLauncherHotspots(
      'tube',
      makeMetadata({ archetype: 'tube', rocket_attachment_point: attachment }),
    )
    const attachmentHotspot = hs.find((h) => h.id === 'tube:rocket_attachment')!
    attachmentHotspot.anchorWorld.set(99, 99, 99)
    // Original metadata vector is untouched.
    expect(attachment.x).toBe(1)
    expect(attachment.y).toBe(2)
    expect(attachment.z).toBe(3)
  })
})

// ===========================================================================
// 4. projectHotspots — generic over Hotspot3D
// ===========================================================================

describe('projectHotspots — generic Hotspot3D shape', () => {
  it('accepts launcher hotspots without compile-time or runtime errors', () => {
    const hs: LauncherHotspot[] = computeLauncherHotspots(
      'tube',
      makeMetadata({ archetype: 'tube' }),
    )
    // Pass through as Hotspot3D[] — TS structural typing acceptance test.
    const projected = projectHotspots(hs as Hotspot3D[], null, null)
    // null camera/canvas → empty record (no crash).
    expect(projected).toEqual({})
  })
})

// ===========================================================================
// 5. LauncherHotspots.vue source-text contracts
// ===========================================================================

describe('LauncherHotspots.vue — imports', () => {
  it('imports projectHotspots + Hotspot3D-friendly LauncherHotspot type', () => {
    expect(OVERLAY_SRC).toMatch(
      /import\s*\{[^}]*\bprojectHotspots\b[^}]*\}\s*from\s*['"]@\/composables\/useRocketHotspots['"]/,
    )
    expect(OVERLAY_SRC).toMatch(
      /import\s+type\s*\{\s*LauncherHotspot\s*\}\s*from\s*['"]@\/composables\/useLauncherHotspots['"]/,
    )
  })

  it('imports PerspectiveCamera type from three', () => {
    expect(OVERLAY_SRC).toMatch(
      /import\s+type\s*\{\s*PerspectiveCamera\s*\}\s*from\s*['"]three['"]/,
    )
  })
})

describe('LauncherHotspots.vue — props contract', () => {
  it('declares hotspots + getCamera + getCanvas props', () => {
    expect(OVERLAY_SRC).toMatch(/hotspots:\s*LauncherHotspot\[\]/)
    expect(OVERLAY_SRC).toMatch(/getCamera:\s*\(\)\s*=>\s*PerspectiveCamera\s*\|\s*null/)
    expect(OVERLAY_SRC).toMatch(/getCanvas:\s*\(\)\s*=>\s*HTMLCanvasElement\s*\|\s*null/)
  })

  it('emits a typed hotspot-click with the LauncherHotspot payload', () => {
    expect(OVERLAY_SRC).toMatch(
      /defineEmits[\s\S]*?hotspot-click[\s\S]*?LauncherHotspot/,
    )
  })
})

describe('LauncherHotspots.vue — accessibility (J-R7.21.18 acceptance)', () => {
  it('renders each hotspot as a real <button> (Tab + Enter native)', () => {
    expect(OVERLAY_SRC).toMatch(/<button[\s\S]*?type="button"/)
  })

  it('every button carries an aria-label that includes the title', () => {
    expect(OVERLAY_SRC).toMatch(/:aria-label="`\$\{hs\.title\}\s*hotspot`"/)
  })

  it('focus ring is visible (focus-visible:ring-2)', () => {
    expect(OVERLAY_SRC).toMatch(/focus-visible:ring-2/)
  })
})

describe('LauncherHotspots.vue — kind discriminator', () => {
  it('attachment hotspots get cyan-400, others get accent', () => {
    expect(OVERLAY_SRC).toMatch(
      /hotspotKind\(id:\s*string\)[\s\S]*?endsWith\(\s*['"]:rocket_attachment['"]\s*\)\s*\?\s*['"]attachment['"]/,
    )
    expect(OVERLAY_SRC).toMatch(/bg-cyan-400/)
    expect(OVERLAY_SRC).toMatch(/bg-accent/)
  })

  it('exposes data-hotspot-kind for stable e2e selectors', () => {
    expect(OVERLAY_SRC).toMatch(/:data-hotspot-kind="hotspotKind\(hs\.id\)"/)
  })
})

describe('LauncherHotspots.vue — projection lifecycle', () => {
  it('schedules updatePositions every requestAnimationFrame', () => {
    expect(OVERLAY_SRC).toMatch(/raf\s*=\s*requestAnimationFrame\(\s*updatePositions\s*\)/)
  })

  it('cancels the rAF on unmount (Rule #16 cleanup)', () => {
    expect(OVERLAY_SRC).toMatch(/cancelAnimationFrame\(\s*raf\s*\)/)
  })

  it('updatePositions calls the generic projectHotspots helper', () => {
    expect(OVERLAY_SRC).toMatch(
      /screenPositions\.value\s*=\s*projectHotspots\(/,
    )
  })
})

// ===========================================================================
// 6. LaunchPlatformPreviewRail.vue wiring (J-R7.21.22)
//
// J-R7.21.22 moved the LauncherHotspots overlay, the info panel, and
// every scrubber / composer / metadata bookkeeping out of Page 2.3
// into the new `LaunchPlatformPreviewRail.vue` component so the
// wizard shell can host the viewer on the right rail. Page 2.3 keeps
// only the form (picker + per-archetype config + attitude / azimuth /
// launch window).
// ===========================================================================

describe('LaunchPlatformPreviewRail.vue — LauncherHotspots wiring (J-R7.21.22)', () => {
  it('imports LauncherHotspots + computeLauncherHotspots + LauncherHotspot type', () => {
    expect(RAIL_SRC).toMatch(
      /import\s+LauncherHotspots\s+from\s+['"]@\/components\/wizard\/launchers\/LauncherHotspots\.vue['"]/,
    )
    expect(RAIL_SRC).toMatch(
      /import\s*\{[\s\S]{0,80}\bcomputeLauncherHotspots\b[\s\S]{0,80}\btype\s+LauncherHotspot\b/,
    )
  })

  it('declares composerRef + selectedHotspot + metadataTick', () => {
    expect(RAIL_SRC).toMatch(/const\s+composerRef\s*=\s*ref\b/)
    expect(RAIL_SRC).toMatch(/const\s+selectedHotspot\s*=\s*ref<LauncherHotspot\s*\|\s*null>/)
    expect(RAIL_SRC).toMatch(/const\s+metadataTick\s*=\s*ref\(\s*0\s*\)/)
  })

  it('launcherHotspots computed reads the picked archetype + composer metadata', () => {
    expect(RAIL_SRC).toMatch(
      /const\s+launcherHotspots\s*=\s*computed[\s\S]*?launcherType\.value[\s\S]*?composerRef\.value\??\.getMetadata[\s\S]*?\(\)/,
    )
    expect(RAIL_SRC).toMatch(/computeLauncherHotspots\(\s*archetype\s*,\s*metadata\s*\)/)
  })

  it('onHotspotClick toggles selectedHotspot when the same id is clicked again', () => {
    expect(RAIL_SRC).toMatch(
      /selectedHotspot\.value\?\.id\s*===\s*hs\.id[\s\S]*?selectedHotspot\.value\s*=\s*null/,
    )
  })

  it('resets selectedHotspot on launcherType change (no stale panel)', () => {
    expect(RAIL_SRC).toMatch(
      /watch\(\s*launcherType\b[\s\S]*?selectedHotspot\.value\s*=\s*null/,
    )
  })

  it('mounts <LauncherHotspots> in the launcher-viewport surface alongside the composer', () => {
    expect(RAIL_SRC).toMatch(
      /<LauncherComposer[\s\S]*?ref="composerRef"[\s\S]*?<LauncherHotspots[\s\S]*?:hotspots="launcherHotspots"/,
    )
  })

  it('exposes the info panel test-IDs (operator-facing UX)', () => {
    expect(RAIL_SRC).toContain('data-testid="launcher-hotspot-panel"')
    expect(RAIL_SRC).toContain('data-testid="launcher-hotspot-panel-title"')
    expect(RAIL_SRC).toContain('data-testid="launcher-hotspot-panel-detail"')
    expect(RAIL_SRC).toContain('data-testid="launcher-hotspot-count"')
  })

  it('cancels the metadata-poll rAF on unmount (Rule #16 cleanup)', () => {
    expect(RAIL_SRC).toMatch(/onBeforeUnmount\(\s*\(\)\s*=>\s*\{[\s\S]*?cancelAnimationFrame\(\s*metadataRaf\s*\)/)
  })
})

describe('Page23LaunchSetup.vue — hotspots extraction (J-R7.21.22)', () => {
  it('no longer imports LauncherHotspots (delegated to the rail)', () => {
    expect(PAGE_SRC).not.toMatch(
      /import\s+LauncherHotspots\s+from\s+['"]@\/components\/wizard\/launchers\/LauncherHotspots\.vue['"]/,
    )
  })

  it('no longer imports computeLauncherHotspots or LauncherHotspot type (rail owns them)', () => {
    expect(PAGE_SRC).not.toMatch(/computeLauncherHotspots/)
    expect(PAGE_SRC).not.toMatch(/\bLauncherHotspot\b/)
  })

  it('no longer renders the hotspot info panel (it lives on the rail now)', () => {
    expect(PAGE_SRC).not.toMatch(/data-testid="launcher-hotspot-panel"/)
  })
})

// ===========================================================================
// 7. useRocketHotspots — generalisation regression
// ===========================================================================

describe('useRocketHotspots — projectHotspots generalisation', () => {
  it('exports the structural Hotspot3D interface', () => {
    expect(ROCKET_HOTSPOTS_SRC).toMatch(/export\s+interface\s+Hotspot3D\s*\{/)
  })

  it('projectHotspots signature accepts readonly Hotspot3D[]', () => {
    expect(ROCKET_HOTSPOTS_SRC).toMatch(
      /export\s+function\s+projectHotspots\(\s*hotspots:\s*readonly\s+Hotspot3D\[\]/,
    )
  })

  it('preserves the original behaviour (RocketHotspot still flows through)', () => {
    expect(ROCKET_HOTSPOTS_SRC).toMatch(
      /export\s+interface\s+RocketHotspot\s+extends\s+Hotspot3D|export\s+interface\s+RocketHotspot\s*\{/,
    )
  })
})
