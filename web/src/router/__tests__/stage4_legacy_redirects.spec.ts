// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/router/__tests__/stage4_legacy_redirects.spec.ts
//
// J-STAGE4-LIVE.3 — pins Stage 4's router-level retirement. Every
// retired slug (run/charts/map/review/compare/sensitivity) must resolve
// to `/stage/simulate/cinema` so an operator who deep-links to a
// deprecated sub-page is never stranded on it.
//
// J-GNC-LIVE-LAB.SENSITIVITY (2026-06-16) — `sensitivity` joined the
// retired set. The orphan Page 4.8 (a route with no nav entry) moved its
// unique Tornado ranking into `GncSensitivityCard` inside the GNC Live
// Lab, beside the Monte Carlo panel; `Page48Sensitivity.vue` is deleted.
//
// One page stays live by design + is NOT tested here:
//   * `cinema` (Page44Cinema) — the new hero page (post-J-STAGE4-LIVE.2:
//     hosts the integrated verdict + KPI rail + soft "Continue to
//     Verify" gate + auto-run on entry).
//
// Rule #20 deep-link parity: route names stay the same
// (`stage.simulate.<slug>`) so every `router-link :to="{ name: ... }"`
// callsite (Stage 4 nav + pipelineState + sidebar breadcrumbs) keeps
// resolving without an `unknown route` warning. Only the resolved
// component changes.
//
// Rule #59 essential — the gate lands with the change.

import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it } from 'vitest'

import appRouter from '../index'

function freshRouter(): ReturnType<typeof createRouter> {
  return createRouter({
    history: createMemoryHistory(),
    routes: appRouter.options.routes,
  })
}

const RETIRED_STAGE4_SLUGS = [
  'run',
  'charts',
  'map',
  'review',
  'compare',
  'sensitivity',
] as const

describe('Stage 4 legacy router retirements (J-STAGE4-LIVE.3)', () => {
  let router: ReturnType<typeof createRouter>

  beforeEach(() => {
    router = freshRouter()
  })

  for (const slug of RETIRED_STAGE4_SLUGS) {
    it(`/stage/simulate/${slug} redirects to /stage/simulate/cinema (Cinema is the hero)`, async () => {
      await router.push(`/stage/simulate/${slug}`)
      expect(router.currentRoute.value.path).toBe('/stage/simulate/cinema')
      expect(router.currentRoute.value.name).toBe('stage.simulate.cinema')
    })

    it(`retired slug "${slug}" carries the stage4LegacyRetired meta marker (for Phase 2 audit gate)`, () => {
      // Use the unique route NAME (`stage.simulate.<slug>`) rather
      // than the bare path — other top-level routes have children
      // with overlapping path strings (e.g. Stage 5 has `review`).
      const matched = router.options.routes
        .flatMap((r) => r.children ?? [])
        .find((r) => r.name === `stage.simulate.${slug}`)
      expect(matched).toBeDefined()
      expect(matched?.meta?.stage4LegacyRetired).toBe(true)
    })
  }

  it('the bare `/stage/simulate` entry-point redirects to Cinema (post-J-STAGE4-LIVE.3)', async () => {
    await router.push('/stage/simulate')
    expect(router.currentRoute.value.path).toBe('/stage/simulate/cinema')
    expect(router.currentRoute.value.name).toBe('stage.simulate.cinema')
  })

  it('Cinema itself is NOT marked retired (it is the canonical surface now)', () => {
    const matched = router.options.routes
      .flatMap((r) => r.children ?? [])
      .find((r) => r.name === 'stage.simulate.cinema')
    expect(matched).toBeDefined()
    expect(matched?.meta?.stage4LegacyRetired).toBeUndefined()
    // It still has a real component mount (not a redirect).
    expect(matched?.component).toBeDefined()
    expect(matched?.redirect).toBeUndefined()
  })
})
