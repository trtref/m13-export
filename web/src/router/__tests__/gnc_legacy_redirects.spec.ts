// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/router/__tests__/gnc_legacy_redirects.spec.ts
//
// J-GNC-LIVE-LAB.HARD-DELETE.PHASE-1 — pins the router-level
// retirement: every retired legacy GNC slug
// (sensors/navigation/guidance/seeker/control/allocation/tuning/review)
// must resolve to `/stage/gnc/live-lab` so an operator who deep-links to a
// retired page is never stranded on it.
//
// J-GNC-LIVE-LAB.FLIGHT-PARAMS (2026-06-16) — `tuning` joined the retired
// set. Its unique surfaces (scheduler rates + signed ParameterStore
// commits/history/rollback) moved into `GncFlightParamsCard` inside the
// Live Lab; its duplicate gain sliders were dropped. There is no
// `gain-schedule` slug at the wizard level — the Page34b lives inside the
// Live Lab as `GncGainSchedulePanel`.
//
// Rule #20 deep-link parity: route names stay the same
// (`stage.gnc.<slug>`) so every `router-link :to="{ name: ... }"`
// callsite (GncWizardNav + pipelineState composable + a handful of
// stage-4 breadcrumbs) keeps resolving without an `unknown route`
// warning. Only the resolved component changes.
//
// Rule #59 essential — the gate (this test) lands with the change.

import { createRouter, createMemoryHistory } from 'vue-router'
import { beforeEach, describe, expect, it } from 'vitest'

import appRouter from '../index'

// Build a fresh memory router with the production route table so each
// test gets clean history.
function freshRouter(): ReturnType<typeof createRouter> {
  // Reuse the production router's routes; only the history needs to be
  // memory-backed so jsdom can navigate.
  return createRouter({
    history: createMemoryHistory(),
    routes: appRouter.options.routes,
  })
}

const RETIRED_SLUGS = [
  'sensors',
  'navigation',
  'guidance',
  'seeker',
  'control',
  'allocation',
  'tuning',
  'review',
] as const

describe('GNC legacy router retirements (J-GNC-LIVE-LAB.HARD-DELETE.PHASE-1)', () => {
  let router: ReturnType<typeof createRouter>

  beforeEach(() => {
    router = freshRouter()
  })

  for (const slug of RETIRED_SLUGS) {
    it(`/stage/gnc/${slug} redirects to /stage/gnc/live-lab (Live Lab is the canonical surface)`, async () => {
      await router.push(`/stage/gnc/${slug}`)
      // The redirect target carries the live-lab path.
      expect(router.currentRoute.value.path).toBe('/stage/gnc/live-lab')
      // The route name resolves to the Live Lab — the legacy name no
      // longer mounts the legacy component.
      expect(router.currentRoute.value.name).toBe('stage.gnc.live-lab')
    })

    it(`retired slug "${slug}" carries the gncLegacyRetired meta marker (for Phase 2 audit gate)`, () => {
      // Use the unique route NAME (`stage.gnc.<slug>`) rather than the
      // bare path — other top-level routes may have children with the
      // same path string (e.g. Stage 5 has a `review` of its own), so
      // the path-only lookup catches the wrong entry.
      const matched = router.options.routes
        .flatMap((r) => r.children ?? [])
        .find((r) => r.name === `stage.gnc.${slug}`)
      expect(matched).toBeDefined()
      expect(matched?.meta?.gncLegacyRetired).toBe(true)
    })
  }

  it('the `tuning` slug IS now retired (J-GNC-LIVE-LAB.FLIGHT-PARAMS — moved into the Live Lab Flight Params card)', async () => {
    await router.push('/stage/gnc/tuning')
    // Redirects to the Live Lab like the other retired slugs.
    expect(router.currentRoute.value.path).toBe('/stage/gnc/live-lab')
    expect(router.currentRoute.value.name).toBe('stage.gnc.live-lab')
  })

  it('`/stage/gnc` (no path) still lands on the Live Lab (pre-Phase 1 contract intact)', async () => {
    await router.push('/stage/gnc')
    expect(router.currentRoute.value.path).toBe('/stage/gnc/live-lab')
    expect(router.currentRoute.value.name).toBe('stage.gnc.live-lab')
  })

  it('all 8 retired route NAMES still resolve (Rule #20 — every legacy `router-link :to="{ name }"` callsite keeps working)', () => {
    for (const slug of RETIRED_SLUGS) {
      const resolved = router.resolve({ name: `stage.gnc.${slug}` })
      expect(resolved.href).toBe(`/stage/gnc/${slug}`)
      // The named route MUST exist even though it redirects — an
      // `unknown route` warning here would break the GncWizardNav.
      expect(resolved.matched.length).toBeGreaterThan(0)
    }
  })
})
